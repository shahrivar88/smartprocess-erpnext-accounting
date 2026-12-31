// Balance Conversion: one source header, a standard destination Grid and server-side audit Legs.
const spBalanceForm = {
	MODE: "Balance",
	DELAY: 0,
	TARGET_TABLE: "balance_targets",
	SOURCE_FIELDS: ["source_party_type", "source_party", "source_account"],
	LEGACY_FIELDS: [
		"conversion_amount",
		"target_rate",
		"target_amount",
		"target_party_type",
		"target_party",
		"target_account",
		"balance_conversion_section",
		"balance_target_section",
		"column_break_balance_conversion",
		"column_break_balance_target",
	],
	SUMMARY_FIELDS: ["as_of_balance", "balance_side", "max_convertible", "balance_total_amount", "balance_remaining", "balance_target_total"],
	TARGET_FIELDS: ["conversion_amount", "target_rate", "target_amount", "target_party_type", "target_party", "target_account"],
	MODE_LABELS: { Receipt: "از سند", Balance: "از مانده حساب" },
	BALANCE_SIDE_LABELS: { Debit: "بدهکار", Credit: "بستانکار" },
	OFF_BALANCE_SIDE_LABELS: { Debit: "مقصد بدهکار", Credit: "مقصد بستانکار" },
	MESSAGES: {
		legsLabel: "تخصیص‌های داخلی (فقط برای حسابرسی)",
		targetsLabel: "ردیف‌های تبدیل",
		currencyKept: "ارز پیشنهادی این طرف حساب {0} است. ارز مقصد انتخاب‌شده ({1}) تغییر نکرد.",
		partial:
			"بخشی از مانده حساب از اسنادی است که فعلاً قابل تبدیل نیستند (مثل اسناد استاندارد ERPNext یا سند ثبت مبهم). فقط سقف معتبر سرور قابل ثبت است.",
		overBalance: "مبلغ این تبدیل از مانده قابل‌تبدیل بیشتر است. در حالت «تبدیل خارج از مانده» ثبت مجاز است و اسناد قبلی مصرف نمی‌شوند.",
		invalidRate: "نرخ باید بزرگ‌تر از صفر باشد.",
		destinationNature: "ماهیت حساب مقصد",
		noCapacity: "ظرفیت قابل استفادهٔ این منبع صفر است.",
		emptyTarget: "حداقل یک ردیف مقصد با مبلغ و نرخ معتبر لازم است.",
		legacyTarget: "ردیف ذخیره‌شده نسخه قبل",
	},

	isBalance(frm) {
		return frm.doc.conversion_mode === this.MODE;
	},

	state(frm) {
		if (frm.__sp_balance?.doc !== frm.doc) {
			frm.__sp_balance = {
				doc: frm.doc,
				mode: frm.doc.conversion_mode,
				summaryTimer: null,
				timer: null,
				summaryRequest: 0,
				previewRequest: 0,
				prefilling: false,
				targetsSeeded: false,
			};
		}
		return frm.__sp_balance;
	},

	companyCurrency(frm) {
		return frm.doc.source_currency || spConversionForm.state(frm).companyCurrency || "";
	},

	setup(frm) {
		const legs = spConversionLegs;
		const partyTypes = () => ({ filters: { name: ["in", legs.documentPartyTypes()] } });
		const parties = (partyType, currency) => ({
			query: legs.method(spConversionForm.PARTY_QUERY),
			filters: { party_type: partyType, company: frm.doc.company, currency },
		});
		frm.set_query("source_party_type", partyTypes);
		frm.set_query("source_party", (doc) => parties(doc.source_party_type, this.companyCurrency(frm)));
		frm.set_query("source_account", (doc) => ({
			filters: legs.accountFilters(doc.company, this.companyCurrency(frm), doc.source_party_type, doc.source_party),
		}));
		frm.set_query("target_party_type", this.TARGET_TABLE, partyTypes);
		frm.set_query("target_party", this.TARGET_TABLE, (doc, cdt, cdn) => {
			const row = frappe.get_doc(cdt, cdn);
			return parties(row.target_party_type, doc.target_currency);
		});
		frm.set_query("target_account", this.TARGET_TABLE, (doc, cdt, cdn) => {
			const row = frappe.get_doc(cdt, cdn);
			return {
				filters: legs.accountFilters(doc.company, doc.target_currency, row.target_party_type, row.target_party),
			};
		});
	},

	async refresh(frm) {
		this.applyLayout(frm);
		frm.set_df_property("conversion_mode", "options", this.selectOptions(this.MODE_LABELS));
		frm.refresh_field("conversion_mode");
		frm.set_df_property("balance_side", "options", [{ value: "", label: "" }, ...this.selectOptions(this.BALANCE_SIDE_LABELS)]);
		frm.set_df_property("off_balance_side", "label", this.MESSAGES.destinationNature);
		frm.set_df_property("off_balance_side", "options", [{ value: "", label: "" }, ...this.selectOptions(this.OFF_BALANCE_SIDE_LABELS)]);
		frm.fields_dict.off_balance_side?.$wrapper?.find(".control-label").text(this.MESSAGES.destinationNature);
		if (!this.isBalance(frm)) {
			this.renderLegacy(frm);
			return;
		}
		frm.set_df_property(spConversionLegs.TABLE, "label", this.MESSAGES.legsLabel);
		frm.set_df_property(this.TARGET_TABLE, "label", this.MESSAGES.targetsLabel);
		this.ensureTargetRow(frm);
		this.loadTargetCurrencies(frm);
		this.applyFormatters(frm);
		this.refreshTotals(frm);
		this.renderLegacy(frm);
		if (frm.doc.docstatus === 0) {
			await this.loadSummary(frm);
			if (this.targetRows(frm).some(row => Number(row.conversion_amount) > 0 && Number(row.target_rate) > 0 && !Number(row.target_amount))) {
				await this.preview(frm, true);
			}
		}
		if (!frm.doc.__islocal && frm.doc.name && !frm.doc.name.startsWith("new-")) {
			const doc = frm.doc;
			try {
				const titles = await frappe.xcall(spConversionLegs.method("receipt_conversion_api.get_conversion_party_titles"), { conversion_name: doc.name });
				if (frm.doc === doc && this.isBalance(frm)) {
					spConversionLegs.setTitles(frm.docname, titles);
					this.applyFormatters(frm);
					frm.refresh_field(this.TARGET_TABLE);
					frm.refresh_field("source_party");
				}
			} catch (_) {
				// Display-only enhancement: leave the original link intact.
			}
		}
	},

	applyLayout(frm) {
		const balance = this.isBalance(frm);
		for (const fieldname of this.LEGACY_FIELDS) {
			frm.set_df_property(fieldname, "hidden", 1);
		}
		for (const fieldname of this.SUMMARY_FIELDS) {
			frm.set_df_property(fieldname, "hidden", balance ? 0 : 1);
			frm.refresh_field(fieldname);
		}
		frm.set_df_property("fill_max_convertible", "hidden", balance && frm.doc.docstatus === 0 ? 0 : 1);
		frm.set_df_property("balance_targets_section", "hidden", balance ? 0 : 1);
		frm.set_df_property(this.TARGET_TABLE, "hidden", balance ? 0 : 1);
		frm.set_df_property("balance_legacy_html", "hidden", 1);
		const locked = frm.doc.docstatus > 0;
		frm.set_df_property("legs_section", "hidden", balance && !locked ? 1 : 0);
		if (balance) {
			frm.set_df_property(this.TARGET_TABLE, "read_only", locked ? 1 : 0);
			frm.set_df_property(this.TARGET_TABLE, "cannot_add_rows", locked);
			frm.set_df_property(this.TARGET_TABLE, "cannot_delete_rows", locked);
			frm.set_df_property(spConversionLegs.TABLE, "read_only", 1);
			frm.set_df_property(spConversionLegs.TABLE, "cannot_add_rows", true);
			frm.set_df_property(spConversionLegs.TABLE, "cannot_delete_rows", true);
			frm.set_df_property(spConversionLegs.TABLE, "hidden", locked ? 0 : 1);
			frm.set_df_property(spConversionLegs.TABLE, "label", this.MESSAGES.legsLabel);
		} else {
			frm.set_df_property(this.TARGET_TABLE, "read_only", 1);
			frm.set_df_property(this.TARGET_TABLE, "cannot_add_rows", true);
			frm.set_df_property(this.TARGET_TABLE, "cannot_delete_rows", true);
			frm.set_df_property(spConversionLegs.TABLE, "read_only", locked ? 1 : 0);
			frm.set_df_property(spConversionLegs.TABLE, "cannot_add_rows", locked);
			frm.set_df_property(spConversionLegs.TABLE, "cannot_delete_rows", locked);
			frm.set_df_property(spConversionLegs.TABLE, "hidden", 0);
			frm.set_df_property(spConversionLegs.TABLE, "label", "ردیف‌های تبدیل");
		}
	},

	selectOptions(labels) {
		return Object.entries(labels).map(([value, label]) => ({ value, label }));
	},

	targetRows(frm) {
		return frm.doc[this.TARGET_TABLE] || [];
	},

	hasTargetInput(row) {
		return (this.TARGET_FIELDS || []).some((field) => row[field] !== null && row[field] !== undefined && row[field] !== "" && Number(row[field]) !== 0);
	},

	activeTargets(frm) {
		return this.targetRows(frm).filter((row) => Number(row.conversion_amount) > 0);
	},

	loadTargetCurrencies(frm) {
		for (const row of this.targetRows(frm)) {
			row.company_currency = this.companyCurrency(frm);
			row.target_currency = frm.doc.target_currency || "";
			if (!row.target_party_type) {
				row.target_party_type = frm.doc.source_party_type || null;
			}
		}
	},

	ensureTargetRow(frm) {
		const state = this.state(frm);
		if (!this.isBalance(frm) || frm.doc.docstatus !== 0 || this.targetRows(frm).length) {
			return;
		}
		const legacy = Boolean(frm.doc.target_account);
		const rows = this.targetRows(frm);
		if (!rows.length && legacy) {
			frm.add_child(this.TARGET_TABLE, {
				conversion_amount: frm.doc.conversion_amount,
				target_rate: frm.doc.target_rate,
				target_amount: frm.doc.target_amount,
				target_party_type: frm.doc.target_party_type,
				target_party: frm.doc.target_party,
				target_account: frm.doc.target_account,
				company_currency: this.companyCurrency(frm),
				target_currency: frm.doc.target_currency || "",
			});
			state.targetsSeeded = true;
		} else if (!rows.length && !state.targetsSeeded) {
			state.targetsSeeded = true;
			frm.add_child(this.TARGET_TABLE, {
				company_currency: this.companyCurrency(frm),
				target_currency: frm.doc.target_currency || "",
			});
		}
		frm.refresh_field(this.TARGET_TABLE);
	},

	formatters() {
		return {
			target_party: (value, df, doc, row) => spConversionLegs.escape(spConversionLegs.partyTitle("target", row || doc) || value || ""),
		};
	},

	applyFormatters(frm) {
		const names = [frm.docname, ...this.targetRows(frm).map((row) => row.name)];
		for (const [fieldname, formatter] of Object.entries(this.formatters())) {
			const base = frappe.meta.docfield_map?.["SmartProcess Balance Conversion Target"]?.[fieldname];
			const grid = frm.fields_dict[this.TARGET_TABLE]?.grid;
			const docfields = [base, ...names.map((name) => frappe.meta.get_docfield("SmartProcess Balance Conversion Target", fieldname, name)),
				grid?.fields_map?.[fieldname], ...(grid?.docfields || []).filter(df => df.fieldname === fieldname),
				...(grid?.grid_rows || []).flatMap(row => (row.docfields || []).filter(df => df.fieldname === fieldname))];
			for (const docfield of docfields) {
				if (docfield) {
					docfield.formatter = formatter;
				}
			}
		}
	},

	targetRowAdded(frm, cdt, cdn) {
		const row = frappe.get_doc(cdt, cdn);
		row.company_currency = this.companyCurrency(frm);
		row.target_currency = frm.doc.target_currency || "";
		row.target_party_type = frm.doc.source_party_type || null;
		row.target_amount = 0;
		this.refreshTotals(frm);
		this.schedulePreview(frm);
	},

	targetRowRemoved(frm) {
		this.refreshTotals(frm);
		this.schedulePreview(frm);
		this.renderLegacy(frm);
	},

	refreshTotals(frm) {
		const total = this.targetRows(frm).reduce((sum, row) => sum + (Number(row.conversion_amount) || 0), 0);
		const targetTotal = this.targetRows(frm).reduce((sum, row) => sum + (Number(row.target_amount) || 0), 0);
		const off = Number(frm.doc.off_balance_conversion);
		const max = Number(frm.doc.max_convertible);
		const remaining = off ? null : Math.max((Number.isFinite(max) ? max : 0) - total, 0);
		this.setNumberField(frm, "balance_total_amount", total);
		this.setNumberField(frm, "balance_target_total", targetTotal);
		this.setNumberField(frm, "balance_remaining", remaining);
		this.showDifference(frm);
	},

	setNumberField(frm, fieldname, value) {
		const next = value === null || value === undefined ? null : String(value);
		if ((frm.doc[fieldname] ?? null) !== next) {
			frm.doc[fieldname] = next;
			frm.refresh_field(fieldname);
		}
	},

	async modeChanged(frm) {
		const state = this.state(frm);
		if (frm.doc.docstatus !== 0) {
			return;
		}
		const next = frm.doc.conversion_mode;
		if (next === state.mode) {
			return;
		}
		state.mode = next;
		state.summaryRequest++;
		state.previewRequest++;
		clearTimeout(state.summaryTimer);
		clearTimeout(state.timer);
		this.applyLayout(frm);
		if (next === this.MODE) {
			this.ensureTargetRow(frm);
			await this.refresh(frm);
			return;
		}
		await spConversionForm.refresh(frm);
		spConversionSides.refresh(frm);
	},

	async sourcePartyTypeChanged(frm) {
		if (frm.doc.source_party) {
			await frm.set_value("source_party", "");
		}
		this.scheduleSummary(frm);
	},

	async sourcePartyChanged(frm) {
		const doc = frm.doc;
		if (doc.source_party && !doc.source_account && this.companyCurrency(frm)) {
			const account = await this.partyAccount(frm, doc.source_party_type, doc.source_party, this.companyCurrency(frm));
			if (account && !frm.doc.source_account) {
				await frm.set_value("source_account", account);
			}
		}
		this.scheduleSummary(frm);
	},

	sourceAccountChanged(frm) {
		this.scheduleSummary(frm);
	},

	postingDateChanged(frm) {
		this.scheduleSummary(frm);
	},

	async targetPartyTypeChanged(frm, cdt, cdn) {
		if (!cdt || !cdn || this.state(frm).prefilling || frm.doc.docstatus !== 0) {
			return;
		}
		this.schedulePreview(frm);
		const row = frappe.get_doc(cdt, cdn);
		if (row.target_party) {
			await frappe.model.set_value(cdt, cdn, "target_party", "");
		}
		if (row.target_account) await frappe.model.set_value(cdt, cdn, "target_account", "");
	},

	async targetPartyChanged(frm, cdt, cdn) {
		if (!cdt || !cdn) {
			return;
		}
		const row = frappe.get_doc(cdt, cdn);
		if (row.target_party && !row.target_party_type) row.target_party_type = frm.doc.source_party_type || null;
		if (this.state(frm).prefilling || !row.target_party) {
			this.schedulePreview(frm);
			return;
		}
		await this.suggestTargetCurrency(frm, row.target_party_type, row.target_party);
		if (row.target_party && !row.target_account && frm.doc.target_currency) {
			const account = await this.partyAccount(frm, row.target_party_type, row.target_party, frm.doc.target_currency);
			if (account && !row.target_account) {
				await frappe.model.set_value(cdt, cdn, "target_account", account);
			}
		}
		this.schedulePreview(frm);
	},

	targetAmountChanged(frm) {
		this.schedulePreview(frm);
		this.refreshTotals(frm);
	},

	// A Party with a default currency fills only an empty Target Currency.
	async suggestTargetCurrency(frm, partyType, party) {
		if (!partyType || !frm.doc.company) {
			return;
		}
		const currency = await frappe.xcall(
			spConversionLegs.method("v2_api.get_party_suggested_currency"),
			{ party_type: partyType, party, company: frm.doc.company },
			"GET",
		);
		if (!currency || currency === this.companyCurrency(frm)) {
			return;
		}
		if (!frm.doc.target_currency) {
			await frm.set_value("target_currency", currency);
		} else if (frm.doc.target_currency !== currency) {
			frappe.show_alert({ message: __(this.MESSAGES.currencyKept, [currency, frm.doc.target_currency]), indicator: "orange" });
		}
	},

	partyAccount(frm, partyType, party, currency) {
		return frappe.xcall(spConversionLegs.method("v2_api.get_receipt_party_account_suggestion"), {
			party_type: partyType,
			party,
			company: frm.doc.company,
			currency,
		});
	},

	currencyChanged(frm) {
		this.loadTargetCurrencies(frm);
		this.schedulePreview(frm);
		this.scheduleSummary(frm);
	},

	async fillMax(frm) {
		if (frm.doc.docstatus !== 0 || !this.isBalance(frm)) {
			return;
		}
		if (frm.doc.company && this.SOURCE_FIELDS.every((fieldname) => frm.doc[fieldname])) {
			await this.loadSummary(frm);
		}
		const offBalance = Number(frm.doc.off_balance_conversion);
		const balance = Math.abs(Number(frm.doc.as_of_balance) || 0);
		const maximum = Number(frm.doc.max_convertible || 0);
		if (!offBalance && balance > maximum) {
			frappe.show_alert({ message: this.MESSAGES.partial, indicator: "orange" });
		}
		const base = offBalance ? balance : maximum;
		if (offBalance) this.ensureOffBalanceSide(frm);
		const rows = this.targetRows(frm);
		const selected = frm.fields_dict[this.TARGET_TABLE]?.grid?.get_selected_children?.()[0] || rows[0];
		if (!selected) {
			frappe.show_alert({ message: this.MESSAGES.emptyTarget, indicator: "orange" });
			return;
		}
		const used = rows
			.filter((row) => row.name !== selected.name)
			.reduce((sum, row) => sum + (Number(row.conversion_amount) || 0), 0);
		const available = Math.max(base - used, 0);
		if (available <= 0) {
			frappe.show_alert({ message: this.MESSAGES.noCapacity, indicator: "blue" });
			return;
		}
		await frappe.model.set_value(selected.doctype, selected.name, "conversion_amount", available);
		this.refreshTotals(frm);
		await this.preview(frm);
	},

	async loadSummary(frm) {
		const state = this.state(frm);
		const doc = frm.doc;
		if (!this.isBalance(frm) || doc.docstatus !== 0) {
			return;
		}
		const request = ++state.summaryRequest;
		if (!doc.company || !this.SOURCE_FIELDS.every((fieldname) => doc[fieldname])) {
			this.showSummary(frm, null);
			return;
		}
		const summary = await frappe.xcall(spConversionLegs.method("balance_conversion_api.get_balance_summary"), {
			company: doc.company,
			source_party_type: doc.source_party_type,
			source_party: doc.source_party,
			source_account: doc.source_account,
			posting_date: doc.posting_date || null,
			target_currency: doc.target_currency || null,
		});
		if (request !== state.summaryRequest || state.doc !== frm.doc || !this.isBalance(frm)) {
			return;
		}
		this.showSummary(frm, summary);
		if (summary?.suggestion) {
			await this.prefill(frm, summary.suggestion);
		}
		this.refreshTotals(frm);
	},

	showSummary(frm, summary) {
		spConversionLegs.setTitles(frm.docname, summary?.titles || {});
		const values = this.summaryValues(summary);
		for (const [fieldname, value] of Object.entries(values)) {
			if ((frm.doc[fieldname] ?? null) !== value) {
				frm.doc[fieldname] = value;
				frm.refresh_field(fieldname);
			}
		}
		frm.set_df_property("source_account", "description", summary?.error ? frappe.utils.escape_html(summary.error) : "");
		this.showDifference(frm);
	},

	summaryValues(summary) {
		const ok = summary && !summary.error;
		const number = (value) => (ok && value !== null && value !== undefined ? Number(value) : null);
		return {
			as_of_balance: number(summary?.as_of_balance),
			balance_side: (ok && summary.balance_side) || "",
			max_convertible: number(summary?.max_convertible),
			...(ok && summary.company_currency ? { source_currency: summary.company_currency } : {}),
		};
	},

	showDifference(frm) {
		if (Number(frm.doc.off_balance_conversion)) {
			frm.set_df_property("max_convertible", "description", this.MESSAGES.overBalance);
			return;
		}
		const differs = this.differs(frm.doc.as_of_balance, frm.doc.max_convertible);
		frm.set_df_property("max_convertible", "description", differs ? this.MESSAGES.partial : "");
	},

	differs(balance, maximum) {
		return balance !== null && balance !== undefined && maximum !== null && maximum !== undefined && Number(balance) !== Number(maximum);
	},

	// A suggestion fills only an empty destination row.
	async prefill(frm, suggestion) {
		const state = this.state(frm);
		if (!suggestion?.target_account || state.prefilling || !this.isBalance(frm) || frm.doc.docstatus !== 0) {
			return;
		}
		const rows = this.targetRows(frm);
		// Summary refresh must never create another destination for an existing conversion.
		// Only initialize a single untouched placeholder (party type may be defaulted).
		if (rows.length > 1 || rows.some((entry) => this.TARGET_FIELDS
			.filter((field) => field !== "target_party_type")
			.some((field) => entry[field] != null && entry[field] !== "" && Number(entry[field]) !== 0))) {
			return;
		}
		let row = rows[0];
		if (!row) {
			row = frm.add_child(this.TARGET_TABLE, {
				company_currency: this.companyCurrency(frm),
				target_currency: frm.doc.target_currency || "",
			});
			frm.refresh_field(this.TARGET_TABLE);
		}
		state.prefilling = true;
		try {
			await frappe.model.set_value(row.doctype, row.name, "target_party_type", suggestion.target_party ? suggestion.target_party_type || frm.doc.source_party_type || "" : "");
			await frappe.model.set_value(row.doctype, row.name, "target_party", suggestion.target_party || "");
			await frappe.model.set_value(row.doctype, row.name, "target_account", suggestion.target_account);
		} finally {
			state.prefilling = false;
		}
	},

	schedulePreview(frm) {
		const state = this.state(frm);
		clearTimeout(state.timer);
		state.timer = setTimeout(() => this.preview(frm), this.DELAY);
	},

	scheduleSummary(frm) {
		const state = this.state(frm);
		clearTimeout(state.summaryTimer);
		state.summaryTimer = setTimeout(() => this.loadSummary(frm), this.DELAY);
	},

	async preview(frm, missingOnly = false) {
		const state = this.state(frm);
		const doc = frm.doc;
		if (!this.isBalance(frm) || doc.docstatus !== 0 || !doc.company || !doc.target_currency) {
			return;
		}
		const candidates = this.activeTargets(frm).filter(row => !missingOnly || (!Number(row.target_amount) && Number(row.target_rate) > 0));
		if (candidates.some((row) => !(Number(row.target_rate) > 0))) {
			frm.set_df_property(this.TARGET_TABLE, "description", this.MESSAGES.invalidRate);
			frappe.show_alert({ message: this.MESSAGES.invalidRate, indicator: "orange" });
			return;
		}
		frm.set_df_property(this.TARGET_TABLE, "description", "");
		const rows = candidates.filter((row) => Number(row.target_rate) > 0);
		if (!rows.length) {
			return;
		}
		const request = ++state.previewRequest;
		const inputs = new Map(rows.map(row => [row, [row.conversion_amount, row.target_rate]]));
		const currency = doc.target_currency;
		const amounts = await frappe.xcall(spConversionLegs.method("receipt_conversion_api.preview_target_amounts"), {
			company: doc.company,
			target_currency: doc.target_currency,
			legs: spConversionLegs.previewPayload(rows),
		});
		if (request !== state.previewRequest || state.doc !== frm.doc || !this.isBalance(frm)) {
			return;
		}
		for (const row of rows) {
			const [amount, rate] = inputs.get(row);
			if (doc.docstatus !== 0 || doc.target_currency !== currency || !this.targetRows(frm).includes(row) || row.conversion_amount !== amount || row.target_rate !== rate || (missingOnly && Number(row.target_amount))) continue;
			const value = spConversionLegs.previewValue(amounts?.[row.name]);
			if (value === null) continue;
			if ((row.target_amount ?? null) !== value) {
				await frappe.model.set_value(row.doctype, row.name, "target_amount", value);
			}
		}
		this.refreshTotals(frm);
	},

	// UI default only: Credit is proposed when the option is enabled on an editable
	// Balance form; an explicit Debit (or Credit) choice is never overwritten.
	ensureOffBalanceSide(frm) {
		if (!this.isBalance(frm) || frm.doc.docstatus !== 0 || !Number(frm.doc.off_balance_conversion)) {
			return false;
		}
		if (["Debit", "Credit"].includes(frm.doc.off_balance_side)) {
			return false;
		}
		frm.doc.off_balance_side = "Credit";
		frm.refresh_field("off_balance_side");
		return true;
	},

	offBalanceChanged(frm) {
		if (!Number(frm.doc.off_balance_conversion)) {
			if (frm.doc.off_balance_side) {
				frm.doc.off_balance_side = "";
				frm.refresh_field("off_balance_side");
			}
		} else {
			this.ensureOffBalanceSide(frm);
		}
		this.refreshTotals(frm);
	},

	renderLegacy(frm) {
		const wrapper = frm.fields_dict.balance_legacy_html?.$wrapper;
		if (!wrapper) {
			return;
		}
		const rows = this.targetRows(frm);
		const show = this.isBalance(frm) && frm.doc.docstatus > 0 && !rows.length && (frm.doc.target_amount || frm.doc.target_account);
		frm.set_df_property("balance_legacy_html", "hidden", show ? 0 : 1);
		if (!show) {
			wrapper.hide();
			wrapper.empty();
			return;
		}
		const escape = (value) => frappe.utils.escape_html(value ?? "");
		const cells = [
			["مبلغ تبدیل", frm.doc.conversion_amount],
			["نرخ", frm.doc.target_rate],
			["مبلغ ارز مقصد", frm.doc.target_amount],
			["نوع طرف مقصد", frm.doc.target_party_type],
			["طرف مقصد", frm.doc.target_party],
			["حساب مقصد", frm.doc.target_account],
		]
			.map(([label, value]) => `<th>${escape(label)}</th><td>${escape(value)}</td>`)
			.join("");
		wrapper.show();
		wrapper.html(`<div dir="rtl" class="sp-balance-legacy"><div class="text-muted small">${escape(this.MESSAGES.legacyTarget)}</div><table class="table table-bordered table-sm small"><tbody><tr>${cells}</tr></tbody></table></div>`);
	},
};

if (typeof module === "object" && module.exports) {
	module.exports = spBalanceForm;
}
