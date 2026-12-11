// Offline regression: exercise the actual per-form lookup guard, using a
// native-controller-shaped stub. No site, data or network writes.
const assert = require("node:assert/strict");
const path = require("node:path");
global.smartprocess_erpnext_accounting = {};
global.flt = (value) => Number(value) || 0;
const handlers = {};
global.frappe = {
	provide() {},
	db: { get_single_value: async () => 1 },
	ui: { form: { on: (doctype, events) => { handlers[doctype] = events; } } },
};
global.erpnext = { get_currency: (company) => company === "Other" ? "EUR" : "IRR" };
require(path.join(__dirname, "../../public/js/manual_invoice_conversion_rate.js"));
const feature = smartprocess_erpnext_accounting.manual_invoice_rate;
feature.schedule_apply = () => {};
feature.bind_input = () => {};

function form(doctype, { fresh = false, rate = 2965000, status = 0 } = {}) {
	const pending = [];
	const frm = {
		doc: { doctype, company: "SP", currency: "USD", conversion_rate: rate, docstatus: status },
		is_new: () => fresh,
		set_value: async (field, value) => { frm.doc[field] = value; },
		cscript: { get_exchange_rate(date, from, to, callback) { pending.push(callback); } },
	};
	handlers[doctype].setup(frm);
	return { frm, pending, lookup(from = frm.doc.currency, to = feature.company_currency(frm)) {
		frm.cscript.get_exchange_rate("2026-12-03", from, to, (value) => {
			frm.doc.conversion_rate = value;
		});
	} };
}

(async () => {
	for (const doctype of ["Sales Invoice", "Purchase Invoice"]) {
		feature._enabled = true;
		const a = form(doctype);
		await handlers[doctype].refresh(a.frm);
		a.lookup();
		assert.equal(a.pending.length, 0);
		assert.equal(a.frm.doc.conversion_rate, 2965000);
		a.frm.doc.posting_date = "2026-12-04";
		a.lookup();
		assert.equal(a.frm.doc.conversion_rate, 2965000);
		// A different pair must use native lookup.
		a.frm.doc.currency = "EUR";
		a.lookup();
		assert.equal(a.pending.length, 1);
		a.pending.shift()(3100000);
		assert.equal(a.frm.doc.conversion_rate, 3100000);

		const b = form(doctype, { fresh: true, rate: 0 });
		b.lookup();
		b.frm._sp_user_editing_rate = true;
		b.frm.doc.conversion_rate = 1234567.89;
		await handlers[doctype].conversion_rate(b.frm);
		b.pending.shift()(0);
		assert.equal(b.frm.doc.conversion_rate, 1234567.89);
		b.lookup();
		assert.equal(b.pending.length, 0);
		// New blank forms still clear unsolicited auto-rates.
		const c = form(doctype, { fresh: true, rate: 500 });
		await handlers[doctype].conversion_rate(c.frm);
		assert.equal(c.frm.doc.conversion_rate, 0);
		// Pending lookup from old currency/document cannot corrupt new context.
		c.lookup();
		c.frm.doc.currency = "EUR";
		c.pending.shift()(999);
		assert.equal(c.frm.doc.conversion_rate, 0);
		c.lookup();
		c.frm.doc = { ...c.frm.doc, conversion_rate: 777 };
		c.pending.shift()(999);
		assert.equal(c.frm.doc.conversion_rate, 777);
		// Submitted documents must not be intercepted.
		const d = form(doctype, { status: 1 });
		d.lookup();
		assert.equal(d.pending.length, 1);
		// Feature off delegates unchanged.
		feature._enabled = false;
		const e = form(doctype);
		e.lookup();
		e.pending.shift()(0);
		assert.equal(e.frm.doc.conversion_rate, 0);
	}
	feature._enabled = null;
	frappe.db.get_single_value = async () => "0";
	assert.equal(await feature.enabled(), false);
	console.log("PASS: manual invoice rate preservation (sales and purchase, context, late replies, feature off)");
})().catch((error) => { console.error(error); process.exitCode = 1; });
