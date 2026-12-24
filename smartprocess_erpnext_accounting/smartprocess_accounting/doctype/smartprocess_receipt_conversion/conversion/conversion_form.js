// Conversion form: two independent side grids, a read-only source summary and server previews.
const spConversionNumberWrappers = new WeakSet();

const spConversionForm = {
	PREVIEW_DELAY: 300,
	TABLES: [
		{ table: "payer_rows", side: "Payer", summary: "payer_summary_html", section: "payer_conversion_section" },
		{ table: "receiver_rows", side: "Receiver", summary: "receiver_summary_html", section: "receiver_conversion_section" },
	],
	LEGACY_TABLE: "legs",
	NUMBER_FIELDS: [
		"original_amount",
		"already_converted",
		"remaining_amount",
		"conversion_amount",
		"target_rate",
		"target_amount",
	],
	LIVE_FIELDS: ["conversion_amount", "target_rate", "common_target_rate"],
	PARTY_QUERY: "v2_api.party_currency_query",
	MESSAGES: {
		currencyChange:
			"با تغییر ارز مقصد، حساب و طرف مقصد، نرخ و مبلغ ارز مقصد همه ردیف‌ها پاک می‌شود و پیشنهادهای ارز جدید بارگذاری می‌شود. «مبلغ تبدیل» حفظ می‌شود. ادامه می‌دهید؟",
		noLegs: "این سند سمتی به ارز پایه شرکت برای تبدیل ندارد.",
		foreignSides:
			"این سند سمت ارزی هم دارد. فقط ردیف‌های با ارز پایه شرکت برای تبدیل در این مرحله نمایش داده می‌شوند.",
		expenseSides:
			"ردیف‌های هزینه و درآمد قابل تبدیل نیستند و کنار گذاشته شدند؛ فقط حساب‌های ترازنامه‌ای برای تبدیل نمایش داده می‌شوند.",
		allZero: "حداقل یک ردیف باید «مبلغ تبدیل» بزرگ‌تر از صفر داشته باشد.",
		restore: "بازگرداندن ردیف‌های سند",
		restoreNone: "ردیفی برای بازگرداندن نیست.",
		noRemaining: "مانده قابل تبدیل این ردیف صفر است.",
		noSource: "برای افزودن ردیف، یک ردیف مبدأ معتبر از همین جدول انتخاب کنید.",
		emptySummary: "برای نمایش خلاصه، سند مبدأ و ارز مقصد را انتخاب کنید.",
	},
	state(frm) {
		if (frm.__sp_conversion?.doc !== frm.doc) {
			frm.__sp_conversion = {
				doc: frm.doc,
				currency: frm.doc.target_currency || "",
				companyCurrency: undefined,
				touched: new Set(),
				reverting: false,
				timer: null,
				sourceRevision: 0,
				previewRequest: 0,
				noteRequest: 0,
				contextRequest: 0,
				numberSettings: null,
				loaded: false,
				titles: {},
				sourceSummary: null,
				summaryReceipt: null,
				sideSummaries: null,
			};
		}
		return frm.__sp_conversion;
	},

	setup(frm) {
		const legs = spConversionLegs;
		frm.set_query("source_receipt", () => ({ query: legs.method("source_document_query.source_document_query"), filters: legs.SOURCE_FILTERS }));
		frm.set_query("target_currency", () => ({ filters: legs.currencyFilters(this.state(frm).companyCurrency) }));
		for (const grid of this.TABLES) {
			frm.set_query("target_party_type", grid.table, () => ({ filters: { name: ["in", legs.documentPartyTypes()] } }));
			frm.set_query("target_account", grid.table, (doc, cdt, cdn) => {
				const row = frappe.get_doc(cdt, cdn);
				return { filters: legs.accountFilters(doc.company, doc.target_currency, row.target_party_type, row.target_party) };
			});
			frm.set_query("target_party", grid.table, (doc, cdt, cdn) => {
				const row = frappe.get_doc(cdt, cdn);
				return {
					query: legs.method(this.PARTY_QUERY),
					filters: { party_type: row.target_party_type, company: doc.company, currency: doc.target_currency },
				};
			});
		}
	},

	async refresh(frm) {
		this.clearSummaries(frm);
		if (!spConversionSides.isReceiptMode(frm.doc)) {
			return;
		}
		const state = this.state(frm);
		const isCurrent = this.sourceIsCurrent(frm);
		const locked = frm.doc.docstatus > 0;
		for (const grid of this.TABLES) {
			frm.set_df_property(grid.table, "read_only", locked ? 1 : 0);
			frm.set_df_property(grid.table, "cannot_add_rows", locked);
			frm.set_df_property(grid.table, "cannot_delete_rows", locked);
			frm.set_df_property(grid.table, "hidden", 0);
		}
		frm.set_df_property(this.LEGACY_TABLE, "read_only", 1);
		frm.set_df_property(this.LEGACY_TABLE, "cannot_add_rows", true);
		frm.set_df_property(this.LEGACY_TABLE, "cannot_delete_rows", true);
		if (this.applyFormatters(frm)) {
			this.refreshGrids(frm);
		}
		this.installNumbers(frm);
		spReceiptNumbers.prepare(frm, frm.fields_dict[spCommonRate.FIELD], this.numberOptions(frm));
		frm.set_df_property("conversion_mode", "options", [
			{ value: "Receipt", label: "از سند" },
			{ value: "Balance", label: "از مانده حساب" },
		]);
		frm.refresh_field("conversion_mode");
		this.setModeLabel(frm);
		setTimeout(() => this.setModeLabel(frm), 300);
		await this.loadCompanyCurrency(frm, state);
		if (!isCurrent()) {
			return;
		}
		if (frm.doc.__islocal) {
			this.prepareNewDoc(frm);
		}
		spConversionSides.refresh(frm);
		if (frm.doc.docstatus > 0) {
			await this.loadSavedContext(frm);
			return;
		}
		if (!this.hasInputRows(frm) && (frm.doc.legs || []).length && !Number(frm.doc.conversion_rows_mode)) {
			this.seedLegacyRows(frm);
		}
		if (this.hasInputRows(frm)) {
			state.loaded = true;
			const isCurrentSource = this.sourceIsCurrent(frm);
			await this.loadSourceContext(frm);
			if (!isCurrentSource()) {
				return;
			}
			await this.loadReceiptNote(frm);
			if (isCurrentSource()) {
				this.schedulePreview(frm);
			}
			return;
		}
		if (this.canLoadSource(frm) && !state.loaded) {
			await this.loadLegs(frm, false);
			return;
		}
		this.renderSourceSummary(frm);
		this.renderSideSummaries(frm);
	},

	clearSummaries(frm) {
		const state = this.state(frm);
		state.sourceRevision++;
		clearTimeout(state.timer);
		state.sideSummaries = null;
		frm.fields_dict.source_summary_html?.$wrapper?.html("");
		for (const grid of this.TABLES) {
			frm.fields_dict[grid.summary]?.$wrapper?.html("");
		}
		this.showReceiptNote(frm, "");
	},

	sourceIsCurrent(frm) {
		const state = this.state(frm);
		const { source_receipt, target_currency } = frm.doc;
		const docname = frm.docname;
		const revision = state.sourceRevision;
		return () => state.doc === frm.doc && frm.docname === docname && state.sourceRevision === revision
			&& frm.doc.source_receipt === source_receipt && frm.doc.target_currency === target_currency
			&& spConversionSides.isReceiptMode(frm.doc);
	},

	setModeLabel(frm) {
		const label = frm.doc.conversion_mode === "Balance" ? "از مانده حساب" : "از سند";
		const wrapper = frm.fields_dict.conversion_mode?.$wrapper;
		const value = wrapper?.find(".control-value");
		if (value?.length) {
			value.text(label);
		}
	},

	numberOptions(frm) {
		return { live: this.LIVE_FIELDS, state: this.state(frm) };
	},

	rows(frm, table) {
		if (table) {
			return frm.doc[table] || [];
		}
		const inputs = this.inputRows(frm);
		return inputs.length ? inputs : frm.doc[this.LEGACY_TABLE] || [];
	},

	inputRows(frm) {
		return ["receiver_rows", "payer_rows"].flatMap((table) => frm.doc[table] || []);
	},

	hasInputRows(frm) {
		return this.TABLES.some((grid) => (frm.doc[grid.table] || []).some((row) => row.source_pair));
	},

	gridForSide(side) {
		return this.TABLES.find((grid) => grid.side === side);
	},

	prepareNewDoc(frm) {
		for (const grid of this.TABLES) {
			const rows = frm.doc[grid.table] || [];
			const kept = rows.filter((row) => row.source_pair);
			if (kept.length !== rows.length) {
				frm.doc[grid.table] = kept;
				frm.refresh_field(grid.table);
			}
		}
		if (frm.doc.target_currency && frm.doc.target_currency === this.state(frm).companyCurrency) {
			frm.doc.target_currency = "";
			this.state(frm).currency = "";
			frm.refresh_field("target_currency");
		}
	},

	rowAdded(frm, cdt, cdn, table, side) {
		if (frm.doc.docstatus !== 0 || !spConversionSides.isReceiptMode(frm.doc)) {
			return;
		}
		const row = frappe.get_doc(cdt, cdn);
		if (!row || row.source_pair) {
			return;
		}
		const candidates = (frm.doc[table] || []).filter((entry) => entry.name !== cdn && entry.source_pair);
		const checked = frm.fields_dict[table]?.grid?.get_selected_children?.() || [];
		const source = checked.find((entry) => entry.name !== cdn && entry.source_pair) || candidates[candidates.length - 1];
		if (!source) {
			frm.doc[table] = (frm.doc[table] || []).filter((entry) => entry.name !== cdn);
			frm.refresh_field(table);
			frappe.msgprint(this.MESSAGES.noSource);
			return;
		}
		this.applySourceFields(row, source);
		row.source_side = side;
		row.target_currency = frm.doc.target_currency || "";
		row.conversion_amount = 0;
		Object.assign(row, spConversionLegs.clearedTargets());
		row.target_party_type ||= row.source_party_type || undefined;
		if (spCommonRate.isOn(frm.doc) && spCommonRate.hasRate(frm.doc)) {
			row.target_rate = frm.doc[spCommonRate.FIELD];
		}
		frm.doc.conversion_rows_mode = 1;
		this.refreshGrids(frm);
		this.schedulePreview(frm);
	},

	legsAdded(frm, cdt, cdn) {
		const row = frappe.get_doc(cdt, cdn);
		const grid = row ? this.gridForSide(row.source_side) : null;
		if (grid) {
			return this.rowAdded(frm, cdt, cdn, grid.table, grid.side);
		}
	},

	rowRemoved(frm, table) {
		frm.doc.conversion_rows_mode = 1;
		this.refreshGrids(frm);
		this.schedulePreview(frm);
	},

	removeRestoreButton(frm) {
		if (typeof frm.remove_custom_button === "function") {
			frm.remove_custom_button(this.MESSAGES.restore);
		}
	},

	seedLegacyRows(frm) {
		const legs = frm.doc[this.LEGACY_TABLE] || [];
		if (!legs.length) {
			return;
		}
		for (const leg of legs) {
			const grid = this.gridForSide(leg.source_side);
			if (!grid) {
				continue;
			}
			const row = { ...leg };
			delete row.name;
			row.source_side = grid.side;
			row.target_currency = frm.doc.target_currency || row.target_currency || "";
			row.target_party_type ||= row.source_party_type || undefined;
			frm.add_child(grid.table, row);
		}
		frm.doc[this.LEGACY_TABLE] = [];
		frm.doc.conversion_rows_mode = 1;
		this.refreshGrids(frm);
	},

	refreshGrids(frm) {
		for (const grid of this.TABLES) {
			frm.refresh_field(grid.table);
		}
		frm.refresh_field(this.LEGACY_TABLE);
		spCommonRate.lockRows(frm);
	},

	async loadReceiptNote(frm) {
		const state = this.state(frm);
		const isCurrent = this.sourceIsCurrent(frm);
		const receipt = frm.doc.source_receipt;
		if (!spConversionSides.isReceiptMode(frm.doc) || !receipt) {
			return;
		}
		const request = ++state.noteRequest;
		const counts = await frappe.xcall(spConversionLegs.method("receipt_conversion_api.get_side_skip_counts"), {
			source_receipt: receipt,
		});
		if (request === state.noteRequest && isCurrent()) {
			this.showReceiptNote(frm, this.sourceNote(counts));
		}
	},

	sourceNote(response) {
		if (response?.error) {
			return response.error;
		}
		const notes = [];
		if (Number(response?.foreign_sides) > 0) {
			notes.push(this.MESSAGES.foreignSides);
		}
		if (Number(response?.expense_sides) > 0) {
			notes.push(this.MESSAGES.expenseSides);
		}
		return notes.join(" ");
	},

	canLoadSource(frm) {
		return frm.doc.docstatus === 0 && spConversionSides.isReceiptMode(frm.doc) && Boolean(frm.doc.source_receipt);
	},

	canLoad(frm) {
		return this.canLoadSource(frm) && Boolean(frm.doc.target_currency);
	},

	async receiptChanged(frm) {
		if (frm.doc.docstatus !== 0 || !spConversionSides.isReceiptMode(frm.doc)) {
			return;
		}
		const state = this.state(frm);
		this.clearSummaries(frm);
		state.touched.clear();
		state.loaded = false;
		state.sourceSummary = null;
		state.summaryReceipt = null;
		state.titles = {};
		for (const grid of this.TABLES) {
			frm.clear_table(grid.table);
		}
		frm.clear_table(this.LEGACY_TABLE);
		this.refreshGrids(frm);
		this.renderSourceSummary(frm);
		this.renderSideSummaries(frm);
		if (this.canLoadSource(frm)) {
			await this.loadLegs(frm, false);
		}
	},

	showReceiptNote(frm, message) {
		frm.set_df_property("source_receipt", "description", message ? frappe.utils.escape_html(message) : "");
	},

	async currencyChanged(frm) {
		const state = this.state(frm);
		const next = frm.doc.target_currency || "";
		if (state.reverting || next === state.currency || frm.doc.docstatus !== 0) {
			return;
		}
		if (state.currency && spConversionLegs.hasTargetInput(this.inputRows(frm), state.touched)) {
			if (!(await this.confirm(this.MESSAGES.currencyChange))) {
				return this.revertCurrency(frm, state);
			}
		}
		const previous = state.currency;
		state.currency = next;
		state.touched.clear();
		if (previous) {
			spCommonRate.clear(frm);
		}
		for (const row of this.inputRows(frm)) {
			Object.assign(row, spConversionLegs.clearedTargets(), { target_currency: next });
			row.target_party_type ||= row.source_party_type || undefined;
		}
		this.refreshGrids(frm);
		if (next && this.canLoad(frm)) {
			return this.loadLegs(frm, true);
		}
		this.renderSideSummaries(frm);
	},

	async revertCurrency(frm, state) {
		state.reverting = true;
		try {
			await frm.set_value("target_currency", state.currency);
		} finally {
			state.reverting = false;
		}
	},

	async loadLegs(frm, merge) {
		const state = this.state(frm);
		const isCurrent = this.sourceIsCurrent(frm);
		const request = ++state.contextRequest;
		const response = await frappe.xcall(spConversionLegs.method("receipt_conversion_api.get_conversion_legs"), {
			source_receipt: frm.doc.source_receipt,
			target_currency: frm.doc.target_currency || null,
		});
		if (request !== state.contextRequest || !isCurrent()) {
			return;
		}
		await this.adoptCompany(frm, state, response?.company);
		if (request !== state.contextRequest || !isCurrent()) {
			return;
		}
		this.showReceiptNote(frm, this.sourceNote(response));
		this.setContext(frm, response);
		if (response?.error) {
			if (!merge) {
				for (const grid of this.TABLES) {
					frm.clear_table(grid.table);
				}
			}
			this.refreshGrids(frm);
			this.renderSourceSummary(frm);
			this.renderSideSummaries(frm);
			return;
		}
		const server = this.serverSides(response);
		if (merge && (state.loaded || this.hasInputRows(frm))) {
			this.mergeServerRows(frm, server);
		} else {
			this.replaceServerRows(frm, server);
		}
		state.loaded = true;
		frm.doc.conversion_rows_mode = 1;
		this.refreshGrids(frm);
		this.applyFormatters(frm);
		this.renderSourceSummary(frm);
		if (!this.inputRows(frm).length) {
			frappe.show_alert({ message: this.MESSAGES.noLegs, indicator: "orange" });
		}
		await spCommonRate.apply(frm);
		if (isCurrent()) {
			this.schedulePreview(frm);
		}
	},

	serverSides(response) {
		const flat = response?.legs || [];
		return {
			Payer: response?.payer_legs || flat.filter((leg) => leg.source_side === "Payer"),
			Receiver: response?.receiver_legs || flat.filter((leg) => leg.source_side === "Receiver"),
		};
	},

	replaceServerRows(frm, server) {
		for (const grid of this.TABLES) {
			frm.clear_table(grid.table);
			for (const leg of server[grid.side] || []) {
				frm.add_child(grid.table, this.normalizedRow(frm, leg, grid.side));
			}
		}
	},

	mergeServerRows(frm, server) {
		for (const grid of this.TABLES) {
			const fresh = server[grid.side] || [];
			const byKey = new Map(fresh.map((leg) => [spConversionLegs.key(leg), leg]));
			const kept = [];
			for (const row of frm.doc[grid.table] || []) {
				const source = byKey.get(spConversionLegs.key(row));
				if (!source) {
					continue;
				}
				this.applySourceFields(row, source);
				row.source_side = grid.side;
				row.target_currency = frm.doc.target_currency || "";
				if (!row.target_party && !row.target_account && !Number(row.target_rate)) {
					this.applySuggestion(row, source);
				}
				kept.push(row);
			}
			frm.doc[grid.table] = kept;
		}
	},

	normalizedRow(frm, leg, side) {
		const row = spConversionLegs.rowFrom(leg, frm.doc.target_currency, Number(leg.remaining_amount) || 0);
		row.source_side = side;
		row.target_party_type ||= row.source_party_type || undefined;
		return row;
	},

	applySuggestion(row, source) {
		row.target_party = source.target_party ?? undefined;
		row.target_account = source.target_account ?? null;
		row.target_party_type = source.target_party_type || row.source_party_type || undefined;
	},

	applySourceFields(row, server) {
		for (const fieldname of spConversionLegs.SOURCE_FIELDS) {
			if (server[fieldname] !== null && server[fieldname] !== undefined) {
				row[fieldname] = server[fieldname];
			}
		}
	},

	async loadSourceContext(frm) {
		if (!frm.doc.source_receipt) {
			this.renderSourceSummary(frm);
			this.renderSideSummaries(frm);
			return;
		}
		const state = this.state(frm);
		const isCurrent = this.sourceIsCurrent(frm);
		const request = ++state.contextRequest;
		const response = await frappe.xcall(spConversionLegs.method("receipt_conversion_api.get_conversion_legs"), {
			source_receipt: frm.doc.source_receipt,
			target_currency: frm.doc.target_currency || null,
		});
		if (request !== state.contextRequest || !isCurrent()) {
			return;
		}
		await this.adoptCompany(frm, state, response?.company);
		if (request !== state.contextRequest || !isCurrent()) {
			return;
		}
		this.showReceiptNote(frm, this.sourceNote(response));
		this.setContext(frm, response);
		this.applyFormatters(frm);
		this.refreshGrids(frm);
		this.renderSourceSummary(frm);
		this.renderSideSummaries(frm);
	},

	setContext(frm, response) {
		const state = this.state(frm);
		state.titles = response?.titles || {};
		state.sourceSummary = response?.summary || [];
		state.summaryReceipt = frm.doc.source_receipt;
		spConversionLegs.setTitles(frm.docname, state.titles);
	},

	async loadSavedContext(frm) {
		const state = this.state(frm);
		const isCurrent = this.sourceIsCurrent(frm);
		const hasSideInputs = this.inputRows(frm).length > 0;
		const legacy = !hasSideInputs && (frm.doc[this.LEGACY_TABLE] || []).length > 0;
		for (const grid of this.TABLES) {
			frm.set_df_property(grid.table, "hidden", legacy ? 1 : 0);
			frm.set_df_property(grid.summary, "hidden", legacy ? 1 : 0);
			frm.set_df_property(grid.section, "hidden", legacy ? 1 : 0);
		}
		const rows = hasSideInputs ? this.inputRows(frm) : frm.doc[this.LEGACY_TABLE] || [];
		state.sourceSummary = this.storedSummary(frm, rows);
		state.summaryReceipt = frm.doc.source_receipt;
		state.sideSummaries = this.storedSideSummaries(frm, rows);
		this.renderSourceSummary(frm);
		this.renderSideSummaries(frm);
		try {
			const titles = await frappe.xcall(spConversionLegs.method("receipt_conversion_api.get_conversion_party_titles"), {
				conversion_name: frm.doc.name,
			});
			if (isCurrent()) {
				state.titles = titles || {};
				spConversionLegs.setTitles(frm.docname, state.titles);
				state.sourceSummary = this.storedSummary(frm, rows);
				this.applyFormatters(frm);
				this.refreshGrids(frm);
				this.renderSourceSummary(frm);
			}
		} catch (error) {
			// Titles are a display enhancement; stored rows remain readable without them.
		}
	},

	storedSummary(frm, rows) {
		const status = frm.doc.docstatus === 2 ? "لغو‌شده" : "ثبت‌شده";
		const seen = new Map();
		for (const row of rows || []) {
			const key = spConversionLegs.key(row);
			if (seen.has(key)) {
				continue;
			}
			const party_type = row.source_party_type || null;
			const party = row.source_party || null;
			seen.set(key, {
				source_pair: row.source_pair,
				source_posting: row.source_posting,
				pair_index: row.pair_index || row.idx,
				source_side: row.source_side,
				source_party_type: party_type,
				source_party: party,
				source_party_title: spConversionLegs.partyTitle("source", row) || party,
				source_account: row.source_account,
				source_currency: row.company_currency || frm.doc.source_currency,
				original_amount: row.original_amount,
				already_converted: row.already_converted,
				remaining_amount: row.remaining_amount,
				eligible: true,
				reason: null,
				status,
			});
		}
		return [...seen.values()];
	},

	storedSideSummaries(frm, rows) {
		const result = {};
		for (const grid of this.TABLES) {
			const sideRows = (rows || []).filter((row) => row.source_side === grid.side);
			result[grid.side] = this.clientSideSummary(sideRows, frm.doc.docstatus === 2 ? "لغو‌شده" : "ثبت‌شده");
		}
		return result;
	},

	clientSideSummary(rows, status) {
		let base = 0;
		let target = 0;
		let positive = 0;
		for (const row of rows) {
			const amount = Number(row.conversion_amount) || 0;
			if (amount > 0) {
				positive += 1;
				base += amount;
				target += Number(row.target_amount) || 0;
			}
		}
		return {
			has_rows: rows.length > 0,
			positive_rows: positive,
			base_total: String(base),
			target_total: String(target),
			weighted_rate: target > 0 ? String(base / target) : null,
			balanced: positive > 0,
			issues: [],
			status,
		};
	},

	async fillSource(frm, sourceKey, cdn) {
		if (frm.doc.docstatus !== 0 || !this.canLoad(frm) || !sourceKey) {
			return;
		}
		const docname = frm.docname;
		const state = this.state(frm);
		const revision = state.sourceRevision;
		const { source_receipt, target_currency } = frm.doc;
		const response = await frappe.xcall(spConversionLegs.method("receipt_conversion_api.get_conversion_legs"), {
			source_receipt,
			target_currency,
		});
		if (frm.docname !== docname || frm.__sp_conversion !== state || state.sourceRevision !== revision
			|| frm.doc.source_receipt !== source_receipt || frm.doc.target_currency !== target_currency || !this.canLoad(frm)) {
			return;
		}
		this.showReceiptNote(frm, this.sourceNote(response));
		const server = (response?.legs || []).find((leg) => spConversionLegs.key(leg) === sourceKey);
		const remaining = Number(server?.remaining_amount) || 0;
		let row = this.inputRows(frm).find((leg) => leg.name === cdn) || this.inputRows(frm).find((leg) => spConversionLegs.key(leg) === sourceKey);
		const used = this.inputRows(frm)
			.filter((leg) => leg.name !== row?.name && spConversionLegs.key(leg) === sourceKey)
			.reduce((total, leg) => total + (Number(leg.conversion_amount) || 0), 0);
		const available = Math.max(remaining - used, 0);
		if (!server || remaining <= 0) {
			if (!row) {
				frappe.show_alert({ message: this.MESSAGES.noRemaining, indicator: "blue" });
			} else if (server) {
				this.applySourceFields(row, server);
				await frappe.model.set_value(row.doctype, row.name, "conversion_amount", 0);
			}
			this.refreshGrids(frm);
			return;
		}
		if (!row) {
			const grid = this.gridForSide(server.source_side);
			row = frm.add_child(grid.table, this.normalizedRow(frm, server, grid.side));
		} else {
			this.applySourceFields(row, server);
		}
		this.state(frm).loaded = true;
		frm.doc.conversion_rows_mode = 1;
		await frappe.model.set_value(row.doctype, row.name, "conversion_amount", available);
		this.applyFormatters(frm);
		this.refreshGrids(frm);
		await spCommonRate.apply(frm);
		this.schedulePreview(frm);
	},

	fillRemaining(frm, cdt, cdn) {
		const row = typeof frappe.get_doc === "function" ? frappe.get_doc(cdt, cdn) : null;
		return this.fillSource(frm, row ? spConversionLegs.key(row) : cdn, cdn);
	},

	async adoptCompany(frm, state, company) {
		if (!company || company === frm.doc.company) {
			return;
		}
		frm.doc.company = company;
		frm.refresh_field("company");
		state.companyCurrency = undefined;
		await this.loadCompanyCurrency(frm, state);
	},

	targetTouched(frm, cdt, cdn) {
		this.state(frm).touched.add(cdn);
	},

	async partyTypeChanged(frm, cdt, cdn) {
		if (frm.doc.docstatus !== 0) return;
		this.targetTouched(frm, cdt, cdn);
		const row = frappe.get_doc(cdt, cdn);
		if (row.target_party) await frappe.model.set_value(cdt, cdn, "target_party", "");
		if (row.target_account) await frappe.model.set_value(cdt, cdn, "target_account", "");
		this.refreshTargetCell(frm, cdn);
		this.schedulePreview(frm);
	},

	async partyChanged(frm, cdt, cdn) {
		this.targetTouched(frm, cdt, cdn);
		const row = frappe.get_doc(cdt, cdn);
		row.target_party_type ||= row.source_party_type || undefined;
		this.refreshTargetCell(frm, cdn);
		if (!row.target_party || row.target_account || !frm.doc.target_currency) {
			this.schedulePreview(frm);
			return;
		}
		const account = await frappe.xcall(spConversionLegs.method("v2_api.get_receipt_party_account_suggestion"), {
			party_type: row.target_party_type,
			party: row.target_party,
			company: frm.doc.company,
			currency: frm.doc.target_currency,
		});
		if (account && !row.target_account) {
			await frappe.model.set_value(cdt, cdn, "target_account", account);
		}
		this.schedulePreview(frm);
	},

	accountChanged(frm, cdt, cdn) {
		this.targetTouched(frm, cdt, cdn);
		this.schedulePreview(frm);
	},

	amountChanged(frm, cdt, cdn) {
		this.schedulePreview(frm);
	},

	rateChanged(frm, cdt, cdn) {
		this.targetTouched(frm, cdt, cdn);
		this.schedulePreview(frm);
	},

	schedulePreview(frm) {
		const state = this.state(frm);
		clearTimeout(state.timer);
		state.timer = setTimeout(() => this.preview(frm), this.PREVIEW_DELAY);
	},

	async preview(frm) {
		const state = this.state(frm);
		const isCurrent = this.sourceIsCurrent(frm);
		if (frm.doc.docstatus === 0 && spCommonRate.isOn(frm.doc) && spCommonRate.hasRate(frm.doc)) {
			await spCommonRate.apply(frm, { schedule: false });
		}
		const rows = this.inputRows(frm);
		if (frm.doc.docstatus !== 0 || !frm.doc.company || !frm.doc.target_currency || !rows.length) {
			return;
		}
		const request = ++state.previewRequest;
		let response = await frappe.xcall(spConversionLegs.method("receipt_conversion_api.preview_conversion_sides"), {
			company: frm.doc.company,
			target_currency: frm.doc.target_currency,
			legs: spConversionLegs.previewPayload(rows),
		});
		if (request !== state.previewRequest || !isCurrent()) {
			return;
		}
		if (!response) {
			response = {
				amounts: await frappe.xcall(spConversionLegs.method("receipt_conversion_api.preview_target_amounts"), {
					company: frm.doc.company,
					target_currency: frm.doc.target_currency,
					legs: spConversionLegs.previewPayload(rows),
				}),
				sides: null,
			};
		}
		for (const row of this.inputRows(frm)) {
			if (request !== state.previewRequest || !isCurrent()) {
				return;
			}
			const amounts = response.amounts || response;
			if (!amounts || !(row.name in amounts)) {
				continue;
			}
			const value = spConversionLegs.previewValue(amounts[row.name]);
			if ((row.target_amount ?? null) !== value) {
				await frappe.model.set_value(row.doctype, row.name, "target_amount", value);
			}
		}
		if (request !== state.previewRequest || !isCurrent()) {
			return;
		}
		state.sideSummaries = response.sides || null;
		this.renderSideSummaries(frm);
	},

	async loadCompanyCurrency(frm, state) {
		if (state.companyCurrency !== undefined || !frm.doc.company) {
			return;
		}
		const company = frm.doc.company;
		const currency = await frappe.xcall(spConversionLegs.method("v2_api.get_company_currency"), {
			company,
		});
		if (state.doc === frm.doc && frm.doc.company === company) {
			state.companyCurrency = currency;
		}
	},

	confirm(message) {
		return new Promise((resolve) => {
			frappe.confirm(message, () => resolve(true), () => resolve(false));
		});
	},

	refreshTargetCell(frm, cdn) {
		for (const grid of this.TABLES) {
			const row = frm.fields_dict[grid.table]?.grid?.grid_rows_by_docname?.[cdn];
			if (row) {
				row.refresh_field("target_account");
				row.refresh_field("target_party");
			}
		}
	},

	formatters() {
		if (!this._formatters) {
			this._formatters = {
				source_side: (value) => spConversionLegs.escape(spConversionLegs.sideLabel(value)),
				source_party: (value, df, doc, row) => spConversionLegs.escape(this.partyTitle("source", row || doc) || value || ""),
				target_party: (value, df, doc, row) => spConversionLegs.escape(this.partyTitle("target", row || doc) || value || ""),
				source_account: (value) => spConversionLegs.escape(value || ""),
				target_account: (value) => spConversionLegs.escape(value || ""),
			};
		}
		return this._formatters;
	},

	gridProperties() {
		if (!this._gridProperties) {
			const sideOptions = Object.entries(spConversionLegs.SIDE_LABELS).map(([value, label]) => ({ value, label }));
			this._gridProperties = [
				["source_side", "options", sideOptions],
				...Object.entries(this.formatters()).map(([fieldname, formatter]) => [fieldname, "formatter", formatter]),
			];
		}
		return this._gridProperties;
	},

	partyTitle(prefix, row) {
		if (!row) {
			return "";
		}
		const party_type = row[`${prefix}_party_type`];
		const party = row[`${prefix}_party`];
		return spConversionLegs.partyTitle(prefix, row) || party || "";
	},

	applyFormatters(frm) {
		const names = [frm.docname, ...this.inputRows(frm).map((row) => row.name), ...(frm.doc[this.LEGACY_TABLE] || []).map((row) => row.name)];
		let changed = false;
		for (const [fieldname, property, value] of this.gridProperties()) {
			const base = property === "formatter" ? frappe.meta.docfield_map?.[spConversionLegs.LEG]?.[fieldname] : null;
			const docfields = [base, ...names.map((name) => frappe.meta.get_docfield(spConversionLegs.LEG, fieldname, name))];
			for (const docfield of docfields) {
				if (docfield && docfield[property] !== value) {
					docfield[property] = value;
					changed = true;
				}
			}
		}
		return changed;
	},

	installNumbers(frm) {
		const wrappers = this.TABLES.map((grid) => frm.fields_dict[grid.table]?.$wrapper?.get(0));
		for (const wrapper of wrappers) {
			if (!wrapper || spConversionNumberWrappers.has(wrapper)) {
				continue;
			}
			spConversionNumberWrappers.add(wrapper);
			const prepareRow = (target) => {
				const gridRow = $(target).closest(".grid-row").data("grid_row");
				for (const fieldname of this.NUMBER_FIELDS) {
					for (const control of [gridRow?.on_grid_fields_dict?.[fieldname], gridRow?.grid_form?.fields_dict?.[fieldname]]) {
						if (control) {
							spReceiptNumbers.prepare(frm, control, this.numberOptions(frm));
						}
					}
				}
			};
			wrapper.addEventListener("click", (event) => setTimeout(() => prepareRow(event.target)), true);
			wrapper.addEventListener("focusin", (event) => prepareRow(event.target));
		}
	},

	amount(value, currency) {
		if (value === null || value === undefined || value === "") {
			return "";
		}
		try {
			return frappe.format(value, { fieldtype: "Currency", options: currency || "" });
		} catch (error) {
			return String(value);
		}
	},

	renderSourceSummary(frm) {
		const wrapper = frm.fields_dict.source_summary_html?.$wrapper;
		if (!wrapper) {
			return;
		}
		const state = this.state(frm);
		const rows = state.summaryReceipt === frm.doc.source_receipt ? state.sourceSummary || [] : [];
		if (!rows.length) {
			wrapper.html(`<div class="text-muted small">${this.MESSAGES.emptySummary}</div>`);
			return;
		}
		const tables = this.TABLES.map(({ side }) => this.sourceSummaryTable(frm, side, rows.filter((row) => row.source_side === side)));
		wrapper.html(tables.join(""));
	},

	sourceSummaryTable(frm, side, rows) {
		const escape = spConversionLegs.escape;
		const body = rows
			.map((row) => {
				const party = row.source_party_title || row.source_party || "";
				const id = row.source_party && row.source_party !== party ? `<div class="text-muted small">${escape(row.source_party)}</div>` : "";
				const statusText = row.reason || row.status || (frm.doc.docstatus === 2 ? "لغو‌شده" : frm.doc.docstatus === 1 ? "ثبت‌شده" : "قابل تبدیل");
				const status = row.reason
					? `<span class="text-warning">${escape(statusText)}</span>`
					: `<span class="text-success">${escape(statusText)}</span>`;
				return `<tr class="${row.eligible ? "" : "text-muted"}">
					<td class="text-nowrap">${escape(String(row.pair_index || ""))}</td>
					<td>${escape(party)}${id}</td>
					<td>${escape(row.source_account || "")}</td>
					<td>${escape(row.source_currency || "")}</td>
					<td class="text-nowrap">${this.amount(row.original_amount, row.source_currency)}</td>
					<td class="text-nowrap">${this.amount(row.already_converted, row.source_currency)}</td>
					<td class="text-nowrap">${this.amount(row.remaining_amount, row.source_currency)}</td>
					<td>${status}</td>
				</tr>`;
			})
			.join("");
		const title = side === "Payer" ? "پرداخت‌کنندگان" : "دریافت‌کنندگان";
		return `<div class="table-responsive">
			<table class="table table-bordered table-sm" dir="rtl">
				<caption style="caption-side: top">${title}</caption>
				<thead><tr><th>ردیف</th><th>طرف‌حساب</th><th>معین</th><th>ارز</th><th>مبلغ اولیه</th><th>قبلاً تبدیل‌شده</th><th>مانده قابل تبدیل</th><th>وضعیت</th></tr></thead>
				<tbody>${body}</tbody>${this.sourceTotals(rows, side)}
			</table>
		</div>`;
	},

	sourceTotals(rows, side) {
		const groups = new Map();
		for (const row of rows) {
			const currency = row.source_currency;
			const item = groups.get(currency) || { currency, original: 0, converted: 0, remaining: 0 };
			item.original += Number(row.original_amount) || 0;
			item.converted += Number(row.already_converted) || 0;
			item.remaining += Number(row.remaining_amount) || 0;
			groups.set(currency, item);
		}
		if (!groups.size) {
			return "";
		}
		return `<tfoot>${[...groups.values()]
			.map((item) => `<tr class="fw-bold"><td colspan="4">جمع ${spConversionLegs.sideLabel(side)} (${spConversionLegs.escape(item.currency)})</td>
				<td class="text-nowrap">${this.amount(item.original, item.currency)}</td>
				<td class="text-nowrap">${this.amount(item.converted, item.currency)}</td>
				<td class="text-nowrap">${this.amount(item.remaining, item.currency)}</td><td></td></tr>`)
			.join("")}</tfoot>`;
	},

	renderSideSummaries(frm) {
		for (const grid of this.TABLES) {
			const wrapper = frm.fields_dict[grid.summary]?.$wrapper;
			if (!wrapper) {
				continue;
			}
			const rows = frm.doc[grid.table] || [];
			const data = this.state(frm).sideSummaries?.[grid.side] || this.clientSideSummary(rows, "");
			const currency = frm.doc.source_currency || this.state(frm).companyCurrency || "";
			const status = data.status
				? data.status
				: !data.has_rows
					? "بدون تبدیل"
					: data.balanced
						? "متوازن"
						: "ناتمام";
			const statusClass = data.balanced ? "text-success" : data.has_rows ? "text-warning" : "text-muted";
			const issue = data.issues?.length ? `<div class="text-warning small">${spConversionLegs.escape(data.issues[0])}</div>` : "";
			wrapper.html(`<div class="text-muted small">
				جمع مبلغ تبدیل: <span class="text-nowrap">${this.amount(data.base_total, currency)}</span>
				· جمع ارز مقصد: <span class="text-nowrap">${this.amount(data.target_total, frm.doc.target_currency)}</span>
				· میانگین موزون نرخ: ${data.weighted_rate ? spConversionLegs.escape(String(data.weighted_rate)) : "—"}
				· وضعیت: <span class="${statusClass}">${spConversionLegs.escape(status)}</span>
			</div>${issue}`);
		}
	},

	beforeSubmit(frm) {
		if (!spConversionLegs.hasPositiveAmount(this.inputRows(frm).length ? this.inputRows(frm) : frm.doc[this.LEGACY_TABLE] || [])) {
			frappe.throw(this.MESSAGES.allZero);
		}
	},
};

if (typeof module === "object" && module.exports) {
	module.exports = spConversionForm;
}
