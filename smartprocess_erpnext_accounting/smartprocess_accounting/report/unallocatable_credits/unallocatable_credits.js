frappe.query_reports["Unallocatable Credits"] = {
	filters: [
		{ fieldname: "company", label: "شرکت", fieldtype: "Link", options: "Company" },
		{ fieldname: "party_type", label: "نوع طرف‌حساب", fieldtype: "Select", options: "\nCustomer\nSupplier" },
		{ fieldname: "party", label: "طرف‌حساب", fieldtype: "Dynamic Link", options: "party_type" },
		{ fieldname: "account", label: "حساب", fieldtype: "Link", options: "Account" },
		{ fieldname: "currency", label: "ارز", fieldtype: "Link", options: "Currency" },
	],
	formatter(value, row, column, data, default_formatter) {
		if (column.fieldname === "operation_type") {
			return { Transfer: "تهاتر", Netting: "انتقال", Receipt: "دریافت", Payment: "پرداخت" }[value] || value || "";
		}
		return default_formatter(value, row, column, data);
	},
};
