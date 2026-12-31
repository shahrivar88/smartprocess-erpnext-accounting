// Pure Receipt UI tests: Frappe is stubbed, nothing touches a site.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const DOCTYPE_DIR = path.join(__dirname, "..", "doctype", "smartprocess_accounting_document");
const RECEIPT_DIR = path.join(DOCTYPE_DIR, "receipt");
const APP_DIR = path.join(__dirname, "..", "..");
const MODULES = {
	spReceiptConfig: "receipt_config.js",
	spFlowText: "flow_text.js",
	spReceiptNumbers: "receipt_numbers.js",
	spReceiptForm: "receipt_form.js",
	spReceiptGridPreferences: "receipt_grid_preferences.js",
	spReceiptGridLayout: "receipt_grid_layout.js",
	spReceiptPartyTitles: "receipt_party_titles.js",
	spReceiptOperation: "receipt_operation.js",
	spReceiptHeader: "receipt_header.js",
	spReceiptPayerHeader: "receipt_payer_header.js",
	spReceiptRowQueries: "receipt_row_queries.js",
	spReceiptRowEvents: "receipt_row_events.js",
	spReceiptTableType: "receipt_table_type.js",
	spReceiptValidation: "receipt_validation_ui.js",
	spReceiptEnter: "receipt_enter.js",
	spReceiptSummary: "receipt_summary.js",
	spReceiptSettlement: "settlement.js",
	spReceiptConversionStatus: "receipt_conversion_status.js",
};

const calls = { xcall: [], msgprint: [], setValue: [], confirm: [] };
let responses = {};
let confirmAnswer = true;
const docs = new Map();

globalThis.window = globalThis;
globalThis.__ = (text, args = []) => text.replace(/\{(\d+)\}/g, (_, index) => args[index]);
globalThis.frappe = {
	validated: true,
	xcall(method, args) {
		calls.xcall.push({ method, args });
		const response = responses[method.split(".").pop()];
		return Promise.resolve(typeof response === "function" ? response(args) : response);
	},
	msgprint(options) {
		calls.msgprint.push(options);
	},
	confirm(message, yes, no) {
		calls.confirm.push(message);
		(confirmAnswer ? yes : no)();
	},
	get_doc(doctype, name) {
		return docs.get(name);
	},
	model: {
		can_write: () => true,
		can_create: () => true,
		async set_value(doctype, name, fieldname, value) {
			calls.setValue.push({ name, fieldname, value });
			docs.get(name)[fieldname] = value;
		},
		clear_doc(doctype, name) {
			const row = docs.get(name);
			const parent = docs.get(row.parent);
			parent.operational_pairs = parent.operational_pairs.filter((candidate) => candidate.name !== name);
		},
	},
	meta: { docfield_map: {}, get_docfield: () => null, get_field_currency: () => null },
	form: { get_formatter: () => (value) => String(value) },
	utils: { escape_html: (value) => String(value).replace(/</g, "&lt;") },
};
for (const [name, file] of Object.entries(MODULES)) {
	globalThis[name] = require(path.join(RECEIPT_DIR, file));
}

function row(name, values = {}) {
	const value = { doctype: "SmartProcess Accounting Pair", name, parent: "new-receipt", ...values };
	docs.set(name, value);
	return value;
}

function form(values = {}, rows = []) {
	const doc = {
		doctype: "SmartProcess Accounting Document",
		name: "new-receipt",
		operation_type: "Receipt",
		docstatus: 0,
		company: "SP",
		company_currency: "IRR",
		receipt_payer_currency: "IRR",
		receipt_credit_currency: "IRR",
		posting_date: "2026-10-05",
		receipt_receiver_kind: "بانک",
		operational_pairs: rows,
		...values,
	};
	docs.set(doc.name, doc);
	const grid = {
		doctype: "SmartProcess Accounting Pair",
		resets: 0,
		open_grid_row: null,
		reset_grid() {
			this.resets += 1;
			this.open_grid_row = null;
		},
	};
	const frm = {
		doc,
		docname: doc.name,
		doctype: doc.doctype,
		fields_dict: {
			receipt_payer_currency: { df: {} },
			receipt_summary: { $wrapper: { html() {}, empty() {}, toggleClass() {} } },
			operational_pairs: {
				grid,
				$wrapper: {
					get: () => ({ addEventListener() {} }),
					closest: () => ({ toggleClass() {} }),
					toggleClass() {},
					find: () => ({ first: () => ({ text() {} }) }),
				},
			},
		},
		set_df_property() {},
		set_query() {},
		get_value(fieldname) {
			return doc[fieldname];
		},
		async set_value(fieldname, value) {
			calls.setValue.push({ name: doc.name, fieldname, value });
			doc[fieldname] = value;
		},
		refresh_field() {},
		refresh_fields() {
			calls.refreshFields = (calls.refreshFields || 0) + 1;
		},
		async set_value(fieldname, value) {
			calls.setValue.push({ name: doc.name, fieldname, value });
			doc[fieldname] = value;
		},
	};
	spReceiptForm.state(frm);
	forms.push(frm);
	return frm;
}

const forms = [];

function reset() {
	for (const frm of forms) {
		clearTimeout(spReceiptForm.state(frm).previewTimer);
	}
	calls.xcall = [];
	calls.msgprint = [];
	calls.setValue = [];
	calls.confirm = [];
	calls.refreshFields = 0;
	responses = {};
	confirmAnswer = true;
	frappe.validated = true;
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const tests = [];
const test = (name, run) => tests.push([name, run]);
const read = (file) => fs.readFileSync(file, "utf-8");
const moduleSources = Object.values(MODULES).map((file) => read(path.join(RECEIPT_DIR, file)));
const formSource = read(path.join(DOCTYPE_DIR, "smartprocess_accounting_document.js"));
const clientSource = [formSource, ...moduleSources].join("\n");
const evalDepends = (expression, doc, parent = doc) =>
	new Function("doc", "parent", `return ${expression.replace(/^eval:/, "")}`)(doc, parent);
const gridProperty = (fieldname, property, doc = {}) =>
	spReceiptForm.receiptGridProperties(doc).filter(([field, prop]) => field === fieldname && prop === property).pop()?.[2];
const docMeta = JSON.parse(read(path.join(DOCTYPE_DIR, "smartprocess_accounting_document.json")));
const pairMeta = JSON.parse(read(path.join(DOCTYPE_DIR, "..", "smartprocess_accounting_pair", "smartprocess_accounting_pair.json")));
const docField = (fieldname) => docMeta.fields.find((field) => field.fieldname === fieldname);
const pairField = (fieldname) => pairMeta.fields.find((field) => field.fieldname === fieldname);

test("1 currency defaults from Company and never overwrites a populated Receipt", async () => {
	const frm = form({ receipt_payer_currency: "", company_currency: "EUR" });
	await spReceiptHeader.applyDefaultCurrency(frm, false);
	assert.equal(frm.doc.receipt_payer_currency, "EUR");
	const populated = form({ receipt_payer_currency: "USD", receipt_payer_account: "Bank USD" });
	await spReceiptHeader.applyDefaultCurrency(populated, true);
	assert.equal(populated.doc.receipt_payer_currency, "USD");
	const empty = form({ receipt_payer_currency: "USD" });
	await spReceiptHeader.applyDefaultCurrency(empty, true);
	assert.equal(empty.doc.receipt_payer_currency, "IRR");
	assert.equal(docField("receipt_payer_currency").label, "ارز دریافت‌کننده");
	assert.ok(!/"IRR"/.test(clientSource));
});

test("2 receiver query respects the Receipt currency", () => {
	const doc = { operation_type: "Receipt", company: "SP", receipt_payer_currency: "USD", receipt_payer_type: "Customer", receipt_receiver_kind: "Customer" };
	assert.deepEqual(spReceiptHeader.receiverPartyQuery(doc).filters, { party_type: "Customer", company: "SP", currency: "USD" });
	assert.deepEqual(spReceiptHeader.receiverAccountFilters(doc), {
		company: "SP", disabled: 0, is_group: 0, account_currency: "USD", account_type: "Receivable",
	});
	assert.equal(spReceiptHeader.receiverAccountFilters({ ...doc, receipt_receiver_kind: "صندوق" }).account_type, "Cash");
});

test("3 Bank receiver lists matching Bank Accounts and fills the linked ledger", async () => {
	reset();
	const doc = { company: "SP", receipt_payer_currency: "USD" };
	assert.deepEqual(spReceiptHeader.bankAccountQuery(doc), {
		query: "smartprocess_erpnext_accounting.smartprocess_accounting.v2_api.bank_account_query",
		filters: { company: "SP", currency: "USD" },
	});
	responses.get_bank_account_details = { account: "Bank USD - SP", account_currency: "USD" };
	const frm = form({ receipt_payer_currency: "USD", receipt_bank_account: "Saman USD" });
	await spReceiptHeader.bankChanged(frm);
	assert.equal(frm.doc.receipt_payer_account, "Bank USD - SP");
	responses.get_bank_account_details = { account: "Bank IRR - SP", account_currency: "IRR" };
	await spReceiptHeader.bankChanged(frm);
	assert.equal(frm.doc.receipt_payer_account, "");
	assert.equal(calls.msgprint.length, 1);
	assert.ok(calls.msgprint[0].message.includes("ارز حساب معین"));
	assert.ok(calls.msgprint[0].message.includes("IRR"));
	assert.ok(calls.msgprint[0].message.includes("USD"));
});

test("4 row Party query uses the header Payer Currency, not the Receiver currency", () => {
	const doc = { operation_type: "Receipt", company: "SP", receipt_payer_currency: "EUR", receipt_credit_currency: "USD" };
	assert.deepEqual(spReceiptRowQueries.payerQuery(doc, { receipt_recipient_type: "Supplier", receipt_currency: "IRR" }).filters, {
		party_type: "Supplier", company: "SP", currency: "USD",
	});
	assert.deepEqual(spReceiptRowQueries.payerQuery(doc, { receipt_recipient_type: "Bank Account" }).filters, {
		company: "SP", currency: "USD",
	});
});

test("5 row Account query uses the header Payer Currency", () => {
	const doc = { company: "SP", receipt_payer_currency: "EUR", receipt_credit_currency: "USD" };
	const filters = (type) => spReceiptRowQueries.payerAccountFilters(doc, { receipt_recipient_type: type, receipt_currency: "IRR" });
	assert.equal(filters("Customer").account_currency, "USD");
	assert.equal(
		spReceiptRowQueries.payerAccountFilters({ company: "SP" }, { receipt_recipient_type: "Customer" }).account_currency,
		spReceiptConfig.NO_ACCOUNT_CURRENCY,
	);
	assert.equal(filters("Customer").account_type, "Receivable");
	assert.equal(filters("Employee").account_type, "Payable");
	assert.equal(filters("SmartProcess Financial Intermediary").account_type, "Receivable");
	assert.equal(filters("Shareholder").account_type, "Payable");
	assert.equal(filters("Bank Account").account_type, "Bank");
	assert.deepEqual(filters("Account").account_type, ["not in", ["Receivable", "Payable"]]);
	assert.deepEqual([filters("Account").disabled, filters("Account").is_group], [0, 0]);
});

test("6 one header Payer Currency; the row Currency is a read-only mirror outside the grid", async () => {
	reset();
	const header = docField("receipt_credit_currency");
	assert.deepEqual([header.fieldtype, header.label], ["Select", "ارز پرداخت‌کننده"]);
	// The payers section holds the helper type and the row currency above the rows.
	assert.equal(docMeta.field_order.indexOf("receipt_row_party_type"), docMeta.field_order.indexOf("row_meta_section") + 1);
	assert.equal(docMeta.field_order.indexOf("row_meta_column_1"), docMeta.field_order.indexOf("receipt_row_party_type") + 1);
	assert.equal(docMeta.field_order.indexOf("receipt_credit_currency"), docMeta.field_order.indexOf("row_meta_column_1") + 1);
	assert.equal(docMeta.field_order.indexOf("row_meta_column_2"), docMeta.field_order.indexOf("receipt_credit_currency") + 1);
	assert.equal(docMeta.field_order.indexOf("pairs_section"), docMeta.field_order.indexOf("row_meta_column_2") + 1);
	assert.equal(docMeta.field_order.indexOf("operational_pairs"), docMeta.field_order.indexOf("pairs_section") + 1);
	assert.equal(Boolean(evalDepends(docField("company_currency").depends_on, { operation_type: "Receipt" })), false);
	const currency = pairField("receipt_currency");
	assert.deepEqual([currency.hidden, currency.read_only, currency.in_list_view], [undefined, 1, undefined]);
	assert.deepEqual(
		["hidden", "read_only", "in_list_view", "reqd"].map((property) => gridProperty("receipt_currency", property)),
		[0, 1, 0, undefined],
	);
	assert.ok(!/receipt_currency\(frm, cdt, cdn\)/.test(formSource));
	assert.ok(/receipt_credit_currency\(frm\)/.test(formSource));
	const fresh = row("row-c1", {});
	const kept = row("row-c2", { receipt_currency: "EUR", credit_amount: 5, credit_exchange_rate: 900000 });
	const frm = form({ receipt_payer_currency: "USD", receipt_credit_currency: "IRR" }, [fresh, kept]);
	await spReceiptRowEvents.applyDefaults(frm, fresh);
	await spReceiptRowEvents.applyDefaults(frm, kept);
	assert.deepEqual([fresh.receipt_currency, fresh.credit_exchange_rate], ["IRR", 1]);
	assert.equal(kept.receipt_currency, "EUR");
});

test("7 row rate: base Payer Currency is 1 and hidden from the grid; foreign rates differ per row", async () => {
	reset();
	assert.equal(gridProperty("credit_exchange_rate", "hidden"), 0);
	const readOnly = gridProperty("credit_exchange_rate", "read_only_depends_on");
	assert.equal(Boolean(evalDepends(readOnly, {}, { company_currency: "IRR", receipt_credit_currency: "IRR" })), true);
	assert.equal(Boolean(evalDepends(readOnly, {}, { company_currency: "IRR", receipt_credit_currency: "USD" })), false);
	const base = { company_currency: "IRR", receipt_credit_currency: "IRR" };
	assert.equal(gridProperty("credit_exchange_rate", "in_list_view", base), 0);
	assert.equal(gridProperty("credit_exchange_rate", "in_list_view", { ...base, receipt_credit_currency: "USD" }), 1);
	assert.equal(gridProperty("credit_company_amount", "read_only"), 1);
	const first = row("row-r1", { credit_exchange_rate: 1600000 });
	const second = row("row-r2", { credit_exchange_rate: 1550000 });
	const foreignForm = form({ receipt_credit_currency: "USD" }, [first, second]);
	await spReceiptRowEvents.rateChanged(foreignForm, first.doctype, first.name);
	await spReceiptRowEvents.rateChanged(foreignForm, second.doctype, second.name);
	assert.deepEqual([first.credit_exchange_rate, second.credit_exchange_rate], [1600000, 1550000]);
	const baseRow = row("row-r3", { credit_exchange_rate: 5 });
	await spReceiptRowEvents.rateChanged(form({}, [baseRow]), baseRow.doctype, baseRow.name);
	assert.equal(baseRow.credit_exchange_rate, 1);
	const payload = spReceiptSummary.payload({ receipt_credit_currency: "USD", operational_pairs: [{ ...first, payment_fee: 5 }] });
	assert.deepEqual([payload.receipt_credit_currency, payload.operational_pairs[0].credit_exchange_rate], ["USD", 1600000]);
	assert.equal(payload.operational_pairs[0].payment_fee, 5);
});

test("7b Payer Currency change asks first, then clears only rows filled in the old currency", async () => {
	reset();
	const filled = () => row("row-x1", {
		receipt_currency: "USD", credit_exchange_rate: 1600000, receipt_recipient_type: "Customer",
		receipt_recipient: "C1", credit_account: "Debtors USD", credit_amount: 2, receipt_posting_date: "2026-10-01",
	});
	let first = filled();
	const placeholder = row("row-x2", { receipt_currency: "USD", receipt_recipient_type: "Customer" });
	let frm = form({ receipt_credit_currency: "EUR" }, [first, placeholder]);
	spReceiptForm.state(frm).payerCurrency = "USD";
	confirmAnswer = false;
	await spReceiptPayerHeader.currencyChanged(frm);
	assert.equal(calls.confirm.length, 1);
	assert.ok(calls.confirm[0].includes("USD") && calls.confirm[0].includes("EUR") && calls.confirm[0].includes("1 ردیف"));
	assert.equal(frm.doc.receipt_credit_currency, "USD");
	assert.deepEqual([first.receipt_currency, first.receipt_recipient, first.credit_account, first.credit_exchange_rate], ["USD", "C1", "Debtors USD", 1600000]);

	reset();
	first = filled();
	frm = form({ receipt_credit_currency: "EUR" }, [first, placeholder]);
	spReceiptForm.state(frm).payerCurrency = "USD";
	await spReceiptPayerHeader.currencyChanged(frm);
	assert.equal(calls.confirm.length, 1);
	assert.deepEqual([first.receipt_currency, first.receipt_recipient, first.credit_account, first.credit_exchange_rate], ["EUR", "", "", null]);
	assert.deepEqual([first.receipt_recipient_type, first.credit_amount, first.receipt_posting_date], ["Customer", 2, "2026-10-01"]);
	assert.equal(placeholder.receipt_currency, "EUR");

	reset();
	frm.doc.receipt_credit_currency = "IRR";
	await spReceiptPayerHeader.currencyChanged(frm);
	assert.equal(calls.confirm.length, 0);
	assert.deepEqual([first.receipt_currency, first.credit_exchange_rate], ["IRR", 1]);
	assert.equal(calls.msgprint.length, 0);
});

test("7c Add Row inherits the Payer Currency and the document date, and copies the rate", async () => {
	reset();
	responses.get_receipt_recipient_type_default = "Customer";
	responses.get_receipt_recipient_type_options = [];
	const first = row("row-a1", { receipt_currency: "USD", credit_exchange_rate: 1600000, receipt_recipient_type: "Customer", receipt_posting_date: "2026-09-01" });
	const second = row("row-a2", {});
	const frm = form({ receipt_credit_currency: "USD", posting_date: "2026-10-05" }, [first, second]);
	await spReceiptRowEvents.rowAdded(frm, second.doctype, second.name);
	assert.deepEqual([second.receipt_currency, second.credit_exchange_rate, second.receipt_posting_date], ["USD", 1600000, "2026-10-05"]);
});

test("7e document date: existing row dates stay, one warning, new rows take the new date", async () => {
	reset();
	responses.get_receipt_recipient_type_default = "Customer";
	responses.get_receipt_recipient_type_options = [];
	const dated = [1, 2, 3].map((index) => row(`row-d${index}`, { receipt_posting_date: "2026-10-05", credit_amount: index }));
	const untouched = row("row-d4", { receipt_posting_date: "2026-10-05", receipt_recipient_type: "Customer" });
	const frm = form({ posting_date: "2026-10-05" }, [...dated, untouched]);
	frm.doc.posting_date = "2026-10-07";
	await spReceiptPayerHeader.postingDateChanged(frm);
	assert.deepEqual(dated.map((candidate) => candidate.receipt_posting_date), Array(3).fill("2026-10-05"));
	assert.equal(untouched.receipt_posting_date, "2026-10-07");
	assert.equal(calls.msgprint.length, 1);
	assert.ok(calls.msgprint[0].message.includes("همگام نمی‌شود"));
	const added = row("row-d5", {});
	frm.doc.operational_pairs.push(added);
	await spReceiptRowEvents.rowAdded(frm, added.doctype, added.name);
	assert.equal(added.receipt_posting_date, "2026-10-07");
	reset();
	const fresh = form({ posting_date: "2026-10-05" }, [row("row-d6", { receipt_recipient_type: "Customer" })]);
	fresh.doc.posting_date = "2026-10-08";
	await spReceiptPayerHeader.postingDateChanged(fresh);
	assert.equal(calls.msgprint.length, 0);
});

test("7f Payer Currency defaults from Company or from the rows of an older Receipt", async () => {
	reset();
	const blank = form({ receipt_credit_currency: "", company_currency: "EUR" });
	await spReceiptPayerHeader.applyDefault(blank, false);
	assert.equal(blank.doc.receipt_credit_currency, "EUR");
	const legacy = form({ receipt_credit_currency: "" }, [row("row-l1", { receipt_currency: "USD", credit_amount: 1 })]);
	await spReceiptPayerHeader.applyDefault(legacy, false);
	assert.equal(legacy.doc.receipt_credit_currency, "USD");
	const filled = form({ receipt_credit_currency: "USD" }, [row("row-l2", { receipt_currency: "USD", credit_amount: 1 })]);
	await spReceiptPayerHeader.applyDefault(filled, true);
	assert.equal(filled.doc.receipt_credit_currency, "USD");
	assert.equal(calls.confirm.length, 0);
});

test("7d Receiver currency change keeps every row currency and payer", async () => {
	reset();
	const first = row("row-h1", { receipt_currency: "USD", credit_exchange_rate: 1600000, receipt_recipient: "C1", credit_account: "Debtors USD" });
	const frm = form({ receipt_payer_currency: "EUR", receipt_credit_currency: "USD", receipt_payer_account: "Bank IRR" }, [first]);
	spReceiptForm.state(frm).currency = "IRR";
	await spReceiptHeader.currencyChanged(frm);
	assert.deepEqual([first.receipt_currency, first.credit_exchange_rate, first.receipt_recipient, first.credit_account], ["USD", 1600000, "C1", "Debtors USD"]);
	assert.equal(frm.doc.receipt_payer_account, "");
});

test("8 base currency rate is 1", async () => {
	const frm = form({ receipt_payer_currency: "IRR", receipt_payer_exchange_rate: 7 });
	await spReceiptHeader.normalizeRate(frm, false);
	assert.equal(frm.doc.receipt_payer_exchange_rate, 1);
	const rate = docField("receipt_payer_exchange_rate");
	assert.equal(evalDepends(rate.read_only_depends_on, frm.doc), true);
});

test("9 foreign currency requires a header rate", async () => {
	const rate = docField("receipt_payer_exchange_rate");
	const foreign = { operation_type: "Receipt", receipt_payer_currency: "USD", company_currency: "IRR" };
	assert.equal(Boolean(evalDepends(rate.mandatory_depends_on, foreign)), true);
	assert.equal(Boolean(evalDepends(rate.mandatory_depends_on, { ...foreign, receipt_payer_currency: "IRR" })), false);
	const frm = form({ receipt_payer_currency: "USD", receipt_payer_exchange_rate: 1 });
	await spReceiptHeader.normalizeRate(frm, true);
	assert.equal(frm.doc.receipt_payer_exchange_rate, null);
});

test("10 field changes never show a popup", async () => {
	reset();
	responses.get_bank_account_details = { account: "", account_currency: "EUR" };
	responses.get_receipt_party_account_suggestion = null;
	responses.preview_receipt = { ready: false, issues: [{ row: 1, field: "credit_amount", message: "x" }] };
	const first = row("row-1", { receipt_currency: "EUR", receipt_recipient_type: "Customer", receipt_recipient: "C1" });
	const frm = form({ receipt_payer_currency: "USD", receipt_credit_currency: "EUR", receipt_bank_account: "B" }, [first]);
	spReceiptForm.state(frm).currency = "IRR";
	spReceiptForm.state(frm).payerCurrency = "";
	await spReceiptHeader.currencyChanged(frm);
	await spReceiptHeader.receiverKindChanged(frm);
	await spReceiptHeader.bankChanged(frm);
	await spReceiptHeader.partyChanged(frm);
	await spReceiptHeader.rateChanged(frm);
	await spReceiptPayerHeader.currencyChanged(frm);
	await spReceiptPayerHeader.postingDateChanged(frm);
	await spReceiptRowEvents.rateChanged(frm, first.doctype, first.name);
	await spReceiptRowEvents.payerTypeChanged(frm, first.doctype, first.name);
	await spReceiptRowEvents.payerChanged(frm, first.doctype, first.name);
	assert.equal(calls.msgprint.length, 0);
	assert.equal(calls.confirm.length, 0);
	assert.ok(!calls.xcall.some((call) => call.method.endsWith("preview_receipt")));
	assert.deepEqual([first.receipt_recipient, first.receipt_currency], ["", "EUR"]);
	const payerHeader = read(path.join(RECEIPT_DIR, MODULES.spReceiptPayerHeader));
	assert.equal(payerHeader.split("msgprint").length - 1, 1);
	assert.ok(/warnRowDates\(\) \{\s+frappe\.msgprint\(/.test(payerHeader));
	const configSource = read(path.join(RECEIPT_DIR, MODULES.spReceiptConfig));
	assert.equal(configSource.split("msgprint").length - 1, 1);
	assert.ok(/rejectMismatchedAccount\(/.test(configSource));
	for (const source of moduleSources.filter(
		(text) =>
			!text.includes("spReceiptValidation = {")
			&& text !== payerHeader
			&& !text.includes("rejectMismatchedAccount("),
	)) {
		assert.ok(!source.includes("msgprint"));
	}
	assert.ok(!formSource.includes("msgprint"));
});

test("10b one Account cannot be used in a second currency", async () => {
	reset();
	assert.equal(spReceiptConfig.accountFilters("SP", "", "Bank").account_currency, spReceiptConfig.NO_ACCOUNT_CURRENCY);
	assert.equal(spReceiptConfig.rejectMismatchedAccount("Bank USD - SP", "USD", "USD"), false);
	assert.equal(calls.msgprint.length, 0);
	assert.equal(spReceiptConfig.rejectMismatchedAccount("Bank USD - SP", "USD", "IRR"), true);
	assert.ok(calls.msgprint[0].message.includes("ارز حساب معین"));
	assert.ok(calls.msgprint[0].message.includes("حساب معین جداگانه‌ای"));

	reset();
	responses.get_account_details = { account_currency: "IRR" };
	const frm = form({ receipt_payer_currency: "USD", receipt_payer_account: "Bank IRR - SP" });
	await spReceiptHeader.accountChanged(frm);
	assert.equal(frm.doc.receipt_payer_account, "");
	assert.equal(calls.msgprint.length, 1);

	reset();
	responses.get_account_details = { account_currency: "EUR" };
	const first = row("row-m1", { credit_account: "Debtors EUR" });
	const rows = form({ receipt_payer_currency: "USD", receipt_credit_currency: "USD" }, [first]);
	await spReceiptRowEvents.accountChanged(rows, first.doctype, first.name);
	assert.equal(first.credit_account, "");
	assert.equal(calls.msgprint.length, 1);

	reset();
	responses.get_account_details = { account_currency: "USD" };
	const matching = form({ receipt_payer_currency: "USD", receipt_payer_account: "Bank USD - SP" });
	await spReceiptHeader.accountChanged(matching);
	assert.equal(matching.doc.receipt_payer_account, "Bank USD - SP");
	assert.equal(calls.msgprint.length, 0);
});

function guardedGrid(frm) {
	const added = [];
	const grid = { frm, add_new_row: (...args) => added.push(args) };
	frm.fields_dict.operational_pairs = { grid };
	spReceiptValidation.installAddRowGuard(frm);
	return { grid, added };
}

test("11 Add Row with an incomplete last row is blocked with one message", async () => {
	reset();
	responses.preview_receipt = { ready: false, issues: [{ row: 1, field: "credit_amount", message: "مبلغ باید بزرگ‌تر از صفر باشد." }] };
	const frm = form({}, [row("row-1", { receipt_recipient_type: "Account", credit_account: "Cash - SP" })]);
	const { grid, added } = guardedGrid(frm);
	grid.add_new_row(null, null, true);
	await flush();
	assert.equal(added.length, 0);
	assert.equal(calls.msgprint.length, 1);
	assert.ok(calls.msgprint[0].message.includes("ردیف 1"));
});

test("12 Add Row with a complete or placeholder last row adds the row", async () => {
	reset();
	responses.preview_receipt = { ready: true, issues: [], rows: [{ row: 1, currency: "IRR", amount: "5", rate: "1", base_amount: "5" }] };
	const frm = form({}, [row("row-1", { receipt_recipient_type: "Account", credit_account: "Cash - SP", credit_amount: 5 })]);
	const { grid, added } = guardedGrid(frm);
	grid.add_new_row(null, null, true);
	await flush();
	assert.equal(added.length, 1);
	assert.equal(calls.msgprint.length, 0);
	reset();
	const placeholder = form({}, [row("row-2", { receipt_recipient_type: "Customer" })]);
	const second = guardedGrid(placeholder);
	second.grid.add_new_row();
	assert.equal(second.added.length, 1);
	assert.equal(calls.xcall.length, 0);
});

test("13 Save with an incomplete Receipt is blocked; a complete one passes", async () => {
	reset();
	responses.preview_receipt = { ready: false, issues: [{ row: null, field: "receipt_payer_account", message: "معین دریافت‌کننده الزامی است." }] };
	const frm = form({}, [row("row-3", { credit_amount: 5 }), row("row-4", { receipt_recipient_type: "Customer" })]);
	await spReceiptValidation.validateSave(frm);
	assert.equal(frappe.validated, false);
	assert.equal(calls.msgprint.length, 1);
	assert.deepEqual(frm.doc.operational_pairs.map((candidate) => candidate.name), ["row-3"]);
	reset();
	responses.preview_receipt = { ready: true, issues: [], rows: [] };
	await spReceiptValidation.validateSave(form({}, [row("row-5", { credit_amount: 5 })]));
	assert.equal(frappe.validated, true);
	assert.equal(calls.msgprint.length, 0);
	assert.ok(!clientSource.includes("frappe.client.set_value"));
});

test("14 Payer Currency summary and Base Amount come from the server preview", async () => {
	reset();
	responses.preview_receipt = {
		ready: true, issues: [], company_currency: "IRR", payer_currency: "EUR",
		receiver_currency: "USD", receiver_rate: "1600000", receiver_amount: "937.5",
		receiver_base_amount: "1500000000", receiver_effective_rate: "1600000", receiver_account: "Bank USD - SP",
		total_base_amount: "1500000000",
		payer_totals: [{ currency: "EUR", amount: "750", rate: "2000000", base_amount: "1500000000" }],
		rows: [{ row: 1, currency: "EUR", amount: "750", rate: "2000000", base_amount: "1234" }],
	};
	const first = row("row-6", { credit_amount: 750, credit_company_amount: 0 });
	const frm = form({ receipt_payer_currency: "USD", receipt_credit_currency: "EUR" }, [first]);
	const preview = await spReceiptSummary.refreshNow(frm);
	assert.equal(spReceiptForm.state(frm).preview, preview);
	assert.equal(first.credit_company_amount, 1234);
	const html = spReceiptSummary.html(preview, frm.doc, (value) => `#${value}`, (value) => value);
	assert.equal((html.match(/sp-receipt-payer-values/g) || []).length, 1);
	for (const text of [
		"<td>EUR</td><td>#750</td><td>#2000000</td><td>#1500000000 IRR</td>",
		"<td>USD</td><td>#937.5</td><td>#1600000</td><td>#1500000000 IRR</td>",
		"Bank USD - SP", "colspan=\"4\"", "میانگین موزون نرخ", "ارز دریافت‌کننده",
	]) {
		assert.ok(html.includes(text), text);
	}
	assert.equal((html.match(/<table/g) || []).length, 1);
});

test("15 no authoritative JS money state", async () => {
	reset();
	responses.preview_receipt = { ready: false, issues: [], rows: [] };
	const first = row("row-7", { credit_amount: 10, credit_company_amount: 15 });
	await spReceiptSummary.refreshNow(form({ receipt_payer_currency: "USD", receipt_payer_exchange_rate: 1.5 }, [first]));
	assert.equal(first.credit_company_amount, null);
	const receiptCode = moduleSources.join("\n");
	for (const pattern of [/amount\s*\*/, /\*\s*rate/, /\/\s*receiverRate/, /summarizeReceiptRows/, /weightedRate/]) {
		assert.ok(!pattern.test(receiptCode), String(pattern));
	}
});

test("16 the old staged validation mechanism is gone", () => {
	for (const text of ["advanceRowStage", "__sp_row_stage", "receiptRowStage", "smartprocess_receipt_stage", "message_log", "get_receipt_receiver_total", "headerReadinessIssue", "setRowValueQuietly", "locals["]) {
		assert.ok(!clientSource.includes(text), text);
	}
	assert.ok(!read(path.join(APP_DIR, "hooks.py")).includes("smartprocess_receipt_stage"));
	assert.ok(!fs.existsSync(path.join(APP_DIR, "public", "js", "smartprocess_receipt_stage.js")));
});

test("17 read-only Base Amount cell drops trailing zeros only when the global setting is on", () => {
	require(path.join(APP_DIR, "public", "js", "smartprocess_numeric.js"));
	globalThis.get_number_format = () => "#,###.##";
	globalThis.get_number_format_info = () => ({ decimal_str: ".", group_sep: "," });
	const frm = form({}, [row("base-1", { credit_company_amount: 15000 })]);
	const control = (doc) => ({
		df: { fieldtype: "Currency", fieldname: "credit_company_amount", read_only: 1, precision: "9" },
		doc,
		value: doc.credit_company_amount,
		format_for_input: (value) => (value === 15000 ? "15,000.000000000" : String(value)),
	});
	const doc = docs.get("base-1");
	try {
		frappe.boot = { smartprocess_accounting: { hide_insignificant_trailing_zeros: 1 } };
		const on = control(doc);
		spReceiptNumbers.prepare(frm, on);
		assert.equal(on.format_for_input(15000), "15,000");
		frappe.boot = { smartprocess_accounting: { hide_insignificant_trailing_zeros: 0 } };
		const off = control(doc);
		spReceiptNumbers.prepare(frm, off);
		assert.equal(off.format_for_input(15000), "15,000.000000000");
		assert.equal(doc.credit_company_amount, 15000, "the stored Base Amount stays the raw number");
	} finally {
		delete frappe.boot;
	}
});

test("6a the party type above the rows reflects a common type and is hidden from both grid and row editor", async () => {
	for (const operation_type of ["Receipt", "Transfer", "Payment"]) {
		assert.equal(gridProperty("receipt_recipient_type", "in_list_view", { operation_type }), 0);
		assert.equal(gridProperty("receipt_recipient_type", "hidden", { operation_type }), 1);
		assert.equal(gridProperty("receipt_recipient_type", "reqd", { operation_type }), 0);
	}
	const first = row("tt-1", {
		receipt_recipient_type: "Customer", receipt_recipient: "C1", credit_account: "AR", credit_amount: 10, credit_description: "one",
	});
	const frm = form({ receipt_credit_currency: "IRR" }, [first]);
	await spReceiptTableType.initialize(frm);
	assert.equal(frm.doc.receipt_row_party_type, "Customer");
	assert.equal(first.receipt_recipient_type, "Customer");
});

test("6b changing the top type changes all rows and keeps their amounts", async () => {
	const first = row("tt-2", {
		receipt_recipient_type: "Customer", receipt_recipient: "C1", credit_account: "AR", credit_amount: 10, credit_description: "one",
	});
	const second = row("tt-3", {
		receipt_recipient_type: "Customer", receipt_recipient: "C2", credit_account: "AR", credit_amount: 20, credit_description: "two",
	});
	const frm = form({}, [first, second]);
	await spReceiptTableType.initialize(frm);
	frm.doc.receipt_row_party_type = "Employee";
	await spReceiptTableType.changed(frm);
	assert.deepEqual(
		[first.receipt_recipient_type, first.receipt_recipient, first.credit_account, first.credit_amount],
		["Employee", "", "", 10],
	);
	assert.deepEqual(
		[second.receipt_recipient_type, second.receipt_recipient, second.credit_account, second.credit_amount, second.credit_description],
		["Employee", "", "", 20, "two"],
	);
});

test("6d the top type controls all rows in Receipt, Transfer and Payment", async () => {
	for (const operation_type of ["Receipt", "Transfer", "Payment"]) {
		reset();
		const first = row(`first-${operation_type}`, { receipt_recipient_type: "Customer", credit_amount: 10, debit_amount: 10 });
		const last = row(`last-${operation_type}`, { receipt_recipient_type: "Customer", credit_amount: 20, debit_amount: 20 });
		const frm = form({ operation_type }, [first, last]);
		frm.doc.receipt_row_party_type = "Supplier";
		await spReceiptTableType.changed(frm);
		assert.equal(first.receipt_recipient_type, "Supplier", operation_type);
		assert.equal(last.receipt_recipient_type, "Supplier", operation_type);
		assert.equal(last.credit_amount ?? last.debit_amount, 20, operation_type);
	}
});

test("6c new rows inherit the header and mixed legacy rows remain intact", async () => {
	reset();
	const first = row("tt-4", { receipt_recipient_type: "Customer", receipt_recipient: "C1", credit_account: "AR" });
	const frm = form({}, [first]);
	await spReceiptTableType.initialize(frm);
	const added = row("tt-5", {});
	frm.doc.operational_pairs.push(added);
	await spReceiptTableType.rowAdded(frm, added);
	assert.equal(added.receipt_recipient_type, "Customer");

	const mixed = row("tt-6", { receipt_recipient_type: "Supplier", receipt_recipient: "S1" });
	frm.doc.operational_pairs.push(mixed);
	await spReceiptTableType.initialize(frm);
	assert.equal(frm.doc.receipt_row_party_type, "");
	assert.equal(mixed.receipt_recipient_type, "Supplier");
	frm.doc.receipt_row_party_type = "Employee";
	confirmAnswer = false;
	await spReceiptTableType.changed(frm);
	assert.equal(frm.doc.receipt_row_party_type, "");
	assert.equal(first.receipt_recipient, "C1");
	assert.equal(mixed.receipt_recipient, "S1");
	frm.doc.operational_pairs.pop();
	await spReceiptTableType.rowRemoved(frm);
	assert.equal(frm.doc.receipt_row_party_type, "Customer");
});

test("18 Payment rows edit the debit side; the Receipt grid stays on the credit side", () => {
	const payment = { operation_type: "Payment", company_currency: "IRR", receipt_credit_currency: "IRR" };
	assert.deepEqual(
		["debit_account", "debit_amount", "debit_company_amount"].map((field) => gridProperty(field, "in_list_view", payment)),
		[1, 1, 0],
		"base-currency Base Amount duplicates Amount and stays out of the default grid",
	);
	assert.equal(gridProperty("debit_company_amount", "in_list_view", { ...payment, receipt_credit_currency: "USD" }), 1);
	assert.deepEqual([gridProperty("debit_account", "reqd", payment), gridProperty("debit_amount", "reqd", payment)], [1, 1]);
	assert.deepEqual(
		["debit_account", "debit_amount", "debit_company_amount"].map((field) => gridProperty(field, "hidden", payment)),
		[0, 0, 0],
		"Payment must unhide the debit editors; hiding Credit is not enough",
	);
	assert.deepEqual([gridProperty("credit_amount", "hidden", payment), gridProperty("credit_amount", "reqd", payment)], [1, 0]);
	assert.equal(gridProperty("credit_account", "in_list_view", payment), 0);
	assert.equal(gridProperty("debit_exchange_rate", "in_list_view", payment), 0);
	assert.equal(gridProperty("debit_exchange_rate", "in_list_view", { ...payment, receipt_credit_currency: "USD" }), 1);
	assert.deepEqual(
		["receipt_recipient_type", "receipt_recipient", "debit_account"].map((field) => gridProperty(field, "label", payment)),
		["نوع دریافت‌کننده", "دریافت‌کننده", "معین دریافت‌کننده"],
	);
	assert.deepEqual([gridProperty("credit_amount", "in_list_view"), gridProperty("debit_amount", "hidden")], [1, 1]);
	assert.equal(gridProperty("receipt_recipient", "label"), "پرداخت‌کننده");
	const restored = spReceiptForm.genericGridProperties().map(([field, property]) => `${field}:${property}`);
	assert.ok(restored.includes("debit_account:label") && restored.includes("credit_account:label"));
});

test("19 Payment header labels mirror Receipt; Receipt keeps its DocType labels", () => {
	const base = (field) => docField(field)?.label;
	const payment = spFlowText.headerLabels({ operation_type: "Payment" }, base);
	assert.deepEqual(
		[payment.receipt_receiver_kind, payment.receipt_payer_currency, payment.receipt_credit_currency],
		["نوع پرداخت‌کننده", "ارز پرداخت‌کننده", "ارز دریافت‌کننده"],
	);
	const receipt = spFlowText.headerLabels({ operation_type: "Receipt" }, base);
	for (const [field, label] of Object.entries(receipt)) {
		assert.equal(label, base(field), field);
	}
	assert.equal(receipt.receipt_credit_currency, "ارز پرداخت‌کننده");
});

test("20 Payment preview, payload, Base Amount and placeholder checks use the debit side", async () => {
	reset();
	responses.preview_payment = { ready: true, issues: [], rows: [{ row: 1, currency: "USD", amount: "2", rate: "1600000", base_amount: "3200000" }] };
	const first = row("pay-1", { debit_account: "Creditors USD", debit_amount: 2, debit_exchange_rate: 1600000, credit_amount: 99 });
	const frm = form({ operation_type: "Payment", receipt_credit_currency: "USD" }, [first]);
	await spReceiptSummary.refreshNow(frm);
	assert.deepEqual(calls.xcall.map((call) => call.method.split(".").slice(-2).join(".")), ["payment_api.preview_payment"]);
	const sent = calls.xcall[0].args.doc.operational_pairs[0];
	assert.deepEqual([sent.debit_account, sent.debit_amount, sent.debit_exchange_rate, "credit_amount" in sent], ["Creditors USD", 2, 1600000, false]);
	assert.equal(first.debit_company_amount, 3200000);
	const placeholder = { receipt_recipient_type: "Supplier", credit_amount: 5 };
	assert.equal(spReceiptValidation.rowHasUserContent(placeholder, frm.doc), false);
	assert.equal(spReceiptValidation.rowHasUserContent({ debit_amount: 5 }, frm.doc), true);
	assert.equal(spReceiptValidation.rowHasUserContent(placeholder, { operation_type: "Receipt" }), true);
	const html = spReceiptSummary.html({ receiver_currency: "IRR" }, frm.doc, String, String);
	assert.ok(html.includes("مجموع برداشت از پرداخت‌کننده") && html.includes("ارز پرداخت‌کننده"));
});

test("21 Payment row events copy and clear the debit side", async () => {
	reset();
	responses.get_receipt_recipient_type_default = "Supplier";
	responses.get_receipt_recipient_type_options = [];
	const first = row("pay-a1", { receipt_currency: "USD", debit_exchange_rate: 1600000, receipt_recipient_type: "Supplier" });
	const second = row("pay-a2", {});
	const frm = form({ operation_type: "Payment", receipt_credit_currency: "USD" }, [first, second]);
	await spReceiptRowEvents.rowAdded(frm, second.doctype, second.name);
	assert.deepEqual([second.debit_exchange_rate, second.credit_exchange_rate], [1600000, undefined]);
	const base = row("pay-a3", { debit_exchange_rate: 5 });
	await spReceiptRowEvents.rateChanged(form({ operation_type: "Payment" }, [base]), base.doctype, base.name);
	assert.equal(base.debit_exchange_rate, 1);
});

test("22 a Payment submitted before Payment V1 keeps the generic two-sided grid", () => {
	const legacy = { operation_type: "Payment", docstatus: 1, receipt_payer_account: "" };
	assert.equal(spReceiptConfig.isFlow(legacy), false);
	assert.equal(spReceiptConfig.isFlow({ ...legacy, docstatus: 2 }), false);
	assert.equal(spReceiptConfig.isFlow({ ...legacy, receipt_payer_account: "Bank - SP" }), true);
	assert.equal(spReceiptConfig.isFlow({ ...legacy, docstatus: 0 }), true);
	assert.equal(spReceiptConfig.isFlow({ operation_type: "Receipt", docstatus: 1 }), true);
});

test("23 a same-currency row starts from the header rate and keeps a typed rate", async () => {
	reset();
	const empty = row("same-1", {});
	const typed = row("same-2", { credit_exchange_rate: 1300 });
	const values = { receipt_payer_currency: "USD", receipt_credit_currency: "USD", receipt_payer_exchange_rate: 1200 };
	const frm = form(values, [empty, typed]);
	await spReceiptRowEvents.normalizeRate(frm, empty, false);
	await spReceiptRowEvents.normalizeRate(frm, typed, false);
	assert.deepEqual([empty.credit_exchange_rate, typed.credit_exchange_rate], [1200, 1300]);
	const cross = row("cross-1", {});
	await spReceiptRowEvents.normalizeRate(form({ ...values, receipt_payer_currency: "IRR" }, [cross]), cross, false);
	assert.equal(cross.credit_exchange_rate, undefined);
	const payment = row("same-p", {});
	await spReceiptRowEvents.normalizeRate(form({ ...values, operation_type: "Payment" }, [payment]), payment, false);
	assert.equal(payment.debit_exchange_rate, 1200);
});

test("24 section and grid titles follow the flow without touching layout metadata", () => {
	const titled = (values) => {
		const frm = form(values);
		const indicator = { nodeType: 1, textContent: "" };
		const text = { nodeType: 3, textContent: "\n Operational Pairs\n" };
		const grid = { length: 1, value: "Operational Pairs", text(value) { this.value = value; } };
		const properties = [];
		frm.fields_dict.pairs_section = { head: { get: () => ({ childNodes: [text, indicator] }) } };
		frm.fields_dict.operational_pairs = { $wrapper: { find: () => ({ first: () => grid }) } };
		frm.set_df_property = (fieldname, property) => properties.push(property);
		spReceiptHeader.configure(frm, spReceiptConfig.isFlow(frm.doc));
		return { section: text.textContent.trim(), grid: grid.value, indicator, properties };
	};
	const receipt = titled({});
	assert.deepEqual([receipt.section, receipt.grid], ["پرداخت‌کنندگان", "ردیف‌های رسید"]);
	assert.equal(receipt.indicator.nodeType, 1);
	const payment = titled({ operation_type: "Payment" });
	assert.deepEqual([payment.section, payment.grid], ["دریافت‌کنندگان", "ردیف‌های پرداخت"]);
	const generic = titled({ operation_type: "Journal" });
	assert.deepEqual([generic.section, generic.grid], ["Operational Pairs", "Operational Pairs"]);
	const touched = new Set([...receipt.properties, ...payment.properties, ...generic.properties]);
	assert.deepEqual([...touched].filter((property) => !["label", "formatter", "options"].includes(property)), []);
});

test("25 live separator settings come from the page boot payload without an RPC", () => {
	reset();
	const boot = { enabled: 1, separator: "٬", decimal_str: ".", group_str: "," };
	try {
		frappe.boot = { smartprocess_accounting: { live_number_separator: boot } };
		const frm = form({});
		const settings = spReceiptNumbers.settings(frm);
		assert.deepEqual(settings, boot);
		assert.equal(spReceiptNumbers.settings(frm), settings, "one settings object per document");
		assert.deepEqual(calls.xcall, []);
		delete frappe.boot;
		spReceiptForm.state(frm).numberSettings = null;
		const fallback = spReceiptNumbers.settings(frm);
		assert.equal(fallback.enabled, 0, "nothing changes until the settings arrive");
		assert.ok(calls.xcall[0].method.endsWith("get_number_input_settings"));
	} finally {
		delete frappe.boot;
	}
});

test("26 preparing number controls never writes the document or marks it dirty", () => {
	require(path.join(APP_DIR, "public", "js", "smartprocess_numeric.js"));
	reset();
	const doc = docs.get(row("dirty-1", { credit_amount: 1500000.5, credit_exchange_rate: 15000 }).name);
	const frm = form({}, [doc]);
	let dirty = 0;
	frm.dirty = () => { dirty += 1; };
	const snapshot = JSON.stringify(doc);
	const listeners = [];
	const control = (fieldname) => {
		const element = { addEventListener: (type) => listeners.push(type) };
		return {
			df: { fieldtype: "Float", fieldname, precision: "9" },
			doc,
			value: doc[fieldname],
			$input: { get: () => element },
			parse: (value) => value,
			set_formatted_input() {},
			format_for_input: (value) => `${value}.000000000`,
		};
	};
	try {
		frappe.boot = { smartprocess_accounting: { hide_insignificant_trailing_zeros: 1, live_number_separator: { enabled: 1 } } };
		for (const fieldname of ["credit_amount", "credit_exchange_rate"]) {
			const ctrl = control(fieldname);
			spReceiptNumbers.prepare(frm, ctrl);
			spReceiptNumbers.prepare(frm, ctrl);
			assert.equal(ctrl.value, doc[fieldname]);
		}
		assert.equal(JSON.stringify(doc), snapshot);
		assert.deepEqual([calls.setValue, dirty], [[], 0]);
		assert.deepEqual(listeners, ["input", "input"], "one input listener per control, however often it is prepared");
	} finally {
		delete frappe.boot;
	}
});

test("27 switching Receipt to Payment moves the row side after confirmation", async () => {
	reset();
	const first = row("sw-1", { credit_account: "AR - SP", credit_amount: 10, credit_exchange_rate: 1, credit_description: "note" });
	const frm = form({ operation_type: "Receipt" }, [first]);
	frm.doc.operation_type = "Payment";
	await spReceiptOperation.changed(frm);
	assert.equal(calls.confirm.length, 1);
	assert.ok(calls.confirm[0].includes("دریافت") && calls.confirm[0].includes("پرداخت"));
	assert.deepEqual(
		[first.debit_account, first.debit_amount, first.debit_description, first.credit_account, first.credit_amount],
		["AR - SP", 10, "note", null, null],
	);
	assert.equal(spReceiptForm.state(frm).operationType, "Payment");
	assert.ok(frm.fields_dict.operational_pairs.grid.resets >= 1);
	assert.equal(gridProperty("debit_amount", "in_list_view", frm.doc), 1);
	assert.deepEqual([gridProperty("debit_account", "hidden", frm.doc), gridProperty("debit_amount", "hidden", frm.doc)], [0, 0]);
	assert.equal(gridProperty("credit_amount", "hidden", frm.doc), 1);
});

test("28 cancelling the operation change restores Receipt and keeps the credit side", async () => {
	reset();
	confirmAnswer = false;
	const first = row("sw-2", { credit_account: "AR - SP", credit_amount: 4 });
	const frm = form({ operation_type: "Receipt" }, [first]);
	frm.doc.operation_type = "Payment";
	await spReceiptOperation.changed(frm);
	assert.equal(frm.doc.operation_type, "Receipt");
	assert.deepEqual([first.credit_account, first.credit_amount, first.debit_account], ["AR - SP", 4, undefined]);
	assert.equal(spReceiptForm.state(frm).operationType, "Receipt");
});

test("29 Payment to Receipt retargets debit values and an empty form skips the confirmation", async () => {
	reset();
	const first = row("sw-3", { debit_account: "Creditors - SP", debit_amount: 8 });
	const frm = form({ operation_type: "Payment" }, [first]);
	frm.doc.operation_type = "Receipt";
	await spReceiptOperation.changed(frm);
	assert.equal(calls.confirm.length, 1);
	assert.deepEqual([first.credit_account, first.credit_amount, first.debit_account], ["Creditors - SP", 8, null]);
	assert.deepEqual([gridProperty("credit_account", "hidden", frm.doc), gridProperty("credit_amount", "hidden", frm.doc)], [0, 0]);
	assert.deepEqual([gridProperty("debit_account", "hidden", frm.doc), gridProperty("debit_amount", "hidden", frm.doc)], [1, 1]);
	const empty = form({ operation_type: "Receipt" });
	reset();
	empty.doc.operation_type = "Payment";
	await spReceiptOperation.changed(empty);
	assert.equal(calls.confirm.length, 0);
	assert.equal(spReceiptForm.state(empty).operationType, "Payment");
});

test("30 the row type Link lists every configured option on click or clear", () => {
	const frm = form({ operation_type: "Payment" });
	spReceiptForm.state(frm).payerTypeOptions = [
		{ value: "Customer", label: "مشتری" },
		{ value: "Bank Account", label: "حساب بانکی" },
		{ value: "Account", label: "سایر حساب‌ها" },
	];
	const listed = [];
	const control = {
		get_value: () => "Customer",
		$input: { val: () => "Customer" },
		awesomplete: {
			minChars: 2,
			list: [],
			evaluate() {
				listed.push(this.list.map((item) => item.value));
			},
		},
		get_data() {
			listed.push(["from-query"]);
		},
	};
	spReceiptRowQueries.preparePayerTypeControl(frm, control, true);
	assert.equal(control.awesomplete.minChars, 0);
	assert.deepEqual(listed.at(-1), ["Customer", "Bank Account", "Account"]);
	// The grid shows the translated label in the input; that is still the current
	// selection, not a search that hides every other option.
	control.$input.val = () => "مشتری";
	spReceiptRowQueries.openPayerTypes(frm, control);
	assert.deepEqual(listed.at(-1), ["Customer", "Bank Account", "Account"]);
	control.get_value = () => "";
	control.$input.val = () => "";
	spReceiptRowQueries.openPayerTypes(frm, control);
	assert.deepEqual(listed.at(-1), ["Customer", "Bank Account", "Account"]);
	const receipt = form({});
	spReceiptForm.state(receipt).payerTypeOptions = spReceiptForm.state(frm).payerTypeOptions;
	spReceiptRowQueries.preparePayerTypeControl(receipt, control, true);
	assert.deepEqual(listed.at(-1), ["Customer", "Bank Account", "Account"]);
});

test("30b RTL grid lists pin to the cell right edge so extra width opens left", () => {
	assert.equal(spReceiptRowQueries.rtlListLeft(347, 20, 250), 77);
	assert.equal(spReceiptRowQueries.rtlListLeft(100, 0, 250), -150);
	const wrapper = {
		classList: { contains: (name) => name === "awesomplete_list_6" },
		style: { position: "absolute", left: "200px", minWidth: "", width: "" },
	};
	const other = {
		classList: { contains: () => false },
		style: { position: "absolute", left: "200px", minWidth: "", width: "" },
	};
	const skipped = { classList: { contains: () => true }, style: { position: "relative", left: "200px" } };
	spReceiptRowQueries.alignRtlGridDropdown(
		{
			getAttribute: (name) => (name === "aria-owns" ? "awesomplete_list_6" : ""),
			getBoundingClientRect: () => ({ left: 120, right: 347, width: 101 }),
		},
		{
			getBoundingClientRect: () => ({ left: 20 }),
			querySelectorAll: () => [wrapper, other, skipped],
		},
	);
	assert.equal(wrapper.style.left, "77px");
	assert.equal(wrapper.style.minWidth, "250px");
	assert.equal(wrapper.style.width, "250px");
	assert.equal(other.style.left, "200px");
	assert.equal(skipped.style.left, "200px");
});

test("31 Receipt→Payment→Receipt remaps account and amount to the visible editable side", () => {
	const editors = (doc) => ({
		credit: ["credit_account", "credit_amount"].map((field) => gridProperty(field, "hidden", doc)),
		debit: ["debit_account", "debit_amount"].map((field) => gridProperty(field, "hidden", doc)),
	});
	const receipt = editors({ operation_type: "Receipt" });
	const payment = editors({ operation_type: "Payment" });
	assert.deepEqual(receipt, { credit: [0, 0], debit: [1, 1] });
	assert.deepEqual(payment, { credit: [1, 1], debit: [0, 0] });
	assert.deepEqual(editors({ operation_type: "Receipt" }), receipt);
	assert.deepEqual(editors({ operation_type: "Payment" }), payment);
});

test("33a Payment rows accept Customer, Supplier and Employee recipients", () => {
	const doc = {
		operation_type: "Payment",
		company: "SP",
		receipt_payer_currency: "IRR",
		receipt_credit_currency: "IRR",
	};
	for (const type of ["Customer", "Supplier", "Employee"]) {
		const query = spReceiptRowQueries.payerQuery(doc, { receipt_recipient_type: type, receipt_currency: "IRR" });
		assert.equal(query.filters.party_type, type, type);
		const filters = spReceiptRowQueries.payerAccountFilters(doc, { receipt_recipient_type: type });
		assert.equal(filters.account_type, type === "Customer" ? "Receivable" : "Payable", type);
	}
	assert.ok(spReceiptConfig.PARTY_TYPES.includes("Employee"));
});

test("33 Shareholder stays out of new documents until both settings flags are on", () => {
	const previous = globalThis.frappe.boot;
	globalThis.frappe.boot = {};
	assert.deepEqual(spReceiptConfig.documentPartyTypes(), [
		"Customer",
		"Supplier",
		"Employee",
		"SmartProcess Financial Intermediary",
	]);
	assert.equal(spReceiptConfig.PARTY_ACCOUNT_TYPES.Shareholder, "Payable");
	assert.equal(spReceiptConfig.RECEIVER_KIND_LABELS.Shareholder, "سهامدار");
	assert.deepEqual(
		spReceiptConfig.receiverKindValues("بانک\nCustomer\nEmployee\nصندوق", "بانک"),
		["بانک", "Customer", "Employee", "صندوق"],
	);
	globalThis.frappe.boot = {
		smartprocess_accounting: { shareholder_accounting: { enabled: 1, show_in_smart_document: 1 } },
	};
	assert.ok(spReceiptConfig.documentPartyTypes().includes("Shareholder"));
	assert.deepEqual(
		spReceiptConfig.receiverKindValues("بانک\nCustomer\nEmployee\nصندوق", "بانک"),
		["بانک", "Customer", "Employee", "Shareholder", "صندوق"],
	);
	globalThis.frappe.boot = {
		smartprocess_accounting: { shareholder_accounting: { enabled: 1, show_in_smart_document: 0 } },
	};
	assert.ok(!spReceiptConfig.documentPartyTypes().includes("Shareholder"));
	assert.deepEqual(
		spReceiptConfig.receiverKindValues("بانک\nCustomer\nShareholder\nEmployee", "بانک"),
		["بانک", "Customer", "Employee"],
	);
	assert.deepEqual(
		spReceiptConfig.receiverKindValues("بانک\nCustomer\nShareholder\nEmployee", "Shareholder"),
		["بانک", "Customer", "Shareholder", "Employee"],
	);
	globalThis.frappe.boot = previous;
});

test("32 new documents offer Transfer, Receipt, Payment and Netting in that order", () => {
	assert.deepEqual(spReceiptConfig.operationTypeChoices({}), [
		{ value: "Transfer", label: "تهاتر" },
		{ value: "Receipt", label: "دریافت" },
		{ value: "Payment", label: "پرداخت" },
		{ value: "Netting", label: "انتقال" },
	]);
	assert.deepEqual(spReceiptConfig.operationTypeChoices({ operation_type: "Currency Conversion" }).at(-1), {
		value: "Currency Conversion", label: "تبدیل ارز",
	});
	const optionValues = (doc) => spReceiptConfig.operationTypeChoices(doc).map(({ value }) => value).join("\n");
	assert.equal(optionValues({}), "Transfer\nReceipt\nPayment\nNetting");
	assert.equal(optionValues({ operation_type: "Receipt" }), "Transfer\nReceipt\nPayment\nNetting");
	assert.equal(optionValues({ operation_type: "Payment" }), "Transfer\nReceipt\nPayment\nNetting");
	assert.equal(optionValues({ operation_type: "Transfer" }), "Transfer\nReceipt\nPayment\nNetting");
	assert.equal(
		optionValues({ operation_type: "Currency Conversion" }),
		"Transfer\nReceipt\nPayment\nNetting\nCurrency Conversion",
	);
	assert.equal(docField("operation_type").options, "Transfer\nReceipt\nPayment\nNetting\nCurrency Conversion");
	assert.ok(
		!docField("operation_type").in_standard_filter,
		"the curated list filter is supplied by the list script, not the raw Select options",
	);
	assert.ok(clientSource.includes("applyOperationTypeOptions"));
	assert.ok(spReceiptConfig.PARTY_TYPES.includes("Employee"), "Employee stays a supported party type");
});

test("34 Transfer renders the Receipt grid", () => {
	assert.equal(spReceiptConfig.isFlow({ operation_type: "Transfer" }), true);
	assert.equal(spReceiptConfig.rowSide({ operation_type: "Transfer" }), "credit");
	assert.equal(spReceiptConfig.rowField({ operation_type: "Transfer" }, "amount"), "credit_amount");
	const transferGrid = spReceiptForm.receiptGridProperties({ operation_type: "Transfer" });
	const receiptGrid = spReceiptForm.receiptGridProperties({ operation_type: "Receipt" });
	assert.deepEqual(transferGrid, receiptGrid);
});

test("35 Payment shows the fee column while Receipt and Transfer hide it", () => {
	const fee = (grid, property) =>
		grid.filter(([field, prop]) => field === "payment_fee" && prop === property).pop()?.[2];
	const payment = spReceiptForm.receiptGridProperties({ operation_type: "Payment" });
	assert.equal(fee(payment, "hidden"), 0);
	assert.equal(fee(payment, "in_list_view"), 1);
	for (const operation_type of ["Receipt", "Transfer"]) {
		const grid = spReceiptForm.receiptGridProperties({ operation_type });
		assert.equal(fee(grid, "hidden"), 1, operation_type);
		assert.equal(fee(grid, "in_list_view"), 0, operation_type);
	}
	assert.equal(pairField("payment_fee").fieldtype, "Currency");
	assert.equal(pairField("payment_fee").default, "0");
	assert.equal(pairMeta.field_order.indexOf("payment_fee"), pairMeta.field_order.indexOf("debit_amount") + 1);
	assert.ok(pairMeta.field_order.indexOf("debit_company_amount") > pairMeta.field_order.indexOf("payment_fee"));
});

test("36 the preview names the fee only when the Payment carries one", () => {
	const doc = { operation_type: "Payment", receipt_payer_currency: "IRR" };
	const withFee = spReceiptSummary.html(
		{ company_currency: "IRR", receiver_currency: "IRR", receiver_amount: "105", fee_total: "5" },
		doc,
	);
	assert.ok(withFee.includes("کارمزد پرداخت"));
	const withoutFee = spReceiptSummary.html(
		{ company_currency: "IRR", receiver_currency: "IRR", receiver_amount: "100", fee_total: "0" },
		doc,
	);
	assert.ok(!withoutFee.includes("کارمزد پرداخت"));
});

test("native user grid preferences survive switches without writing saved settings", () => {
	const saved = [{fieldname: "credit_amount", hidden: 1, width: 220, sticky: true}, {fieldname: "receipt_recipient", width: 180}];
	const grid = {frm: {doc: {operation_type: "Payment"}}, fields_map: {
		debit_amount: {fieldname: "debit_amount", hidden: 0, columns: 2},
	}, user_defined_columns: saved, setup_user_defined_columns() {this.user_defined_columns = saved;}};
	spReceiptForm.ownColumns(grid);
	grid.setup_user_defined_columns();
	assert.deepEqual(grid.user_defined_columns.map(df => [df.fieldname, df.width]), [["debit_amount", 220], ["receipt_recipient", 180]]);
	assert.equal(grid.user_defined_columns[0].sticky, true);
	assert.equal(saved[0].fieldname, "credit_amount");
	assert.equal(grid.fields_map.debit_amount.width, undefined);
	grid.frm.doc.operation_type = "Currency Conversion";
	grid.setup_user_defined_columns();
	assert.equal(grid.user_defined_columns, saved);
});

test("saved grid preferences add the active exchange-rate column for a foreign payer", () => {
	const fields_map = {
		credit_amount: {fieldname: "credit_amount", hidden: 0},
		debit_amount: {fieldname: "debit_amount", hidden: 0},
		credit_account: {fieldname: "credit_account", hidden: 0},
		debit_account: {fieldname: "debit_account", hidden: 0},
		credit_exchange_rate: {fieldname: "credit_exchange_rate", hidden: 0, in_list_view: 0, label: "نرخ ارز"},
		debit_exchange_rate: {fieldname: "debit_exchange_rate", hidden: 0, in_list_view: 0, label: "نرخ ارز"},
	};
	const grid = (operation_type, currency, user_defined_columns, map = fields_map) => ({
		frm: {doc: {operation_type, company_currency: "IRR", receipt_credit_currency: currency}},
		fields_map: map,
		user_defined_columns,
	});
	const savedFor = (side) => [
		{fieldname: "receipt_recipient", hidden: 0, width: 180, sticky: true},
		{fieldname: "credit_amount", hidden: side === "credit" ? 0 : 1, width: 220, sticky: false},
		{fieldname: "credit_account", hidden: side === "credit" ? 0 : 1, width: 140},
	];
	for (const [operation_type, side] of [["Transfer", "credit"], ["Receipt", "credit"], ["Payment", "debit"]]) {
		const saved = savedFor(side);
		const snapshot = JSON.stringify(saved);
		const columns = spReceiptGridPreferences.visible(grid(operation_type, "USD", saved));
		assert.deepEqual(columns.map((df) => df.fieldname), [
			"receipt_recipient",
			`${side}_amount`,
			`${side}_exchange_rate`,
			`${side}_account`,
		], operation_type);
		assert.equal(columns[0].width, 180);
		assert.equal(columns[0].sticky, true);
		assert.equal(columns[1].width, 220);
		assert.equal(columns[2].in_list_view, 1);
		assert.equal(columns[2].hidden, 0);
		assert.equal(columns[2].label, "نرخ ارز");
		assert.equal(JSON.stringify(saved), snapshot, "saved preferences must not be mutated");
		const unchanged = spReceiptGridPreferences.visible(grid(operation_type, "IRR", saved));
		assert.deepEqual(unchanged.map((df) => df.fieldname), ["receipt_recipient", `${side}_amount`, `${side}_account`], operation_type);
	}
	const noAmount = spReceiptGridPreferences.visible(grid("Receipt", "USD", [
		{fieldname: "receipt_recipient", hidden: 0, width: 180},
		{fieldname: "credit_account", hidden: 0, width: 140},
	]));
	assert.deepEqual(noAmount.map((df) => df.fieldname), ["receipt_recipient", "credit_account", "credit_exchange_rate"]);
	assert.equal(noAmount[2].in_list_view, 1);
	const existingRate = spReceiptGridPreferences.visible(grid("Receipt", "USD", [
		{fieldname: "credit_amount", hidden: 0, width: 220},
		{fieldname: "credit_exchange_rate", hidden: 1, width: 99, sticky: true},
		{fieldname: "credit_account", hidden: 0, width: 140},
	]));
	assert.deepEqual(existingRate.map((df) => df.fieldname), ["credit_amount", "credit_exchange_rate", "credit_account"]);
	assert.equal(existingRate[1].width, 99);
	assert.equal(existingRate[1].sticky, true);
	assert.deepEqual(spReceiptGridPreferences.visible(grid("Payment", "USD", [])), []);
	const hiddenRate = {...fields_map, credit_exchange_rate: {...fields_map.credit_exchange_rate, hidden: 1}};
	assert.deepEqual(
		spReceiptGridPreferences.visible(grid("Receipt", "USD", [{fieldname: "credit_amount", hidden: 0}], hiddenRate)).map((df) => df.fieldname),
		["credit_amount"],
	);
	assert.equal(fields_map.credit_exchange_rate.in_list_view, 0);
});

test("saved columns cannot bring back row type or suppress the Payment fee", () => {
	for (const operation_type of ["Receipt", "Transfer", "Payment"]) {
		const payment = operation_type === "Payment";
		const amount = payment ? "debit_amount" : "credit_amount";
		const fee = {fieldname: "payment_fee", hidden: 0, label: "کارمزد"};
		const storedType = {fieldname: "receipt_recipient_type", hidden: 0, width: 130};
		const storedAmount = {fieldname: amount, hidden: 0, width: 210, sticky: true};
		const saved = [storedType, storedAmount];
		const grid = {
			frm: {doc: {operation_type, company_currency: "IRR", receipt_credit_currency: "IRR"}},
			fields_map: {payment_fee: fee},
			user_defined_columns: saved,
		};
		const columns = spReceiptGridPreferences.visible(grid);
		assert.deepEqual(columns.map(df => df.fieldname), payment ? [amount, "payment_fee"] : [amount]);
		assert.equal(columns[0].width, 210);
		assert.equal(columns[0].sticky, true);
		assert.deepEqual(saved, [storedType, storedAmount]);
		grid.user_defined_columns = [storedType, storedAmount, {...fee, width: 112}];
		const explicit = spReceiptGridPreferences.visible(grid);
		assert.deepEqual(explicit.map(df => df.fieldname), payment ? [amount, "payment_fee"] : [amount]);
		if (payment) assert.equal(explicit[1].width, 112);
	}
});

test("placeholder row never reaches preview payload and seeding happens only for a new flow document", () => {
	const placeholder = row("ph-1", { receipt_recipient_type: "Customer", receipt_currency: "IRR", receipt_posting_date: "2026-10-05" });
	const filled = row("ph-2", { receipt_recipient_type: "Customer", receipt_recipient: "C1", credit_account: "Debtors", credit_amount: 10 });
	const doc = { operation_type: "Receipt", docstatus: 0, operational_pairs: [placeholder, filled], receipt_credit_currency: "IRR" };
	const payload = spReceiptSummary.payload(doc);
	assert.deepEqual(payload.operational_pairs.map((entry) => entry.name), ["ph-2"]);
	assert.equal(placeholder.receipt_recipient, undefined, "the stored placeholder is not rewritten");
	const added = [];
	const newFrm = {
		doc: { operation_type: "Receipt", docstatus: 0, __islocal: 1, operational_pairs: [] },
		is_new: () => true,
		add_child(table, values) { added.push([table, values]); this.doc[table].push({ ...values, name: `new-${added.length}` }); },
		refresh_field() {},
	};
	spReceiptRowEvents.ensureInitialRow(newFrm, true);
	spReceiptRowEvents.ensureInitialRow(newFrm, true);
	assert.equal(added.length, 1, "refresh or repeated refresh never duplicates the initial row");
	assert.equal(newFrm.doc.operational_pairs.length, 1);
	const amended = {
		doc: { operation_type: "Receipt", docstatus: 0, __islocal: 1, amended_from: "OLD", operational_pairs: [] },
		is_new: () => true,
		add_child() { throw new Error("must not add an empty row to an amended document"); },
	};
	spReceiptRowEvents.ensureInitialRow(amended, true);
	const existing = {
		doc: { operation_type: "Receipt", docstatus: 0, __islocal: 0, operational_pairs: [] },
		is_new: () => false,
		add_child() { throw new Error("must not add an empty row to an existing document"); },
	};
	spReceiptRowEvents.ensureInitialRow(existing, true);
	const populated = {
		doc: { operation_type: "Receipt", docstatus: 0, __islocal: 1, operational_pairs: [filled] },
		is_new: () => true,
		add_child() { throw new Error("must not add a row when rows exist"); },
	};
	spReceiptRowEvents.ensureInitialRow(populated, true);
	const readOnly = {
		doc: { operation_type: "Receipt", docstatus: 1, __islocal: 1, operational_pairs: [] },
		is_new: () => true,
		add_child() { throw new Error("must not add a row to a submitted document"); },
	};
	spReceiptRowEvents.ensureInitialRow(readOnly, true);
	const netting = {
		doc: { operation_type: "Netting", docstatus: 0, __islocal: 1, operational_pairs: [] },
		is_new: () => true,
		add_child() { throw new Error("must not add a row to a table-less Netting form"); },
	};
	spReceiptRowEvents.ensureInitialRow(netting, false);
});

test("header exchange rate is hidden for the base receiver currency", () => {
	const rate = docField("receipt_payer_exchange_rate");
	const foreign = { operation_type: "Receipt", receipt_payer_currency: "USD", company_currency: "IRR" };
	assert.equal(Boolean(evalDepends(rate.depends_on, foreign)), true);
	assert.equal(Boolean(evalDepends(rate.depends_on, { ...foreign, receipt_payer_currency: "IRR" })), false);
	assert.equal(Boolean(evalDepends(rate.mandatory_depends_on, foreign)), true);
	assert.equal(Boolean(evalDepends(rate.mandatory_depends_on, { ...foreign, receipt_payer_currency: "IRR" })), false);
	for (const operation_type of ["Receipt", "Transfer", "Payment"]) {
		assert.equal(Boolean(evalDepends(rate.depends_on, { ...foreign, operation_type })), true, operation_type);
	}
});

test("row editor shows only the active side section, without an empty counter-side heading", () => {
	const docs = (operation_type) => ({ operation_type, company_currency: "IRR", receipt_credit_currency: "IRR" });
	const property = (doc, field, prop) => spReceiptForm.receiptGridProperties(doc)
		.filter(([fieldname, name]) => fieldname === field && name === prop).pop()?.[2];
	for (const operation_type of ["Receipt", "Transfer"]) {
		const doc = docs(operation_type);
		assert.equal(property(doc, "credit_section", "hidden"), 0);
		assert.equal(property(doc, "debit_section", "hidden"), 1);
		assert.ok(property(doc, "credit_section", "label"));
	}
	const payment = docs("Payment");
	assert.equal(property(payment, "debit_section", "hidden"), 0);
	assert.equal(property(payment, "credit_section", "hidden"), 1);
	assert.ok(property(payment, "debit_section", "label"));
});

test("base-currency Base Amount stays out of default grid but saved preferences keep it", () => {
	const doc = { operation_type: "Receipt", company_currency: "IRR", receipt_credit_currency: "IRR" };
	assert.equal(gridProperty("credit_company_amount", "in_list_view", doc), 0);
	assert.equal(gridProperty("credit_company_amount", "in_list_view", { ...doc, receipt_credit_currency: "USD" }), 1);
	const saved = [{ fieldname: "credit_company_amount", hidden: 0, width: 150 }];
	const fields = {
		credit_amount: { fieldname: "credit_amount", hidden: 0 },
		credit_company_amount: { fieldname: "credit_company_amount", hidden: 0, in_list_view: 0 },
	};
	const grid = { frm: { doc }, fields_map: fields, user_defined_columns: saved };
	assert.deepEqual(
		spReceiptGridPreferences.visible(grid).map((df) => df.fieldname),
		["credit_company_amount"],
	);
	assert.equal(grid.user_defined_columns[0].width, 150);
});

test("optional row details and payment fee count as user content and are never dropped as placeholders", () => {
	for (const field of [...spReceiptConfig.ROW_DETAIL_FIELDS, "payment_fee"]) {
		const value = field === "payment_fee" ? 5 : field.includes("_date") || field === "receipt_date" ? "2026-10-05" : "detail-value";
		const populated = row(`detail-${field}`, { [field]: value });
		assert.equal(spReceiptValidation.rowHasUserContent(populated, { operation_type: "Receipt" }), true, field);
	}
	const placeholder = row("detail-placeholder", {
		receipt_recipient_type: "Customer", receipt_currency: "IRR", receipt_posting_date: "2026-10-05", credit_exchange_rate: 1,
	});
	const keeper = row("detail-keeper", { details_note: "only a note" });
	const frm = form({ operation_type: "Receipt", receipt_credit_currency: "IRR" }, [placeholder, keeper]);
	assert.equal(spReceiptValidation.rowHasUserContent(placeholder, frm.doc), false);
	spReceiptValidation.dropPlaceholderRows(frm);
	assert.deepEqual(frm.doc.operational_pairs.map((entry) => entry.name), [keeper.name]);
});

test("switching operations prompts when a row carries only optional details or a fee", () => {
	for (const values of [{ bank_reference: "REF-1" }, { details_note: "note" }, { payment_fee: 12 }]) {
		reset();
		const only = row(`switch-${Object.keys(values)[0]}`, values);
		const frm = form({ operation_type: "Receipt", receipt_credit_currency: "IRR" }, [only]);
		spReceiptForm.state(frm).operationType = "Receipt";
		assert.equal(spReceiptOperation.hasEnteredValues(frm, "Receipt"), true, JSON.stringify(values));
	}
});

test("switching away from optional-only data can be cancelled without losing it", async () => {
	reset();
	const only = row("switch-cancel-2", { bank_reference: "KEEP-ME" });
	const frm = form({ operation_type: "Receipt", receipt_credit_currency: "IRR" }, [only]);
	spReceiptForm.state(frm).operationType = "Receipt";
	confirmAnswer = false;
	frm.doc.operation_type = "Payment";
	await spReceiptOperation.changed(frm);
	assert.equal(calls.confirm.length, 1);
	assert.equal(frm.doc.operation_type, "Receipt");
	assert.equal(only.bank_reference, "KEEP-ME");
});

test("settlement controls hide when disabled and stay visible for historical settlement data", () => {
	const previous = globalThis.frappe.boot;
	try {
		globalThis.frappe.boot = { smartprocess_accounting: { payment_entry_settlement: 0 } };
		const frm = form({ operation_type: "Receipt", settlement_payment_entry: null, settlement_allocations: [] });
		frm.fields_dict.settlement_section = { df: {} };
		frm.fields_dict.settlement_summary = { df: {}, $wrapper: { empty() {} } };
		const calls = [];
		frm.set_df_property = (field, property, value) => calls.push([field, property, value]);
		spReceiptSettlement.configure(frm, true);
		assert.deepEqual(calls.filter(([field]) => field === "settlement_section").map(([, , value]) => value), [1]);
		calls.length = 0;
		globalThis.frappe.boot = { smartprocess_accounting: { payment_entry_settlement: 1 } };
		spReceiptSettlement.configure(frm, true);
		assert.deepEqual(calls.filter(([field]) => field === "settlement_section").map(([, , value]) => value), [0]);
		calls.length = 0;
		globalThis.frappe.boot = { smartprocess_accounting: { payment_entry_settlement: 0 } };
		frm.doc.settlement_payment_entry = "PE-1";
		spReceiptSettlement.configure(frm, true);
		assert.deepEqual(calls.filter(([field]) => field === "settlement_section").map(([, , value]) => value), [0]);
		calls.length = 0;
		frm.doc.settlement_payment_entry = null;
		frm.doc.operation_type = "Netting";
		spReceiptSettlement.configure(frm, false);
		assert.deepEqual(calls.filter(([field]) => field === "settlement_section").map(([, , value]) => value), [1]);
	} finally {
		globalThis.frappe.boot = previous;
	}
});

test("37 field-type-aware content detection covers zero-only text, empty text and numeric zero for Receipt, Payment and Transfer", () => {
	const operations = ["Receipt", "Payment", "Transfer"];
	const sideFor = (operation_type) => (operation_type === "Payment" ? "debit" : "credit");
	const docFor = (operation_type, extra = {}) => ({
		operation_type, company_currency: "IRR", receipt_payer_currency: "IRR", receipt_credit_currency: "IRR", ...extra,
	});
	let seq = 0;
	const candidate = (values) => row(`content-${++seq}`, values);
	const empties = [null, undefined, "", "   ", "\t\n", "\u00a0"];
	const zeroTexts = ["0", "0000", "0.0", "۰", "۰۰۰", "٠", "٠٠٠"];
	for (const operation_type of operations) {
		const side = sideFor(operation_type);
		const doc = docFor(operation_type);
		// Untouched automatic defaults are not user content.
		const auto = candidate({
			receipt_recipient_type: "Customer", receipt_currency: "IRR", receipt_posting_date: "2026-10-05",
			[`${side}_exchange_rate`]: 1, [`${side}_company_amount`]: 0,
			[`${side}_account_currency`]: "IRR", [`${side}_suggested_account`]: "Debtors",
		});
		assert.equal(spReceiptValidation.rowHasUserContent(auto, doc), false, `${operation_type} automatic defaults`);
		const sameDoc = docFor(operation_type, {
			receipt_payer_currency: "USD", receipt_credit_currency: "USD", receipt_payer_exchange_rate: 1200,
		});
		const sameAuto = candidate({ [`${side}_exchange_rate`]: 1200 });
		assert.equal(spReceiptValidation.rowHasUserContent(sameAuto, sameDoc), false, `${operation_type} header auto rate`);
		assert.equal(spReceiptValidation.rowHasUserContent({ [`${side}_exchange_rate`]: 1300 }, sameDoc), true, `${operation_type} typed rate`);
		assert.equal(spReceiptValidation.rowHasUserContent({ [`${side}_exchange_rate`]: "0" }, doc), false, `${operation_type} zero rate`);

		for (const name of ["receipt_recipient", `${side}_account`, `${side}_description`]) {
			for (const empty of empties) {
				assert.equal(spReceiptValidation.rowHasUserContent(candidate({ [name]: empty }), doc), false, `${operation_type} ${name} empty ${JSON.stringify(empty)}`);
			}
			for (const value of zeroTexts) {
				assert.equal(spReceiptValidation.rowHasUserContent(candidate({ [name]: value }), doc), true, `${operation_type} ${name} ${value}`);
			}
		}
		for (const name of spReceiptConfig.ROW_DETAIL_FIELDS) {
			for (const empty of empties) {
				assert.equal(spReceiptValidation.rowHasUserContent(candidate({ [name]: empty }), doc), false, `${operation_type} ${name} empty ${JSON.stringify(empty)}`);
			}
			for (const value of zeroTexts) {
				assert.equal(spReceiptValidation.rowHasUserContent(candidate({ [name]: value }), doc), true, `${operation_type} ${name} ${value}`);
			}
		}
		for (const [name, values] of Object.entries({
			tracking_number: ["0", "0000"], bank_reference: ["0", "0000"], cheque_number: ["0000"],
			source_account_no: ["000123", "0000"], target_account_no: ["000456", "0000"], details_note: ["0"],
		})) {
			for (const value of values) {
				assert.equal(spReceiptValidation.rowHasUserContent(candidate({ [name]: value }), doc), true, `${operation_type} ${name}=${value}`);
			}
		}
		for (const name of [`${side}_amount`, "payment_fee"]) {
			for (const value of [0, "0", "0000", "0.0", "", "   ", null, undefined]) {
				assert.equal(spReceiptValidation.rowHasUserContent(candidate({ [name]: value }), doc), false, `${operation_type} ${name}=${JSON.stringify(value)}`);
			}
			for (const value of [1, "1", 5, "12.5"]) {
				assert.equal(spReceiptValidation.rowHasUserContent(candidate({ [name]: value }), doc), true, `${operation_type} ${name}=${value}`);
			}
		}
		const initial = {
			doc: { operation_type, docstatus: 0, __islocal: 1, operational_pairs: [] },
			is_new: () => true,
			add_child(table, values) { this.doc[table].push({ doctype: "SmartProcess Accounting Pair", name: `seed-${operation_type}`, ...values }); },
			refresh_field() {},
		};
		spReceiptRowEvents.ensureInitialRow(initial, true);
		assert.equal(initial.doc.operational_pairs.length, 1);
		assert.equal(spReceiptValidation.rowHasUserContent(initial.doc.operational_pairs[0], initial.doc), false, `${operation_type} initial row`);
	}
});

test("38 optional-details-only rows after a populated row survive cleanup, preview payload and save validation for all operations", async () => {
	const operations = ["Receipt", "Payment", "Transfer"];
	const previewKeys = { Receipt: "preview_receipt", Payment: "preview_payment", Transfer: "preview_transfer" };
	for (const operation_type of operations) {
		reset();
		const side = operation_type === "Payment" ? "debit" : "credit";
		const doc = { operation_type, company_currency: "IRR", receipt_payer_currency: "IRR", receipt_credit_currency: "IRR" };
		const populated = row(`${operation_type}-populated`, {
			receipt_recipient: "C1", [`${side}_account`]: "Debtors - SP", [`${side}_amount`]: 10,
		});
		const placeholder = row(`${operation_type}-placeholder`, {
			receipt_recipient_type: "Customer", receipt_currency: "IRR", receipt_posting_date: "2026-10-05",
			[`${side}_exchange_rate`]: 1, [`${side}_company_amount`]: 0,
		});
		const details = {
			tracking_number: "0000", bank_reference: "0", cheque_number: "0000",
			source_account_no: "000123", target_account_no: "000456", details_note: "0",
		};
		const detailsOnly = row(`${operation_type}-details`, details);
		const frm = form(doc, [populated, placeholder, detailsOnly]);
		const payload = spReceiptSummary.payload(frm.doc);
		assert.deepEqual(payload.operational_pairs.map((entry) => entry.name), [populated.name, detailsOnly.name], `${operation_type} payload keeps details-only row`);
		assert.equal(spReceiptSummary.isUntouchedRow(detailsOnly, frm.doc), false, `${operation_type} details row is not untouched`);
		spReceiptValidation.dropPlaceholderRows(frm);
		assert.deepEqual(frm.doc.operational_pairs.map((entry) => entry.name), [populated.name, detailsOnly.name], `${operation_type} cleanup keeps details-only row`);
		for (const [field, value] of Object.entries(details)) {
			assert.equal(detailsOnly[field], value, `${operation_type} ${field} preserved`);
		}
		responses[previewKeys[operation_type]] = {
			ready: false, issues: [{ row: 2, field: "tracking_number", message: "row is incomplete" }],
		};
		frappe.validated = true;
		await spReceiptValidation.validateSave(frm);
		assert.equal(frappe.validated, false, `${operation_type} save blocked`);
		assert.equal(calls.msgprint.length, 1, `${operation_type} one validation message`);
		assert.ok(String(calls.msgprint[0].message).includes("2"), `${operation_type} row number shown`);
		assert.ok(calls.xcall.at(-1).method.endsWith(previewKeys[operation_type]), `${operation_type} preview method`);
		assert.deepEqual(frm.doc.operational_pairs.map((entry) => entry.name), [populated.name, detailsOnly.name], `${operation_type} save keeps details-only row`);
		for (const [field, value] of Object.entries(details)) {
			assert.equal(detailsOnly[field], value, `${operation_type} ${field} preserved after save validation`);
		}
		reset();
		const alone = row(`${operation_type}-alone`, { tracking_number: "0000", bank_reference: "0" });
		const aloneFrm = form(doc, [alone]);
		assert.deepEqual(spReceiptSummary.payload(aloneFrm.doc).operational_pairs.map((entry) => entry.name), [alone.name], `${operation_type} sole details row reaches preview`);
		responses[previewKeys[operation_type]] = {
			ready: false, issues: [{ row: 1, field: "tracking_number", message: "row is incomplete" }],
		};
		frappe.validated = true;
		await spReceiptValidation.validateSave(aloneFrm);
		assert.equal(frappe.validated, false, `${operation_type} sole details save blocked`);
		assert.deepEqual(aloneFrm.doc.operational_pairs.map((entry) => entry.name), [alone.name], `${operation_type} sole details row kept`);
		assert.deepEqual([alone.tracking_number, alone.bank_reference], ["0000", "0"], `${operation_type} sole details preserved`);
		spReceiptValidation.dropPlaceholderRows(aloneFrm);
		assert.deepEqual(aloneFrm.doc.operational_pairs.map((entry) => entry.name), [alone.name], `${operation_type} sole details row kept after cleanup`);
		const onlyPlaceholderFrm = form(doc, [row(`${operation_type}-only-placeholder`, placeholder)]);
		spReceiptValidation.dropPlaceholderRows(onlyPlaceholderFrm);
		assert.equal(onlyPlaceholderFrm.doc.operational_pairs.length, 1, `${operation_type} sole placeholder stays editable`);
	}
});

test("39 payment fee without accounting inputs is preserved and validated for all operations", async () => {
	const operations = ["Receipt", "Payment", "Transfer"];
	const previewKeys = { Receipt: "preview_receipt", Payment: "preview_payment", Transfer: "preview_transfer" };
	for (const operation_type of operations) {
		reset();
		const side = operation_type === "Payment" ? "debit" : "credit";
		const doc = { operation_type, company_currency: "IRR", receipt_payer_currency: "IRR", receipt_credit_currency: "IRR" };
		const feeOnly = row(`${operation_type}-fee`, { payment_fee: 25 });
		const placeholder = row(`${operation_type}-fee-placeholder`, {
			receipt_recipient_type: "Customer", receipt_currency: "IRR", receipt_posting_date: "2026-10-05",
			[`${side}_exchange_rate`]: 1,
		});
		const frm = form(doc, [placeholder, feeOnly]);
		assert.equal(spReceiptValidation.rowHasUserContent(feeOnly, frm.doc), true, `${operation_type} fee-only content`);
		assert.deepEqual(spReceiptSummary.payload(frm.doc).operational_pairs.map((entry) => entry.name), [feeOnly.name], `${operation_type} fee-only preview payload`);
		assert.equal(spReceiptOperation.hasEnteredValues(frm, operation_type), true, `${operation_type} fee prompts operation switch`);
		spReceiptValidation.dropPlaceholderRows(frm);
		assert.deepEqual(frm.doc.operational_pairs.map((entry) => entry.name), [feeOnly.name], `${operation_type} fee-only kept`);
		responses[previewKeys[operation_type]] = {
			ready: false, issues: [{ row: 1, field: "payment_fee", message: "fee requires an account" }],
		};
		frappe.validated = true;
		await spReceiptValidation.validateSave(frm);
		assert.equal(frappe.validated, false, `${operation_type} fee save blocked`);
		assert.equal(feeOnly.payment_fee, 25);
		assert.deepEqual(frm.doc.operational_pairs.map((entry) => entry.name), [feeOnly.name]);
	}
});

test("40 zero-only optional details prompt on operation change and cancelling preserves them for all operations", async () => {
	const operations = ["Receipt", "Payment", "Transfer"];
	const targets = { Receipt: "Payment", Payment: "Receipt", Transfer: "Receipt" };
	for (const operation_type of operations) {
		reset();
		const details = {
			tracking_number: "0", transfer_reference: "0000", source_account_no: "000123",
			target_account_no: "000456", details_note: "0",
		};
		const only = row(`${operation_type}-switch-details`, details);
		const frm = form({
			operation_type, company_currency: "IRR", receipt_payer_currency: "IRR", receipt_credit_currency: "IRR",
		}, [only]);
		spReceiptForm.state(frm).operationType = operation_type;
		assert.equal(spReceiptOperation.hasEnteredValues(frm, operation_type), true, `${operation_type} details prompt`);
		confirmAnswer = false;
		frm.doc.operation_type = targets[operation_type];
		await spReceiptOperation.changed(frm);
		assert.equal(calls.confirm.length, 1, `${operation_type} one confirmation`);
		assert.equal(frm.doc.operation_type, operation_type, `${operation_type} operation restored`);
		assert.equal(spReceiptForm.state(frm).operationType, operation_type);
		assert.deepEqual(frm.doc.operational_pairs.map((entry) => entry.name), [only.name]);
		for (const [field, value] of Object.entries(details)) {
			assert.equal(only[field], value, `${operation_type} ${field} kept after cancel`);
		}
	}
});

test("41 row event date handling treats zero-only optional details as user content for all operations", async () => {
	for (const operation_type of ["Receipt", "Payment", "Transfer"]) {
		reset();
		const side = operation_type === "Payment" ? "debit" : "credit";
		const doc = { operation_type, company_currency: "IRR", receipt_payer_currency: "IRR", receipt_credit_currency: "IRR" };
		const detailsOnly = row(`${operation_type}-date-details`, {
			receipt_posting_date: "2026-10-05", tracking_number: "0000", details_note: "0",
		});
		const placeholder = row(`${operation_type}-date-placeholder`, {
			receipt_posting_date: "2026-10-05", receipt_recipient_type: "Customer", receipt_currency: "IRR",
			[`${side}_exchange_rate`]: 1,
		});
		const frm = form(doc, [detailsOnly, placeholder]);
		frm.doc.posting_date = "2026-10-07";
		const kept = await spReceiptRowEvents.postingDateChanged(frm, "2026-10-05");
		assert.deepEqual(kept.map((entry) => entry.name), [detailsOnly.name], `${operation_type} details date kept`);
		assert.equal(detailsOnly.receipt_posting_date, "2026-10-05");
		assert.equal(placeholder.receipt_posting_date, "2026-10-07", `${operation_type} placeholder follows document date`);
	}
});

test("modules stay small and are included by the form", () => {
	for (const file of Object.values(MODULES)) {
		const lines = read(path.join(RECEIPT_DIR, file)).split("\n").length;
		assert.ok(lines <= 300, `${file}: ${lines} lines`);
		assert.ok(formSource.includes(`receipt/${file}" %}`), file);
	}
	assert.ok(formSource.split("\n").length <= 300);
});

(async () => {
	for (const [name, run] of tests) {
		await run();
		console.log(`ok - ${name}`);
	}
	reset();
	console.log(`receipt_ui: ${tests.length} tests passed`);
})().catch((error) => {
	console.error(error);
	process.exitCode = 1;
});
