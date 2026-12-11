// List-only presentation. Never persist defaults or mutate shared DocType meta.
frappe.provide("smartprocess");
smartprocess.operationList = {
	install(listview) {
		if (listview.__spNumberFirst) return;
		listview.__spNumberFirst = true;
		const setup = listview.setup_columns.bind(listview);
		const normalize = () => {
			const columns = listview.columns;
			if (!columns?.length) return;
			const subject = columns[0];
			const id = { fieldname: "name", label: __("ID") };
			if (subject.df?.fieldname !== "name") {
				const title = subject.df;
				columns[0] = { type: "Subject", df: id };
				const oldId = columns.findIndex((col, index) => index > 0 && col.df?.fieldname === "name");
				if (oldId >= 0) columns.splice(oldId, 1);
				let index = columns[1]?.type === "Tag" ? 2 : 1;
				try {
					const order = JSON.parse(listview.list_view_settings.fields || "[]");
					const position = order.findIndex(f => f.fieldname === title.fieldname);
					if (position >= 0) {
						const before = new Set(order.slice(0, position).map(f => f.fieldname));
						index += columns.slice(index).filter(c => before.has(c.type === "Status" ? "status_field" : c.df?.fieldname)).length;
					}
				} catch (_) { /* native defaults */ }
				columns.splice(index, 0, { type: "Field", df: title });
			}
			// Native settings fixes the first entry. Normalize the in-memory
			// settings only; keep every selected column and its relative order.
			const settings = listview.list_view_settings || {};
			let saved;
			try { saved = settings.fields ? JSON.parse(settings.fields) : null; } catch (_) { return; }
			const fields = Array.isArray(saved) ? saved : [
				...(frappe.has_indicator(listview.doctype) ? [{fieldname: "status_field", label: __("Status"), type: "Status"}] : []),
				...listview.meta.fields.filter(df => df.in_list_view && !frappe.model.no_value_type.includes(df.fieldtype))
					.map(df => ({fieldname: df.fieldname, label: df.label})),
			];
			if (subject.df?.fieldname && subject.df.fieldname !== "name" && !fields.some(f => f.fieldname === subject.df.fieldname)) {
				fields.unshift({fieldname: subject.df.fieldname, label: subject.df.label});
			}
			listview.list_view_settings = {...settings, fields: JSON.stringify([id, ...fields.filter(f => f.fieldname !== "name")])};
		};
		listview.setup_columns = (...args) => { setup(...args); normalize(); };
		normalize();
		listview.render_header(true);
	},
	// Native Dynamic Link values remain IDs. Resolve only readable party records
	// and update the text of the rendered filter link, not its filter value.
	partyCell(field, value, doc) {
		if (!value) return "";
		const escape = frappe.utils.escape_html;
		return `<a class="filterable ellipsis" data-filter="${field},=,${escape(value)}" data-sp-dynamic-row="${escape(doc.name)}" data-sp-dynamic-field="${field}">${escape(value)}</a>`;
	},
	async loadDynamicTitles(listview, fields) {
		const rows = listview.data || [];
		const groups = new Map(), titles = new Map();
		const displayFields = {Customer: "customer_name", Supplier: "supplier_name", Employee: "employee_name",
			Shareholder: "title", "SmartProcess Financial Intermediary": "intermediary_name"};
		for (const row of rows) for (const [field, typeField] of fields) {
			const type = row[typeField], name = row[field];
			if (!name || !displayFields[type] || !frappe.model.can_read(type)) continue;
			if (!groups.has(type)) groups.set(type, new Set());
			groups.get(type).add(name);
		}
		await Promise.allSettled(Array.from(groups, async ([type, names]) => {
			const field = displayFields[type];
			const data = await frappe.xcall("frappe.client.get_list", {
				doctype: type, fields: ["name", field], filters: {name: ["in", [...names]]},
				limit_page_length: names.size,
			});
			titles.set(type, new Map(data.map(row => [row.name, row[field]])));
		}));
		if (rows !== listview.data) return;
		const lookup = new Map(rows.map(row => [row.name, row]));
		const typeFields = new Map(fields);
		listview.$result?.find("[data-sp-dynamic-row]").each(function () {
			const row = lookup.get(this.dataset.spDynamicRow), field = this.dataset.spDynamicField;
			const title = row && titles.get(row[typeFields.get(field)])?.get(row[field]);
			if (title) this.textContent = title;
		});
	},
	statusFilter() {
		return {fieldname: "docstatus", label: __("وضعیت سند"), fieldtype: "Select", options: [
			{value: "0", label: __("پیش‌نویس")}, {value: "1", label: __("ثبت‌شده")}, {value: "2", label: __("لغوشده")},
		]};
	},
};
