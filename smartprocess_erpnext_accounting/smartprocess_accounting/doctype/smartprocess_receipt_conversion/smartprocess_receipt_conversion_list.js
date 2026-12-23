// Keep display titles scoped to the fetched list rows. Filters use the stored party ID.
const spConversionListTitles = new WeakMap();

function spAddConversionDocstatusSort(listview) {
	const selector = listview.sort_selector;
	if (!selector?.args?.options || selector.args.options.some((option) => option.fieldname === "docstatus")) {
		return;
	}
	selector.args.options.unshift({ fieldname: "docstatus", label: __("وضعیت سند") });
	selector.labels = selector.labels || {};
	selector.labels.docstatus = __("وضعیت سند");
}

async function spLoadConversionListTitles(listview) {
	const rows = listview.data;
	const groups = new Map();
	for (const row of rows) {
		const type = row.source_party_type;
		if (!row.source_party || !type || spConversionListTitles.has(row) || !frappe.model.can_read(type)) {
			continue;
		}
		if (!groups.has(type)) groups.set(type, []);
		groups.get(type).push(row);
	}
	// A restricted party type must not suppress titles for the other types.
	await Promise.allSettled(Array.from(groups, async ([type, parties]) => {
		await frappe.model.with_doctype(type);
		const field = frappe.get_meta(type).title_field;
		if (!field || field === "name") return;
		const names = [...new Set(parties.map(row => row.source_party))];
		const records = await frappe.xcall("frappe.client.get_list", {
			doctype: type, fields: ["name", field], filters: { name: ["in", names] },
			limit_page_length: names.length,
		});
		const titles = new Map(records.map(record => [record.name, record[field]]));
		for (const row of parties) {
			spConversionListTitles.set(row, titles.get(row.source_party) || row.source_party);
		}
	}));
	if (rows !== listview.data) return;
	const titlesByRow = new Map(rows.map(row => [row.name, spConversionListTitles.get(row)]));
	listview.$result.find("[data-sp-party-row]").each(function () {
		const title = titlesByRow.get(this.dataset.spPartyRow);
		if (title) this.textContent = title;
	});
}

// The Select formatter translates without context; the mode labels live in the DocType context only.
frappe.listview_settings["SmartProcess Receipt Conversion"] = {
	add_fields: ["source_party_type", "target_party_type", "target_party"],
	filters: [["SmartProcess Receipt Conversion", "docstatus", "!=", 2]],
	async refresh(listview) {
		await spLoadConversionListTitles(listview);
		if (typeof smartprocess !== "undefined") await smartprocess.operationList.loadDynamicTitles(listview, [["target_party", "target_party_type"]]);
	},
	custom_filter_configs() {
		return [
			{
				fieldname: "docstatus",
				label: __("وضعیت سند"),
				fieldtype: "Select",
				options: [
					{ value: "0", label: __("پیش‌نویس") },
					{ value: "1", label: __("ثبت‌شده") },
					{ value: "2", label: __("لغوشده") },
				],
			},
		];
	},
	onload(listview) {
		if (typeof smartprocess !== "undefined") {
			smartprocess.operationList.install(listview);
			smartprocess.operationList.installDocstatusViews(listview, "SmartProcess Receipt Conversion");
		}
		spAddConversionDocstatusSort(listview);
	},
	formatters: {
		target_party(value, df, doc) { return smartprocess.operationList.partyCell("target_party", value, doc); },
		source_party(value, df, doc) {
			if (!value) return "";
			const escape = frappe.utils.escape_html;
			const title = spConversionListTitles.get(doc) || value;
			return `<a class="filterable ellipsis" data-filter="source_party,=,${escape(value)}" data-sp-party-row="${escape(doc.name)}">${escape(title)}</a>`;
		},
		conversion_mode(value) {
			return frappe.utils.escape_html(__(value || "", null, "SmartProcess Receipt Conversion"));
		},
	},
};
