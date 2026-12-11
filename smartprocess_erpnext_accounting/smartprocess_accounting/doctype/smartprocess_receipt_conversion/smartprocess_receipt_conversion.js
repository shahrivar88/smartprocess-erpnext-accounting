{% include "smartprocess_erpnext_accounting/public/js/cancelled_document_deletion.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_accounting_document/receipt/receipt_numbers.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_receipt_conversion/conversion/conversion_legs.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_receipt_conversion/conversion/conversion_sides.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_receipt_conversion/conversion/conversion_rate.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_receipt_conversion/conversion/conversion_form.js" %}
{% include "smartprocess_erpnext_accounting/smartprocess_accounting/doctype/smartprocess_receipt_conversion/conversion/balance_form.js" %}

frappe.ui.form.on("SmartProcess Receipt Conversion", {
	setup(frm) {
		spConversionForm.setup(frm);
		spBalanceForm.setup(frm);
	},
	async refresh(frm) {
		void spCancelledDeletion.refresh(frm);
		await spConversionForm.refresh(frm);
		const result = await spBalanceForm.refresh(frm);
		spConversionForm.setModeLabel(frm);
		setTimeout(() => spConversionForm.setModeLabel(frm), 400);
		return result;
	},
	before_submit(frm) {
		if (!spBalanceForm.isBalance(frm)) {
			spConversionForm.beforeSubmit(frm);
		}
	},
	target_currency(frm) {
		if (spBalanceForm.isBalance(frm)) {
			return spBalanceForm.currencyChanged(frm);
		}
		return spConversionForm.currencyChanged(frm);
	},
	conversion_mode(frm) {
		return spBalanceForm.modeChanged(frm);
	},
	source_receipt(frm) {
		return spConversionForm.receiptChanged(frm);
	},
	payer_rows_add(frm, cdt, cdn) {
		return spConversionForm.rowAdded(frm, cdt, cdn, "payer_rows", "Payer");
	},
	receiver_rows_add(frm, cdt, cdn) {
		return spConversionForm.rowAdded(frm, cdt, cdn, "receiver_rows", "Receiver");
	},
	payer_rows_remove(frm) {
		spConversionForm.rowRemoved(frm, "payer_rows");
	},
	receiver_rows_remove(frm) {
		spConversionForm.rowRemoved(frm, "receiver_rows");
	},
	legs_remove(frm) {
		if (!spBalanceForm.isBalance(frm)) {
			spConversionSides.refresh(frm);
			spConversionForm.removeRestoreButton(frm);
		}
	},
	use_common_rate(frm) {
		return spCommonRate.toggled(frm);
	},
	common_target_rate(frm) {
		return spCommonRate.rateChanged(frm);
	},
	company(frm) {
		spBalanceForm.scheduleSummary(frm);
	},
	posting_date(frm) {
		spBalanceForm.postingDateChanged(frm);
	},
	source_party_type(frm) {
		return spBalanceForm.sourcePartyTypeChanged(frm);
	},
	source_party(frm) {
		return spBalanceForm.sourcePartyChanged(frm);
	},
	source_account(frm) {
		spBalanceForm.sourceAccountChanged(frm);
	},
	conversion_amount(frm) {
		spBalanceForm.schedulePreview(frm);
	},
	target_rate(frm) {
		spBalanceForm.schedulePreview(frm);
	},
	fill_max_convertible(frm) {
		return spBalanceForm.fillMax(frm);
	},
	target_party_type(frm) {
		return spBalanceForm.targetPartyTypeChanged(frm);
	},
	target_party(frm) {
		return spBalanceForm.targetPartyChanged(frm, null, null);
	},
	off_balance_conversion(frm) {
		return spBalanceForm.offBalanceChanged(frm);
	},
	off_balance_side(frm) {
		spBalanceForm.showDifference(frm);
	},
});

frappe.ui.form.on("SmartProcess Receipt Conversion Leg", {
	legs_add(frm, cdt, cdn) {
		return spConversionForm.legsAdded(frm, cdt, cdn);
	},
	fill_remaining(frm, cdt, cdn) {
		return spConversionForm.fillRemaining(frm, cdt, cdn);
	},
	conversion_amount(frm, cdt, cdn) {
		spConversionForm.amountChanged(frm, cdt, cdn);
	},
	target_rate(frm, cdt, cdn) {
		spConversionForm.rateChanged(frm, cdt, cdn);
	},
	target_party_type(frm, cdt, cdn) {
		return spConversionForm.partyTypeChanged(frm, cdt, cdn);
	},
	target_party(frm, cdt, cdn) {
		return spConversionForm.partyChanged(frm, cdt, cdn);
	},
	target_account(frm, cdt, cdn) {
		return spConversionForm.accountChanged(frm, cdt, cdn);
	},
});

frappe.ui.form.on("SmartProcess Balance Conversion Target", {
	balance_targets_add(frm, cdt, cdn) {
		return spBalanceForm.targetRowAdded(frm, cdt, cdn);
	},
	balance_targets_remove(frm) {
		spBalanceForm.targetRowRemoved(frm);
	},
	conversion_amount(frm) {
		spBalanceForm.targetAmountChanged(frm);
	},
	target_rate(frm) {
		spBalanceForm.targetAmountChanged(frm);
	},
	target_party_type(frm, cdt, cdn) {
		return spBalanceForm.targetPartyTypeChanged(frm, cdt, cdn);
	},
	target_party(frm, cdt, cdn) {
		return spBalanceForm.targetPartyChanged(frm, cdt, cdn);
	},
	target_account(frm) {
		spBalanceForm.targetAmountChanged(frm);
	},
});
