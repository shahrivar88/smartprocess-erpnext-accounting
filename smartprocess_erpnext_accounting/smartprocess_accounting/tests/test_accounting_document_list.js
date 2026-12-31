const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

globalThis.__ = (text) => text;
globalThis.frappe = { listview_settings: {}, boot: { read_only: false } };

const source = path.join(__dirname, "../doctype/smartprocess_accounting_document/smartprocess_accounting_document_list.js");
new Function(fs.readFileSync(source, "utf8"))();
const settings = frappe.listview_settings["SmartProcess Accounting Document"];

function make_listview(can_create) {
	const calls = [];
	const type_field = {
		value: "Transfer",
		set_value(value) {
			this.value = value;
		},
		get_value() {
			return this.value;
		},
	};
	const sort_selector = { args: { options: [{ fieldname: "modified", label: "modified" }] }, labels: {} };
	const listview = {
		can_create,
		settings,
		created: 0,
		sort_selector,
		page: {
			set_primary_action: (label, click, icon) => calls.push({ label, click, icon }),
			fields_dict: { operation_type: type_field },
		},
		make_new_doc() {
			this.created += 1;
		},
		// Frappe's own button: «Add {DocType label}».
		set_primary_action() {
			if (this.can_create) {
				this.page.set_primary_action("Add SmartProcess Accounting Document", () => this.make_new_doc(), "add");
			}
		},
	};
	return { listview, calls, type_field, sort_selector };
}

// The Type filter offers the unfiltered list plus the three live operations.
{
	const [config] = settings.custom_filter_configs();
	assert.equal(config.fieldname, "operation_type");
	assert.equal(config.fieldtype, "Select");
	assert.equal(config.label, "نوع");
	assert.deepEqual(
		config.options.map((option) => option.value),
		["Transfer", "Receipt", "Payment", "Netting", ""],
	);
	assert.deepEqual(
		config.options.map((option) => option.label),
		["تهاتر", "دریافت", "پرداخت", "انتقال", "همه عملیات"],
	);
	assert.equal(settings.formatters.operation_type("Transfer"), "تهاتر");
	assert.equal(settings.formatters.operation_type("Netting"), "انتقال");
	assert.equal(settings.formatters.operation_type("Receipt"), "دریافت");
	assert.equal(settings.formatters.operation_type("Payment"), "پرداخت");
	assert.deepEqual(settings.filters, [["SmartProcess Accounting Document", "docstatus", "!=", 2]]);
}

// The status quick filter uses the standard docstatus values and the same strip.
{
	const [, status] = settings.custom_filter_configs();
	assert.equal(status.fieldname, "docstatus");
	assert.deepEqual(status.options.map((option) => option.value), ["0", "1", "2"]);
	assert.deepEqual(status.options.map((option) => option.label), ["پیش‌نویس", "ثبت‌شده", "لغوشده"]);
}

// Only the create button's label changes; it still opens the standard new form.
{
	const { listview, calls, type_field, sort_selector } = make_listview(true);
	settings.onload(listview);
	assert.equal(type_field.value, "Transfer", "saved operation filters are never reset");
	assert.equal(sort_selector.args.options[0].fieldname, "docstatus");
	assert.equal(sort_selector.args.options[0].label, "وضعیت سند");

	assert.equal(calls.at(-1).label, "افزودن رسید هوشمند");
	assert.equal(calls.at(-1).icon, "add");
	calls.at(-1).click();
	assert.equal(listview.created, 1);

	listview.set_primary_action();
	assert.equal(calls.at(-1).label, "افزودن رسید هوشمند", "the label survives Frappe rebuilding the button");
}

// No create permission: Frappe's behaviour is untouched, no button is added.
{
	const { listview, calls } = make_listview(false);
	settings.onload(listview);
	assert.equal(calls.length, 0);
}

function list_for_titles(rows) {
	const cells = [];
	for (const row of rows) {
		for (const field of ["payer_party", "receiver_party"]) {
			cells.push({
				dataset: { spPartyRow: row.name, spPartyField: field },
				textContent: row[field] || "",
			});
		}
	}
	return {
		data: rows,
		$result: {
			find() {
				return { each(fn) { for (const cell of cells) fn.call(cell); } };
			},
		},
		cells,
	};
}

function title_row(name) {
	return { name, payer_party: `P-${name}`, receiver_party: `R-${name}` };
}

async function with_title_batches(lengths, loader, check) {
	const original = frappe.xcall;
	const calls = [];
	let listview;
	frappe.xcall = async (method, args) => {
		calls.push(args.document_names);
		return loader ? loader(args.document_names, calls.length - 1) : {};
	};
	globalThis.frappe.xcall = frappe.xcall;
	try {
		for (const length of lengths) {
			calls.length = 0;
			const rows = Array.from({ length }, (_, index) => title_row(`D${index}`));
			listview = list_for_titles(rows);
			await settings.refresh(listview);
			check(length, calls, listview, rows);
		}
	} finally {
		frappe.xcall = original;
		globalThis.frappe.xcall = original;
	}
}

// Curated banking-operation list columns: only approved fields, Persian labels,
// and saved preferences filtered without losing valid order or widths.
{
	const policy = settings.column_policy;
	const approved = [
		["name", "شماره سند"], ["status_field", "وضعیت"], ["posting_date", "تاریخ ثبت"],
		["operation_type", "نوع عملیات"], ["payer_party", "پرداخت‌کننده"],
		["payer_account", "معین پرداخت‌کننده"], ["payer_total_amount", "مبلغ پرداخت‌کننده"],
		["payer_currency", "ارز پرداخت‌کننده"], ["payer_exchange_rate", "نرخ ارز پرداخت‌کننده"],
		["receiver_party", "دریافت‌کننده"], ["receiver_account", "معین دریافت‌کننده"],
		["receiver_total_amount", "مبلغ دریافت‌کننده"], ["receiver_currency", "ارز دریافت‌کننده"],
		["receiver_exchange_rate", "نرخ ارز دریافت‌کننده"], ["general_description", "شرح"],
		["general_reference", "شماره مرجع"], ["company", "شرکت"], ["payment_fee_total", "کارمزد"],
	];
	assert.deepEqual(policy.allowed.map((column) => [column.fieldname, column.label]), approved);
	assert.deepEqual(
		policy.defaultFields().map((field) => field.fieldname),
		["name", "status_field", "posting_date", "operation_type", "payer_party", "payer_account",
			"payer_total_amount", "payer_currency", "payer_exchange_rate", "receiver_party",
			"receiver_account", "receiver_total_amount", "receiver_currency", "receiver_exchange_rate",
			"general_description"],
		"company, general_reference and payment_fee_total stay optional",
	);
	const saved = [
		{ fieldname: "name", label: "ID" }, { fieldname: "posting_date", label: "تاریخ ثبت", width: 84 },
		{ fieldname: "status_field", label: "وضعیت", width: 117.7578 }, { fieldname: "operation_type", label: "نوع" },
		{ fieldname: "receipt_payer", label: "دریافت‌کننده", width: 127.1875 },
		{ fieldname: "receiver_currency", label: "ارز دریافت‌کننده" },
		{ fieldname: "payer_total_amount", label: "جمع پرداخت‌کننده" },
		{ fieldname: "receiver_total_amount", label: "جمع دریافت‌کننده" },
		{ fieldname: "general_description", label: "شرح", width: 242 },
		{ fieldname: "settlement_payment_entry", label: "سند دریافت یا پرداخت" },
		{ fieldname: "general_reference", label: "مرجع", width: 88 },
		{ fieldname: "receipt_payer_account", label: "معین دریافت‌کننده", width: 149 },
		{ fieldname: "payer_exchange_rate", label: "نرخ ارز پرداخت‌کننده" },
		{ fieldname: "receipt_receiver_kind", label: "نوع دریافت‌کننده" },
		{ fieldname: "netting_amount", label: "مبلغ تهاتر" },
		{ fieldname: "custom_column_break_qtm1t", label: "" },
		{ fieldname: "company", label: "Company" },
	];
	const cleaned = policy.cleanFields(saved);
	assert.deepEqual(
		cleaned.map((field) => field.fieldname),
		["name", "posting_date", "status_field", "operation_type", "receiver_currency",
			"payer_total_amount", "receiver_total_amount", "general_description", "general_reference",
			"payer_exchange_rate", "company"],
		"only excluded/unknown selections are removed; valid order and optional custom choice are preserved",
	);
	assert.equal(cleaned.find((field) => field.fieldname === "posting_date").width, 84);
	assert.equal(cleaned.find((field) => field.fieldname === "general_reference").width, 88);
	assert.equal(cleaned.find((field) => field.fieldname === "payer_total_amount").label, "مبلغ پرداخت‌کننده");
	assert.equal(cleaned.find((field) => field.fieldname === "general_description").label, "شرح");
	assert.ok(!cleaned.some((field) => ["receipt_payer", "receipt_payer_account", "settlement_payment_entry", "receipt_receiver_kind", "netting_amount", "custom_column_break_qtm1t"].includes(field.fieldname)));
	assert.deepEqual(policy.cleanFields("").map((field) => field.fieldname), policy.defaultFields().map((field) => field.fieldname));

	// Runtime columns are rebuilt from the allowlist and never mutate shared meta.
	const originalMeta = { title_field: null, fields: [
		{ fieldname: "receipt_payer", label: "دریافت‌کننده", in_list_view: 1 },
		{ fieldname: "posting_date", label: "OLD", in_list_view: 1 },
		{ fieldname: "payer_party", label: "OLD", in_list_view: 1 },
		{ fieldname: "company", label: "Company", in_list_view: 1 },
		{ fieldname: "settlement_payment_entry", label: "سند", in_list_view: 1 },
	] };
	const originalSnapshot = JSON.stringify(originalMeta);
	const calls = [];
	const listview = {
		doctype: "SmartProcess Accounting Document",
		can_create: false,
		meta: originalMeta,
		list_view_settings: { fields: JSON.stringify(saved), show_tags: 1 },
		columns: [],
		filter_area: { get: () => [["SmartProcess Accounting Document", "docstatus", "!=", 2]] },
		page: { wrapper: { addClass() {} } },
		set_primary_action() {},
		render_header() { calls.push("render"); },
		setup_columns(fieldsOverride) {
			this.columns = fieldsOverride.map((field) => {
				if (field.fieldname === "status_field") return { type: "Status", df: { fieldname: "status_field", ...(field.width ? { width: field.width } : {}) } };
				const df = { fieldname: field.fieldname, label: `META:${field.fieldname}` };
				if (field.width) df.width = field.width;
				return { type: field.fieldname === "name" ? "Subject" : "Field", df };
			});
			this.columns.splice(1, 0, { type: "Tag" });
		},
	};
	const smartprocessBefore = globalThis.smartprocess;
	globalThis.smartprocess = { operationList: { install() {}, installDocstatusViews() {} } };
	try {
		settings.onload(listview);
		const columns = listview.columns.filter((column) => column.type !== "Tag");
		assert.equal(columns[0].df.fieldname, "name");
		assert.equal(columns[0].df.label, "شماره سند");
		const statusColumn = columns.find((column) => column.type === "Status");
		assert.equal(statusColumn.df.fieldname, "status_field");
		assert.equal(statusColumn.df.label, "وضعیت");
		assert.ok(columns.every((column) => policy.allowed.some((allowed) => allowed.fieldname === (column.df?.fieldname || "status_field"))));
		assert.ok(!columns.some((column) => column.df?.fieldname === "receipt_payer"));
		assert.equal(JSON.parse(listview.list_view_settings.fields).find((field) => field.fieldname === "posting_date").width, 84);
		assert.equal(listview.list_view_settings.show_tags, 1);
		assert.deepEqual(listview.filter_area.get(), [["SmartProcess Accounting Document", "docstatus", "!=", 2]]);
		assert.equal(JSON.stringify(originalMeta), originalSnapshot, "shared DocType meta is not mutated");
		assert.ok(listview.__spDocumentListColumns);
	} finally {
		if (smartprocessBefore === undefined) delete globalThis.smartprocess;
		else globalThis.smartprocess = smartprocessBefore;
	}

	// Column chooser receives only allowed fields with approved labels and restores meta methods.
	const dialogCalls = [];
	const chooserMeta = {
		fields: [
			...approved.slice(2).map(([fieldname]) => ({ fieldname, label: "OLD", fieldtype: fieldname.endsWith("_date") ? "Date" : "Data" })),
			{ fieldname: "receipt_payer", label: "OLD", fieldtype: "Dynamic Link" },
			{ fieldname: "settlement_payment_entry", label: "OLD", fieldtype: "Link" },
			{ fieldname: "operational_pairs", label: "OLD", fieldtype: "Table" },
			{ fieldname: "netting_amount", label: "OLD", fieldtype: "Currency" },
		],
	};
	const chooserSnapshot = JSON.stringify(chooserMeta);
	const baselineGetMeta = (doctype) => (doctype === "SmartProcess Accounting Document" ? chooserMeta : { title_field: null, fields: [] });
	const baselineGetDocfield = () => ({ label: "META", fieldname: "payer_party" });
	frappe.get_meta = baselineGetMeta;
	frappe.meta = { get_docfield: baselineGetDocfield };
	frappe.model = { with_doctype: (_name, callback) => callback() };
	const chooser = {
		show_list_settings() {
			dialogCalls.push({
				fields: frappe.get_meta("SmartProcess Accounting Document").fields.map((field) => [field.fieldname, field.label]),
				pair_label: frappe.meta.get_docfield("SmartProcess Accounting Document", "payer_party", null).label,
				other_meta: frappe.get_meta("Another DocType"),
			});
		},
	};
	policy.installSettingsDialog(chooser);
	chooser.show_list_settings();
	assert.deepEqual(dialogCalls[0].fields, [
		["posting_date", "تاریخ ثبت"], ["operation_type", "نوع عملیات"], ["payer_party", "پرداخت‌کننده"],
		["payer_account", "معین پرداخت‌کننده"], ["payer_total_amount", "مبلغ پرداخت‌کننده"],
		["payer_currency", "ارز پرداخت‌کننده"], ["payer_exchange_rate", "نرخ ارز پرداخت‌کننده"],
		["receiver_party", "دریافت‌کننده"], ["receiver_account", "معین دریافت‌کننده"],
		["receiver_total_amount", "مبلغ دریافت‌کننده"], ["receiver_currency", "ارز دریافت‌کننده"],
		["receiver_exchange_rate", "نرخ ارز دریافت‌کننده"], ["general_description", "شرح"],
		["general_reference", "شماره مرجع"], ["company", "شرکت"], ["payment_fee_total", "کارمزد"],
	]);
	assert.equal(dialogCalls[0].pair_label, "پرداخت‌کننده");
	assert.deepEqual(dialogCalls[0].other_meta, { title_field: null, fields: [] }, "other DocTypes use unchanged meta");
	assert.equal(JSON.stringify(chooserMeta), chooserSnapshot, "shared meta is never mutated");
	assert.equal(frappe.get_meta, baselineGetMeta);
	assert.equal(frappe.meta.get_docfield, baselineGetDocfield);
	delete frappe.model;
	delete frappe.meta;
	frappe.get_meta = undefined;

	// DocType source metadata also keeps only default allowlisted columns.
	const metaJson = JSON.parse(fs.readFileSync(path.join(__dirname, "../doctype/smartprocess_accounting_document/smartprocess_accounting_document.json"), "utf8"));
	const metaFields = metaJson.fields.filter((field) => field.in_list_view).map((field) => field.fieldname);
	assert.deepEqual([...metaFields].sort(), [
		"operation_type", "posting_date", "general_description", "payer_party", "payer_account",
		"payer_total_amount", "payer_currency", "payer_exchange_rate", "receiver_party", "receiver_account",
		"receiver_total_amount", "receiver_currency", "receiver_exchange_rate",
	].sort());
	const metaMap = Object.fromEntries(metaJson.fields.map((field) => [field.fieldname, field]));
	for (const [fieldname, label] of approved.slice(2)) {
		if (["general_reference", "company", "payment_fee_total"].includes(fieldname)) continue;
		assert.equal(metaMap[fieldname].label, label, fieldname);
	}
}

(async () => {
	await with_title_batches([20, 100, 101, 500, 1000, 2500], null, (length, calls, listview, rows) => {
		assert.equal(calls.length, Math.ceil(length / 100), `batch count for ${length}`);
		assert.ok(calls.every((batch) => batch.length > 0 && batch.length <= 100), `batch size for ${length}`);
		assert.equal(calls.flat().length, length, `no duplicate names for ${length}`);
	});
	await with_title_batches([101], (batch) => Object.fromEntries(batch.map((name) => [name, {
		payer_party: `payer-${name}`, receiver_party: `receiver-${name}`,
	}])), (_length, calls, listview, rows) => {
		const first = listview.cells.find((cell) => cell.dataset.spPartyRow === "D0" && cell.dataset.spPartyField === "payer_party");
		const last = listview.cells.find((cell) => cell.dataset.spPartyRow === "D100" && cell.dataset.spPartyField === "receiver_party");
		assert.equal(first.textContent, "payer-D0", "titles merge across batches");
		assert.equal(last.textContent, "receiver-D100", "the last batch renders titles");
	});
	// A failed batch leaves stored IDs in place while later batches still apply.
	await with_title_batches([201], (batch, index) => {
		if (index === 0) throw new Error("denied");
		return Object.fromEntries(batch.map((name) => [name, { payer_party: `ok-${name}` }]));
	}, (_length, _calls, listview) => {
		const failed = listview.cells.find((cell) => cell.dataset.spPartyRow === "D0" && cell.dataset.spPartyField === "payer_party");
		const good = listview.cells.find((cell) => cell.dataset.spPartyRow === "D150" && cell.dataset.spPartyField === "payer_party");
		assert.equal(failed.textContent, "P-D0", "failed batch keeps the stored ID");
		assert.equal(good.textContent, "ok-D150", "successful batch still renders");
	});
	// A stale refresh cannot overwrite the titles of the new row set.
	{
		const original = frappe.xcall;
		let resolveFirst;
		let call = 0;
		frappe.xcall = (method, args) => {
			call += 1;
			if (call === 1) return new Promise((resolve) => { resolveFirst = resolve; });
			return Promise.resolve(Object.fromEntries(args.document_names.map((name) => [name, { payer_party: `new-${name}` }])));
		};
		globalThis.frappe.xcall = frappe.xcall;
		try {
			const oldRows = [title_row("OLD")];
			const listview = list_for_titles(oldRows);
			const first = settings.refresh(listview);
			const newRows = [title_row("NEW")];
			const secondView = list_for_titles(newRows);
			listview.data = secondView.data;
			listview.$result = secondView.$result;
			listview.cells = secondView.cells;
			const second = settings.refresh(listview);
			await second;
			resolveFirst({ OLD: { payer_party: "old-title" } });
			await first;
			assert.equal(listview.cells[0].textContent, "new-NEW", "the old response does not overwrite the new rows");
			assert.equal(oldRows[0].payer_party, "P-OLD", "stored IDs are never mutated");
		} finally {
			frappe.xcall = original;
			globalThis.frappe.xcall = original;
		}
	}
	console.log("accounting document list tests passed");
})().catch((error) => {
	console.error(error);
	process.exitCode = 1;
});
