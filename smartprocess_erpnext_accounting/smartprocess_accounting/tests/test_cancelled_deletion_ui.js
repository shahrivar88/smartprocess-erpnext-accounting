const assert = require("node:assert/strict");
const path = require("node:path");
const action = require(path.join(__dirname, "../../public/js/cancelled_document_deletion.js"));
let allowed = false, hidden = 0, menu = [], calls = [];
global.__ = s => s;
global.frappe = {xcall: async (method, args) => {calls.push([method, args]); return {allowed};}};
const frm = {doc: {docstatus: 2, doctype: "SmartProcess Accounting Document", name: "TEST"},
	page: {menu: {find(selector) {assert.match(selector, /Delete/); return {hide(){hidden++;}};}},
	add_menu_item(label, callback) {menu.push([label,callback]);}}};
(async () => {
	await action.refresh(frm);
	assert.equal(hidden, 1);
	assert.equal(menu.length, 1);
	assert.equal(menu[0][0], "علت عدم امکان حذف");
	allowed = true;
	await action.refresh(frm);
	assert.equal(menu.length, 2);
	assert.equal(menu[1][0], action.label);
	assert.equal(calls[0][1].name, "TEST");
	frm.doc.docstatus = 0;
	await action.refresh(frm);
	assert.equal(calls.length, 2);
	console.log("cancelled deletion UI: 3 checks passed");
})().catch(e => {console.error(e); process.exitCode = 1;});
