{% include "smartprocess_erpnext_accounting/public/js/cancelled_document_deletion.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_config.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/flow_text.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_numbers.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_party_titles.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_grid_preferences.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_grid_layout.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_form.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_operation.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_header.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_payer_header.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_row_queries.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_row_events.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_table_type.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_validation_ui.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_enter.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_summary.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/settlement.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_conversion_status.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/netting_form.js" %}

frappe.ui.form.on("SmartProcess Accounting Document", {
	setup(frm) {
		spReceiptForm.setup(frm);

for (const side of ["debit", "credit"]) {
			frm.set_query(`${side}_account`, "operational_pairs", (doc, cdt, cdn) => {
				const row = frappe.get_doc(cdt, cdn);
				if (isFlowForm(frm) && side === spReceiptConfig.rowSide(frm.doc)) {
					return { filters: spReceiptRowQueries.payerAccountFilters(frm.doc, row) };
				}
				const filters = { company: frm.doc.company, disabled: 0, is_group: 0 };
				const category = row[`${side}_account_category`];
				if (["Bank", "Cash", "Receivable", "Payable"].includes(category)) {
					filters.account_type = category;
				} else if (["Expense", "Income"].includes(category)) {
					filters.root_type = category;
				} else if (category === "Financial Intermediary") {
					filters.account_type = "Receivable";
				}
				return { filters };
			});
			frm.set_query(`${side}_party_type`, "operational_pairs", () => ({
				filters: { name: ["in", spReceiptConfig.documentPartyTypes()] },
			}));
		}
	},
	refresh(frm) {
		void spCancelledDeletion.refresh(frm);
		// Posting units must cancel only through the Receipt's authorized path; keep
		// frappe's linked-docs auto-cancel from cancelling them directly.
		frm.ignore_doctypes_on_cancel_all = ["SmartProcess Accounting Posting", "Payment Entry"];
		if (canStartCorrection(frm)) {
			frm.add_custom_button(__("Correction"), () => promptForCorrection(frm));
		}
		if (canConvertCurrency(frm)) {
			frm.add_custom_button("تبدیل ارز", () => startReceiptConversion(frm));
		}
		void spReceiptConversionStatus.refresh(frm);
		void spReceiptForm.refresh(frm);
	},
	validate(frm) {
		return spReceiptForm.validate(frm);
	},
	operation_type(frm) {
		return spReceiptOperation.changed(frm);
	},
	receipt_row_party_type(frm) {
		return spReceiptTableType.changed(frm);
	},
	async company(frm) {
		const currency = frm.doc.company
			? await frappe.xcall(spReceiptConfig.method("v2_api.get_company_currency"), { company: frm.doc.company })
			: "";
		await frm.set_value("company_currency", currency || "");
		for (const row of frm.doc.operational_pairs || []) {
			await frappe.model.set_value(row.doctype, row.name, "company_currency", currency || "");
		}
		if (isFlowForm(frm)) {
			await spReceiptHeader.companyChanged(frm);
		}
	},
	posting_date(frm) {
		return isFlowForm(frm) && spReceiptPayerHeader.postingDateChanged(frm);
	},
	receipt_payer_currency(frm) {
		return isFlowForm(frm) && spReceiptHeader.currencyChanged(frm);
	},
	receipt_credit_currency(frm) {
		return isFlowForm(frm) && spReceiptPayerHeader.currencyChanged(frm);
	},
	receipt_receiver_kind(frm) {
		return isFlowForm(frm) && spReceiptHeader.receiverKindChanged(frm);
	},
	receipt_bank_account(frm) {
		return isFlowForm(frm) && spReceiptHeader.bankChanged(frm);
	},
	receipt_payer(frm) {
		return isFlowForm(frm) && spReceiptHeader.partyChanged(frm);
	},
	receipt_payer_account(frm) {
		return isFlowForm(frm) && spReceiptHeader.accountChanged(frm);
	},
	receipt_payer_exchange_rate(frm) {
		return isFlowForm(frm) && spReceiptHeader.rateChanged(frm);
	},
	settlement_mode(frm) {
		return isFlowForm(frm) && spReceiptSettlement.refresh(frm);
	},
});

// Receipt and Payment share the header / row client.
function isFlowForm(frm) {
	return spReceiptConfig.isFlow(frm.doc);
}

function receiptPreviewChanged(frm) {
	if (isFlowForm(frm)) {
		spReceiptSummary.schedule(frm);
		spReceiptSettlement.refresh(frm);
	}
}

function canStartCorrection(frm) {
	const hasPermission = (permissionType) =>
		(frm.perm || []).some((permission) => Boolean(permission[permissionType]));
	return [1, 2].includes(frm.doc.docstatus)
		&& ["read", "write", "cancel", "amend", "create"].every(hasPermission);
}

const SP_RECEIPT_CONVERSION = "SmartProcess Receipt Conversion";
const SP_CONVERTIBLE_OPERATIONS = ["Receipt", "Payment", "Transfer"];

function canConvertCurrency(frm) {
	return !frm.doc.settlement_payment_entry && SP_CONVERTIBLE_OPERATIONS.includes(frm.doc.operation_type) && frm.doc.docstatus === 1 && frappe.model.can_create(SP_RECEIPT_CONVERSION);
}

// Opens an unsaved Conversion in From Document mode; nothing is saved until the user saves it.
function startReceiptConversion(frm) {
	return frappe.new_doc(SP_RECEIPT_CONVERSION, { source_receipt: frm.doc.name, company: frm.doc.company, conversion_mode: "Receipt", target_currency: "" });
}

const CORRECTION_TEXT = {
	continueLabel: "ادامه",
	confirm:
		"با ادامه این عملیات، سند اصلی لغو شده و یک سند اصلاحی جدید به‌صورت پیش‌نویس ایجاد می‌شود. سند اصلی و سوابق حسابداری آن حفظ خواهند شد. آیا مطمئن هستید؟",
	confirmLabel: "تأیید و اصلاح",
	cancelLabel: "انصراف",
};

function promptForCorrection(frm) {
	frappe.prompt(
		[
			{
				fieldname: "correction_reason",
				fieldtype: "Small Text",
				label: __("Correction Reason"),
				reqd: 1,
			},
		],
		(values) => confirmCorrection(frm, values.correction_reason),
		__("Correction"),
		CORRECTION_TEXT.continueLabel,
	);
}

// The server call is reachable only from the primary action; dismissing the
// standard confirmation (or closing it) sends nothing.
function confirmCorrection(frm, correctionReason) {
	frappe.confirm(
		CORRECTION_TEXT.confirm,
		() => startCorrection(frm, correctionReason),
		null,
		CORRECTION_TEXT.confirmLabel,
		CORRECTION_TEXT.cancelLabel,
	);
}

function startCorrection(frm, correctionReason) {
	return frm.call({
		method: "start_correction",
		// Without the doc, Frappe resolves the name against the module; the
		// whitelisted method lives on the controller class (run_doc_method).
		doc: frm.doc,
		args: { correction_reason: correctionReason },
		freeze: true,
		freeze_message: __("Creating correction Draft..."),
		callback({ message }) {
			if (message?.doctype && message?.name) {
				frappe.set_route("Form", message.doctype, message.name);
			}
		},
	});
}

// Generic Conversion pair calculation. Receipt, Payment and Transfer rows never
// use it: their amounts come from the server preview.
const spAccountingPair = {
	async refresh_account(frm, cdt, cdn, side) {
		const row = frappe.get_doc(cdt, cdn);
		const account = row[`${side}_account`];
		if (!account || !frm.doc.company) {
			return;
		}
		const message = await frappe.xcall(spReceiptConfig.method("v2_api.get_account_details"), {
			account,
			company: frm.doc.company,
		});
		await frappe.model.set_value(cdt, cdn, `${side}_account_currency`, message.account_currency);
		await frappe.model.set_value(cdt, cdn, "company_currency", frm.doc.company_currency);
		if (message.account_currency === frm.doc.company_currency) {
			await frappe.model.set_value(cdt, cdn, `${side}_exchange_rate`, 1);
		}
		await this.calculate(frm, cdt, cdn, side);
		await this.suggest(frm, cdt, cdn, side);
	},
	async calculate(frm, cdt, cdn, side) {
		const row = frappe.get_doc(cdt, cdn);
		if (row.__sp_calculating) {
			return;
		}
		row.__sp_calculating = true;
		try {
			const accountCurrency = row[`${side}_account_currency`];
			let rate = Number(row[`${side}_exchange_rate`] || 0);
			if (accountCurrency && accountCurrency === frm.doc.company_currency) {
				rate = 1;
				await frappe.model.set_value(cdt, cdn, `${side}_exchange_rate`, 1);
			}
			const amount = Number(row[`${side}_amount`] || 0);
			await frappe.model.set_value(cdt, cdn, `${side}_company_amount`, amount * rate);
			const meaning = accountCurrency && frm.doc.company_currency && rate > 0
				? `1 ${accountCurrency} = ${rate} ${frm.doc.company_currency}`
				: "";
			await frappe.model.set_value(cdt, cdn, `${side}_rate_direction`, meaning);
		} finally {
			row.__sp_calculating = false;
		}
	},
	async suggest(frm, cdt, cdn, side) {
		const row = frappe.get_doc(cdt, cdn);
		const partyType = row[`${side}_party_type`];
		const party = row[`${side}_party`];
		const currency = row[`${side}_account_currency`];
		if (!partyType || !party || !frm.doc.company || !currency) {
			return frappe.model.set_value(cdt, cdn, `${side}_suggested_account`, "");
		}
		const message = await frappe.xcall(spReceiptConfig.method("v2_api.get_party_account_suggestion"), {
			party_type: partyType,
			party,
			company: frm.doc.company,
			currency,
		});
		return frappe.model.set_value(cdt, cdn, `${side}_suggested_account`, message || "");
	},
};

const pairEvents = {
	operational_pairs_add(frm, cdt, cdn) {
		return spReceiptRowEvents.rowAdded(frm, cdt, cdn);
	},
	operational_pairs_remove(frm) {
		receiptPreviewChanged(frm);
		return spReceiptTableType.rowRemoved(frm);
	},
	receipt_recipient_type(frm, cdt, cdn) {
		return spReceiptRowEvents.payerTypeChanged(frm, cdt, cdn);
	},
	receipt_recipient(frm, cdt, cdn) {
		return spReceiptRowEvents.payerChanged(frm, cdt, cdn);
	},
	receipt_posting_date: receiptPreviewChanged,
	payment_fee(frm) {
		if (frm.doc.operation_type === spReceiptConfig.PAYMENT) {
			receiptPreviewChanged(frm);
		}
	},
};

for (const side of ["debit", "credit"]) {
	// In a Receipt / Payment only the row side is edited; the server fills the other.
	const rowChange = (frm) => side === spReceiptConfig.rowSide(frm.doc) && receiptPreviewChanged(frm);
	const rowRateChange = (frm, cdt, cdn) => side === spReceiptConfig.rowSide(frm.doc) && spReceiptRowEvents.rateChanged(frm, cdt, cdn);
	const pick = (flow, generic) => (frm, cdt, cdn) =>
		isFlowForm(frm) ? flow(frm, cdt, cdn) : generic(frm, cdt, cdn);
	pairEvents[`${side}_description`] = rowChange;
	pairEvents[`${side}_account`] = pick(
		(frm, cdt, cdn) => spReceiptRowEvents.accountChanged(frm, cdt, cdn),
		(frm, cdt, cdn) => spAccountingPair.refresh_account(frm, cdt, cdn, side),
	);
	pairEvents[`${side}_amount`] = pick(rowChange, (frm, cdt, cdn) => spAccountingPair.calculate(frm, cdt, cdn, side));
	pairEvents[`${side}_exchange_rate`] = pick(rowRateChange, (frm, cdt, cdn) => spAccountingPair.calculate(frm, cdt, cdn, side));
	pairEvents[`${side}_party_type`] = pick(() => {}, (frm, cdt, cdn) => spAccountingPair.suggest(frm, cdt, cdn, side));
	pairEvents[`${side}_party`] = pick(() => {}, (frm, cdt, cdn) => spAccountingPair.suggest(frm, cdt, cdn, side));
}
frappe.ui.form.on("SmartProcess Accounting Pair", pairEvents);
