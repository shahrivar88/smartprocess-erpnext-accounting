// The Pair DocType is shared by payment and receipt/transfer. Keep the native
// per-user preference, project counterpart columns onto the active row side,
// and leave the saved settings untouched.
const spReceiptGridPreferences = {
	visible(grid) {
		const currentSide = spReceiptConfig.rowSide(grid.frm.doc);
		const seen = new Set();
		return (grid.user_defined_columns || []).map(df => {
			if (!df.hidden) return df;
			const match = /^(debit|credit)_(.+)$/.exec(df.fieldname);
			const active = match && grid.fields_map?.[`${currentSide}_${match[2]}`];
			if (!active || active.hidden) return null;
			return {...active, in_list_view: 1, width: df.width, sticky: df.sticky};
		}).filter(df => {
			if (!df || seen.has(df.fieldname)) return false;
			seen.add(df.fieldname);
			return true;
		});
	},
};
if (typeof module !== "undefined") module.exports = spReceiptGridPreferences;
