const spSettlementWorkbench = {
	API: "smartprocess_erpnext_accounting.smartprocess_accounting.settlement.workbench",
	ROUTE: "settlement-workbench",

	method(name) {
		return `${this.API}.${name}`;
	},

	filtersOf(page) {
		return {
			company: page.company.get_value(),
			party_type: page.party_type.get_value(),
			party: page.party.get_value(),
			account: page.account.get_value(),
			currency: page.currency.get_value(),
		};
	},

	filtersReady(filters) {
		return Boolean(filters.company && filters.party_type && filters.party && filters.account);
	},

	allocationDisplayRows(rows) {
		return (rows || [])
			.filter((row) => Number(row.allocated_amount || 0))
			.map((row) => ({
				payment: row.reference_name || "",
				invoice: row.invoice_number || "",
				amount: Number(row.allocated_amount || 0),
				currency: row.currency || "",
			}));
	},

	allocationTotals(rows) {
		const display = this.allocationDisplayRows(rows);
		const by_currency = {};
		for (const row of display) {
			by_currency[row.currency] = (by_currency[row.currency] || 0) + row.amount;
		}
		return { count: display.length, by_currency };
	},

};

if (typeof module === "object" && module.exports) {
	module.exports = spSettlementWorkbench;
}
