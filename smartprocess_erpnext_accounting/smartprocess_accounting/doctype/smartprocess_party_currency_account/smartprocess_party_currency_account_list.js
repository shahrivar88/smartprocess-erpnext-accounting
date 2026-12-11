frappe.listview_settings["SmartProcess Party Currency Account"] = {
	add_fields: ["party", "party_type"],
	onload(listview) { smartprocess.operationList.install(listview); },
	refresh(listview) { return smartprocess.operationList.loadDynamicTitles(listview, [["party", "party_type"]]); },
	formatters: {
		party(value, df, doc) { return smartprocess.operationList.partyCell("party", value, doc); },
	},
};
