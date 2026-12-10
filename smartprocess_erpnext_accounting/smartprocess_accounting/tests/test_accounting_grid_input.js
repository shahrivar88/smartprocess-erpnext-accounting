const assert = require("node:assert/strict");
const api = require("../../public/js/accounting_grid_input.js");
assert.ok(api.own({doctype:"SmartProcess Accounting Document"}));
assert.ok(api.own({doctype:"SmartProcess Receipt Conversion"}));
assert.ok(api.own({doctype:"SmartProcess Currency Conversion"}));
assert.ok(!api.own({doctype:"Sales Invoice"}));
const fields = [{editable:true},{editable:false},{editable:true}];
assert.equal(api.nextField(fields, fields[0]), fields[2]);
assert.equal(api.nextField(fields, fields[2]), undefined);
let attached = 0;
global.smartprocessAccounting = {numeric:{
	trailingZerosEnabledFor:()=>true,
	compactFormattedNumber: value=>value.replace(/\.0+$/, ""),
	liveNumberSeparator:{attach(){attached++;}}, liveSeparatorConfigFor:()=>({enabled:1})
}};
global.frappe = {meta:{get_field_currency:()=> "IRR"}};
global.get_number_format = ()=>"#,###.##";
global.get_number_format_info = ()=>({decimal_str:"."});
const frm = {doctype:"SmartProcess Receipt Conversion",doc:{docstatus:0}};
const ctrl = {df:{fieldtype:"Float"},format_for_input:()=> "123.000"};
const row = {on_grid_fields_dict:{rate:ctrl},make_control(column){column.field=ctrl;}};
api.prepareRow(row,frm);
assert.equal(ctrl.format_for_input(123),"123");
const wrapped = ctrl.format_for_input;
api.prepareRow(row,frm);
assert.equal(ctrl.format_for_input,wrapped);
assert.equal(attached,2);
let blurred=0, focused=0, prevented=0;
const next = {tagName:"INPUT",type:"text",getClientRects:()=>[1],focus(){focused++;},select(){}};
const scope = {querySelectorAll:()=>[input,next]};
const cell = {querySelector:()=>null};
const rowEl = {};
const input = {matches:()=>true,getClientRects:()=>[1],closest(s){return {".grid-row":rowEl,"[data-fieldname]":cell,".grid-form":scope}[s];},getAttribute:()=>null,blur(){blurred++;}};
global.jQuery = ()=>({data:()=>({grid:{frm}})});
const event = {key:"Enter",target:input,preventDefault(){prevented++;},stopPropagation(){}};
api.enter(event,frm);
assert.deepEqual([blurred,focused,prevented],[1,1,1]);
frm.doc.docstatus=1;
api.enter(event,frm);
assert.equal(prevented,1);
console.log("accounting_grid_input: passed");
