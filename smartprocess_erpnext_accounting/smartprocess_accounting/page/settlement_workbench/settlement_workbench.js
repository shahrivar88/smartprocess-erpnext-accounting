{% include "smartprocess_erpnext_accounting/smartprocess_accounting/page/settlement_workbench/workbench_logic.js" %}

frappe.pages["settlement-workbench"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("تطبیق و تسویه"),
		single_column: true,
	});
	frappe.settlement_workbench = new SettlementWorkbench(page);
};

class SettlementWorkbench {
	constructor(page) {
		this.page = page;
		this.entries = { invoices: [], payments: [], legacy_unallocatable: [] };
		this.allocation = [];
		this.busy = false;
		this.generation = 0;
		this.loadedKey = null;
		this.syncDepth = 0;
		this.buttons = {};
		this.makeFilters();
		this.makeLayout();
		for (const field of ["company", "party_type", "party", "account", "currency"]) {
			this.page[field].df.onchange = () => this.filterChanged(field);
		}
		this.page.set_primary_action(__("بارگذاری"), () => this.load());
		this.buttons.fifo = this.page.add_inner_button(__("پیشنهاد FIFO"), () => this.suggest());
		this.buttons.reconcile = this.page.add_inner_button(__("ثبت تخصیص"), () => this.reconcile());
		this.buttons.offset = this.page.add_inner_button(__("تهاتر"), () => this.offset());
		this.buttons.unreconcile = this.page.add_inner_button(__("لغو تطبیق"), () => this.unreconcile());
		this.page.add_menu_item(__("اعتبارهای نیازمند بررسی"), () => {
			frappe.set_route("query-report", "Unallocatable Credits");
		});
		this.applyFieldLabels();
		this.render();
		this.setActionsEnabled();
		this.initialize();
	}

	async initialize() {
		try {
			const access = await frappe.xcall(spSettlementWorkbench.method("require_settlement_access"));
			if (!this.page.company.get_value() && access?.company) {
				await this.setFilterValue("company", access.company);
			}
			if (!this.page.party_type.get_value()) {
				await this.setFilterValue("party_type", "Customer");
			}
			this.applyFieldLabels();
			this.setActionsEnabled();
		} catch (error) {
			frappe.msgprint({
				title: __("تطبیق و تسویه"),
				indicator: "red",
				message: frappe.utils.escape_html(this.errorText(error)),
			});
		}
	}

	errorText(error) {
		return error?.message || String(error || __("خطای نامشخص"));
	}

	makeFilters() {
		this.page.company = this.page.add_field({
			fieldname: "company",
			label: __("شرکت"),
			fieldtype: "Link",
			options: "Company",
			reqd: 1,
			default: frappe.defaults.get_default("company"),
		});
		this.page.party_type = this.page.add_field({
			fieldname: "party_type",
			label: __("نوع طرف‌حساب"),
			fieldtype: "Select",
			options: "Customer\nSupplier",
			reqd: 1,
			default: "Customer",
		});
		this.page.party = this.page.add_field({
			fieldname: "party",
			label: __("طرف‌حساب"),
			fieldtype: "Dynamic Link",
			options: "party_type",
			reqd: 1,
			// Page controls are not bound to a form doc; resolve the Dynamic Link
			// target from the visible Party Type control directly.
			get_options: () => this.page.party_type.get_value() || "",
			get_query: () => ({ filters: { disabled: 0 } }),
		});
		this.page.account = this.page.add_field({
			fieldname: "account",
			label: __("حساب دریافتنی / پرداختنی"),
			fieldtype: "Link",
			options: "Account",
			reqd: 1,
			get_query: () => {
				const partyType = this.page.party_type.get_value();
				const currency = this.page.currency.get_value();
				return {
					filters: {
						company: this.page.company.get_value() || "",
						is_group: 0,
						account_type: partyType === "Supplier" ? "Payable" : "Receivable",
						...(currency ? { account_currency: currency } : {}),
					},
				};
			},
		});
		this.page.currency = this.page.add_field({
			fieldname: "currency",
			label: __("ارز حساب"),
			fieldtype: "Link",
			options: "Currency",
		});
	}

	makeLayout() {
		// add_field() creates .page-form inside page.main; append a body section
		// instead of replacing page.main so the native controls stay visible.
		this.$body = $(`
			<div class="sp-settle-body">
				<p class="text-muted">${frappe.utils.escape_html(__("فاکتورهای باز و دریافت‌های تخصیص‌نیافته از مسیر استاندارد تطبیق ERPNext خوانده می‌شوند."))}</p>
				<div class="sp-settle-summary"></div>
				<h5>${frappe.utils.escape_html(__("فاکتورهای باز"))}</h5>
				<div class="sp-settle-invoices"></div>
				<h5>${frappe.utils.escape_html(__("دریافت و پرداخت تخصیص‌نیافته"))}</h5>
				<div class="sp-settle-payments"></div>
				<h5>${frappe.utils.escape_html(__("پیشنهاد تخصیص"))}</h5>
				<p class="text-muted sp-settle-proposal-note">${frappe.utils.escape_html(__("پیشنهاد FIFO فقط‌خواندنی است و تا پیش از ثبت تخصیص هیچ تغییری در اسناد ایجاد نمی‌کند."))}</p>
				<div class="sp-settle-allocation"></div>
				<h5>${frappe.utils.escape_html(__("اعتبارهای تاریخی نیازمند بررسی"))}</h5>
				<p class="text-muted">${frappe.utils.escape_html(__("این اعتبارها سند دریافت یا پرداخت استاندارد برای تخصیص ندارند؛ فقط نمایش داده می‌شوند و مبلغ تخصیص‌نیافته استاندارد نیستند."))}</p>
				<div class="sp-settle-legacy"></div>
			</div>
		`).appendTo(this.page.main);
	}

	applyFieldLabels() {
		const labels = {
			company: __("شرکت"),
			party_type: __("نوع طرف‌حساب"),
			party: __("طرف‌حساب"),
			account: __(spSettlementWorkbench.accountLabel(this.page.party_type.get_value())),
			currency: __("ارز حساب"),
		};
		for (const [fieldname, label] of Object.entries(labels)) {
			const field = this.page[fieldname];
			if (!field) continue;
			if (field.df) field.df.label = label;
			try {
				field.set_label?.(label);
			} catch (_) { /* older control API */ }
			field.$wrapper?.find(".control-label").text(label);
			const $wrapper = field.$wrapper;
			if (!$wrapper?.length) continue;
			let $label = $wrapper.find(".sp-settle-filter-label").first();
			if (!$label.length) {
				$label = $("<label class='sp-settle-filter-label small text-muted d-block'></label>");
				$wrapper.prepend($label);
			}
			$label.text(label);
		}
	}

	async setFilterValue(fieldname, value) {
		const field = this.page[fieldname];
		if (!field || (field.get_value?.() || "") === (value || "")) return;
		this.syncDepth += 1;
		try {
			await field.set_value(value || "");
		} finally {
			this.syncDepth -= 1;
		}
	}

	async clearFilters(fieldnames) {
		for (const fieldname of fieldnames) {
			await this.setFilterValue(fieldname, "");
		}
	}

	async filterChanged(fieldname) {
		if (this.syncDepth) return;
		this.generation++;
		this.entries = { invoices: [], payments: [], legacy_unallocatable: [] };
		this.allocation = [];
		this.loadedKey = null;
		if (fieldname === "company") {
			await this.clearFilters(["party", "account", "currency"]);
		} else if (fieldname === "party_type") {
			await this.clearFilters(["party", "account", "currency"]);
			this.applyFieldLabels();
		} else if (fieldname === "party") {
			await this.clearFilters(["account", "currency"]);
		} else if (fieldname === "account") {
			await this.syncAccountCurrency();
		}
		this.render();
		this.setActionsEnabled();
	}

	async syncAccountCurrency() {
		const account = this.page.account.get_value();
		if (!account) return;
		const generation = this.generation;
		try {
			const value = await frappe.db.get_value("Account", account, "account_currency");
			const currency = value?.message?.account_currency ?? value?.account_currency;
			if (generation !== this.generation || this.page.account.get_value() !== account || !currency) return;
			if (this.page.currency.get_value() !== currency) {
				await this.setFilterValue("currency", currency);
			}
		} catch (_) { /* account permission/read failure is reported by server on load */ }
	}

	actionState() {
		return spSettlementWorkbench.actionState({
			filters: spSettlementWorkbench.filtersOf(this.page),
			entries: this.entries,
			allocation: this.allocation,
			loadedKey: this.loadedKey,
			busy: this.busy,
		});
	}

	setActionsEnabled() {
		const state = this.actionState();
		const setDisabled = (button, disabled) => {
			if (!button) return;
			button.prop?.("disabled", Boolean(disabled));
			button.toggleClass?.("disabled", Boolean(disabled));
		};
		setDisabled(this.page.btn_primary, !state.load);
		setDisabled(this.buttons.fifo, !state.fifo);
		setDisabled(this.buttons.reconcile, !state.apply);
		setDisabled(this.buttons.offset, !state.offset);
		setDisabled(this.buttons.unreconcile, !state.unreconcile);
	}

	async load() {
		const filters = spSettlementWorkbench.filtersOf(this.page);
		if (!spSettlementWorkbench.filtersReady(filters)) {
			frappe.msgprint(__("شرکت، طرف‌حساب و حساب را کامل کنید."));
			return;
		}
		if (this.busy) return;
		this.busy = true;
		this.setActionsEnabled();
		try {
			const generation = ++this.generation;
			const key = spSettlementWorkbench.filterKey(filters);
			const entries = await frappe.xcall(spSettlementWorkbench.method("load_entries"), { filters });
			if (generation !== this.generation || key !== spSettlementWorkbench.filterKey(spSettlementWorkbench.filtersOf(this.page))) return;
			this.entries = entries || { invoices: [], payments: [], legacy_unallocatable: [] };
			this.loadedKey = key;
			this.allocation = [];
			this.render();
		} catch (error) {
			frappe.msgprint({
				title: __("بارگذاری ناموفق"),
				indicator: "red",
				message: frappe.utils.escape_html(this.errorText(error)),
			});
		} finally {
			this.busy = false;
			this.setActionsEnabled();
		}
	}

	async suggest() {
		const filters = spSettlementWorkbench.filtersOf(this.page);
		if (!spSettlementWorkbench.filtersReady(filters)) return;
		const key = spSettlementWorkbench.filterKey(filters);
		if (this.loadedKey !== key || !this.entries.invoices.length || !this.entries.payments.length) {
			await this.load();
		}
		if (this.busy || this.loadedKey !== key) return;
		this.busy = true;
		this.setActionsEnabled();
		try {
			const generation = ++this.generation;
			const rows = await frappe.xcall(spSettlementWorkbench.method("preview_allocations"), { filters });
			if (generation !== this.generation || key !== spSettlementWorkbench.filterKey(spSettlementWorkbench.filtersOf(this.page))) return;
			this.allocation = Array.isArray(rows) ? rows : [];
			this.render();
		} catch (error) {
			frappe.msgprint({
				title: __("پیشنهاد تخصیص ناموفق"),
				indicator: "red",
				message: frappe.utils.escape_html(this.errorText(error)),
			});
		} finally {
			this.busy = false;
			this.setActionsEnabled();
		}
	}

	async reconcile() {
		if (this.busy) return;
		const filters = spSettlementWorkbench.filtersOf(this.page);
		if (!spSettlementWorkbench.filtersReady(filters)) {
			frappe.msgprint(__("شرکت، طرف‌حساب و حساب را کامل کنید."));
			return;
		}
		if (!this.allocation.length) {
			await this.suggest();
		}
		if (!this.allocation.length) {
			frappe.msgprint(__("تخصیصی برای ثبت وجود ندارد."));
			return;
		}
		const rows = this.allocation;
		const generation = this.generation;
		const key = spSettlementWorkbench.filterKey(filters);
		const stale = () => generation !== this.generation || key !== spSettlementWorkbench.filterKey(spSettlementWorkbench.filtersOf(this.page));
		if (stale()) return;
		const dialog = new frappe.ui.Dialog({
			title: __("تأیید ثبت تخصیص"),
			size: "large",
			fields: [{ fieldtype: "HTML", fieldname: "summary", options: this.allocationHtml(rows) }],
			primary_action_label: __("ثبت تخصیص"),
			primary_action: async () => {
				if (this.busy) return;
				this.busy = true;
				this.setActionsEnabled();
				try {
					if (stale()) return dialog.hide();
					const entries = await frappe.xcall(spSettlementWorkbench.method("reconcile_entries"), {
						filters,
						allocations: rows,
					});
					if (stale()) return dialog.hide();
					this.entries = entries;
					this.loadedKey = key;
					this.allocation = [];
					this.render();
					dialog.hide();
					frappe.show_alert({ message: __("تخصیص ثبت شد."), indicator: "green" });
				} catch (error) {
					frappe.msgprint({
						title: __("ثبت تخصیص ناموفق"),
						indicator: "red",
						message: frappe.utils.escape_html(this.errorText(error)),
					});
				} finally {
					this.busy = false;
					this.setActionsEnabled();
				}
			},
		});
		dialog.show();
	}

	allocationHtml(rows) {
		const display = spSettlementWorkbench.allocationDisplayRows(rows);
		const totals = spSettlementWorkbench.allocationTotals(rows);
		const head = [__("دریافت/پرداخت"), __("فاکتور"), __("مبلغ تخصیص"), __("ارز")]
			.map((title) => `<th>${frappe.utils.escape_html(String(title))}</th>`)
			.join("");
		const body = display
			.map(
				(row) =>
					`<tr><td>${frappe.utils.escape_html(row.payment)}</td>` +
					`<td>${frappe.utils.escape_html(row.invoice)}</td>` +
					`<td>${frappe.utils.escape_html(String(row.amount))}</td>` +
					`<td>${frappe.utils.escape_html(row.currency)}</td></tr>`,
			)
			.join("");
		const total = Object.entries(totals.by_currency)
			.map(([currency, amount]) => `${frappe.utils.escape_html(String(amount))} ${frappe.utils.escape_html(currency)}`)
			.join(" · ");
		return (
			`<p>${frappe.utils.escape_html(__("{0} ردیف تخصیص ثبت می‌شود.", [String(totals.count)]))}</p>` +
			`<table class="table table-bordered"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>` +
			`<p>${frappe.utils.escape_html(__("جمع"))}: ${total}</p>`
		);
	}

	offset() {
		const filters = spSettlementWorkbench.filtersOf(this.page);
		if (!filters.company) {
			frappe.msgprint(__("ابتدا شرکت را انتخاب کنید."));
			return;
		}
		const dialog = new frappe.ui.Dialog({
			title: __("تهاتر بدون بانک"),
			fields: [
				{ fieldname: "posting_date", label: __("تاریخ"), fieldtype: "Date", reqd: 1, default: frappe.datetime.get_today() },
				{ fieldname: "receivable_party", label: __("مشتری"), fieldtype: "Link", options: "Customer", reqd: 1 },
				{ fieldname: "receivable_account", label: __("حساب دریافتنی"), fieldtype: "Link", options: "Account", reqd: 1 },
				{ fieldname: "receivable_invoice", label: __("فاکتور فروش"), fieldtype: "Link", options: "Sales Invoice", reqd: 1 },
				{ fieldname: "payable_party", label: __("تأمین‌کننده"), fieldtype: "Link", options: "Supplier", reqd: 1 },
				{ fieldname: "payable_account", label: __("حساب پرداختنی"), fieldtype: "Link", options: "Account", reqd: 1 },
				{ fieldname: "payable_invoice", label: __("فاکتور خرید"), fieldtype: "Link", options: "Purchase Invoice", reqd: 1 },
				{ fieldname: "amount", label: __("مبلغ تهاتر"), fieldtype: "Data", reqd: 1 },
			],
			primary_action_label: __("ثبت تهاتر"),
			primary_action: async (values) => {
				if (this.busy) return;
				const payload = {
					...values,
					company: filters.company,
					company_currency: frappe.defaults.get_default("currency"),
				};
				this.busy = true;
				this.setActionsEnabled();
				try {
					const preview = await frappe.xcall(spSettlementWorkbench.method("preview_journal_offset"), { payload });
					const lines = [preview.company, preview.posting_date,
						...[preview.receivable, preview.payable].map(s => [s.party, s.account, s.voucher_no, s.outstanding].join(" · ")),
						preview.amount + " " + preview.currency, __("نرخ ارز") + " " + preview.exchange_rate,
						__("مبلغ پایه") + " " + preview.company_amount];
					const confirmed = await new Promise(resolve => frappe.confirm(
						lines.map(s => frappe.utils.escape_html(String(s))).join("<br>"),
						() => resolve(true), () => resolve(false)));
					if (!confirmed) return;
					payload.confirmed_preview = preview;
					const result = await frappe.xcall(spSettlementWorkbench.method("submit_journal_offset"), { payload });
					dialog.hide();
					frappe.set_route("Form", "Journal Entry", result.name);
					frappe.show_alert({ message: __("تهاتر ثبت شد: {0}", [preview.amount]), indicator: "green" });
				} catch (error) {
					frappe.msgprint({
						title: __("تهاتر ناموفق"),
						indicator: "red",
						message: frappe.utils.escape_html(this.errorText(error)),
					});
				} finally {
					this.busy = false;
					this.setActionsEnabled();
				}
			},
		});
		dialog.show();
	}

	unreconcile() {
		const filters = spSettlementWorkbench.filtersOf(this.page);
		if (!filters.company) {
			frappe.msgprint(__("ابتدا شرکت را انتخاب کنید."));
			return;
		}
		const dialog = new frappe.ui.Dialog({
			title: __("لغو تطبیق استاندارد"),
			fields: [
				{ fieldname: "doctype", label: __("نوع سند"), fieldtype: "Select", options: "Sales Invoice\nPurchase Invoice\nPayment Entry\nJournal Entry", reqd: 1 },
				{ fieldname: "name", label: __("شماره سند"), fieldtype: "Data", reqd: 1 },
			],
			primary_action_label: __("نمایش تخصیص‌ها"),
			primary_action: async (values) => {
				if (this.busy) return;
				this.busy = true;
				this.setActionsEnabled();
				try {
					const links = await frappe.xcall(spSettlementWorkbench.method("load_links"), {
						company: filters.company,
						doctype: values.doctype,
						name: values.name,
					});
					if (!links.length) {
						frappe.msgprint(__("تخصیص فعالی برای این سند نیست."));
						return;
					}
					dialog.hide();
					const selections = links.map((row) => ({
						company: filters.company,
						voucher_type: values.doctype === "Payment Entry" || values.doctype === "Journal Entry" ? values.doctype : row.reference_doctype,
						voucher_no: values.doctype === "Payment Entry" || values.doctype === "Journal Entry" ? values.name : row.reference_name,
						against_voucher_type: values.doctype === "Payment Entry" || values.doctype === "Journal Entry" ? row.reference_doctype : values.doctype,
						against_voucher_no: values.doctype === "Payment Entry" || values.doctype === "Journal Entry" ? row.reference_name : values.name,
					}));
					this.confirmUnreconcile(values, links, selections);
				} catch (error) {
					frappe.msgprint({
						title: __("لغو تطبیق ناموفق"),
						indicator: "red",
						message: frappe.utils.escape_html(this.errorText(error)),
					});
				} finally {
					this.busy = false;
					this.setActionsEnabled();
				}
			},
		});
		dialog.show();
	}

	confirmUnreconcile(values, links, selections) {
		const head = [__("سند"), __("در برابر"), __("مبلغ")]
			.map((title) => `<th>${frappe.utils.escape_html(String(title))}</th>`)
			.join("");
		const body = links
			.map(
				(row) =>
					`<tr><td>${frappe.utils.escape_html(row.reference_doctype || "")} ${frappe.utils.escape_html(row.reference_name || "")}</td>` +
					`<td>${frappe.utils.escape_html(values.doctype)} ${frappe.utils.escape_html(values.name)}</td>` +
					`<td>${frappe.utils.escape_html(String(row.allocated_amount ?? row.amount ?? ""))}</td></tr>`,
			)
			.join("");
		const dialog = new frappe.ui.Dialog({
			title: __("تأیید لغو تطبیق"),
			size: "large",
			fields: [
				{
					fieldtype: "HTML",
					fieldname: "summary",
					options:
						`<p>${frappe.utils.escape_html(__("{0} تخصیص لغو می‌شود.", [String(links.length)]))}</p>` +
						`<table class="table table-bordered"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`,
				},
			],
			primary_action_label: __("لغو تطبیق"),
			primary_action: async () => {
				if (this.busy) return;
				this.busy = true;
				this.setActionsEnabled();
				let reload = false;
				try {
					await frappe.xcall(spSettlementWorkbench.method("unreconcile_entries"), { selections });
					dialog.hide();
					frappe.show_alert({ message: __("لغو تطبیق انجام شد."), indicator: "green" });
					reload = true;
				} catch (error) {
					frappe.msgprint({
						title: __("لغو تطبیق ناموفق"),
						indicator: "red",
						message: frappe.utils.escape_html(this.errorText(error)),
					});
				} finally {
					this.busy = false;
					this.setActionsEnabled();
				}
				if (reload) await this.load();
			},
		});
		dialog.show();
	}

	render() {
		const body = this.$body || this.page.main;
		const summary = body.find(".sp-settle-summary");
		const currency = this.summaryCurrency();
		summary.html(`
			<p>${__("مانده فاکتورها")}: ${frappe.utils.escape_html(this.amount(this.entries.outstanding || 0, currency))}</p>
			<p>${__("اعتبار آزاد")}: ${frappe.utils.escape_html(this.amount(this.entries.unallocated || 0, currency))}</p>
		`);
		body.find(".sp-settle-invoices").html(this.table(
			[__("فاکتور"), __("مانده"), __("ارز")],
			(this.entries.invoices || []).map((row) => [
				this.link(row.invoice_type, row.invoice_number),
				this.amount(row.outstanding_amount, row.currency),
				row.currency,
			]),
		));
		body.find(".sp-settle-payments").html(this.table(
			[__("سند"), __("مبلغ آزاد"), __("سند مادر")],
			(this.entries.payments || []).map((row) => [
				this.link(row.reference_type, row.reference_name),
				this.amount(row.amount, row.currency),
				row.source_document ? this.link("SmartProcess Accounting Document", row.source_document) : "",
			]),
		));
		body.find(".sp-settle-allocation").html(this.table(
			[__("دریافت"), __("فاکتور"), __("تخصیص")],
			(this.allocation || []).map((row) => [
				frappe.utils.escape_html(row.reference_name || ""),
				frappe.utils.escape_html(row.invoice_number || ""),
				this.amount(row.allocated_amount, row.currency),
			]),
		));
		body.find(".sp-settle-legacy").html(this.table(
			[__("سند مبدأ"), __("طرف‌حساب"), __("حساب"), __("ارز"), __("اعتبار")],
			(this.entries.legacy_unallocatable || []).map((row) => [
				this.link("SmartProcess Accounting Document", row.source_document),
				frappe.utils.escape_html(row.party || ""),
				frappe.utils.escape_html(row.account || ""),
				frappe.utils.escape_html(row.account_currency || ""),
				this.amount(row.credit_amount, row.account_currency),
			]),
		));
	}

	summaryCurrency() {
		const first = (this.entries.invoices || [])[0] || (this.entries.payments || [])[0] || (this.entries.legacy_unallocatable || [])[0];
		return first?.currency || first?.account_currency || "";
	}

	amount(value, currency) {
		if (value === null || value === undefined || value === "") {
			return "";
		}
		return format_currency(value, currency || undefined);
	}

	table(headers, rows) {
		const head = headers.map((title) => `<th>${frappe.utils.escape_html(String(title))}</th>`).join("");
		const body = (rows || []).map((row) => `<tr>${row.map((cell) => `<td>${cell}</td>`).join("")}</tr>`).join("");
		const empty = `<tr><td colspan="${headers.length}" class="text-muted">${frappe.utils.escape_html(
			__("موردی یافت نشد"),
		)}</td></tr>`;
		return (
			`<div class="table-responsive"><table class="table table-bordered">` +
			`<thead><tr>${head}</tr></thead><tbody>${body || empty}</tbody></table></div>`
		);
	}

	link(doctype, name) {
		if (!name) return "";
		const slug = String(doctype).toLowerCase().replace(/ /g, "-");
		const safeName = frappe.utils.escape_html(name);
		return `<a href="${frappe.utils.escape_html(`/app/${slug}/${encodeURIComponent(name)}`)}">${safeName}</a>`;
	}
}
