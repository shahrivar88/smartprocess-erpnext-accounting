const assert = require("node:assert/strict");
global.__ = value => value;
global.frappe = {provide(name) {global[name] ||= {};}, has_indicator: () => true, model: {no_value_type: ["Table"]}};
require("../../public/js/operation_list_common.js");
const helper = smartprocess.operationList;
const meta = {title_field: "title", fields: [
	{fieldname: "title", label: "Title", in_list_view: 1},
	{fieldname: "company", label: "Company", in_list_view: 1},
]};
const list = {doctype: "SmartProcess Financial Intermediary", meta,
	list_view_settings: {fields: JSON.stringify([{fieldname: "title", label: "Title"}, {fieldname: "company", label: "Company"}]), show_tags: 1},
	setup_columns() {this.columns = [{type:"Subject", df:meta.fields[0]}, {type:"Tag"}, {type:"Field",df:meta.fields[1]}, {type:"Field",df:{fieldname:"name"}}];},
	render_header() {}};
list.setup_columns();
helper.install(list);
assert.equal(list.columns[0].df.fieldname,"name");
assert.equal(list.columns.filter(c=>c.df?.fieldname === "name").length,1);
assert.equal(meta.title_field,"title");
assert.equal(list.list_view_settings.show_tags,1);
assert.deepEqual(JSON.parse(list.list_view_settings.fields).map(f=>f.fieldname), ["name","title","company"]);
list.setup_columns();
assert.equal(list.columns[0].df.fieldname,"name");
assert.equal(list.columns.filter(c=>c.df?.fieldname === "name").length,1);
console.log("list number and settings preservation tests passed");
