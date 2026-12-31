// Focused Enter-key regression tests for Receipt / Payment / Transfer.
// Frappe is stubbed; nothing touches a site or Frappe/ERPNext core.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const DOCTYPE_DIR = path.join(__dirname, "..", "doctype", "smartprocess_accounting_document");
const RECEIPT_DIR = path.join(DOCTYPE_DIR, "receipt");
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

const calls = { xcall: [], msgprint: [], setValue: [], clear: [] };
let responses = {};
const docs = new Map();
const forms = [];
let docSeq = 0;
let rowSeq = 0;

globalThis.window = globalThis;
globalThis.__ = (text, args = []) => text.replace(/\{(\d+)\}/g, (_, index) => args[index]);
globalThis.get_number_format = () => "#,###.##";
globalThis.get_number_format_info = () => ({ decimal_str: ".", group_sep: "," });
globalThis.frappe = {
	validated: true,
	boot: { smartprocess_accounting: {} },
	xcall(method) {
		calls.xcall.push(method);
		const key = method.split(".").pop();
		const response = responses[key];
		return Promise.resolve(typeof response === "function" ? response() : response);
	},
	msgprint(options) {
		calls.msgprint.push(options);
	},
	get_doc(doctype, name) {
		return docs.get(name);
	},
	model: {
		can_write: () => true,
		can_create: () => true,
		async set_value(doctype, name, fieldname, value) {
			const target = docs.get(name);
			if (target) target[fieldname] = value;
			calls.setValue.push({ name, fieldname, value });
		},
		clear_doc(doctype, name) {
			calls.clear.push(name);
			const row = docs.get(name);
			const parent = docs.get(row?.parent);
			if (parent) parent.operational_pairs = parent.operational_pairs.filter((candidate) => candidate.name !== name);
			docs.delete(name);
		},
	},
	meta: { docfield_map: {}, get_docfield: () => null, get_field_currency: () => null },
	form: { get_formatter: () => (value) => String(value) },
	utils: { escape_html: (value) => String(value).replace(/</g, "&lt;") },
};
for (const [name, file] of Object.entries(MODULES)) {
	globalThis[name] = require(path.join(RECEIPT_DIR, file));
}

const amountField = (frm) => spReceiptConfig.rowField(frm.doc, "amount");
const accountField = (frm) => spReceiptConfig.rowField(frm.doc, "account");
const rateField = (frm) => spReceiptConfig.rowField(frm.doc, "exchange_rate");
const descriptionField = (frm) => spReceiptConfig.rowField(frm.doc, "description");

function row(name, values = {}) {
	const value = { doctype: "SmartProcess Accounting Pair", name, ...values };
	docs.set(name, value);
	return value;
}

function makeInput(grid, child) {
	return {
		value: "",
		disabled: false,
		readOnly: false,
		focused: 0,
		blurred: 0,
		focus() {
			this.focused += 1;
			grid.focusedRow = child.name;
		},
		blur() {
			this.blurred += 1;
		},
		select() {
			this.selected = true;
		},
	};
}

function makeGridRow(frm, grid, child) {
	const fieldname = amountField(frm);
	const input = makeInput(grid, child);
	const control = {
		df: { fieldtype: "Currency", fieldname },
		$input: { get: () => input },
		get_input_value: () => input.value,
		async parse_validate_and_set_in_model(value) {
			const text = String(value ?? "").trim();
			const parsed = text === "" ? null : Number(text.replace(/,/g, ""));
			const result = Number.isFinite(parsed) ? parsed : null;
			child[fieldname] = result;
			input.value = result === null ? "" : String(result);
			return result;
		},
	};
	const gridRow = {
		grid,
		doc: child,
		row: { get: () => ({ querySelector: () => ({ querySelector: () => input }) }) },
		on_grid_fields_dict: { [fieldname]: control },
		columns: { [fieldname]: { field: control } },
		grid_form: null,
		input,
		control,
		toggle_editable_row(show) {
			grid.activeRow = show ? gridRow : (grid.activeRow === gridRow ? null : grid.activeRow);
		},
	};
	grid.rowsByName.set(child.name, gridRow);
	return gridRow;
}

function form(values = {}, rows = []) {
	const name = `doc-${++docSeq}`;
	const doc = {
		doctype: "SmartProcess Accounting Document",
		name,
		docname: name,
		operation_type: "Receipt",
		docstatus: 0,
		company: "SP",
		company_currency: "IRR",
		receipt_payer_currency: "IRR",
		receipt_credit_currency: "IRR",
		posting_date: "2026-10-05",
		receipt_recipient_type: "Customer",
		receipt_row_party_type: "",
		operational_pairs: rows,
		...values,
	};
	for (const child of doc.operational_pairs) {
		child.parent = doc.name;
		docs.set(child.name, child);
	}
	docs.set(doc.name, doc);
	const grid = {
		frm: null,
		doctype: "SmartProcess Accounting Pair",
		docfields: [],
		fields_map: {},
		grid_rows: [],
		rowsByName: new Map(),
		resets: 0,
		setFocusCalls: 0,
		activeRow: null,
		focusedRow: null,
		open_grid_row: null,
		is_editable: () => doc.docstatus === 0,
		allow_on_grid_editing: () => true,
		set_focus_on_row() {
			this.setFocusCalls += 1;
		},
		reset_grid() {
			this.resets += 1;
			this.open_grid_row = null;
		},
	};
	grid.add_new_row = function (idx, callback, show) {
		const child = row(`new-${docSeq}-${++rowSeq}`, { parent: doc.name, idx: doc.operational_pairs.length + 1 });
		doc.operational_pairs.push(child);
		const gridRow = makeGridRow(frm, grid, child);
		grid.grid_rows.push(gridRow);
		Promise.resolve().then(() => spReceiptRowEvents.rowAdded(frm, child.doctype, child.name));
		return child;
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
			doc[fieldname] = value;
		},
		refresh_field() {},
		refresh_fields() {},
	};
	grid.frm = frm;
	for (const child of doc.operational_pairs) grid.grid_rows.push(makeGridRow(frm, grid, child));
	spReceiptForm.state(frm);
	spReceiptEnter.install(frm);
	spReceiptValidation.installAddRowGuard(frm);
	forms.push(frm);
	return frm;
}

function reset() {
	for (const frm of forms) clearTimeout(spReceiptForm.state(frm).previewTimer);
	calls.xcall = [];
	calls.msgprint = [];
	calls.setValue = [];
	calls.clear = [];
	responses = {
		get_receipt_recipient_type_default: "",
		get_receipt_recipient_type_options: [],
		preview_receipt: { ready: true, issues: [], rows: [] },
		preview_payment: { ready: true, issues: [], rows: [] },
		preview_transfer: { ready: true, issues: [], rows: [] },
	};
	frappe.validated = true;
}

const flush = async () => {
	for (let i = 0; i < 6; i += 1) await Promise.resolve();
	await new Promise((resolve) => setTimeout(resolve, 0));
};

function press(frm, child, value, extra = {}) {
	const grid = frm.fields_dict.operational_pairs.grid;
	const gridRow = grid.rowsByName.get(child.name);
	const fieldname = amountField(frm);
	if (value !== undefined) gridRow.input.value = value;
	const cell = { dataset: { fieldname }, getAttribute: () => fieldname };
	const event = {
		key: "Enter",
		target: gridRow.input,
		isComposing: false,
		shiftKey: false,
		ctrlKey: false,
		altKey: false,
		metaKey: false,
		defaultPrevented: false,
		repeat: false,
		prevented: 0,
		stopped: 0,
		preventDefault() {
			this.prevented += 1;
			this.defaultPrevented = true;
		},
		stopPropagation() {
			this.stopped += 1;
		},
		...extra,
	};
	const handled = spReceiptEnter.handle(frm, event, { input: gridRow.input, cell, gridRow, rowElement: gridRow.row, expanded: null });
	return { handled, event, gridRow, input: gridRow.input };
}

async function enterAndWait(frm, child, value, extra = {}) {
	const result = press(frm, child, value, extra);
	const state = spReceiptForm.state(frm);
	if (state.enterPromise) await state.enterPromise;
	else await flush();
	return result;
}

function populatedRow(operation, name = `seed-${++rowSeq}`, extra = {}) {
	const side = operation === "Payment" ? "debit" : "credit";
	return row(name, {
		receipt_recipient_type: "Customer",
		receipt_recipient: "C1",
		receipt_currency: "IRR",
		receipt_posting_date: "2026-10-05",
		[`${side}_account`]: `${side === "debit" ? "Receivable" : "Cash"} - SP`,
		[`${side}_amount`]: 10,
		[`${side}_exchange_rate`]: 1,
		...extra,
	});
}

const tests = [];
const test = (name, run) => tests.push([name, run]);

test("Enter creates exactly one inherited row for Receipt, Payment and Transfer", async () => {
	for (const operation of ["Receipt", "Payment", "Transfer"]) {
		reset();
		const side = operation === "Payment" ? "debit" : "credit";
		const first = populatedRow(operation, `inherit-${operation}`, {
			[`${side}_description`]: "previous description",
			payment_fee: 25,
			tracking_number: "TRK-1",
			bank_reference: "BANK-1",
			source_account_no: "000123",
		});
		const frm = form({ operation_type: operation }, [first]);
		const before = frm.doc.operational_pairs.length;
		const result = await enterAndWait(frm, first, "1250");
		assert.equal(result.handled, true, operation);
		assert.equal(result.event.prevented, 1, operation);
		assert.equal(frm.doc.operational_pairs.length, before + 1, `${operation}: exactly one row`);
		const added = frm.doc.operational_pairs.at(-1);
		assert.equal(first[amountField(frm)], 1250, `${operation}: current amount committed`);
		assert.equal(added.receipt_recipient_type, "Customer", `${operation}: type inherited`);
		assert.equal(added.receipt_recipient, "C1", `${operation}: party inherited`);
		assert.equal(added[accountField(frm)], first[accountField(frm)], `${operation}: account inherited`);
		assert.equal(added.receipt_currency, "IRR", `${operation}: currency context inherited`);
		assert.equal(added[rateField(frm)], 1, `${operation}: rate context inherited`);
		assert.ok(!Number(added[amountField(frm)]), `${operation}: new amount stays empty`);
		assert.equal(frm.fields_dict.operational_pairs.grid.rowsByName.get(added.name).input.value, "", `${operation}: amount input empty`);
		assert.notEqual(added[descriptionField(frm)], "previous description", `${operation}: no description copy`);
		assert.ok(!Number(added.payment_fee), `${operation}: no fee copy`);
		assert.equal(added.tracking_number, undefined, `${operation}: no reference copy`);
		assert.equal(added.bank_reference, undefined, `${operation}: no banking detail copy`);
		assert.equal(added.source_account_no, undefined, `${operation}: no account number copy`);
		assert.equal(frm.fields_dict.operational_pairs.grid.focusedRow, added.name, `${operation}: focus moves to new amount`);
	}
});

test("foreign currency context is inherited without copying the amount", async () => {
	reset();
	const first = populatedRow("Receipt", "fx-row", {
		receipt_currency: "USD",
		credit_exchange_rate: 1300,
		credit_company_amount: 13000,
	});
	const frm = form({
		operation_type: "Receipt",
		company_currency: "IRR",
		receipt_payer_currency: "USD",
		receipt_credit_currency: "USD",
		receipt_payer_exchange_rate: 1200,
	}, [first]);
	await enterAndWait(frm, first, "20");
	const added = frm.doc.operational_pairs.at(-1);
	assert.equal(added.receipt_currency, "USD");
	assert.equal(added.credit_exchange_rate, 1300, "previous row rate is reused");
	assert.ok(!Number(added.credit_amount), "new amount stays empty");
	assert.ok(!Number(added.credit_company_amount), "computed base amount is not copied");
	assert.equal(frm.fields_dict.operational_pairs.grid.focusedRow, added.name);
});

test("Enter in an intermediate row moves focus to the next existing amount", async () => {
	reset();
	const rows = [1, 2, 3].map((n) => populatedRow("Receipt", `mid-${n}`, { credit_amount: n * 10 }));
	const frm = form({ operation_type: "Receipt" }, rows);
	const grid = frm.fields_dict.operational_pairs.grid;
	const result = await enterAndWait(frm, rows[0], "111");
	assert.equal(result.handled, true);
	assert.equal(frm.doc.operational_pairs.length, 3, "no row inserted");
	assert.equal(rows[0].credit_amount, 111, "current amount committed");
	assert.equal(grid.focusedRow, rows[1].name, "focus moves to the next row amount");
	assert.equal(grid.rowsByName.get(rows[1].name).input.focused >= 1, true);
	assert.equal(grid.rowsByName.get(rows[2].name).input.focused, 0, "later row untouched");
});

test("empty, zero and invalid amounts never create a row", async () => {
	for (const operation of ["Receipt", "Payment", "Transfer"]) {
		reset();
		const side = operation === "Payment" ? "debit" : "credit";
		const only = populatedRow(operation, `invalid-${operation}`);
		const frm = form({ operation_type: operation }, [only]);
		for (const value of [undefined, "", "   ", "0", "0.0", "000", "۰", "٠", "abc", "-5", "+", "12.3.4", "1/2"]) {
			const result = press(frm, only, value);
			assert.equal(result.handled, false, `${operation}: ${JSON.stringify(value)}`);
			assert.equal(frm.doc.operational_pairs.length, 1, `${operation}: no row for ${JSON.stringify(value)}`);
			assert.equal(only[amountField(frm)], 10, `${operation}: existing amount unchanged`);
		}
		void side;
	}
});

test("consecutive entry of 20 amounts creates 20 rows and focuses each new amount", async () => {
	for (const operation of ["Receipt", "Payment", "Transfer"]) {
		reset();
		const first = populatedRow(operation, `seq-${operation}-0`);
		const frm = form({ operation_type: operation }, [first]);
		const grid = frm.fields_dict.operational_pairs.grid;
		let current = first;
		for (let index = 1; index <= 20; index += 1) {
			const result = await enterAndWait(frm, current, String(index * 100));
			assert.equal(result.handled, true, `${operation} #${index}`);
			assert.equal(frm.doc.operational_pairs.length, index + 1, `${operation} #${index} rows`);
			const added = frm.doc.operational_pairs.at(-1);
			assert.equal(current[amountField(frm)], index * 100, `${operation} #${index} committed`);
			assert.ok(!Number(added[amountField(frm)]), `${operation} #${index} empty amount`);
			assert.equal(added.receipt_recipient, "C1", `${operation} #${index} party inherited`);
			assert.equal(added[accountField(frm)], first[accountField(frm)], `${operation} #${index} account inherited`);
			assert.equal(grid.focusedRow, added.name, `${operation} #${index} focus`);
			current = added;
		}
		assert.equal(frm.doc.operational_pairs.length, 21, `${operation}: 20 new rows`);
	}
});

test("repeated Enter events and async rendering never duplicate a row", async () => {
	reset();
	const first = populatedRow("Receipt", "repeat-1");
	const frm = form({ operation_type: "Receipt" }, [first]);
	const firstPress = press(frm, first, "500");
	assert.equal(firstPress.handled, true);
	const secondPress = press(frm, first, "500");
	assert.equal(secondPress.handled, true, "busy Enter is consumed");
	assert.equal(secondPress.event.prevented, 1);
	const repeatPress = press(frm, first, "500", { repeat: true });
	assert.equal(repeatPress.handled, true, "key repeat is consumed");
	await spReceiptForm.state(frm).enterPromise;
	assert.equal(frm.doc.operational_pairs.length, 2, "exactly one row created");
	const added = frm.doc.operational_pairs.at(-1);
	await flush();
	assert.equal(frm.doc.operational_pairs.length, 2, "rowAdded refresh never adds another row");
	assert.equal(frm.fields_dict.operational_pairs.grid.focusedRow, added.name);
});

test("Persian, Arabic and English numeric input are committed and accepted", async () => {
	reset();
	assert.equal(spReceiptEnter.parseAmount("۱۲۳", { doctype: "SmartProcess Accounting Document" }), 123);
	assert.equal(spReceiptEnter.parseAmount("١٢٣", { doctype: "SmartProcess Accounting Document" }), 123);
	assert.equal(spReceiptEnter.parseAmount("۱۲۳٫۴۵", { doctype: "SmartProcess Accounting Document" }), 123.45);
	assert.equal(spReceiptEnter.parseAmount("۱۲۳٬۴۵۶", { doctype: "SmartProcess Accounting Document" }), 123456);
	assert.equal(spReceiptEnter.parseAmount("1,234.5", { doctype: "SmartProcess Accounting Document" }), 1234.5);
	assert.equal(spReceiptEnter.parseAmount("۰", { doctype: "SmartProcess Accounting Document" }), null);
	for (const [raw, committed] of [["۱۲۳۴", 1234], ["١٢٣٤", 1234], ["1,234.5", 1234.5]]) {
		reset();
		const first = populatedRow("Receipt", `num-${rowSeq}`);
		const frm = form({ operation_type: "Receipt" }, [first]);
		const result = await enterAndWait(frm, first, raw);
		assert.equal(result.handled, true, raw);
		assert.equal(first[amountField(frm)], committed, raw);
		if (/[۰-۹٠-٩]/.test(raw)) assert.equal(result.input.value, String(committed), `${raw}: digits normalized for Frappe parse`);
		assert.equal(frm.doc.operational_pairs.length, 2, raw);
	}
});

test("saving drops only the untouched Enter-generated trailing row", async () => {
	for (const operation of ["Receipt", "Payment", "Transfer"]) {
		reset();
		const first = populatedRow(operation, `save-${operation}`);
		const frm = form({ operation_type: operation }, [first]);
		await enterAndWait(frm, first, "250");
		const added = frm.doc.operational_pairs.at(-1);
		assert.equal(spReceiptValidation.rowHasUserContent(added, frm.doc), false, `${operation}: trailing row is a placeholder`);
		assert.deepEqual(spReceiptSummary.payload(frm.doc).operational_pairs.map((entry) => entry.name), [first.name], `${operation}: preview excludes trailing`);
		await spReceiptValidation.validateSave(frm);
		assert.equal(frappe.validated, true, `${operation}: save is not blocked`);
		assert.deepEqual(frm.doc.operational_pairs.map((entry) => entry.name), [first.name], `${operation}: trailing dropped`);
		assert.equal(first[amountField(frm)], 250, `${operation}: real amount preserved`);
	}
});

test("manually entered and partially completed rows are never discarded", async () => {
	reset();
	const first = populatedRow("Receipt", "partial-real");
	const frm = form({ operation_type: "Receipt" }, [first]);
	await enterAndWait(frm, first, "100");
	const added = frm.doc.operational_pairs.at(-1);
	added.tracking_number = "0";
	assert.equal(spReceiptValidation.rowHasUserContent(added, frm.doc), true, "zero-like text is user content");
	responses.preview_receipt = { ready: false, issues: [{ row: 2, field: "tracking_number", message: "row incomplete" }] };
	frappe.validated = true;
	await spReceiptValidation.validateSave(frm);
	assert.equal(frappe.validated, false, "partial row blocks save");
	assert.equal(calls.msgprint.length, 1);
	assert.deepEqual(frm.doc.operational_pairs.map((entry) => entry.name), [first.name, added.name], "partial row preserved");
	assert.equal(added.tracking_number, "0", "zero-like text preserved");

	reset();
	const second = populatedRow("Payment", "partial-account");
	const frm2 = form({ operation_type: "Payment" }, [second]);
	await enterAndWait(frm2, second, "75");
	const added2 = frm2.doc.operational_pairs.at(-1);
	added2.debit_account = "Other Receivable - SP";
	assert.equal(spReceiptValidation.rowHasUserContent(added2, frm2.doc), true, "edited account is user content");
	spReceiptValidation.dropPlaceholderRows(frm2);
	assert.deepEqual(frm2.doc.operational_pairs.map((entry) => entry.name), [second.name, added2.name], "edited partial row preserved");
});

test("manual row creation, Tab navigation and submitted/cancelled documents stay unchanged", async () => {
	reset();
	const first = populatedRow("Receipt", "manual-1");
	const frm = form({ operation_type: "Receipt" }, [first]);
	const grid = frm.fields_dict.operational_pairs.grid;
	await enterAndWait(frm, first, "50");
	const trailing = frm.doc.operational_pairs.at(-1);
	const state = spReceiptForm.state(frm);
	assert.equal(state.enterBusy, false);
	// Mouse/Add Row on the untouched trailing placeholder uses the native path.
	const manual = grid.add_new_row(null, null, true);
	assert.equal(manual.__sp_auto_placeholder, undefined, "manual Add Row is not an Enter row");
	assert.equal(frm.doc.operational_pairs.length, 3);
	await flush();
	// Tab is not handled by the amount Enter hook; existing grid navigation remains.
	const tab = press(frm, trailing, "10", { key: "Tab" });
	assert.equal(tab.handled, false);
	assert.equal(tab.event.prevented, 0);
	// Enter on a non-amount field is not handled either.
	const gridRow = grid.rowsByName.get(first.name);
	const wrongCell = { dataset: { fieldname: descriptionField(frm) }, getAttribute: () => descriptionField(frm) };
	const event = { key: "Enter", preventDefault() {}, stopPropagation() {}, defaultPrevented: false };
	assert.equal(spReceiptEnter.handle(frm, event, { input: gridRow.input, cell: wrongCell, gridRow }), false);

	for (const docstatus of [1, 2]) {
		reset();
		const locked = populatedRow("Receipt", `locked-${docstatus}`);
		const lockedFrm = form({ operation_type: "Receipt", docstatus }, [locked]);
		const lockedGrid = lockedFrm.fields_dict.operational_pairs.grid;
		const result = press(lockedFrm, locked, "999");
		assert.equal(result.handled, false, `docstatus ${docstatus}`);
		assert.equal(result.event.prevented, 0, `docstatus ${docstatus} not prevented by hook`);
		assert.equal(lockedFrm.doc.operational_pairs.length, 1, `docstatus ${docstatus} read-only`);
		assert.equal(locked[amountField(lockedFrm)], 10, `docstatus ${docstatus} unchanged`);
		assert.equal(lockedGrid.focusedRow, null, `docstatus ${docstatus} no focus move`);
		lockedGrid.is_editable = () => false;
	}
});

test("switching operation rebases only untouched Enter placeholders", async () => {
	reset();
	const first = populatedRow("Receipt", "switch-keep");
	const frm = form({ operation_type: "Receipt" }, [first]);
	await enterAndWait(frm, first, "30");
	const trailing = frm.doc.operational_pairs.at(-1);
	const edited = row("switch-edited", {
		receipt_recipient_type: "Customer", receipt_recipient: "C1", credit_account: "Cash - SP",
		credit_exchange_rate: 1, receipt_currency: "IRR",
	});
	edited.__sp_auto_placeholder = true;
	edited.__sp_auto_baseline = spReceiptValidation.autoPlaceholderBaseline(edited, frm.doc);
	edited.credit_account = "Other";
	frm.doc.operational_pairs.push(edited);
	const changedDoc = { ...frm.doc, operation_type: "Payment" };
	await spReceiptOperation.retargetSides({ ...frm, doc: changedDoc }, "Receipt", "Payment");
	changedDoc.operational_pairs = frm.doc.operational_pairs;
	assert.equal(spReceiptValidation.rowHasUserContent(trailing, changedDoc), false, "untouched Enter row stays a placeholder after switching");
	assert.equal(trailing.debit_account, "Cash - SP", "moved account is still inherited");
	assert.equal(spReceiptValidation.rowHasUserContent(edited, changedDoc), true, "edited row is preserved as user content");
});

test("the global grid Enter hook delegates amount cells and preserves other fields", () => {
	const api = require("../../public/js/accounting_grid_input.js");
	let hookCalls = 0;
	const frm = {
		doctype: "SmartProcess Accounting Document",
		doc: { docstatus: 0 },
		__sp_amountEnter(event, context) {
			hookCalls += 1;
			assert.equal(context.cell.dataset.fieldname, "credit_amount");
			event.preventDefault();
			return true;
		},
	};
	const input = {
		matches: () => true,
		getClientRects: () => [1],
		getAttribute: () => null,
		closest(selector) {
			return { ".grid-row": rowEl, "[data-fieldname]": cell, ".grid-form": null }[selector] || null;
		},
		blur() {},
	};
	const cell = { dataset: { fieldname: "credit_amount" }, querySelector: () => null };
	const rowEl = {};
	globalThis.jQuery = () => ({ data: () => ({ grid: { frm } }) });
	const event = { key: "Enter", target: input, preventDefault() {}, stopPropagation() {} };
	api.enter(event, frm);
	assert.equal(hookCalls, 1);
});

(async () => {
	for (const [name, run] of tests) {
		await run();
		console.log(`ok - ${name}`);
	}
	reset();
	console.log(`receipt_enter_ui: ${tests.length} tests passed`);
})().catch((error) => {
	console.error(error);
	process.exitCode = 1;
});
