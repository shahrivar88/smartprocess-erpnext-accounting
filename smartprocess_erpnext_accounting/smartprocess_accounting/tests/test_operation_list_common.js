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
// Cancelled documents stay reachable through standard list views without
// dropping the active default from route links.
{
	const views = helper.docstatusViews("X");
	assert.deepEqual(views.map((view) => view.label), ["اسناد فعال", "اسناد لغوشده", "همه اسناد"]);
	assert.deepEqual(views[0].filters, [["X", "docstatus", "!=", 2]]);
	assert.deepEqual(views[1].filters, [["X", "docstatus", "=", 2]]);
	assert.deepEqual(views[2].filters, []);
	const menu = [];
	const listview = {
		doctype: "X",
		parse_filters_from_route_options: () => [["X", "operation_type", "=", "Transfer"]],
		page: { add_menu_item: (label, action) => menu.push({ label, action }) },
	};
	helper.installDocstatusViews(listview, "X");
	assert.deepEqual(listview.parse_filters_from_route_options(), [
		["X", "operation_type", "=", "Transfer"],
		["X", "docstatus", "!=", 2],
	]);
	assert.deepEqual(menu.map((item) => item.label), ["اسناد فعال", "اسناد لغوشده", "همه اسناد"]);
	listview.parse_filters_from_route_options = () => [["X", "docstatus", "=", 2]];
	const explicit = { ...listview, __spDocstatusViews: false };
	helper.installDocstatusViews(explicit, "X");
	assert.deepEqual(explicit.parse_filters_from_route_options(), [["X", "docstatus", "=", 2]]);
}

console.log("list number and settings preservation tests passed");
