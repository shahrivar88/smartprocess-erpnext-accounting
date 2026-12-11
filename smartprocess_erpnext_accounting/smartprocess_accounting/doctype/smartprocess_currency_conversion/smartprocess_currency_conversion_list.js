frappe.listview_settings["SmartProcess Currency Conversion"] = {
	onload(listview) { smartprocess.operationList.install(listview); },
	custom_filter_configs() { return [smartprocess.operationList.statusFilter()]; },
};
