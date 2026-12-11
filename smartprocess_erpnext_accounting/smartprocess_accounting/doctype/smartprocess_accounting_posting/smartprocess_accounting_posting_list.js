frappe.listview_settings["SmartProcess Accounting Posting"] = {
	onload(listview) { smartprocess.operationList.install(listview); },
	custom_filter_configs() { return [smartprocess.operationList.statusFilter()]; },
};
