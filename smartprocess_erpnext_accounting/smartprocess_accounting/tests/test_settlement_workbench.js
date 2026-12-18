const assert = require("node:assert/strict");
const path = require("node:path");

const workbench = require("../page/settlement_workbench/workbench_logic.js");

function test(name, fn) {
	fn();
	console.log(`ok - ${name}`);
}

test("workbench API stays on the settlement module", () => {
	assert.equal(workbench.method("load_entries"), "smartprocess_erpnext_accounting.smartprocess_accounting.settlement.workbench.load_entries");
	assert.equal(workbench.ROUTE, "settlement-workbench");
});

test("filters are ready only with company party and account", () => {
	assert.equal(workbench.filtersReady({ company: "SP", party_type: "Customer", party: "C", account: "Debtors" }), true);
	assert.equal(workbench.filtersReady({ company: "SP", party_type: "Customer", party: "C" }), false);
});

test("confirmation relies on the native server proposal even without a previous suggestion", () => {
	const source = require("node:fs").readFileSync(path.join(__dirname, "../page/settlement_workbench/settlement_workbench.js"), "utf8");
	assert.ok(source.includes("await this.suggest()"));
	assert.ok(!source.includes("allocationRows("));
	assert.ok(source.includes("payload.confirmed_preview = preview"));
	assert.ok(source.includes("frappe.confirm("));
});

test("allocation display rows name every financial effect shown in the confirmation", () => {
	const rows = workbench.allocationDisplayRows([
		{ reference_name: "PE-1", invoice_number: "SI-1", allocated_amount: 600, currency: "USD" },
		{ reference_name: "PE-1", invoice_number: "SI-2", allocated_amount: 0, currency: "USD" },
	]);
	assert.deepEqual(rows, [{ payment: "PE-1", invoice: "SI-1", amount: 600, currency: "USD" }]);
});

test("allocation totals group by currency and skip empty allocations", () => {
	const totals = workbench.allocationTotals([
		{ reference_name: "PE-1", invoice_number: "SI-1", allocated_amount: 600, currency: "USD" },
		{ reference_name: "PE-2", invoice_number: "SI-2", allocated_amount: 200, currency: "USD" },
		{ reference_name: "PE-3", invoice_number: "SI-3", allocated_amount: 50, currency: "IRR" },
		{ reference_name: "PE-4", invoice_number: "SI-4", allocated_amount: 0, currency: "IRR" },
	]);
	assert.equal(totals.count, 3);
	assert.deepEqual(totals.by_currency, { USD: 800, IRR: 50 });
});

test("settlement tables use the standard table shell and a standard empty state", () => {
	const fs = require("node:fs");
	const path = require("node:path");
	const source = fs.readFileSync(
		path.join(__dirname, "../page/settlement_workbench/settlement_workbench.js"),
		"utf8",
	);
	assert.ok(source.includes('class="table-responsive"'));
	assert.ok(source.includes('class="table table-bordered"'));
	assert.ok(source.includes("موردی یافت نشد"));
	assert.ok(!source.includes("<b>"), "no stray bold markup in the settlement report");
});
