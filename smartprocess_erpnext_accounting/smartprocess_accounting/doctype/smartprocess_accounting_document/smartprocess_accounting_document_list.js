// Only the list's create button is renamed; the DocType label, routes, permissions and
// the create flow stay standard. Frappe rebuilds the button after a selection is
// cleared, so the label is reapplied each time Frappe sets it.
// The list keeps one stored rate when every row agrees, and marks a weighted
// effective rate when the rows carry different rates.
const spOperationList = {
	rate(value, df, doc, weighted) {
		if (value === null || value === undefined || value === "") {
			return "";
		}
		const text = frappe.format(value, df, { inline: true }, doc);
		return weighted ? `${text} <span class="text-muted">(ترکیبی وزنی)</span>` : text;
	},

	docstatusFilter() {
		return {
			fieldname: "docstatus",
			label: __("وضعیت سند"),
			fieldtype: "Select",
			options: [
				{ value: "0", label: __("پیش‌نویس") },
				{ value: "1", label: __("ثبت‌شده") },
				{ value: "2", label: __("لغوشده") },
			],
		};
	},

	addDocstatusSort(listview) {
		const selector = listview.sort_selector;
		if (!selector?.args?.options || selector.args.options.some((option) => option.fieldname === "docstatus")) {
			return;
		}
		selector.args.options.unshift({ fieldname: "docstatus", label: __("وضعیت سند") });
		selector.labels = selector.labels || {};
		selector.labels.docstatus = __("وضعیت سند");
	},
};

// Display-only lookup; the click/filter still uses the original stored ID.
const spOperationPartyTitles = new WeakMap();

function spOperationPartyCell(field, value, doc) {
	if (!value) return "";
	const escape = frappe.utils.escape_html;
	const title = spOperationPartyTitles.get(doc)?.[field] || value;
	return `<a class="filterable ellipsis" data-filter="${field},=,${escape(value)}" data-sp-party-row="${escape(doc.name)}" data-sp-party-field="${field}">${escape(title)}</a>`;
}

async function spLoadOperationPartyTitles(listview) {
	const rows = listview.data || [];
	if (!rows.length || !listview.$result) return;
	const names = rows.map(row => row.name);
	try {
		const result = await frappe.xcall("smartprocess_erpnext_accounting.smartprocess_accounting.source_document_query.get_operation_list_party_titles", {document_names: names});
		if (rows !== listview.data) return;
		for (const row of rows) spOperationPartyTitles.set(row, result?.[row.name] || {});
		listview.$result.find("[data-sp-party-row][data-sp-party-field]").each(function () {
			const title = result?.[this.dataset.spPartyRow]?.[this.dataset.spPartyField];
			if (title) this.textContent = title;
		});
	} catch (_) { /* Leave original IDs visible on denied or failed reads. */ }
}

frappe.listview_settings["SmartProcess Accounting Document"] = {
	add_label: "افزودن رسید هوشمند",
	refresh: spLoadOperationPartyTitles,

	// The list's Type filter. Historical conversion documents stay in the data
	// and open from any view, but the filter offers only the live operations
	// plus the unfiltered list.
	formatters: {
		payer_party(value, df, doc) { return spOperationPartyCell("payer_party", value, doc); },
		receiver_party(value, df, doc) { return spOperationPartyCell("receiver_party", value, doc); },
		payment_fee_total(value, df, doc) {
			if (doc.operation_type !== "Payment") {
				return "";
			}
			return frappe.format(value ?? 0, df, { inline: true }, doc);
		},

		payer_total_amount(value, df, doc) {
			return doc.payer_is_mixed_currency ? "" : frappe.format(value, df, { inline: true }, doc);
		},

		receiver_total_amount(value, df, doc) {
			return doc.receiver_is_mixed_currency ? "" : frappe.format(value, df, { inline: true }, doc);
		},

		payer_currency(value, df, doc) {
			return doc.payer_is_mixed_currency ? "چندارزی" : (value || "");
		},

		receiver_currency(value, df, doc) {
			return doc.receiver_is_mixed_currency ? "چندارزی" : (value || "");
		},

		payer_exchange_rate(value, df, doc) {
			return doc.payer_is_mixed_currency
				? ""
				: spOperationList.rate(value, df, doc, doc.payer_rate_is_weighted);
		},

		receiver_exchange_rate(value, df, doc) {
			return doc.receiver_is_mixed_currency
				? ""
				: spOperationList.rate(value, df, doc, doc.receiver_rate_is_weighted);
		},
	},

	custom_filter_configs() {
		return [
			{
				fieldname: "operation_type",
				label: __("نوع"),
				fieldtype: "Select",
				options: [
					{ value: "Transfer", label: __("انتقال") },
					{ value: "Receipt", label: __("دریافت") },
					{ value: "Payment", label: __("پرداخت") },
					{ value: "Netting", label: __("تهاتر") },
					{ value: "", label: __("همه عملیات") },
				],
			},
			spOperationList.docstatusFilter(),
		];
	},

	onload(listview) {
		if (typeof smartprocess !== "undefined") smartprocess.operationList.install(listview);
		listview.page?.wrapper?.addClass?.("sp-operation-list");
		spOperationList.addDocstatusSort(listview);
		const set_primary_action = listview.set_primary_action.bind(listview);
		listview.set_primary_action = () => {
			set_primary_action();
			if (listview.can_create && !frappe.boot.read_only) {
				listview.page.set_primary_action(
					__(listview.settings.add_label),
					() => (listview.settings.primary_action ? listview.settings.primary_action() : listview.make_new_doc()),
					"add"
				);
			}
		};
		listview.set_primary_action();
	},
};
