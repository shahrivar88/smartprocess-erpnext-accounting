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
	// Standard list views keep cancelled documents reachable without mixing them
	// into the default active list. Saved user filters/layouts keep priority.
	docstatusViews(doctype) {
		return [
			{ key: "active", label: __("اسناد فعال"), filters: [[doctype, "docstatus", "!=", 2]] },
			{ key: "cancelled", label: __("اسناد لغوشده"), filters: [[doctype, "docstatus", "=", 2]] },
			{ key: "all", label: __("همه اسناد"), filters: [] },
		];
	},
	installDocstatusViews(listview, doctype) {
		if (!listview || listview.__spDocstatusViews) return;
		listview.__spDocstatusViews = true;
		// Route links (for example the sidebar operation filter) must not drop
		// the active-only default unless they explicitly name docstatus.
		const original = listview.parse_filters_from_route_options?.bind(listview);
		if (original) {
			listview.parse_filters_from_route_options = (...args) => {
				const filters = original(...args) || [];
				if (!filters.some((filter) => filter && filter[1] === "docstatus")) {
					filters.push([doctype, "docstatus", "!=", 2]);
				}
				return filters;
			};
		}
		const page = listview.page;
		if (!page?.add_menu_item) return;
		for (const view of this.docstatusViews(doctype)) {
			page.add_menu_item(view.label, async () => {
				const area = listview.filter_area;
				if (!area) return;
				await area.clear(false);
				if (view.filters.length) {
					await area.add(view.filters.map((filter) => [...filter]));
				} else {
					listview.start = 0;
					await listview.refresh();
				}
			});
		}
	},
};
