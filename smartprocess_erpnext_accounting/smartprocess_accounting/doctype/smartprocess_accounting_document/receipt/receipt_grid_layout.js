// Shared grid layout helpers for Receipt / Payment / Transfer child rows.
const spReceiptGridLayout = {
	ROW_SECTION_LABEL: "اطلاعات حساب و مبلغ",
	COMPANY_AMOUNT_COLUMNS: 2,

	sectionProperties(doc = {}) {
		const side = spReceiptConfig.rowSide(doc);
		const headerSide = side === "credit" ? "debit" : "credit";
		return [
			[`${headerSide}_section`, "hidden", 1],
			[`${side}_section`, "hidden", 0],
			[`${side}_section`, "label", this.ROW_SECTION_LABEL],
		];
	},

	// Meta copies, grid.docfields, fields_map, grid rows and an open row editor
	// stay in sync. Frappe Grid only shows !hidden && in_list_view columns.
	setProperty(frm, grid, fieldname, property, value) {
		let changed = false;
		const apply = (docfield) => {
			if (!docfield || (docfield[property] ?? null) === (value ?? null)) {
				return;
			}
			docfield[property] = value;
			changed = true;
		};
		const names = [frm.docname, ...(frm.doc[spReceiptConfig.TABLE] || []).map((row) => row.name)];
		for (const name of names) {
			apply(frappe.meta.get_docfield(grid.doctype, fieldname, name));
		}
		for (const docfield of grid.docfields || []) {
			if (docfield.fieldname === fieldname) {
				apply(docfield);
			}
		}
		apply(grid.fields_map?.[fieldname]);
		for (const gridRow of grid.grid_rows || []) {
			for (const docfield of gridRow.docfields || []) {
				if (docfield.fieldname === fieldname) {
					apply(docfield);
				}
			}
			const control = gridRow.grid_form?.fields_dict?.[fieldname];
			if (control?.df) {
				apply(control.df);
				if (typeof gridRow.grid_form?.refresh_field === "function") {
					gridRow.grid_form.refresh_field(fieldname);
				}
			}
		}
		return changed;
	},
};

if (typeof module === "object" && module.exports) {
	module.exports = spReceiptGridLayout;
}
