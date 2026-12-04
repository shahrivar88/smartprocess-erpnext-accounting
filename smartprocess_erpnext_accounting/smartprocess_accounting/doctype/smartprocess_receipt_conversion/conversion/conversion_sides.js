// Receipt mode uses the standard `legs` child-table grid. This helper keeps the
// Receipt/Balance switch and the grid labels; Frappe owns row numbers, checkboxes,
// add/delete, the details form and column settings.
const spConversionSides = {
	isReceiptMode(doc) {
		return doc?.conversion_mode !== "Balance";
	},

	refresh(frm) {
		// The stored Select values stay Receiver / Payer; the grid shows Persian labels.
		const options = Object.entries(spConversionLegs.SIDE_LABELS).map(([value, label]) => ({ value, label }));
		frm.set_df_property("source_side", "options", options);
		frm.set_df_property(spConversionLegs.TABLE, "label", "ردیف‌های تبدیل");
	},
};

if (typeof module === "object" && module.exports) {
	module.exports = spConversionSides;
}
