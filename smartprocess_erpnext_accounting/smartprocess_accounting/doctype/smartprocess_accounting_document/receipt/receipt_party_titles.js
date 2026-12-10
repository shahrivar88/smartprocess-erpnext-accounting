const spReceiptPartyTitles = {
	async loadPartyTitles(frm) {
		const doc = frm.doc;
		if (doc.__islocal || !doc.name || doc.name.startsWith("new-") || !frappe.utils?.add_link_title) return;
		try {
			const titles = await frappe.xcall("smartprocess_erpnext_accounting.smartprocess_accounting.source_document_query.get_operation_party_titles", { document_name: doc.name });
			if (frm.doc !== doc) return;
			for (const [type, entries] of Object.entries(titles || {})) {
				for (const [name, title] of Object.entries(entries)) frappe.utils.add_link_title(type, name, title);
			}
			frm.refresh_field("receipt_payer");
			frm.refresh_field(spReceiptConfig.TABLE);
		} catch (_) {
			// No accounting fields are changed by display-title lookup.
		}
	},

	partyFormatter(value, df, options, doc) {
		const type = doc?.[df.options];
		const title = type && frappe.utils?.get_link_title?.(type, value);
		return frappe.utils?.escape_html?.(title || value || "") ?? (title || value || "");
	},
};
if (typeof module !== "undefined") module.exports = spReceiptPartyTitles;
