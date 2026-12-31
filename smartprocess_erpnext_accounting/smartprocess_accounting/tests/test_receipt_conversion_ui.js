// Pure Receipt Conversion UI tests: Frappe is stubbed, nothing touches a site.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const DOCTYPE_DIR = path.join(__dirname, "..", "doctype");
const CONVERSION_DIR = path.join(DOCTYPE_DIR, "smartprocess_receipt_conversion");
const LEG = "SmartProcess Receipt Conversion Leg";

const calls = { xcall: [], confirm: [], setValue: [], alerts: [] };
let responses = {};
let confirmAnswer = true;
const docs = new Map();
const linkTitles = {};

globalThis.window = globalThis;
globalThis.frappe = {
	xcall(method, args) {
		calls.xcall.push({ method, args });
		const response = responses[method.split(".").pop()];
		return Promise.resolve(typeof response === "function" ? response(args) : response);
	},
	confirm(message, yes, no) {
		calls.confirm.push(message);
		(confirmAnswer ? yes : no)();
	},
	throw(message) {
		throw new Error(message);
	},
	show_alert(options) {
		calls.alerts.push(options);
	},
	get_doc(doctype, name) {
		return docs.get(name);
	},
	model: {
		async set_value(doctype, name, fieldname, value) {
			calls.setValue.push({ name, fieldname, value });
			docs.get(name)[fieldname] = value;
		},
	},
	meta: { docfield_map: {}, get_docfield: () => null },
	listview_settings: {},
	utils: {
		escape_html: (value) => String(value).replace(/</g, "&lt;"),
		add_link_title: (doctype, name, title) => (linkTitles[`${doctype}::${name}`] = title),
		get_link_title: (doctype, name) => linkTitles[`${doctype}::${name}`],
	},
};
const RECEIPT_DIR = path.join(DOCTYPE_DIR, "smartprocess_accounting_document", "receipt");
globalThis.spReceiptConfig = require(path.join(RECEIPT_DIR, "receipt_config.js"));
globalThis.spReceiptConversionStatus = require(path.join(RECEIPT_DIR, "receipt_conversion_status.js"));
globalThis.spConversionLegs = require(path.join(CONVERSION_DIR, "conversion", "conversion_legs.js"));
globalThis.spConversionSides = require(path.join(CONVERSION_DIR, "conversion", "conversion_sides.js"));
globalThis.spCommonRate = require(path.join(CONVERSION_DIR, "conversion", "conversion_rate.js"));
globalThis.spConversionForm = require(path.join(CONVERSION_DIR, "conversion", "conversion_form.js"));
globalThis.spReceiptNumbers = require(path.join(RECEIPT_DIR, "receipt_numbers.js"));
globalThis.spBalanceForm = require(path.join(CONVERSION_DIR, "conversion", "balance_form.js"));
spConversionForm.PREVIEW_DELAY = 0;
spBalanceForm.DELAY = 0;

function serverLeg(side, values = {}) {
	return {
		source_pair: "pair-1",
		source_side: side,
		source_posting: "SP-POST-1",
		source_account: side === "Receiver" ? "Bank - SP" : "Debtors - SP",
		source_party_type: side === "Receiver" ? null : "Customer",
		source_party: side === "Receiver" ? null : "CUST-1",
		company_currency: "IRR",
		original_amount: "100000000",
		already_converted: "0",
		remaining_amount: "100000000",
		conversion_amount: 0,
		target_currency: "USD",
		...values,
	};
}

function form(values = {}) {
	let counter = 0;
	const initialLegs = values.legs || [];
	const doc = {
		doctype: "SmartProcess Receipt Conversion",
		name: "new-conversion",
		docstatus: 0,
		source_receipt: "SP-REC-1",
		company: "SP",
		target_currency: "",
		payer_rows: [],
		receiver_rows: [],
		conversion_rows_mode: 1,
		balance_targets: [],
		...values,
	};
	delete doc.legs;
	let legacyLegs = [];
	const distribute = (rows) => {
		doc.payer_rows = [];
		doc.receiver_rows = [];
		for (const row of rows || []) {
			const table = row.source_side === "Payer" ? doc.payer_rows : doc.receiver_rows;
			table.push(row);
		}
	};
	Object.defineProperty(doc, "legs", {
		configurable: true,
		get() {
			if (!doc.conversion_rows_mode) {
				return legacyLegs;
			}
			return [...doc.receiver_rows, ...doc.payer_rows];
		},
		set(rows) {
			if (doc.conversion_rows_mode) {
				distribute(rows);
			} else {
				legacyLegs = rows || [];
			}
		},
	});
	if (initialLegs.length) {
		doc.legs = initialLegs;
	}
	const frm = {
		doc,
		docname: doc.name,
		fields_dict: {},
		refreshed: 0,
		tableProperties: {},
		set_query() {},
		customButtons: [],
		set_df_property(fieldname, property, value) {
			this.tableProperties[`${fieldname}:${property}`] = value;
		},
		add_custom_button(label) {
			this.customButtons.push(label);
		},
		remove_custom_button(label) {
			this.customButtons = this.customButtons.filter((name) => name !== label);
		},
		refresh_field() {
			this.refreshed++;
		},
		clear_table(fieldname) {
			this.doc[fieldname] = [];
		},
		add_child(fieldname, row) {
			const child = { doctype: LEG, name: `leg-${++counter}`, parent: this.doc.name, ...row };
			docs.set(child.name, child);
			this.doc[fieldname].push(child);
			return child;
		},
		async set_value(fieldname, value) {
			doc[fieldname] = value;
			if (fieldname === spCommonRate.FIELD) {
				return spCommonRate.rateChanged(frm);
			}
			await spConversionForm.currencyChanged(frm);
		},
	};
	for (const row of [...(doc.legs || []), ...(doc.balance_targets || [])]) {
		if (row.name) {
			docs.set(row.name, row);
		}
	}
	spConversionForm.state(frm);
	return frm;
}

async function selectCurrency(frm, currency) {
	frm.doc.target_currency = currency;
	await spConversionForm.currencyChanged(frm);
	await settle();
}

function reset() {
	calls.xcall = [];
	calls.confirm = [];
	calls.setValue = [];
	calls.alerts = [];
	confirmAnswer = true;
	responses = {
		get_conversion_legs: () => ({
			legs: [serverLeg("Receiver"), serverLeg("Payer", { target_party_type: "Customer" })],
			titles: { Customer: { "CUST-1": "مشتری یک" } },
		}),
		preview_target_amounts: ({ legs }) =>
			Object.fromEntries(legs.map((leg) => [leg.name, Number(leg.conversion_amount) && Number(leg.target_rate) ? "1111.11" : "0"])),
	};
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 5));
const tests = [];
const test = (name, run) => tests.push([name, run]);
const read = (file) => fs.readFileSync(file, "utf-8");
const legMeta = JSON.parse(read(path.join(DOCTYPE_DIR, "smartprocess_receipt_conversion_leg", "smartprocess_receipt_conversion_leg.json")));
const conversionMeta = JSON.parse(read(path.join(CONVERSION_DIR, "smartprocess_receipt_conversion.json")));
const field = (meta, fieldname) => meta.fields.find((df) => df.fieldname === fieldname);

test("selecting the first currency loads every server leg without a confirmation", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	assert.equal(calls.confirm.length, 0);
	assert.deepEqual(frm.doc.legs.map((leg) => leg.source_side), ["Receiver", "Payer"]);
	assert.deepEqual(calls.xcall[0].args, { source_receipt: "SP-REC-1", target_currency: "USD" });
	assert.equal(frm.doc.legs[1].target_party_type, "Customer");
});

test("initial rows default to their remaining amounts; edited amounts survive refresh and a new currency", async () => {
	const frm = form();
	responses.get_conversion_legs = {
		legs: [
			serverLeg("Receiver", { remaining_amount: "50000000", conversion_amount: 1 }),
			serverLeg("Payer", { remaining_amount: "30000000", conversion_amount: 1 }),
			serverLeg("Payer", { source_pair: "pair-2", remaining_amount: "0", conversion_amount: 1 }),
		],
	};
	await selectCurrency(frm, "USD");
	const [receiver, payer, used] = frm.doc.legs;
	assert.deepEqual(frm.doc.legs.map((row) => row.conversion_amount), [50000000, 30000000, 0]);
	assert.equal(payer.source_posting, "SP-POST-1");
	payer.conversion_amount = 12000000;
	receiver.conversion_amount = 0;
	const split = frm.add_child("payer_rows", { ...payer, name: "split", conversion_amount: 5000000 });
	responses.get_conversion_legs.legs[1].remaining_amount = "25000000";
	await spConversionForm.refresh(frm);
	await selectCurrency(frm, "EUR");
	assert.deepEqual(frm.doc.legs, [receiver, payer, used, split]);
	assert.deepEqual(frm.doc.legs.map((row) => row.conversion_amount), [0, 12000000, 0, 5000000]);
	assert.equal(split.remaining_amount, "25000000");
});

test("a new Conversion drops Frappe's default Company currency and empty mandatory row while loading source rows before target currency", async () => {
	const frm = form({ __islocal: 1, target_currency: "IRR", legs: [{ doctype: LEG, name: "empty-row" }] });
	responses.get_company_currency = "IRR";
	await spConversionForm.refresh(frm);
	assert.equal(frm.doc.target_currency, "");
	assert.equal(frm.doc.legs.length, 2);
	assert.deepEqual(calls.xcall.find((call) => call.method.endsWith("get_conversion_legs")).args, {
		source_receipt: "SP-REC-1",
		target_currency: null,
	});
	assert.ok(frm.doc.legs.every((row) => row.source_pair && row.target_currency === "" && !row.target_rate));
	assert.equal(frm.tableProperties["payer_rows:cannot_add_rows"], false);
	assert.equal(frm.tableProperties["payer_rows:cannot_delete_rows"], false);
	await selectCurrency(frm, "USD");
	assert.equal(calls.confirm.length, 0);
	assert.equal(frm.doc.legs.length, 2);
});

test("Draft may omit loaded sides; refresh and currency change do not restore them", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	assert.ok(!frm.customButtons.includes(spConversionForm.MESSAGES.restore));
	frm.doc.legs = frm.doc.legs.filter((leg) => leg.source_side === "Receiver");
	Object.assign(frm.doc.legs[0], { conversion_amount: 100000000, target_rate: 90000, target_account: "USD Bank - SP" });
	calls.xcall = [];
	await spConversionForm.refresh(frm);
	assert.deepEqual(frm.doc.legs.map((leg) => leg.source_side), ["Receiver"]);
	await selectCurrency(frm, "EUR");
	assert.deepEqual(frm.doc.legs.map((leg) => [leg.source_side, leg.conversion_amount]), [["Receiver", 100000000]]);
});

test("کل مانده on an omitted side restores that source key and fills remaining", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const receiver = frm.doc.legs[0];
	Object.assign(receiver, { conversion_amount: 40000000, target_rate: 90000, target_account: "USD Bank - SP" });
	frm.doc.legs = [receiver];
	responses.get_conversion_legs = {
		legs: [serverLeg("Receiver", { remaining_amount: "60000000" }), serverLeg("Payer", { remaining_amount: "80000000" })],
		titles: {},
	};
	await spConversionForm.fillSource(frm, "pair-1|Payer");
	await settle();
	assert.deepEqual(frm.doc.legs.map((leg) => [leg.source_side, Number(leg.conversion_amount), leg.target_account]), [
		["Receiver", 40000000, "USD Bank - SP"],
		["Payer", 80000000, undefined],
	]);
	await spConversionForm.fillSource(frm, "pair-1|Payer");
	await settle();
	assert.equal(frm.doc.legs.length, 2);
	assert.equal(Number(frm.doc.legs[1].conversion_amount), 80000000);
});

test("a reopened saved Draft fills an omitted side from کل مانده after reload", async () => {
	const frm = form({
		__islocal: 0,
		name: "SP-RCONV-SAVED",
		target_currency: "USD",
		legs: [{ doctype: LEG, name: "saved-receiver", ...serverLeg("Receiver"), conversion_amount: 40 }],
	});
	responses.get_conversion_legs = { legs: [serverLeg("Receiver"), serverLeg("Payer", { remaining_amount: "90000000" })], titles: {} };
	await spConversionForm.refresh(frm);
	assert.equal(spConversionForm.state(frm).loaded, true);
	assert.ok(!frm.customButtons.includes(spConversionForm.MESSAGES.restore));
	await spConversionForm.fillSource(frm, "pair-1|Payer");
	await settle();
	assert.deepEqual(
		frm.doc.legs.map((leg) => [leg.source_side, Number(leg.conversion_amount)]),
		[
			["Receiver", 40],
			["Payer", 90000000],
		],
	);
});

test("کل مانده still applies after Frappe replaces frm.doc during the request", async () => {
	const frm = form({
		__islocal: 0,
		name: "SP-RCONV-SAVED",
		target_currency: "USD",
		legs: [{ doctype: LEG, name: "saved-receiver", ...serverLeg("Receiver"), conversion_amount: 40 }],
	});
	responses.get_conversion_legs = { legs: [serverLeg("Receiver"), serverLeg("Payer", { remaining_amount: "50000000" })], titles: {} };
	await spConversionForm.refresh(frm);
	const original = frappe.xcall;
	frappe.xcall = async (method, args) => {
		const result = await original(method, args);
		if (String(method).endsWith("get_conversion_legs")) {
			frm.doc = { ...frm.doc };
		}
		return result;
	};
	try {
		await spConversionForm.fillSource(frm, "pair-1|Payer");
		await settle();
	} finally {
		frappe.xcall = original;
	}
	assert.deepEqual(
		spConversionForm.inputRows(frm).map((leg) => [leg.source_side, Number(leg.conversion_amount)]).sort(),
		[
			["Payer", 50000000],
			["Receiver", 40],
		],
	);
});

test("کل مانده does not create a fully converted side and does not add duplicates", async () => {
	responses.get_conversion_legs = {
		legs: [serverLeg("Receiver"), serverLeg("Payer", { remaining_amount: "0" }), serverLeg("Receiver", { source_pair: "pair-2", remaining_amount: "30000000" })],
		titles: {},
	};
	const frm = form({
		__islocal: 0,
		name: "SP-RCONV-SAVED",
		target_currency: "USD",
		legs: [{ doctype: LEG, name: "saved-receiver", ...serverLeg("Receiver"), conversion_amount: 10 }],
	});
	await spConversionForm.fillSource(frm, "pair-1|Payer");
	await settle();
	assert.equal(frm.doc.legs.length, 1);
	assert.equal(calls.alerts[0].message, spConversionForm.MESSAGES.noRemaining);
	await spConversionForm.fillSource(frm, "pair-2|Receiver");
	await settle();
	assert.deepEqual(
		frm.doc.legs.map((leg) => [leg.source_pair, leg.source_side, Number(leg.conversion_amount)]),
		[
			["pair-1", "Receiver", 10],
			["pair-2", "Receiver", 30000000],
		],
	);
	await spConversionForm.fillSource(frm, "pair-2|Receiver");
	await settle();
	assert.equal(frm.doc.legs.length, 2);
});

test("refresh does not reload an emptied table after the first server load", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	frm.doc.legs = [];
	calls.xcall = [];
	await spConversionForm.refresh(frm);
	assert.deepEqual(frm.doc.legs, []);
	assert.ok(!calls.xcall.some((call) => call.method.endsWith("get_conversion_legs")));
});

test("a submitted Conversion cannot add or delete rows", async () => {
	const frm = form({ docstatus: 1, target_currency: "USD", legs: [{ doctype: LEG, name: "saved-1", ...serverLeg("Receiver") }] });
	await spConversionForm.refresh(frm);
	assert.equal(frm.tableProperties["legs:cannot_add_rows"], true);
	assert.equal(frm.tableProperties["legs:cannot_delete_rows"], true);
	assert.ok(!frm.customButtons.includes(spConversionForm.MESSAGES.restore));
	assert.ok(!calls.xcall.some((call) => call.method.endsWith("get_conversion_legs")));
});

test("only server legs are shown: a foreign side the server does not return never appears", async () => {
	const frm = form();
	responses.get_conversion_legs = { legs: [serverLeg("Receiver")], titles: {} };
	await selectCurrency(frm, "USD");
	assert.deepEqual(frm.doc.legs.map((leg) => leg.source_side), ["Receiver"]);
});

test("a prefilled suggestion alone never asks for a confirmation", async () => {
	const frm = form();
	responses.get_conversion_legs = { legs: [serverLeg("Payer", { target_account: "USD Debtors - SP" })], titles: {} };
	await selectCurrency(frm, "USD");
	await selectCurrency(frm, "EUR");
	assert.equal(calls.confirm.length, 0);
});

test("a currency change after a rate asks once and resets targets but keeps amounts", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const [receiver, payer] = frm.doc.legs;
	Object.assign(receiver, { conversion_amount: 100000000, target_rate: 90000, target_account: "USD Bank - SP" });
	Object.assign(payer, { conversion_amount: 50000000, target_rate: 100000, target_party: "CUST-9" });
	await selectCurrency(frm, "EUR");
	assert.equal(calls.confirm.length, 1);
	const [newReceiver, newPayer] = frm.doc.legs;
	assert.deepEqual([newReceiver.conversion_amount, newPayer.conversion_amount], [100000000, 50000000]);
	for (const leg of frm.doc.legs) {
		assert.equal(leg.target_rate, null);
		assert.equal(leg.target_account, null);
		assert.equal(leg.target_currency, "EUR");
	}
	assert.equal(newPayer.target_party, undefined);
	assert.equal(newPayer.target_party_type, "Customer", "the target type follows the source while the target party is blank");
});

test("cancelling the confirmation restores the previous currency and keeps every row", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	Object.assign(frm.doc.legs[0], { conversion_amount: 100000000, target_rate: 90000 });
	const before = frm.doc.legs;
	confirmAnswer = false;
	await selectCurrency(frm, "EUR");
	assert.equal(calls.confirm.length, 1);
	assert.equal(frm.doc.target_currency, "USD");
	assert.deepEqual(frm.doc.legs, before);
	assert.equal(frm.doc.legs[0].target_rate, 90000);
	assert.equal(calls.xcall.filter((call) => call.method.endsWith("get_conversion_legs")).length, 1);
});

test("a user-edited target counts as input even before a rate", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	spConversionForm.targetTouched(frm, LEG, frm.doc.legs[0].name);
	await selectCurrency(frm, "EUR");
	assert.equal(calls.confirm.length, 1);
});

test("preview writes only target_amount and never the business rate", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const [receiver, payer] = frm.doc.legs;
	Object.assign(receiver, { conversion_amount: 100000000, target_rate: 90000 });
	payer.conversion_amount = 0;
	calls.setValue = [];
	spConversionForm.rateChanged(frm, LEG, receiver.name);
	await settle();
	assert.equal(receiver.target_amount, 1111.11);
	assert.equal(receiver.target_rate, 90000);
	assert.equal(payer.target_amount, 0, "a zero leg stays with a zero Target Amount");
	assert.ok(calls.setValue.every((call) => call.fieldname === "target_amount"));
});

test("receiver and payer are sent independently: 100m/0 and 100m/50m at different rates", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const [receiver, payer] = frm.doc.legs;
	Object.assign(receiver, { conversion_amount: 100000000, target_rate: 90000 });
	payer.conversion_amount = 0;
	spConversionForm.amountChanged(frm);
	await settle();
	let sent = calls.xcall.filter((call) => call.method.endsWith("preview_target_amounts")).pop().args.legs;
	assert.deepEqual(sent.map((leg) => [leg.conversion_amount, leg.target_rate]), [[100000000, 90000], [0, undefined]]);
	Object.assign(payer, { conversion_amount: 50000000, target_rate: 100000 });
	spConversionForm.amountChanged(frm);
	await settle();
	sent = calls.xcall.filter((call) => call.method.endsWith("preview_target_amounts")).pop().args.legs;
	assert.deepEqual(sent.map((leg) => [leg.conversion_amount, leg.target_rate]), [[100000000, 90000], [50000000, 100000]]);
	assert.equal(frm.doc.legs.length, 2, "rows are never merged or removed");
});

test("a stale preview response is ignored", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const receiver = frm.doc.legs[0];
	let release;
	responses.preview_conversion_sides = () => new Promise((resolve) => (release = () => resolve({ amounts: { [receiver.name]: "1" }, sides: null })));
	const first = spConversionForm.preview(frm);
	responses.preview_conversion_sides = { amounts: { [receiver.name]: "2" }, sides: null };
	await spConversionForm.preview(frm);
	release();
	await first;
	assert.equal(receiver.target_amount, 2);
});

test("کل مانده copies the remaining amount and still allows manual amounts", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const payer = frm.doc.legs[1];
	payer.conversion_amount = 1000;
	responses.get_conversion_legs = {
		legs: [serverLeg("Receiver"), serverLeg("Payer", { remaining_amount: "70000000" })],
		titles: {},
	};
	await spConversionForm.fillRemaining(frm, LEG, payer.name);
	await settle();
	assert.equal(Number(payer.conversion_amount), 70000000);
	frm.doc.docstatus = 1;
	responses.get_conversion_legs = { legs: [serverLeg("Payer", { remaining_amount: "1" })], titles: {} };
	await spConversionForm.fillRemaining(frm, LEG, payer.name);
	assert.equal(Number(payer.conversion_amount), 70000000, "a submitted Conversion never changes");
});

test("submit with every amount zero stops with a Persian message", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	for (const row of [...frm.doc.payer_rows, ...frm.doc.receiver_rows]) {
		row.conversion_amount = 0;
	}
	assert.throws(() => spConversionForm.beforeSubmit(frm), /حداقل یک ردیف/);
	frm.doc.legs[0].conversion_amount = 1;
	spConversionForm.beforeSubmit(frm);
});

test("account and party filters follow the target currency and the chosen Party", () => {
	assert.deepEqual(spConversionLegs.accountFilters("SP", "USD", "Customer", ""), {
		company: "SP",
		disabled: 0,
		is_group: 0,
		account_currency: "USD",
	});
	assert.equal(spConversionLegs.accountFilters("SP", "USD", "Customer", "CUST-1").account_type, "Receivable");
	assert.equal(spConversionLegs.accountFilters("SP", "USD", "Supplier", "SUP-1").account_type, "Payable");
	assert.equal(spConversionLegs.accountFilters("SP", "USD", "Shareholder", "SH-1").account_type, "Payable");
	assert.equal(spConversionLegs.accountFilters("SP", "USD", "SmartProcess Financial Intermediary", "FI-1").account_type, "Receivable");
	assert.deepEqual(spConversionLegs.currencyFilters("IRR"), { enabled: 1, name: ["!=", "IRR"] });
});

test("grid labels: Persian side and plain Account; Party stays in row details", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const formatters = spConversionForm.formatters();
	const payer = frm.doc.legs[1];
	assert.equal(formatters.source_side("Receiver"), "دریافت‌کننده");
	assert.equal(formatters.source_side("Payer"), "پرداخت‌کننده");
	assert.equal(formatters.source_account(payer.source_account, {}, {}, payer), "Debtors - SP");
	assert.equal(formatters.source_account("Bank - SP", {}, {}, frm.doc.legs[0]), "Bank - SP");
	assert.equal(formatters.target_account("<x>", {}, {}, {}), "&lt;x>");
	const options = spConversionForm.gridProperties().find(([fieldname, property]) => fieldname === "source_side" && property === "options")[2];
	assert.deepEqual(options, [
		{ value: "Receiver", label: "دریافت‌کننده" },
		{ value: "Payer", label: "پرداخت‌کننده" },
	]);
});

test("leg grid columns are the agreed compact set, in order", () => {
	const columns = legMeta.field_order.filter((fieldname) => field(legMeta, fieldname).in_list_view);
	assert.deepEqual(columns, [
		"source_party",
		"conversion_amount",
		"target_rate",
		"target_amount",
		"target_party_type",
		"target_party",
		"target_account",
	]);
	const width = columns.reduce((total, fieldname) => total + field(legMeta, fieldname).columns, 0);
	assert.ok(width > 10, "past 10 columns Frappe scrolls the grid instead of truncating headers");
	for (const fieldname of ["source_side", "source_account", "original_amount", "already_converted", "remaining_amount", "target_amount"]) {
		assert.equal(field(legMeta, fieldname).read_only, 1, fieldname);
	}
	for (const fieldname of ["conversion_amount", "target_rate", "target_account", "target_party", "target_party_type"]) {
		assert.ok(!field(legMeta, fieldname).read_only, fieldname);
	}
	assert.equal(field(legMeta, "posting_exchange_rate").hidden, 1);
	assert.equal(field(legMeta, "fill_remaining").label, "کل مانده");
});

test("header labels are Persian, the Receipt is selectable and Company follows it", () => {
	assert.deepEqual(
		["source_receipt", "posting_date", "target_currency", "remarks"].map((fieldname) => field(conversionMeta, fieldname).label),
		["سند مبدأ", "تاریخ تبدیل", "ارز مقصد", "توضیحات"],
	);
	assert.ok(!field(conversionMeta, "source_receipt").read_only);
	assert.equal(field(conversionMeta, "company").read_only_depends_on, "eval:doc.conversion_mode!=='Balance'");
	assert.ok(!field(conversionMeta, "target_currency").read_only);
});

test("the Receipt only gains an unsaved-Conversion button", () => {
	const receiptForm = read(path.join(DOCTYPE_DIR, "smartprocess_accounting_document", "smartprocess_accounting_document.js"));
	assert.match(receiptForm, /add_custom_button\("تبدیل ارز", \(\) => startReceiptConversion\(frm\)\)/);
	assert.match(receiptForm, /SP_CONVERTIBLE_OPERATIONS = \["Receipt", "Payment", "Transfer"\]/);
	assert.match(receiptForm, /frappe\.new_doc\(SP_RECEIPT_CONVERSION, \{ source_receipt: frm\.doc\.name, company: frm\.doc\.company, conversion_mode: "Receipt", target_currency: "" \}\)/);
	assert.match(receiptForm, /frm\.doc\.docstatus === 1/);
	const conversionForm = read(path.join(CONVERSION_DIR, "conversion", "conversion_form.js"));
	assert.ok(!/\.save\(|\.savesubmit\(|\.submit\(/.test(conversionForm), "the form never saves or submits by itself");
	assert.ok(!/posting_exchange_rate/.test(conversionForm), "the hidden posting rate is never written");
	assert.ok(!/setRestoreButton|restoreLegs/.test(conversionForm), "the global restore button is gone");
	const doctypeScript = read(path.join(CONVERSION_DIR, "smartprocess_receipt_conversion.js"));
	for (const file of ["receipt/receipt_numbers.js", "conversion/conversion_legs.js", "conversion/conversion_form.js"]) {
		assert.ok(doctypeScript.includes(`${file}" %}`), file);
	}
});

function receiptForm(values = {}) {
	const shown = { indicators: [], buttons: [] };
	const frm = {
		doc: { name: "SP-REC-1", operation_type: "Receipt", docstatus: 1, ...values },
		dashboard: { add_indicator: (label, color) => shown.indicators.push([label, color]) },
		add_custom_button: (label, action) => shown.buttons.push([label, action]),
	};
	return { frm, shown };
}

test("Receipt status indicator uses the server status and Persian labels", async () => {
	const expected = {
		"Not Converted": ["تبدیل نشده", "gray"],
		"Partially Converted": ["تبدیل جزئی", "orange"],
		"Fully Converted": ["تبدیل کامل", "green"],
	};
	for (const [status, indicator] of Object.entries(expected)) {
		const { frm, shown } = receiptForm();
		responses.get_receipt_conversion_status = { status, linked_count: 0, active_count: 0 };
		await spReceiptConversionStatus.refresh(frm);
		assert.deepEqual(shown.indicators, [indicator]);
		assert.deepEqual(shown.buttons, [], "no linked Conversion, no list button");
	}
	assert.deepEqual(calls.xcall.at(-1).args, { source_receipt: "SP-REC-1" });
});

test("related Conversions button shows the active count and lists Receipt- and Balance-mode history", async () => {
	const { frm, shown } = receiptForm();
	const routes = [];
	frappe.set_route = (...args) => routes.push(args);
	const names = ["SP-RCONV-1", "SP-RCONV-2", "SP-RCONV-3"];
	responses.get_receipt_conversion_status = { status: "Partially Converted", linked_count: 3, active_count: 2, names };
	await spReceiptConversionStatus.refresh(frm);
	assert.equal(shown.buttons[0][0], "تبدیل‌های مرتبط (2)");
	shown.buttons[0][1]();
	assert.deepEqual(routes, [["List", "SmartProcess Receipt Conversion", { name: ["in", names] }]]);
	assert.equal(spReceiptConversionStatus.listLabel(0), "تبدیل‌های مرتبط", "only drafts/cancelled: no count");
	delete frappe.set_route;
});

test("a settlement Receipt with no conversion status still opens", async () => {
	const { frm, shown } = receiptForm();
	responses.get_receipt_conversion_status = { status: null, linked_count: 0, active_count: 0, names: [] };
	await spReceiptConversionStatus.refresh(frm);
	assert.deepEqual(shown.indicators, []);
	assert.deepEqual(shown.buttons, []);
});

test("status is shown only on a submitted Receipt and a stale response is dropped", async () => {
	for (const values of [{ docstatus: 0 }, { docstatus: 2 }, { operation_type: "Payment" }]) {
		const { frm, shown } = receiptForm(values);
		await spReceiptConversionStatus.refresh(frm);
		assert.deepEqual(shown.indicators, []);
	}
	assert.ok(!calls.xcall.some((call) => call.method.endsWith("get_receipt_conversion_status")));
	const { frm, shown } = receiptForm();
	let release;
	responses.get_receipt_conversion_status = () => new Promise((resolve) => (release = resolve));
	const first = spReceiptConversionStatus.refresh(frm);
	responses.get_receipt_conversion_status = { status: "Fully Converted", linked_count: 1, active_count: 1 };
	await spReceiptConversionStatus.refresh(frm);
	release({ status: "Not Converted", linked_count: 0, active_count: 0 });
	await first;
	assert.deepEqual(shown.indicators, [["تبدیل کامل", "green"]]);
});

function targetRow(values = {}) {
	const row = {
		doctype: "SmartProcess Balance Conversion Target",
		name: `target-${++targetCounter}`,
		conversion_amount: 0,
		target_rate: null,
		target_amount: 0,
		target_party_type: "Customer",
		target_party: "CUST-USD",
		target_account: "Debtors USD - SP",
		company_currency: "IRR",
		target_currency: "USD",
		...values,
	};
	docs.set(row.name, row);
	return row;
}

let targetCounter = 0;

function balanceForm(values = {}) {
	const frm = form({
		conversion_mode: "Balance",
		source_receipt: null,
		target_currency: "USD",
		source_party_type: "Customer",
		source_party: "CUST-1",
		source_account: "Debtors - SP",
		balance_targets: [],
		...values,
	});
	frm.set_value = async (fieldname, value) => {
		Object.assign(frm.doc, typeof fieldname === "object" ? fieldname : { [fieldname]: value });
	};
	for (const row of frm.doc.balance_targets || []) {
		docs.set(row.name, row);
	}
	return frm;
}

const SUMMARY = {
	company_currency: "IRR",
	as_of_balance: "150000000",
	balance_side: "Credit",
	max_convertible: "100000000",
	suggestion: { target_party_type: "Customer", target_party: "CUST-USD", target_account: "Debtors USD - SP" },
};

test("Balance mode shows the source summary, destination Grid and audit legs separately", () => {
	const labels = Object.fromEntries(conversionMeta.fields.map((df) => [df.fieldname, df.label]));
	assert.deepEqual(
		["balance_source_section", "as_of_balance", "max_convertible", "balance_targets_section", "balance_targets", "balance_total_amount", "balance_remaining", "balance_target_total", "fill_max_convertible", "legs"].map((name) => labels[name]),
		["منبع", "مانده حساب", "حداکثر قابل تبدیل", "ردیف‌های تبدیل", "", "جمع مبلغ تبدیل", "مانده قابل تبدیل", "جمع مبلغ ارز مقصد", "کل مانده قابل تبدیل", "ردیف‌های تبدیل"],
	);
	assert.equal(field(conversionMeta, "conversion_mode").default, "Receipt");
	assert.equal(field(conversionMeta, "source_receipt").depends_on, "eval:doc.conversion_mode!=='Balance'");
	assert.equal(field(conversionMeta, "legs").depends_on, "eval:(doc.conversion_mode==='Balance' && doc.docstatus>0) || (doc.conversion_mode!=='Balance' && doc.docstatus>0 && !(doc.payer_rows||[]).length && !(doc.receiver_rows||[]).length)");
	assert.equal(field(conversionMeta, "posting_date").read_only_depends_on, undefined, "Balance date is editable");
	assert.equal(field(conversionMeta, "balance_targets").options, "SmartProcess Balance Conversion Target");
	assert.equal(field(conversionMeta, "balance_targets").depends_on, "eval:doc.conversion_mode==='Balance'");
	for (const name of ["as_of_balance", "balance_side", "max_convertible", "balance_total_amount", "balance_remaining", "balance_target_total"]) {
		assert.equal(field(conversionMeta, name).read_only, 1, name);
	}
	for (const name of ["conversion_amount", "target_rate", "target_amount", "target_party_type", "target_party", "target_account"]) {
		assert.equal(field(conversionMeta, name).hidden, 1, name);
	}
	for (const name of ["balance_conversion_section", "balance_target_section"]) {
		assert.equal(field(conversionMeta, name), undefined, name);
	}
	assert.equal(field(conversionMeta, "off_balance_conversion").label, "تبدیل خارج از مانده");
	assert.equal(field(conversionMeta, "off_balance_side").label, "ماهیت حساب مقصد");
	assert.equal(field(conversionMeta, "off_balance_side").depends_on, "eval:doc.conversion_mode==='Balance' && doc.off_balance_conversion");
	const targetFields = JSON.parse(read(path.join(DOCTYPE_DIR, "smartprocess_balance_conversion_target", "smartprocess_balance_conversion_target.json")));
	const targetNames = targetFields.field_order;
	assert.deepEqual(targetNames.slice(0, 6), ["conversion_amount", "target_rate", "target_amount", "target_party_type", "target_party", "target_account"]);
	assert.equal(field(targetFields, "conversion_amount").reqd, 1);
	assert.equal(field(targetFields, "target_account").reqd, 1);
	assert.equal(field(targetFields, "target_amount").read_only, 1);
	assert.equal(conversionMeta.field_order[0], "naming_series");
	assert.equal(field(conversionMeta, "naming_series").hidden, 1);
	assert.deepEqual(conversionMeta.field_order.slice(2, 7), ["source_receipt", "company", "column_break_header", "posting_date", "target_currency"]);
});

test("Balance layout hides legacy header target fields and keeps the destination Grid editable", () => {
	const frm = balanceForm();
	spBalanceForm.applyLayout(frm);
	for (const fieldname of ["conversion_amount", "target_rate", "target_amount", "target_party_type", "target_party", "target_account"]) {
		assert.equal(frm.tableProperties[`${fieldname}:hidden`], 1, fieldname);
	}
	assert.equal(frm.tableProperties["balance_targets:read_only"], 0);
	assert.equal(frm.tableProperties["balance_targets:cannot_add_rows"], false);
	assert.equal(frm.tableProperties["balance_targets:cannot_delete_rows"], false);
	assert.equal(frm.tableProperties["legs:read_only"], 1);
	assert.equal(frm.tableProperties["legs:hidden"], 1, "audit Legs stay hidden in a Balance draft");
	assert.equal(frm.tableProperties["balance_total_amount:hidden"], 0);
	frm.doc.docstatus = 1;
	spBalanceForm.applyLayout(frm);
	assert.equal(frm.tableProperties["balance_targets:read_only"], 1);
	assert.equal(frm.tableProperties["legs:hidden"], 0, "audit Legs are visible after submit");
});

test("the list shows mode, source Receipt, date, currency, source Party and amount with contextual mode labels", () => {
	const columns = conversionMeta.field_order.filter((name) => field(conversionMeta, name)?.in_list_view);
	assert.deepEqual(columns, ["conversion_mode", "source_receipt", "posting_date", "target_currency", "source_party", "conversion_amount"]);
	const csv = read(path.join(__dirname, "..", "..", "translations", "fa.csv"));
	assert.match(csv, /^SmartProcess Receipt Conversion,تبدیل ارز,$/m);
	assert.match(csv, /^Receipt,از سند,SmartProcess Receipt Conversion$/m);
	assert.match(csv, /^Balance,از مانده حساب,SmartProcess Receipt Conversion$/m);
	assert.doesNotMatch(csv, /^Receipt,از سند,$/m);

	const contexts = [];
	globalThis.__ = (text, args, context) => (contexts.push(context), { Balance: "از مانده حساب" }[text] || text);
	require(path.join(CONVERSION_DIR, "smartprocess_receipt_conversion_list.js"));
	assert.equal(frappe.listview_settings["SmartProcess Receipt Conversion"].formatters.conversion_mode("Balance"), "از مانده حساب");
	assert.deepEqual(contexts, ["SmartProcess Receipt Conversion"]);
	delete globalThis.__;
});

test("conversion list resolves titles by type, preserves party IDs and falls back for hidden names", async () => {
	const settings = frappe.listview_settings["SmartProcess Receipt Conversion"];
	assert.ok(settings.add_fields.includes("source_party_type"));
	const rows = ["Customer", "Supplier", "SmartProcess Financial Intermediary", "Customer", "Employee"].map((type, i) => ({
		name: "SX-" + i, source_party_type: type, source_party: "001",
	}));
	const cells = rows.map(row => ({ dataset: { spPartyRow: row.name }, textContent: "001" }));
	const list = {data: rows, $result: { find: () => ({each: fn => cells.forEach(cell => fn.call(cell))}) }};
	const previous = {xcall: frappe.xcall, get_meta: frappe.get_meta, ...frappe.model};
	const requests = [];
	try {
		frappe.model.can_read = type => type !== "Employee";
		frappe.model.with_doctype = async () => {};
		frappe.get_meta = type => ({ title_field: type === "Customer" ? "customer_name" : type === "SmartProcess Financial Intermediary" ? "intermediary_name" : "supplier_name" });
		frappe.xcall = async (method, args) => {
			requests.push(args.doctype);
			assert.equal(method, "frappe.client.get_list");
			assert.deepEqual(args.filters.name, ["in", ["001"]]);
			return [{ name: "001", [args.fields[1]]: args.doctype + " <title>" }];
		};
		await settings.refresh(list);
		assert.deepEqual(requests.sort(), ["Customer", "SmartProcess Financial Intermediary", "Supplier"]);
		assert.deepEqual(cells.map(cell => cell.textContent), ["Customer <title>", "Supplier <title>", "SmartProcess Financial Intermediary <title>", "Customer <title>", "001"]);
		const html = settings.formatters.source_party("001", {}, rows[0]);
		assert.match(html, /source_party,=,001/);
		assert.match(html, /Customer &lt;title/);
		assert.equal(settings.formatters.source_party("", {}, {}), "");
	} finally {
		frappe.xcall = previous.xcall;
		frappe.get_meta = previous.get_meta;
		frappe.model.can_read = previous.can_read;
		frappe.model.with_doctype = previous.with_doctype;
	}
});

test("conversion list exposes the standard docstatus filter and sort option", () => {
	const previous = globalThis.__;
	globalThis.__ = (text) => text;
	try {
		const settings = frappe.listview_settings["SmartProcess Receipt Conversion"];
		const [status] = settings.custom_filter_configs();
		assert.equal(status.fieldname, "docstatus");
		assert.deepEqual(status.options.map((option) => option.value), ["0", "1", "2"]);
		assert.deepEqual(status.options.map((option) => option.label), ["پیش‌نویس", "ثبت‌شده", "لغوشده"]);
		const sort_selector = { args: { options: [] }, labels: {} };
		settings.onload({ sort_selector });
		assert.equal(sort_selector.args.options[0].fieldname, "docstatus");
		assert.equal(sort_selector.args.options[0].label, "وضعیت سند");
	} finally {
		if (previous === undefined) delete globalThis.__;
		else globalThis.__ = previous;
	}
});

test("Balance summary comes from the server, keeps balance and maximum apart and prefills only an empty target", async () => {
	const frm = balanceForm();
	responses.get_balance_summary = SUMMARY;
	await spBalanceForm.loadSummary(frm);
	assert.deepEqual(calls.xcall.at(-1).args, {
		company: "SP",
		source_party_type: "Customer",
		source_party: "CUST-1",
		source_account: "Debtors - SP",
		posting_date: null,
		target_currency: "USD",
	});
	assert.deepEqual([frm.doc.as_of_balance, frm.doc.max_convertible, frm.doc.balance_side], [150000000, 100000000, "Credit"]);
	assert.equal(frm.tableProperties["max_convertible:description"], spBalanceForm.MESSAGES.partial);
	assert.equal(frm.doc.balance_targets[0].target_account, "Debtors USD - SP");
	assert.equal(frm.doc.balance_targets[0].target_party, "CUST-USD");
	frm.doc.balance_targets[0].target_account = "My USD - SP";
	frm.doc.balance_targets[0].target_party = "";
	await spBalanceForm.loadSummary(frm);
	assert.equal(frm.doc.balance_targets[0].target_account, "My USD - SP", "a user target is never replaced");
});

test("Repeated Balance summaries never append a destination to an existing conversion", async () => {
	const row = targetRow({ conversion_amount: 1640000000, target_rate: 2679999.346341, target_amount: 611.94, target_party: "CUST-USD", target_account: "Debtors USD - SP" });
	const frm = balanceForm({ balance_targets: [row], off_balance_conversion: 1 });
	const original = { ...row };
	responses.get_balance_summary = SUMMARY;
	for (let i = 0; i < 4; i++) {
		await spBalanceForm.loadSummary(frm);
		assert.equal(frm.doc.balance_targets.length, 1);
		assert.deepEqual(row, original);
	}
});

test("Balance suggestions do not fill a partially entered or manually added destination", async () => {
	const partial = targetRow({ conversion_amount: 100, target_rate: 0, target_party: "", target_account: "" });
	const frm = balanceForm({ balance_targets: [partial] });
	responses.get_balance_summary = SUMMARY;
	await spBalanceForm.loadSummary(frm);
	assert.equal(frm.doc.balance_targets.length, 1);
	assert.equal(partial.target_account, "");
	const blank = targetRow({ target_party: "", target_account: "", conversion_amount: 0, target_rate: 0, target_amount: 0 });
	frm.doc.balance_targets.push(blank);
	await spBalanceForm.loadSummary(frm);
	assert.equal(frm.doc.balance_targets.length, 2);
	assert.equal(blank.target_account, "");
});

test("Balance summary errors are shown on the source and a stale answer is dropped", async () => {
	const frm = balanceForm();
	responses.get_balance_summary = { error: "Source Account must be in the Company currency IRR." };
	await spBalanceForm.loadSummary(frm);
	assert.deepEqual([frm.doc.as_of_balance ?? null, frm.doc.max_convertible ?? null], [null, null]);
	assert.match(frm.tableProperties["source_account:description"], /Company currency/);
	let release;
	responses.get_balance_summary = () => new Promise((resolve) => (release = resolve));
	const first = spBalanceForm.loadSummary(frm);
	responses.get_balance_summary = { ...SUMMARY, max_convertible: "150000000", suggestion: null };
	await spBalanceForm.loadSummary(frm);
	release({ ...SUMMARY, max_convertible: "1" });
	await first;
	assert.equal(frm.doc.max_convertible, 150000000);
	assert.equal(frm.tableProperties["max_convertible:description"], "", "equal balance and maximum: no note");
});

test("a Party default currency fills only an empty Balance Target Currency and never the rate", async () => {
	globalThis.__ = (text, args) => text.replace(/\{(\d+)\}/g, (_match, index) => args[index]);
	try {
		responses.get_party_suggested_currency = "USD";
		responses.get_receipt_party_account_suggestion = "Debtors USD - SP";
		const fr = balanceForm({ target_currency: "", source_party_type: "SmartProcess Financial Intermediary" });
		fr.doc.balance_targets = [targetRow({ target_party_type: "SmartProcess Financial Intermediary", target_party: "FI-USD", target_rate: 0, target_account: "" })];
		spConversionForm.state(fr).companyCurrency = "IRR";
		await spBalanceForm.targetPartyChanged(fr, LEG, fr.doc.balance_targets[0].name);
		const call = calls.xcall.find((entry) => entry.method.endsWith("get_party_suggested_currency"));
		assert.deepEqual(call.args, { party_type: "SmartProcess Financial Intermediary", party: "FI-USD", company: "SP" });
		assert.deepEqual([fr.doc.target_currency, fr.doc.balance_targets[0].target_account, fr.doc.balance_targets[0].target_rate], ["USD", "Debtors USD - SP", 0]);
		assert.equal(fr.doc.source_account, "Debtors - SP", "the source side never changes");

		reset();
		responses.get_party_suggested_currency = "USD";
		responses.get_receipt_party_account_suggestion = null;
		const chosen = balanceForm({ target_currency: "EUR" });
		chosen.doc.balance_targets = [targetRow({ target_party_type: "SmartProcess Financial Intermediary", target_party: "FI-USD", target_account: "" })];
		spConversionForm.state(chosen).companyCurrency = "IRR";
		await spBalanceForm.targetPartyChanged(chosen, LEG, chosen.doc.balance_targets[0].name);
		assert.equal(chosen.doc.target_currency, "EUR", "a chosen currency is kept");
		assert.match(calls.alerts.at(-1).message, /USD.*EUR/);

		for (const suggestion of [null, "IRR"]) {
			reset();
			responses.get_party_suggested_currency = suggestion;
			const empty = balanceForm({ target_currency: "" });
			empty.doc.balance_targets = [targetRow({ target_party_type: "Customer", target_party: "CUST-1", target_account: "" })];
			spConversionForm.state(empty).companyCurrency = "IRR";
			await spBalanceForm.targetPartyChanged(empty, LEG, empty.doc.balance_targets[0].name);
			assert.equal(empty.doc.target_currency, "", "no default currency, or the source currency: nothing is filled");
			assert.equal(calls.alerts.length, 0);
		}

		reset();
		const prefilling = balanceForm({ target_currency: "" });
		prefilling.doc.balance_targets = [targetRow({ target_party: "FI-USD", target_party_type: "SmartProcess Financial Intermediary", target_account: "" })];
		spBalanceForm.state(prefilling).prefilling = true;
		await spBalanceForm.targetPartyChanged(prefilling, LEG, prefilling.doc.balance_targets[0].name);
		assert.equal(calls.xcall.length, 0, "a server prefill asks nothing");
	} finally {
		delete globalThis.__;
	}
});

test("off-balance کل مانده fills the selected destination and sets destination nature", async () => {
	responses.get_balance_summary = { ...SUMMARY, suggestion: null };
	const frm = balanceForm({ off_balance_conversion: 1, as_of_balance: 150000000, max_convertible: 0, balance_side: "Credit" });
	frm.doc.balance_targets = [targetRow({ target_rate: 1500000 })];
	await spBalanceForm.fillMax(frm);
	assert.equal(Number(frm.doc.balance_targets[0].conversion_amount), 150000000);
	assert.equal(frm.doc.off_balance_side, "Credit");
	assert.equal(Number(frm.doc.balance_targets[0].target_amount), 1111.11);
	const empty = balanceForm({ off_balance_conversion: 1, as_of_balance: 0, max_convertible: 0 });
	empty.doc.balance_targets = [targetRow({ target_rate: 1500000 })];
	responses.get_balance_summary = { company_currency: "IRR", as_of_balance: "0", balance_side: "", max_convertible: "0" };
	await spBalanceForm.fillMax(empty);
	assert.equal(Number(empty.doc.balance_targets[0].conversion_amount), 0);
});

test("کل مانده uses max_convertible, subtracts other targets and does not bypass the server cap", async () => {
	responses.get_balance_summary = { ...SUMMARY, suggestion: null };
	const frm = balanceForm({ as_of_balance: 150000000, max_convertible: 100000000, balance_side: "Credit" });
	frm.doc.balance_targets = [targetRow({ target_rate: 90000 }), targetRow({ conversion_amount: 40000000, target_rate: 90000 })];
	frm.fields_dict.balance_targets = { grid: { get_selected_children: () => [frm.doc.balance_targets[0]] } };
	await spBalanceForm.fillMax(frm);
	assert.equal(Number(frm.doc.balance_targets[0].conversion_amount), 60000000);
	assert.match(calls.alerts.at(-1).message, /سقف معتبر سرور/);
	const submitted = balanceForm({ docstatus: 1, as_of_balance: 5, max_convertible: 5 });
	submitted.doc.balance_targets = [targetRow({ conversion_amount: 1, target_rate: 90000 })];
	await spBalanceForm.fillMax(submitted);
	assert.equal(Number(submitted.doc.balance_targets[0].conversion_amount), 1);
});

test("the Balance Target Amount is a row server preview and the rate is never written", async () => {
	const frm = balanceForm();
	frm.doc.balance_targets = [targetRow({ conversion_amount: 100000000, target_rate: 90000 })];
	await spBalanceForm.preview(frm);
	const call = calls.xcall.at(-1);
	assert.ok(call.method.endsWith("receipt_conversion_api.preview_target_amounts"));
	assert.deepEqual(call.args.legs, [{ name: frm.doc.balance_targets[0].name, conversion_amount: 100000000, target_rate: 90000 }]);
	assert.deepEqual([frm.doc.balance_targets[0].target_amount, frm.doc.balance_targets[0].target_rate], [1111.11, 90000]);
	frm.doc.balance_targets[0].target_rate = 0;
	await spBalanceForm.preview(frm);
	assert.match(calls.alerts.at(-1).message, /نرخ باید بزرگ‌تر از صفر/);
	assert.equal(Number(frm.doc.balance_targets[0].target_amount), 1111.11, "an invalid rate does not overwrite the last valid amount");
});

test("Balance refresh computes missing amounts without touching valid destinations or submitted docs", async () => {
	const missing = targetRow({ conversion_amount: 100000000, target_rate: 90000, target_amount: 0 });
	const valid = targetRow({ conversion_amount: 100000000, target_rate: 90000, target_amount: 1234 });
	const frm = balanceForm({ balance_targets: [missing, valid] });
	await spBalanceForm.refresh(frm);
	assert.equal(missing.target_amount, 1111.11);
	assert.equal(valid.target_amount, 1234);
	assert.equal(missing.target_rate, 90000);
	assert.equal(frm.doc.balance_targets.length, 2);
	const count = calls.xcall.length;
	frm.doc.docstatus = 1;
	await spBalanceForm.refresh(frm);
	assert.equal(calls.xcall.length, count);
});

test("Receipt-mode legs never load for a Balance Conversion", async () => {
	const frm = balanceForm();
	responses.get_company_currency = "IRR";
	responses.get_balance_summary = { ...SUMMARY, suggestion: null };
	await spConversionForm.refresh(frm);
	await spBalanceForm.refresh(frm);
	assert.ok(!calls.xcall.some((call) => call.method.endsWith("get_conversion_legs")));
	assert.equal(frm.tableProperties["legs:read_only"], 1);
	assert.equal(frm.tableProperties["legs:label"], spBalanceForm.MESSAGES.legsLabel);
	assert.deepEqual(frm.tableProperties["conversion_mode:options"].map((option) => option.label), ["از سند", "از مانده حساب"]);
});

test("Receipt mode has separate Payer and Receiver tables before the stored legs table", () => {
	const order = conversionMeta.field_order;
	const at = (fieldname) => order.indexOf(fieldname);
	assert.ok(at("payer_conversion_section") < at("receiver_conversion_section"));
	assert.ok(at("receiver_rows") < at("legs_section"));
	assert.deepEqual(
		["payer_conversion_section", "receiver_conversion_section"].map((fieldname) => field(conversionMeta, fieldname).label),
		["تبدیل پرداخت‌کنندگان", "تبدیل دریافت‌کنندگان"],
	);
	for (const fieldname of ["payer_conversion_section", "receiver_conversion_section"]) {
		assert.ok(field(conversionMeta, fieldname).depends_on, fieldname);
	}
	assert.equal(field(conversionMeta, "payer_rows").fieldtype, "Table");
	assert.equal(field(conversionMeta, "receiver_rows").fieldtype, "Table");
	assert.equal(field(conversionMeta, "payer_rows").options, LEG);
	assert.equal(field(conversionMeta, "receiver_rows").options, LEG);
});

test("standard Link queries: submitted Receipts, target-currency Accounts, Party independent of the source", () => {
	const queries = {};
	const frm = form({ target_currency: "USD" });
	frm.set_query = (fieldname, table, fn) => (queries[fieldname] = typeof table === "function" ? table : fn);
	spConversionForm.setup(frm);
	assert.equal(field(conversionMeta, "source_receipt").fieldtype, "Link");
	assert.equal(field(conversionMeta, "source_receipt").options, "SmartProcess Accounting Document");
	assert.deepEqual(queries.source_receipt().filters, { operation_type: ["in", ["Receipt", "Payment", "Transfer"]], docstatus: 1 });
	assert.match(read(path.join(CONVERSION_DIR, "smartprocess_receipt_conversion.js")), /source_receipt\(frm\)\s*\{\s*return spConversionForm\.receiptChanged\(frm\);/);
	const row = { doctype: LEG, name: "leg-q", ...serverLeg("Payer"), target_party_type: "Supplier", target_party: "SUP-7" };
	docs.set(row.name, row);
	const account = queries.target_account(frm.doc, LEG, row.name).filters;
	assert.deepEqual(account, { company: "SP", disabled: 0, is_group: 0, account_currency: "USD", account_type: "Payable" });
	const party = queries.target_party(frm.doc, LEG, row.name);
	assert.deepEqual(party.filters, { party_type: "Supplier", company: "SP", currency: "USD" });
	assert.ok(!JSON.stringify([account, party]).includes(row.source_party));
});

test("a mixed Receipt shows one passive note that foreign-currency sides are left out", async () => {
	const frm = form({ target_currency: "USD" });
	responses.get_conversion_legs = { legs: [serverLeg("Receiver")], titles: {}, foreign_sides: 1 };
	await spConversionForm.receiptChanged(frm);
	await settle();
	assert.equal(frm.tableProperties["source_receipt:description"], spConversionForm.MESSAGES.foreignSides);
	assert.match(spConversionForm.MESSAGES.foreignSides, /فقط ردیف‌های با ارز پایه شرکت/);
	assert.deepEqual([calls.confirm.length, calls.alerts.length], [0, 0]);
	responses.get_conversion_legs = () => ({ legs: [serverLeg("Receiver"), serverLeg("Payer")], titles: {}, foreign_sides: 0 });
	await spConversionForm.receiptChanged(frm);
	await settle();
	assert.equal(frm.tableProperties["source_receipt:description"], "");
});

test("the Workspace and sidebar open the Receipt Conversion as «تبدیل ارز»", () => {
	const workspace = JSON.parse(read(path.join(__dirname, "..", "workspace", "smartprocess_accounting", "smartprocess_accounting.json")));
	const links = workspace.links.filter((link) => link.type === "Link");
	assert.deepEqual(
		links.filter((link) => link.label === "تبدیل ارز").map((link) => [link.link_type, link.link_to]),
		[["DocType", "SmartProcess Receipt Conversion"]],
	);
	assert.ok(!links.some((link) => link.link_to === "SmartProcess Currency Conversion"));
	const sidebar = JSON.parse(read(path.join(__dirname, "..", "sidebar", "smartprocess_accounting", "smartprocess_accounting.json")));
	assert.deepEqual(
		sidebar.items.filter((row) => row.label === "تبدیل ارز").map((row) => [row.link_type, row.link_to]),
		[["DocType", "SmartProcess Receipt Conversion"]],
	);
	assert.ok(!sidebar.items.some((row) => row.link_to === "SmartProcess Currency Conversion"));
});

test("choosing a Receipt directly loads its rows once the target currency is known", async () => {
	const frm = form({ source_receipt: "", target_currency: "USD" });
	frm.doc.source_receipt = "SP-REC-2";
	await spConversionForm.receiptChanged(frm);
	await settle();
	assert.deepEqual(calls.xcall[0].args, { source_receipt: "SP-REC-2", target_currency: "USD" });
	assert.equal(frm.doc.legs.length, 2);
	assert.equal(calls.confirm.length, 0);
	const empty = form({ source_receipt: "" });
	await spConversionForm.receiptChanged(empty);
	assert.ok(!calls.xcall.some((call) => call.args?.source_receipt === "SP-REC-1"));
});

test("a prefilled new Conversion loads summary and rows before target currency while target currency and rate stay user inputs", async () => {
	const frm = form({ __islocal: 1, target_currency: "" });
	responses.get_conversion_legs = {
		legs: [serverLeg("Receiver", { target_currency: null }), serverLeg("Payer", { target_currency: null, target_party_type: "Customer" })],
		summary: [{ source_side: "Receiver", source_party: null, source_party_title: null, source_account: "Bank - SP", source_currency: "IRR", source_posting: "SP-POST-1", pair_index: 1, original_amount: "100000000", already_converted: "0", remaining_amount: "100000000", eligible: true, reason: null }],
		titles: { Customer: { "CUST-1": "مشتری یک" } },
	};
	await spConversionForm.refresh(frm);
	await settle();
	assert.deepEqual(calls.xcall.find((call) => call.method.endsWith("get_conversion_legs")).args, {
		source_receipt: "SP-REC-1",
		target_currency: null,
	});
	assert.equal(frm.doc.target_currency, "");
	assert.equal(frm.doc.legs.length, 2);
	assert.ok(frm.doc.legs.every((row) => row.target_currency === "" && row.target_rate === undefined));
	assert.equal(spConversionForm.state(frm).sourceSummary.length, 1);
});

test("a new Receipt replaces every row and target input from the previous one", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	Object.assign(frm.doc.legs[1], { conversion_amount: 5, target_rate: 90000, target_party: "CUST-9" });
	responses.get_conversion_legs = { legs: [serverLeg("Receiver", { source_pair: "pair-2", remaining_amount: "0" })], titles: {} };
	frm.doc.source_receipt = "SP-REC-2";
	await spConversionForm.receiptChanged(frm);
	await settle();
	assert.deepEqual(frm.doc.legs.map((leg) => [leg.source_pair, leg.conversion_amount, leg.target_party]), [["pair-2", 0, undefined]]);
	assert.equal(calls.confirm.length, 0);
});

test("an ineligible Receipt shows the server message inline and loads no rows", async () => {
	const frm = form({ target_currency: "USD" });
	responses.get_conversion_legs = { error: "رسید SP-REC-1 سمتی به ارز پایه شرکت (IRR) برای تبدیل ندارد.", legs: [], titles: {} };
	await spConversionForm.receiptChanged(frm);
	await settle();
	assert.deepEqual(frm.doc.legs, []);
	assert.match(frm.tableProperties["source_receipt:description"], /سمتی به ارز پایه/);
	assert.equal(calls.confirm.length, 0);
	assert.equal(calls.alerts.length, 0);
	responses.get_conversion_legs = () => ({ legs: [serverLeg("Receiver")], titles: {} });
	await spConversionForm.receiptChanged(frm);
	await settle();
	assert.equal(frm.tableProperties["source_receipt:description"], "");
});

test("the Conversion adopts the Company of the chosen Receipt", async () => {
	const frm = form({ target_currency: "USD" });
	responses.get_company_currency = "IRR";
	responses.get_conversion_legs = { company: "SP-2", legs: [serverLeg("Receiver")], titles: {} };
	await spConversionForm.receiptChanged(frm);
	await settle();
	assert.equal(frm.doc.company, "SP-2");
});

test("targets are independent: no source Party is copied and accounts follow the target currency", async () => {
	const frm = form();
	responses.get_conversion_legs = { legs: [serverLeg("Receiver"), serverLeg("Payer")], titles: {} };
	await selectCurrency(frm, "USD");
	const payer = frm.doc.legs[1];
	assert.equal(payer.source_party, "CUST-1");
	assert.equal(payer.target_party_type, "Customer");
	assert.equal(payer.target_party, undefined);
	assert.equal(payer.target_account, undefined);
	assert.equal(spConversionLegs.accountFilters("SP", "USD", "Supplier", "SUP-7").account_currency, "USD");
	assert.equal(spConversionLegs.accountFilters("SP", "USD", "Supplier", "SUP-7").account_type, "Payable");
});

test("typing in the side grids never asks for a confirmation", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const row = frm.doc.legs[1];
	for (const value of [1, 12, 123]) {
		row.conversion_amount = value;
		spConversionForm.amountChanged(frm, LEG, row.name);
		row.target_rate = value * 10;
		spConversionForm.rateChanged(frm, LEG, row.name);
	}
	await settle();
	assert.equal(calls.confirm.length, 0);
	assert.equal(calls.alerts.length, 0);
});

async function loadedForm(values = {}) {
	const frm = form({ target_currency: "USD", ...values });
	await spConversionForm.receiptChanged(frm);
	await settle();
	return frm;
}

const rates = (frm) => frm.doc.legs.map((leg) => leg.target_rate);

function withDocfields(run) {
	const docfields = {};
	const original = frappe.meta.get_docfield;
	frappe.meta.get_docfield = (doctype, fieldname, name) => (docfields[`${fieldname}:${name}`] ||= { fieldname });
	try {
		return run(docfields);
	} finally {
		frappe.meta.get_docfield = original;
	}
}

test("the common-rate option and field exist only in Receipt mode", () => {
	const check = field(conversionMeta, "use_common_rate");
	const rate = field(conversionMeta, "common_target_rate");
	assert.deepEqual([check.fieldtype, check.label, check.default], ["Check", "نرخ ارز یکسان", "0"]);
	assert.deepEqual([rate.fieldtype, rate.label, rate.precision], ["Float", "نرخ ارز مشترک", field(legMeta, "target_rate").precision]);
	assert.equal(check.depends_on, "eval:doc.conversion_mode!=='Balance'");
	assert.equal(rate.depends_on, "eval:doc.conversion_mode!=='Balance' && doc.use_common_rate");
	assert.equal(rate.mandatory_depends_on, rate.depends_on);
	const order = conversionMeta.field_order;
	assert.deepEqual(order.slice(order.indexOf("target_currency"), order.indexOf("target_currency") + 3), ["target_currency", "use_common_rate", "common_target_rate"]);
	assert.equal(spCommonRate.isOn({ conversion_mode: "Receipt", use_common_rate: 1 }), true);
	assert.equal(spCommonRate.isOn({ conversion_mode: "Balance", use_common_rate: 1 }), false);
	assert.equal(spCommonRate.isOn({ conversion_mode: "Receipt", use_common_rate: 0 }), false);
});

test("turning the option on prefills only a rate every filled row already shares", async () => {
	const same = await loadedForm();
	same.doc.legs[0].target_rate = 15000;
	same.doc.use_common_rate = 1;
	await spCommonRate.toggled(same);
	assert.equal(same.doc.common_target_rate, 15000);
	assert.deepEqual(rates(same), [15000, 15000]);
	const mixed = await loadedForm();
	Object.assign(mixed.doc.legs[0], { target_rate: 15000 });
	Object.assign(mixed.doc.legs[1], { target_rate: 16000 });
	mixed.doc.use_common_rate = 1;
	await spCommonRate.toggled(mixed);
	assert.equal(mixed.doc.common_target_rate ?? null, null);
	assert.deepEqual(rates(mixed), [15000, 16000]);
	const empty = await loadedForm();
	empty.doc.use_common_rate = 1;
	await spCommonRate.toggled(empty);
	assert.equal(empty.doc.common_target_rate ?? null, null);
	assert.deepEqual(rates(empty), [undefined, undefined]);
	assert.equal(calls.confirm.length, 0);
});

test("a common rate goes to every Receiver and Payer row and refreshes amounts through the server", async () => {
	const frm = await loadedForm({ use_common_rate: 1 });
	Object.assign(frm.doc.legs[0], { conversion_amount: 5000000, target_party: "" });
	Object.assign(frm.doc.legs[1], { conversion_amount: 500000, target_party_type: "Customer", target_party: "CUST-9" });
	calls.xcall = [];
	await frm.set_value("common_target_rate", 15000);
	await settle();
	assert.deepEqual(rates(frm), [15000, 15000]);
	assert.deepEqual(frm.doc.legs.map((leg) => leg.conversion_amount), [5000000, 500000]);
	assert.deepEqual(frm.doc.legs.map((leg) => leg.target_party), ["", "CUST-9"]);
	const preview = calls.xcall.find((call) => call.method.endsWith("preview_target_amounts"));
	assert.deepEqual(preview.args.legs.map((leg) => leg.target_rate), [15000, 15000]);
	assert.deepEqual(frm.doc.legs.map((leg) => leg.target_amount), [1111.11, 1111.11]);
	await frm.set_value("common_target_rate", 16000);
	assert.deepEqual(rates(frm), [16000, 16000]);
	await frm.set_value("common_target_rate", 0);
	assert.deepEqual(rates(frm), [16000, 16000], "an empty or zero common rate changes no row");
});

test("row rates are read-only only while the option is on; off keeps every rate", async () => {
	const frm = await loadedForm({ use_common_rate: 1 });
	await frm.set_value("common_target_rate", 15000);
	withDocfields((docfields) => {
		spCommonRate.lockRows(frm);
		const names = [frm.docname, ...frm.doc.legs.map((leg) => leg.name)];
		assert.deepEqual(names.map((name) => docfields[`target_rate:${name}`].read_only), [1, 1, 1]);
		frm.doc.use_common_rate = 0;
		spCommonRate.lockRows(frm);
		assert.deepEqual(names.map((name) => docfields[`target_rate:${name}`].read_only), [0, 0, 0]);
	});
	await spCommonRate.toggled(frm);
	assert.equal(frm.doc.common_target_rate, null);
	assert.deepEqual(rates(frm), [15000, 15000]);
	frm.doc.legs[1].target_rate = 17000;
	spConversionForm.rateChanged(frm, LEG, frm.doc.legs[1].name);
	await settle();
	assert.deepEqual(rates(frm), [15000, 17000]);
});

test("common rate locks row rates on toggle/refresh and preview uses the header rate", async () => {
	reset();
	const docfields = {};
	const original = frappe.meta.get_docfield;
	frappe.meta.get_docfield = (doctype, fieldname, name) => (docfields[`${fieldname}:${name}`] ||= { fieldname });
	try {
		const frm = await loadedForm({ use_common_rate: 1 });
		await frm.set_value("common_target_rate", 15000);
		const names = () => [frm.docname, ...frm.doc.legs.map((leg) => leg.name)];
		assert.deepEqual(names().map((name) => docfields[`target_rate:${name}`].read_only), [1, 1, 1]);
		frm.doc.legs[1].target_rate = 100;
		calls.xcall = [];
		await spConversionForm.preview(frm);
		const preview = calls.xcall.find((call) => call.method.endsWith("preview_target_amounts"));
		assert.deepEqual(preview.args.legs.map((leg) => leg.target_rate), [15000, 15000]);
		assert.deepEqual(frm.doc.legs.map((leg) => leg.target_rate), [15000, 15000]);
		const added = frm.add_child("payer_rows", { source_side: "Payer", target_party_type: "Customer", target_party: "CUST-1" });
		await spConversionForm.rowAdded(frm, LEG, added.name, "payer_rows", "Payer");
		assert.equal(docfields[`target_rate:${added.name}`].read_only, 1);
		assert.equal(added.target_rate, 15000);
		frm.doc.use_common_rate = 0;
		await spCommonRate.toggled(frm);
		assert.deepEqual(names().map((name) => docfields[`target_rate:${name}`].read_only), [0, 0, 0, 0]);
	} finally {
		frappe.meta.get_docfield = original;
	}
});

test("a Balance Conversion never locks or fills row rates", async () => {
	const frm = balanceForm();
	frm.doc.use_common_rate = 1;
	frm.doc.common_target_rate = 15000;
	withDocfields((docfields) => {
		spCommonRate.lockRows(frm);
		assert.ok(!docfields[`target_rate:${frm.docname}`].read_only);
	});
	await spCommonRate.apply(frm);
	assert.ok(!calls.setValue.some((call) => call.fieldname === "target_rate"));
});

test("a target currency change clears the common rate with the row rates; the first choice keeps it", async () => {
	const frm = form({ use_common_rate: 1, common_target_rate: 15000 });
	await selectCurrency(frm, "USD");
	assert.equal(frm.doc.common_target_rate, 15000);
	assert.deepEqual(rates(frm), [15000, 15000]);
	await selectCurrency(frm, "EUR");
	assert.equal(calls.confirm.length, 1);
	assert.equal(frm.doc.common_target_rate, null);
	assert.deepEqual(rates(frm), [null, null]);
});

test("a new Receipt keeps a valid common rate and applies it to the new rows", async () => {
	const frm = await loadedForm({ use_common_rate: 1 });
	await frm.set_value("common_target_rate", 15000);
	frm.doc.source_receipt = "SP-REC-2";
	await spConversionForm.receiptChanged(frm);
	await settle();
	assert.equal(frm.doc.common_target_rate, 15000);
	assert.deepEqual(rates(frm), [15000, 15000]);
});

function liveControl(fieldname, fieldtype = "Float") {
	const listeners = [];
	const element = {
		value: "",
		selectionStart: null,
		addEventListener: (type, handler) => listeners.push(handler),
		setSelectionRange(start) {
			this.selectionStart = start;
		},
	};
	return {
		element,
		type(text) {
			element.value = text;
			element.selectionStart = text.length;
			listeners.forEach((handler) => handler());
			return element.value;
		},
		control: {
			df: { fieldtype, fieldname, precision: "12" },
			value: null,
			format_for_input: (value) => (value === 15000 ? "15,000.000000000000" : String(value ?? "")),
			parse: (value) => value,
			set_formatted_input() {},
			$input: { get: () => element },
		},
	};
}

test("Conversion inputs group thousands live through the shared Receipt helper; raw values stay unchanged", () => {
	const numeric = require(path.join(__dirname, "..", "..", "public", "js", "smartprocess_numeric.js"));
	const previous = { app: window.smartprocessAccounting, format: globalThis.get_number_format, info: globalThis.get_number_format_info };
	window.smartprocessAccounting = { numeric };
	globalThis.get_number_format = () => "#,###.##";
	globalThis.get_number_format_info = () => ({ decimal_str: ".", group_sep: "," });
	try {
		const frm = form();
		const state = spConversionForm.state(frm);
		state.numberSettings = { enabled: 1, separator: ",", decimal_str: ".", group_str: "," };
		const typed = {};
		for (const fieldname of spConversionForm.LIVE_FIELDS) {
			const input = liveControl(fieldname);
			spReceiptNumbers.prepare(frm, input.control, spConversionForm.numberOptions(frm));
			typed[fieldname] = [input.type("15000"), input.type("1500000"), input.type("92000"), input.type("1500000.25"), input.type("-1500")];
			assert.equal(input.control.parse("1,500,000.25"), "1500000.25", "the parsed model value has no separators");
		}
		for (const values of Object.values(typed)) {
			assert.deepEqual(values, ["15,000", "1,500,000", "92,000", "1,500,000.25", "-1,500"]);
		}
		const amount = liveControl("target_amount", "Currency");
		spReceiptNumbers.prepare(frm, amount.control, spConversionForm.numberOptions(frm));
		assert.equal(amount.type("15000"), "15000", "a calculated field gets no live grouping");
		frappe.boot = { smartprocess_accounting: { hide_insignificant_trailing_zeros: 1 } };
		const compact = liveControl("target_rate");
		spReceiptNumbers.prepare(frm, compact.control, spConversionForm.numberOptions(frm));
		assert.equal(compact.control.format_for_input(15000), "15,000");
		frappe.boot = { smartprocess_accounting: { hide_insignificant_trailing_zeros: 0 } };
		const full = liveControl("target_rate");
		spReceiptNumbers.prepare(frm, full.control, spConversionForm.numberOptions(frm));
		assert.equal(full.control.format_for_input(15000), "15,000.000000000000");
		assert.ok(!calls.xcall.some((call) => call.method.endsWith("get_number_input_settings")), "the Conversion state supplied the settings");
	} finally {
		delete frappe.boot;
		window.smartprocessAccounting = previous.app;
		globalThis.get_number_format = previous.format;
		globalThis.get_number_format_info = previous.info;
	}
});

test("a reopened Receipt-mode Conversion asks the server for the skipped-side note", async () => {
	const frm = form({ target_currency: "USD", legs: [{ doctype: LEG, name: "saved-1", ...serverLeg("Receiver") }] });
	responses.get_company_currency = "IRR";
	responses.get_side_skip_counts = { foreign_sides: 1, expense_sides: 0 };
	await spConversionForm.refresh(frm);
	const call = calls.xcall.find((entry) => entry.method.endsWith("get_side_skip_counts"));
	assert.deepEqual(call.args, { source_receipt: "SP-REC-1" });
	assert.equal(frm.tableProperties["source_receipt:description"], spConversionForm.MESSAGES.foreignSides);
	responses.get_side_skip_counts = { foreign_sides: 0, expense_sides: 1 };
	await spConversionForm.refresh(frm);
	assert.equal(frm.tableProperties["source_receipt:description"], spConversionForm.MESSAGES.expenseSides);
	responses.get_side_skip_counts = { foreign_sides: 1, expense_sides: 1 };
	await spConversionForm.refresh(frm);
	assert.equal(
		frm.tableProperties["source_receipt:description"],
		`${spConversionForm.MESSAGES.foreignSides} ${spConversionForm.MESSAGES.expenseSides}`,
	);
	responses.get_side_skip_counts = { foreign_sides: 0, expense_sides: 0 };
	await spConversionForm.refresh(frm);
	assert.equal(frm.tableProperties["source_receipt:description"], "");
	assert.deepEqual([calls.confirm.length, calls.alerts.length], [0, 0]);
	calls.xcall = [];
	await spConversionForm.refresh(balanceForm());
	assert.ok(!calls.xcall.some((entry) => entry.method.endsWith("get_side_skip_counts")));
});

test("the two side grids carry the Receipt input and the audit legs stay read-only", () => {
	assert.equal(field(conversionMeta, "legs").depends_on, "eval:(doc.conversion_mode==='Balance' && doc.docstatus>0) || (doc.conversion_mode!=='Balance' && doc.docstatus>0 && !(doc.payer_rows||[]).length && !(doc.receiver_rows||[]).length)");
	for (const fieldname of ["payer_conversion_section", "receiver_conversion_section"]) {
		assert.ok(!field(conversionMeta, fieldname).hidden, fieldname);
	}
	for (const fieldname of ["payer_conversion_html", "receiver_conversion_html"]) {
		assert.equal(field(conversionMeta, fieldname), undefined, fieldname);
	}
	for (const fieldname of ["payer_rows", "receiver_rows"]) {
		assert.equal(field(conversionMeta, fieldname).fieldtype, "Table", fieldname);
		assert.equal(field(conversionMeta, fieldname).options, LEG, fieldname);
	}
	for (const fieldname of ["source_side", "source_account", "original_amount", "already_converted", "remaining_amount", "target_amount"]) {
		assert.equal(field(legMeta, fieldname).read_only, 1, fieldname);
	}
	for (const fieldname of ["conversion_amount", "target_rate", "target_account", "target_party", "target_party_type"]) {
		assert.ok(!field(legMeta, fieldname).read_only, fieldname);
	}
});

test("Add Row copies the last source identity and starts with a zero target share", () => {
	const frm = form({ target_currency: "USD" });
	frm.doc.payer_rows = [{ doctype: LEG, name: "leg-1", ...serverLeg("Payer") }];
	const row = { doctype: LEG, name: "leg-2", parent: frm.doc.name };
	docs.set(row.name, row);
	frm.doc.payer_rows.push(row);
	spConversionForm.rowAdded(frm, LEG, row.name, "payer_rows", "Payer");
	assert.equal(row.source_side, "Payer");
	assert.equal(row.source_pair, "pair-1");
	assert.equal(row.source_posting, "SP-POST-1");
	assert.equal(Number(row.conversion_amount), 0);
	assert.equal(row.target_account, "");
	assert.equal(row.target_party, "");
	assert.equal(row.target_currency, "USD");
});

test("Add Row never splits a submitted Conversion or a Balance Conversion", () => {
	const submitted = form({ docstatus: 1 });
	const row = { doctype: LEG, name: "leg-2", parent: submitted.doc.name };
	docs.set(row.name, row);
	submitted.doc.legs = [{ doctype: LEG, name: "leg-1", ...serverLeg("Payer") }, row];
	spConversionForm.legsAdded(submitted, LEG, row.name);
	assert.equal(row.source_side, undefined);
	const balance = form({ conversion_mode: "Balance" });
	const balanceRow = { doctype: LEG, name: "leg-3", parent: balance.doc.name };
	docs.set(balanceRow.name, balanceRow);
	balance.doc.legs = [{ doctype: LEG, name: "leg-1", ...serverLeg("Payer") }, balanceRow];
	spConversionForm.legsAdded(balance, LEG, balanceRow.name);
	assert.equal(balanceRow.source_side, undefined);
});

test("leaving Balance mode restores an editable Receipt grid and preserves both input sets", async () => {
	const frm = form({ conversion_mode: "Balance" });
	await spBalanceForm.refresh(frm);
	assert.equal(frm.tableProperties["legs:read_only"], 1);
	const target = targetRow({ conversion_amount: 10, target_rate: 90000 });
	frm.doc.balance_targets = [target];
	frm.doc.legs = [{ doctype: LEG, name: "leg-1", ...serverLeg("Payer"), conversion_amount: 20 }];
	frm.doc.conversion_mode = "Receipt";
	await spBalanceForm.modeChanged(frm);
	assert.equal(frm.tableProperties["payer_rows:read_only"], 0);
	assert.equal(frm.tableProperties["payer_rows:cannot_add_rows"], false);
	assert.equal(frm.tableProperties["payer_rows:cannot_delete_rows"], false);
	assert.equal(frm.doc.balance_targets.length, 1, "Balance input is not deleted by a mode switch");
	assert.equal(Number(frm.doc.legs[0].conversion_amount), 20, "Receipt input is not deleted by a mode switch");
});

test("a split row added under a common rate starts with that rate", () => {
	const frm = form({ target_currency: "USD", use_common_rate: 1, common_target_rate: 90000 });
	frm.doc.payer_rows = [{ doctype: LEG, name: "leg-1", ...serverLeg("Payer") }];
	const row = { doctype: LEG, name: "leg-2", parent: frm.doc.name };
	docs.set(row.name, row);
	frm.doc.payer_rows.push(row);
	spConversionForm.rowAdded(frm, LEG, row.name, "payer_rows", "Payer");
	assert.equal(Number(row.target_rate), 90000);
});

test("کل مانده on a split row subtracts the other rows of the same source", async () => {
	const frm = form({ target_currency: "USD" });
	const first = { doctype: LEG, name: "leg-1", ...serverLeg("Payer"), conversion_amount: 40000000 };
	const second = { doctype: LEG, name: "leg-2", ...serverLeg("Payer") };
	docs.set(first.name, first);
	docs.set(second.name, second);
	frm.doc.legs = [first, second];
	responses.get_conversion_legs = { legs: [serverLeg("Payer", { remaining_amount: "100000000" })], titles: {} };
	await spConversionForm.fillSource(frm, spConversionLegs.key(second), second.name);
	await settle();
	assert.equal(Number(second.conversion_amount), 60000000);
});

test("Balance totals, remaining and independent row previews are calculated", async () => {
	const frm = balanceForm({ max_convertible: 100000000 });
	const first = targetRow({ conversion_amount: 30000000, target_rate: 90000 });
	const second = targetRow({ conversion_amount: 20000000, target_rate: 92000 });
	frm.doc.balance_targets = [first, second];
	responses.preview_target_amounts = ({ legs }) =>
		Object.fromEntries(legs.map((leg) => [leg.name, Number(leg.conversion_amount) / Number(leg.target_rate)]));
	spBalanceForm.refreshTotals(frm);
	assert.equal(Number(frm.doc.balance_total_amount), 50000000);
	assert.equal(Number(frm.doc.balance_remaining), 50000000);
	await spBalanceForm.preview(frm);
	assert.ok(Number(first.target_amount) > 0);
	assert.ok(Number(second.target_amount) > 0);
	assert.equal(Number(frm.doc.balance_target_total), Number(first.target_amount) + Number(second.target_amount));
});

test("adding a Balance target row sets its currencies and starts at zero", () => {
	const frm = balanceForm({ target_currency: "USD", source_currency: "IRR" });
	const row = targetRow({ name: "new-target", company_currency: "", target_currency: "", target_amount: 9 });
	frm.doc.balance_targets = [row];
	spBalanceForm.targetRowAdded(frm, "SmartProcess Balance Conversion Target", "new-target");
	assert.equal(row.company_currency, "IRR");
	assert.equal(row.target_currency, "USD");
	assert.equal(Number(row.target_amount), 0);
});

test("a legacy v0.8.2 draft seeds one Balance target row from its header", async () => {
	const frm = balanceForm({
		conversion_amount: 100000000,
		target_rate: 90000,
		target_party_type: "Customer",
		target_party: "CUST-1",
		target_account: "Debtors USD - SP",
	});
	await spBalanceForm.refresh(frm);
	assert.equal(frm.doc.balance_targets.length, 1);
	assert.equal(Number(frm.doc.balance_targets[0].conversion_amount), 100000000);
	assert.equal(frm.doc.balance_targets[0].target_account, "Debtors USD - SP");
});

test("a submitted legacy Balance doc renders its stored row without today's balance", async () => {
	const wrapper = { shown: false, htmlText: "", show() { this.shown = true; return this; }, hide() { this.shown = false; return this; }, empty() { this.htmlText = ""; return this; }, html(value) { this.htmlText = value; return this; } };
	const frm = balanceForm({
		docstatus: 1,
		conversion_amount: 100000000,
		target_rate: 90000,
		target_amount: 1111.11,
		target_party_type: "Customer",
		target_party: "CUST-1",
		target_account: "Debtors USD - SP",
	});
	frm.fields_dict.balance_legacy_html = { $wrapper: wrapper };
	spBalanceForm.renderLegacy(frm);
	assert.equal(wrapper.shown, true);
	for (const text of ["100000000", "90000", "1111.11", "Debtors USD - SP"]) {
		assert.ok(wrapper.htmlText.includes(text), text);
	}
});

test("the target Party Type defaults to the source but preserves an explicit destination type", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const receiver = frm.doc.legs.find((leg) => leg.source_side === "Receiver");
	Object.assign(receiver, { source_party_type: "Customer", source_party: "CUST-1", target_party: "CUST-2", target_party_type: "" });
	await spConversionForm.partyChanged(frm, LEG, receiver.name);
	assert.equal(receiver.target_party_type, "Customer");
	const payer = frm.doc.legs.find((leg) => leg.source_side === "Payer");
	Object.assign(payer, { conversion_amount: 1000000, target_rate: 90000, target_party: "FI-3", target_party_type: "SmartProcess Financial Intermediary" });
	await spConversionForm.partyChanged(frm, LEG, payer.name);
	assert.equal(payer.target_party_type, "SmartProcess Financial Intermediary");
	await settle();
});

test("changing destination type clears only dependent destination fields, not amount or rate", async () => {
	const frm = balanceForm();
	const row = targetRow({target_party_type: "SmartProcess Financial Intermediary", target_party: "OLD", target_account: "OLD-ACCOUNT", conversion_amount: 1000000, target_rate: 90000});
	frm.doc.balance_targets = [row];
	await spBalanceForm.targetPartyTypeChanged(frm, LEG, row.name);
	assert.equal(row.target_party_type, "SmartProcess Financial Intermediary");
	assert.equal(row.target_party, "");
	assert.equal(row.target_account, "");
	assert.equal(row.conversion_amount, 1000000);
	assert.equal(row.target_rate, 90000);
	await settle();
});

test("Add Row stays inside the chosen side grid", () => {
	const frm = form({ target_currency: "USD" });
	const receiver = { doctype: LEG, name: "r-1", ...serverLeg("Receiver") };
	docs.set(receiver.name, receiver);
	frm.doc.receiver_rows = [receiver];
	const row = { doctype: LEG, name: "r-2", parent: frm.doc.name };
	docs.set(row.name, row);
	frm.doc.receiver_rows.push(row);
	spConversionForm.rowAdded(frm, LEG, row.name, "receiver_rows", "Receiver");
	assert.equal(row.source_side, "Receiver");
	assert.equal(row.source_pair, receiver.source_pair);
	assert.equal(frm.doc.payer_rows.length, 0);
});

test("the new side preview renders both independent summaries", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const wrap = () => ({ htmlText: "", html(value) { this.htmlText = value; return this; } });
	const payer = wrap();
	const receiver = wrap();
	frm.fields_dict.payer_summary_html = { $wrapper: payer };
	frm.fields_dict.receiver_summary_html = { $wrapper: receiver };
	responses.preview_conversion_sides = {
		amounts: {},
		sides: {
			Payer: { has_rows: true, positive_rows: 1, base_total: "500000000", target_total: "250", weighted_rate: "2000000", balanced: true, issues: [] },
			Receiver: { has_rows: true, positive_rows: 1, base_total: "1000000000", target_total: "400", weighted_rate: "2500000", balanced: false, issues: ["حساب مقصد الزامی است."] },
		},
	};
	await spConversionForm.preview(frm);
	assert.ok(payer.htmlText.includes("500,000,000") || payer.htmlText.includes("500000000"));
	assert.ok(payer.htmlText.includes("متوازن"));
	assert.ok(receiver.htmlText.includes("ناتمام"));
	assert.ok(receiver.htmlText.includes("حساب مقصد الزامی است."));
});

function sourceSummaryWrapper(frm) {
	const wrapper = { htmlText: "", html(value) { this.htmlText = value; return this; } };
	frm.fields_dict.source_summary_html = { $wrapper: wrapper };
	return wrapper;
}

test("the read-only source summary keeps titles, reasons and per-side totals", async () => {
	const frm = form();
	const wrapper = sourceSummaryWrapper(frm);
	spConversionForm.setContext(frm, { summary: [
		{ source_side: "Payer", source_party: "CUST-1", source_party_title: "مشتری یک", source_account: "Debtors - SP", source_currency: "IRR", source_posting: "SP-POST-1", pair_index: 1, original_amount: "100000000", already_converted: "20000000", remaining_amount: "80000000", eligible: true, reason: null },
		{ source_side: "Payer", source_account: "EUR - SP", source_currency: "EUR", pair_index: 2, original_amount: "100", already_converted: "0", remaining_amount: "0", eligible: false },
		{ source_side: "Receiver", source_party: null, source_party_title: null, source_account: "Bank - SP", source_currency: "IRR", pair_index: 2, original_amount: "100000000", already_converted: "0", remaining_amount: "0", eligible: false, reason: "این ردیف قابل تبدیل نیست." },
	] });
	spConversionForm.renderSourceSummary(frm);
	assert.ok(wrapper.htmlText.includes("مشتری یک"));
	assert.ok(wrapper.htmlText.includes("Debtors - SP"));
	assert.ok(wrapper.htmlText.includes("این ردیف قابل تبدیل نیست."));
	assert.ok(wrapper.htmlText.includes("جمع پرداخت‌کننده"));
	assert.ok(wrapper.htmlText.includes("جمع دریافت‌کننده"));
	const tables = wrapper.htmlText.match(/<table\b[\s\S]*?<\/table>/g);
	assert.equal(tables.length, 2);
	assert.ok(tables[0].includes("پرداخت‌کنندگان") && tables[1].includes("دریافت‌کنندگان"));
	assert.ok(tables[0].includes("Debtors - SP") && !tables[1].includes("Debtors - SP"));
	assert.ok(tables[1].includes("Bank - SP") && !tables[0].includes("Bank - SP"));
	assert.ok(tables[0].includes("جمع پرداخت‌کننده (IRR)") && tables[0].includes("جمع پرداخت‌کننده (EUR)"));
	assert.ok(tables[1].includes("جمع دریافت‌کننده (IRR)") && !tables[1].includes("جمع پرداخت‌کننده"));
	assert.deepEqual(tables.map((table) => table.match(/<th>/g).length), [8, 8]);
	assert.doesNotMatch(wrapper.htmlText, /<th>سمت<\/th>|SP-POST-1/);
});

test("refresh clears the old HTML and ignores the earlier draft summary after changing source", async () => {
	const frm = form({ target_currency: "USD", legs: [{ doctype: LEG, name: "saved-1", ...serverLeg("Payer") }] });
	const wrapper = sourceSummaryWrapper(frm);
	wrapper.html("Previous source summary");
	let finishOldRequest;
	let signalOldRequest;
	const oldRequestStarted = new Promise((resolve) => { signalOldRequest = resolve; });
	responses.get_conversion_legs = ({ source_receipt }) => {
		if (source_receipt === "SP-REC-1") {
			return new Promise((resolve) => {
				finishOldRequest = resolve;
				signalOldRequest();
			});
		}
		return { legs: [serverLeg("Receiver", { source_pair: "pair-new" })], summary: [{ source_side: "Receiver", source_account: "New bank" }] };
	};
	const oldRefresh = spConversionForm.refresh(frm);
	assert.equal(wrapper.htmlText, "");
	await oldRequestStarted;
	frm.doc.source_receipt = "SP-REC-2";
	await spConversionForm.receiptChanged(frm);
	finishOldRequest({ error: "Old warning", summary: [{ source_side: "Payer", source_account: "Old bank" }] });
	await oldRefresh;
	assert.match(wrapper.htmlText, /New bank/);
	assert.doesNotMatch(wrapper.htmlText, /Old bank/);
	assert.equal(frm.tableProperties["source_receipt:description"], "");
	assert.deepEqual(frm.doc.legs.map((row) => row.source_pair), ["pair-new"]);
});

test("an old initial row request cannot write a replacement Conversion form", async () => {
	const frm = form({ target_currency: "USD" });
	const wrapper = sourceSummaryWrapper(frm);
	let finishOldRequest;
	responses.get_conversion_legs = () => new Promise((resolve) => { finishOldRequest = resolve; });
	const oldLoad = spConversionForm.loadLegs(frm, false);
	frm.doc = form({ source_receipt: "", target_currency: "" }).doc;
	await spConversionForm.refresh(frm);
	finishOldRequest({ legs: [serverLeg("Payer")], summary: [{ source_side: "Payer", source_account: "Old bank" }] });
	await oldLoad;
	assert.deepEqual(frm.doc.legs, []);
	assert.doesNotMatch(wrapper.htmlText, /Old bank/);
});

test("a server suggestion never overwrites a manually edited target", async () => {
	const frm = form();
	await selectCurrency(frm, "USD");
	const payer = frm.doc.legs.find((leg) => leg.source_side === "Payer");
	Object.assign(payer, { target_party: "CUST-MANUAL", target_account: "Manual USD - SP", target_rate: 77777, conversion_amount: 5000000 });
	responses.get_conversion_legs = { legs: [serverLeg("Receiver"), serverLeg("Payer", { target_party: "CUST-SERVER", target_account: "Server USD - SP", target_rate: 90000 })], titles: {} };
	await spConversionForm.loadLegs(frm, true);
	assert.equal(frm.doc.legs.find((leg) => leg.source_side === "Payer").target_party, "CUST-MANUAL");
	assert.equal(frm.doc.legs.find((leg) => leg.source_side === "Payer").target_account, "Manual USD - SP");
	assert.equal(Number(frm.doc.legs.find((leg) => leg.source_side === "Payer").conversion_amount), 5000000);
});

test("saved balance targets display party titles without changing IDs or amounts", async () => {
	const row = {name: "target-row", parent: "SX-TEST", target_party_type: "Customer", target_party: "CU-040008", conversion_amount: 18000000000, target_rate: 2925000};
	const frm = form({name: "SX-TEST", conversion_mode: "Balance", docstatus: 1, balance_targets: [row]});
	responses.get_conversion_party_titles = {Customer: {"CU-040008": "امیر اسعد عزیزی $"}};
	await spBalanceForm.refresh(frm);
	assert.equal(spBalanceForm.formatters().target_party(row.target_party, {}, row), "امیر اسعد عزیزی $");
	assert.equal(row.target_party, "CU-040008");
	assert.equal(row.conversion_amount, 18000000000);
	assert.equal(row.target_rate, 2925000);
	assert.equal(frm.doc.balance_targets.length, 1);
});

test("off-balance conversion defaults to Credit and keeps an explicit Debit through refresh and fillMax", async () => {
	responses.get_balance_summary = { ...SUMMARY, suggestion: null };
	responses.preview_target_amounts = { "target-1": 1111.11 };
	const frm = balanceForm({ off_balance_conversion: 0, off_balance_side: "" });
	frm.doc.balance_targets = [targetRow({ conversion_amount: 100000000, target_rate: 90000 })];

	// Enabling the option on an editable Balance form proposes Credit.
	frm.doc.off_balance_conversion = 1;
	spBalanceForm.offBalanceChanged(frm);
	assert.equal(frm.doc.off_balance_side, "Credit");

	// An explicit Debit choice survives refresh, summary, preview and amount/rate changes.
	frm.doc.off_balance_side = "Debit";
	await spBalanceForm.refresh(frm);
	assert.equal(frm.doc.off_balance_side, "Debit", "refresh keeps the explicit destination nature");
	await spBalanceForm.loadSummary(frm);
	assert.equal(frm.doc.off_balance_side, "Debit", "summary loading keeps the explicit destination nature");
	await spBalanceForm.preview(frm);
	assert.equal(frm.doc.off_balance_side, "Debit", "preview keeps the explicit destination nature");
	spBalanceForm.targetAmountChanged(frm);
	spBalanceForm.schedulePreview(frm);
	spBalanceForm.scheduleSummary(frm);
	assert.equal(frm.doc.off_balance_side, "Debit", "amount/rate scheduling keeps the explicit destination nature");
	clearTimeout(spBalanceForm.state(frm).timer);
	clearTimeout(spBalanceForm.state(frm).summaryTimer);

	// fillMax must not copy balance_side over the user's destination nature.
	frm.doc.as_of_balance = 150000000;
	frm.doc.max_convertible = 0;
	frm.doc.balance_side = "Credit";
	frm.doc.balance_targets = [targetRow({ target_rate: 1500000, conversion_amount: 0, target_amount: 0 })];
	responses.preview_target_amounts = { [frm.doc.balance_targets[0].name]: 1111.11 };
	await spBalanceForm.fillMax(frm);
	assert.equal(frm.doc.off_balance_side, "Debit", "fillMax never overwrites an explicit Debit");
	assert.equal(Number(frm.doc.balance_targets[0].conversion_amount), 150000000);

	// Disabling clears as before; enabling again proposes Credit.
	frm.doc.off_balance_conversion = 0;
	spBalanceForm.offBalanceChanged(frm);
	assert.equal(frm.doc.off_balance_side, "");
	frm.doc.off_balance_conversion = 1;
	spBalanceForm.offBalanceChanged(frm);
	assert.equal(frm.doc.off_balance_side, "Credit");

	// Submitted documents are never changed by the UI default.
	const submitted = balanceForm({ docstatus: 1, off_balance_conversion: 0, off_balance_side: "" });
	submitted.doc.off_balance_conversion = 1;
	spBalanceForm.offBalanceChanged(submitted);
	assert.equal(submitted.doc.off_balance_side, "", "submitted document stays untouched");
});

(async () => {
	for (const [name, run] of tests) {
		reset();
		await run();
		console.log(`ok - ${name}`);
	}
	console.log(`receipt_conversion_ui: ${tests.length} tests passed`);
})().catch((error) => {
	console.error(error);
	process.exitCode = 1;
});
