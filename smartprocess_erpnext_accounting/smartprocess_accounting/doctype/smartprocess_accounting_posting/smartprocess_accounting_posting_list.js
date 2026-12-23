frappe.listview_settings["SmartProcess Accounting Posting"] = {
	filters: [["SmartProcess Accounting Posting", "docstatus", "!=", 2]],
	onload(listview) {
		smartprocess.operationList.install(listview);
		smartprocess.operationList.installDocstatusViews(listview, "SmartProcess Accounting Posting");
	},
	custom_filter_configs() { return [smartprocess.operationList.statusFilter()]; },
};
