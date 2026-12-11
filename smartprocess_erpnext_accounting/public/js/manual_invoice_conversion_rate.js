frappe.provide("smartprocess_erpnext_accounting");

smartprocess_erpnext_accounting.manual_invoice_rate = {
	message: "نرخ تبدیل ارز را به‌صورت دستی وارد کنید.",
	_enabled: null,

	async enabled() {
		if (this._enabled === null) {
			this._enabled = Boolean(Number(await frappe.db.get_single_value(
				"SmartProcess Accounting Settings",
				"enable_manual_invoice_rate_feature",
			)));
		}
		return this._enabled;
	},

	company_currency(frm) {
		return frm.doc.company ? erpnext.get_currency(frm.doc.company) : "";
	},

	is_foreign(frm) {
		const company_currency = this.company_currency(frm);
		return !!(frm.doc.currency && company_currency && frm.doc.currency !== company_currency);
	},

	// A form instance can be reused for another document. Never carry a rate
	// or manual-entry state across documents, companies or currencies.
	rate_context(frm) {
		return JSON.stringify([frm.doc.company, frm.doc.currency, this.company_currency(frm)]);
	},

	sync_context(frm) {
		const context = this.rate_context(frm);
		if (frm._sp_rate_doc !== frm.doc) {
			frm._sp_rate_doc = frm.doc;
			frm._sp_rate_context = context;
			frm._sp_manual_rate = !frm.is_new() && flt(frm.doc.conversion_rate) > 0;
			frm._sp_user_editing_rate = false;
		} else if (frm._sp_rate_context !== context) {
			frm._sp_rate_context = context;
			frm._sp_manual_rate = false;
			frm._sp_user_editing_rate = false;
		}
	},

	setup(frm) {
		frm._sp_clearing_rate = false;
		this.sync_context(frm);
		this.install_rate_guard(frm);
	},

	// ERPNext posting_date triggers currency(), which asks get_exchange_rate
	// again even when the currency pair is unchanged. Preserve the explicitly
	// entered/saved rate at that lookup boundary, before native code can
	// overwrite it (or recalculate margins/taxes using a zero lookup).
	// Only this invoice controller instance is wrapped, not ERPNext globals.
	install_rate_guard(frm) {
		const controller = frm.cscript;
		if (!controller || typeof controller.get_exchange_rate !== "function" ||
			controller._sp_manual_lookup_guard) {
			return;
		}
		const original = controller.get_exchange_rate;
		const feature = this;
		controller.get_exchange_rate = function (date, from, to, callback) {
			if (feature._enabled !== true || frm.doc.docstatus !== 0) {
				return original.call(this, date, from, to, callback);
			}
			feature.sync_context(frm);
			const doc = frm.doc;
			const context = feature.rate_context(frm);
			const same_pair = from === doc.currency && to === feature.company_currency(frm);
			const protected_rate = () => feature._enabled === true && frm.doc.docstatus === 0 &&
				same_pair && feature.is_foreign(frm) && frm._sp_manual_rate &&
				flt(frm.doc.conversion_rate) > 0;
			if (protected_rate()) {
				callback(flt(doc.conversion_rate));
				return Promise.resolve();
			}
			return original.call(this, date, from, to, (rate) => {
				// A late response must not overwrite a new document, a changed
				// currency pair, or a manual rate entered while awaiting lookup.
				if (feature._enabled === true && (frm.doc !== doc ||
					feature.rate_context(frm) !== context ||
					frm.doc.docstatus !== 0)) {
					return;
				}
				callback(protected_rate() ? flt(frm.doc.conversion_rate) : rate);
			});
		};
		controller._sp_manual_lookup_guard = true;
	},

	async refresh(frm) {
		if (!(await this.enabled())) {
			return;
		}
		this.sync_context(frm);
		this.install_rate_guard(frm);
		this.schedule_apply(frm);
		this.bind_input(frm);
	},

	decimal_separator() {
		const format = typeof get_number_format === "function" ? get_number_format() : "#,###.##";
		const info = typeof get_number_format_info === "function" ? get_number_format_info(format) : null;
		return (info && info.decimal_str) || ".";
	},

	// Follows the global "hide_insignificant_trailing_zeros" setting.
	strip_trailing_zeros(formatted) {
		const numeric = window.smartprocessAccounting?.numeric;
		if (!formatted || !numeric || !frappe.boot?.smartprocess_accounting?.hide_insignificant_trailing_zeros) {
			return formatted;
		}
		return numeric.compactFormattedNumber(formatted, this.decimal_separator());
	},

	install_display(ctrl) {
		if (!ctrl || ctrl._sp_trim_zeros) {
			return;
		}
		ctrl._sp_trim_zeros = true;
		const original_format = ctrl.format_for_input.bind(ctrl);
		ctrl.format_for_input = (value) => this.strip_trailing_zeros(original_format(value));
		const original_disp = ctrl.set_disp_area.bind(ctrl);
		ctrl.set_disp_area = function (value) {
			original_disp(value);
			if (this.disp_area) {
				$(this.disp_area).text(this.format_for_input(this.value ?? value));
			}
		};
		if (!ctrl.$input || !ctrl.$input.is(":focus")) {
			ctrl.set_formatted_input(ctrl.value);
			if (typeof ctrl.set_disp_area === "function") {
				ctrl.set_disp_area(ctrl.value);
			}
		}
	},

	apply_field(frm) {
		if (frm.doc.docstatus !== 0 || !this.is_foreign(frm)) {
			return;
		}
		frm.set_df_property("conversion_rate", "read_only", 0);
		frm.set_df_property("conversion_rate", "reqd", 1);
	},

	schedule_apply(frm) {
		this.apply_field(frm);
		frappe.after_ajax(() => {
			this.apply_field(frm);
			setTimeout(() => this.apply_field(frm), 50);
		});
	},

	bind_input(frm) {
		const ctrl = frm.fields_dict.conversion_rate;
		if (!ctrl) {
			return;
		}
		this.install_display(ctrl);
		if (ctrl._sp_rate_bound) {
			return;
		}
		const $input = ctrl.$input || (ctrl.$wrapper && ctrl.$wrapper.find("input"));
		if (!$input || !$input.length) {
			return;
		}
		ctrl._sp_rate_bound = true;
		$input.on("input.sp_rate change.sp_rate", () => {
			this.sync_context(frm);
			frm._sp_user_editing_rate = true;
			frm._sp_manual_rate = true;
		});
	},

	async currency(frm) {
		if (!(await this.enabled())) {
			return;
		}
		if (frm.doc.docstatus !== 0) {
			return;
		}
		this.sync_context(frm);
		this.install_rate_guard(frm);
		this.schedule_apply(frm);
	},

	async conversion_rate(frm) {
		if (!(await this.enabled())) {
			return;
		}
		if (frm._sp_clearing_rate || frm.doc.docstatus !== 0) {
			return;
		}
		this.sync_context(frm);
		if (frm._sp_user_editing_rate && flt(frm.doc.conversion_rate) > 0) {
			frm._sp_manual_rate = true;
			this.schedule_apply(frm);
			return;
		}
		if (frm.is_new() && !frm._sp_manual_rate && this.is_foreign(frm) && flt(frm.doc.conversion_rate) > 0) {
			frm._sp_clearing_rate = true;
			try {
				await frm.set_value("conversion_rate", 0);
			} finally {
				frm._sp_clearing_rate = false;
			}
		}
		this.schedule_apply(frm);
	},

	async validate(frm) {
		if (!(await this.enabled())) {
			return;
		}
		if (!this.is_foreign(frm)) {
			return;
		}
		if (flt(frm.doc.conversion_rate) <= 0) {
			frappe.msgprint({
				message: __(this.message),
				indicator: "red",
			});
			frappe.validated = false;
		}
	},
};

["Sales Invoice", "Purchase Invoice"].forEach((doctype) => {
	frappe.ui.form.on(doctype, {
		setup(frm) {
			smartprocess_erpnext_accounting.manual_invoice_rate.setup(frm);
		},
		refresh(frm) {
			return smartprocess_erpnext_accounting.manual_invoice_rate.refresh(frm);
		},
		currency(frm) {
			return smartprocess_erpnext_accounting.manual_invoice_rate.currency(frm);
		},
		conversion_rate(frm) {
			return smartprocess_erpnext_accounting.manual_invoice_rate.conversion_rate(frm);
		},
		validate(frm) {
			return smartprocess_erpnext_accounting.manual_invoice_rate.validate(frm);
		},
	});
});
