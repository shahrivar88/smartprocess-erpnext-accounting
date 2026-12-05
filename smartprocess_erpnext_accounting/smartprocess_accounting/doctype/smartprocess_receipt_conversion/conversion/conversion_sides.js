// Receipt mode uses the standard `legs` child-table grid. This helper keeps the
// Receipt/Balance switch and the grid labels; Frappe owns row numbers, checkboxes,
// add/delete, the details form and column settings.
const spConversionSides = {
	isReceiptMode(doc) {
		return doc?.conversion_mode !== "Balance";
	},

	refresh(frm) {
		// The stored Select values stay Receiver / Payer; the grids show Persian labels.
		const options = Object.entries(spConversionLegs.SIDE_LABELS).map(([value, label]) => ({ value, label }));
		for (const table of ["payer_rows", "receiver_rows", "legs"]) {
			frm.set_df_property("source_side", "options", options);
			frm.set_df_property(table, "label", table === "legs" ? "تخصیص حسابرسی" : table === "payer_rows" ? "ردیف‌های پرداخت‌کننده" : "ردیف‌های دریافت‌کننده");
		}
	},
};

if (typeof module === "object" && module.exports) {
	module.exports = spConversionSides;
}
