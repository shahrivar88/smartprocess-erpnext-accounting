// The type above the grid applies to every row. Keep the typed row payload for
// posting and leave legacy mixed-type documents intact until explicitly edited.
const spReceiptTableType = {
	field: "receipt_row_party_type",

	rows(frm) {
		return frm.doc[spReceiptConfig.TABLE] || [];
	},

	types(frm) {
		return [...new Set(this.rows(frm).map(row => row.receipt_recipient_type).filter(Boolean))];
	},

	value(frm) {
		return (frm.doc[this.field] || "").trim();
	},

	async initialize(frm) {
		if (!spReceiptConfig.isFlow(frm.doc)) return;
		frm.set_df_property(this.field, "label", spFlowText.of(frm.doc).rows.receipt_recipient_type);
		frm.set_query(this.field, () => ({
			query: spReceiptConfig.method("v2_api.receipt_recipient_type_query"),
		}));
		await this.syncFromRows(frm);
	},

	async setHelper(frm, value) {
		if (this.value(frm) === (value || "")) return;
		if (frm.doc.docstatus !== 0) {
			frm.doc[this.field] = value || "";
			frm.refresh_field(this.field);
			return;
		}
		await spReceiptForm.quietly(frm, () =>
			frappe.model.set_value(frm.doctype, frm.doc.name, this.field, value || ""),
		);
	},

	async syncFromRows(frm) {
		const types = this.types(frm);
		frm.set_df_property(this.field, "description", types.length > 1
			? __("ردیف‌های این سند نوع‌های متفاوت دارند. انتخاب نوع جدید آن را به همهٔ ردیف‌ها اعمال می‌کند.")
			: "");
		if (types.length) {
			await this.setHelper(frm, types.length === 1 ? types[0] : "");
		}
	},

	async changed(frm) {
		if (frm.doc.docstatus !== 0 || spReceiptForm.isQuiet(frm) || !spReceiptConfig.isFlow(frm.doc)) return;
		const type = this.value(frm);
		const account = spReceiptConfig.rowField(frm.doc, "account");
		const suggested = spReceiptConfig.rowField(frm.doc, "suggested_account");
		const affected = this.rows(frm).filter(row => (row.receipt_recipient_type || "") !== type);
		if (!type || !affected.length) {
			await this.syncFromRows(frm);
			return;
		}
		if (affected.some(row => row.receipt_recipient || row[account])) {
			const confirmed = await new Promise(resolve => {
				frappe.confirm(
					__("با تغییر نوع طرف، انتخاب طرف و معین ردیف‌های ناسازگار پاک می‌شود. ادامه می‌دهید؟"),
					() => resolve(true), () => resolve(false),
				);
			});
			if (!confirmed) {
				await this.syncFromRows(frm);
				return;
			}
		}
		await spReceiptForm.quietly(frm, async () => {
			for (const row of affected) {
				await spReceiptRowEvents.setRowValue(row, "receipt_recipient_type", type);
				await spReceiptRowEvents.setRowValue(row, "receipt_recipient", "");
				await spReceiptRowEvents.setRowValue(row, account, "");
				await spReceiptRowEvents.setRowValue(row, suggested, "");
			}
		});
		await this.syncFromRows(frm);
		frm.refresh_field(spReceiptConfig.TABLE);
		spReceiptSummary.schedule(frm);
	},

	async rowAdded(frm, row) {
		if (!spReceiptConfig.isFlow(frm.doc)) return;
		const types = this.types(frm);
		const type = this.value(frm)
			|| (types.length === 1 ? types[0] : spReceiptForm.state(frm).payerTypeDefault);
		if (type) {
			await spReceiptForm.quietly(frm, () =>
				spReceiptRowEvents.setRowValue(row, "receipt_recipient_type", type),
			);
		}
		await this.syncFromRows(frm);
	},

	async rowTypeChanged(frm) {
		if (frm.doc.docstatus === 0 && !spReceiptForm.isQuiet(frm) && spReceiptConfig.isFlow(frm.doc)) {
			await this.syncFromRows(frm);
		}
	},

	async rowRemoved(frm) {
		if (frm.doc.docstatus === 0 && spReceiptConfig.isFlow(frm.doc)) {
			await this.syncFromRows(frm);
		}
	},
};

if (typeof module === "object" && module.exports) {
	module.exports = spReceiptTableType;
}
