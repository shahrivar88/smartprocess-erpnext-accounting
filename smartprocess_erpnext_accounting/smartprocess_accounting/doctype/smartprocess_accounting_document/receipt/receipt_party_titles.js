const spReceiptPartyTitles = {
	_titles: new WeakMap(),
	async loadPartyTitles(frm) {
		const doc = frm.doc;
		if (doc.__islocal || !doc.name || doc.name.startsWith("new-")) return;
		try {
			const titles = await frappe.xcall("smartprocess_erpnext_accounting.smartprocess_accounting.source_document_query.get_operation_party_titles", { document_name: doc.name });
			if (frm.doc !== doc) return;
			for (const row of doc.operational_pairs || []) this._titles.set(row, titles || {});
			this._titles.set(doc, titles || {});
			for (const [type, entries] of Object.entries(titles || {})) {
				for (const [name, title] of Object.entries(entries)) frappe.utils?.add_link_title?.(type, name, title);
			}
			frm.refresh_field("receipt_payer");
			frm.refresh_field(spReceiptConfig.TABLE);
		} catch (_) {
			// No accounting fields are changed by display-title lookup.
		}
	},

	partyFormatter(value, df, options, doc) {
		const type = df._options || doc?.[df.options];
		const title = type && (spReceiptPartyTitles._titles.get(doc)?.[type]?.[value] || frappe.utils?.get_link_title?.(type, value));
		return frappe.utils?.escape_html?.(title || value || "") ?? (title || value || "");
	},
};
if (typeof module !== "undefined") module.exports = spReceiptPartyTitles;
