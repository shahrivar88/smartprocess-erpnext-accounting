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

	accountLabel(partyType) {
		if (partyType === "Supplier") return "حساب پرداختنی";
		if (partyType === "Customer") return "حساب دریافتنی";
		return "حساب دریافتنی / پرداختنی";
	},

	filterKey(filters) {
		return JSON.stringify({
			company: filters?.company || "",
			party_type: filters?.party_type || "",
			party: filters?.party || "",
			account: filters?.account || "",
			currency: filters?.currency || "",
		});
	},

	actionState({ filters, entries, allocation, loadedKey, busy } = {}) {
		const ready = this.filtersReady(filters || {});
		const loaded = ready && Boolean(entries && loadedKey === this.filterKey(filters));
		const hasInvoices = Boolean(entries?.invoices?.length);
		const hasPayments = Boolean(entries?.payments?.length);
		return {
			load: ready && !busy,
			fifo: loaded && hasInvoices && hasPayments && !busy,
			apply: loaded && Boolean(allocation?.length) && !busy,
			offset: ready && !busy,
			unreconcile: Boolean(filters?.company) && !busy,
			all: !busy,
		};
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
