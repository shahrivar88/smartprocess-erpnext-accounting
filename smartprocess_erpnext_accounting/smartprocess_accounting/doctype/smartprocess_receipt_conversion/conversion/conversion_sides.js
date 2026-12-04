// Receipt mode uses the standard `legs` child-table grid. This helper keeps the
// Receipt/Balance switch and the per-side display labels only; Frappe owns row
// numbers, checkboxes, add/delete, the details form and column settings.
const spConversionSides = {
	SIDES: {
		Receiver: { field: "receiver_conversion_html", party: "دریافت‌کننده" },
		Payer: { field: "payer_conversion_html", party: "پرداخت‌کننده" },
	},
	TEXT: {
		account: "حساب مبدا",
		targetAccount: "حساب مقصد",
		fill: "کل مانده",
	},

	isReceiptMode(doc) {
		return doc?.conversion_mode !== "Balance";
	},

	rows(frm, side) {
		return this.isReceiptMode(frm.doc) ? (frm.doc[spConversionLegs.TABLE] || []).filter((row) => row.source_side === side) : [];
	},

	setup(frm) {
		this.frm = frm;
	},

	refresh(frm) {
		// The stored Select values stay Receiver / Payer; the grid shows Persian labels.
		const options = Object.entries(spConversionLegs.SIDE_LABELS).map(([value, label]) => ({ value, label }));
		frm.set_df_property("source_side", "options", options);
		frm.set_df_property(spConversionLegs.TABLE, "label", "ردیف‌های تبدیل");
	},

	// Kept for callers that used the old per-side grids; there are none now.
	grids() {
		return [];
	},

	teardown(frm) {
		delete frm.__sp_sides;
	},
};

if (typeof module === "object" && module.exports) {
	module.exports = spConversionSides;
}
