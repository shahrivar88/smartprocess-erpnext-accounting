// Project saved columns onto the active side without modifying the saved layout.
const spReceiptGridPreferences = {
	visible(grid) {
		const doc = grid.frm.doc;
		const side = spReceiptConfig.rowSide(doc);
		const payment = spReceiptConfig.isPayment(doc);
		const seen = new Set();
		const columns = (grid.user_defined_columns || []).map(df => {
			if (df.fieldname === "receipt_recipient_type" || (df.fieldname === "payment_fee" && !payment)) {
				return null;
			}
			if (!df.hidden) return df;
			const match = /^(debit|credit)_(.+)$/.exec(df.fieldname);
			const active = match && grid.fields_map?.[`${side}_${match[2]}`];
			if (!active || active.hidden) return null;
			return {...active, in_list_view: 1, width: df.width, sticky: df.sticky};
		}).filter(df => {
			if (!df || seen.has(df.fieldname)) return false;
			seen.add(df.fieldname);
			return true;
		});
		// An empty preference delegates to the metadata defaults.
		if (!columns.length) return columns;
		const amount = `${side}_amount`;
		const rate = `${side}_exchange_rate`;
		if (spReceiptConfig.isForeignPayer(doc)) {
			this.ensureColumn(grid, columns, rate, [amount]);
		}
		if (payment) {
			this.ensureColumn(grid, columns, "payment_fee", [rate, amount]);
		}
		return columns;
	},

	ensureColumn(grid, columns, name, anchors) {
		if (columns.some(df => df.fieldname === name)) return;
		const field = grid.fields_map?.[name];
		if (!field || field.hidden) return;
		const after = anchors.map(anchor => columns.findIndex(df => df.fieldname === anchor))
			.find(index => index >= 0);
		columns.splice(after === undefined ? columns.length : after + 1, 0, {...field, in_list_view: 1});
	},
};
if (typeof module !== "undefined") module.exports = spReceiptGridPreferences;
