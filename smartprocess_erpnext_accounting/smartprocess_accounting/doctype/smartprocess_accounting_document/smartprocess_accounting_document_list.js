// Only the list's create button is renamed; the DocType label, routes, permissions and
// the create flow stay standard. Frappe rebuilds the button after a selection is
// cleared, so the label is reapplied each time Frappe sets it.
// The list keeps one stored rate when every row agrees, and marks a weighted
// effective rate when the rows carry different rates.
const spOperationList = {
	OPERATION_LABELS: {
		Transfer: "تهاتر",
		Receipt: "دریافت",
		Payment: "پرداخت",
		Netting: "انتقال",
	},

	operationLabel(value) {
		return this.OPERATION_LABELS[value] || value || "";
	},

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

const SP_OPERATION_TITLE_BATCH = 100;
const spOperationTitleRequests = new WeakMap();

function spPartyTitleBatches(names, size = SP_OPERATION_TITLE_BATCH) {
	const unique = [...new Set(names.filter(Boolean))];
	const batches = [];
	for (let index = 0; index < unique.length; index += size) {
		batches.push(unique.slice(index, index + size));
	}
	return batches;
}

function spApplyOperationTitles(listview, rows, rowByName, result) {
	if (!result) return;
	for (const [name, labels] of Object.entries(result)) {
		const row = rowByName.get(name);
		if (!row) continue;
		const current = spOperationPartyTitles.get(row) || {};
		spOperationPartyTitles.set(row, { ...current, ...(labels || {}) });
	}
	listview.$result?.find("[data-sp-party-row][data-sp-party-field]").each(function () {
		const row = rowByName.get(this.dataset.spPartyRow);
		const title = row && spOperationPartyTitles.get(row)?.[this.dataset.spPartyField];
		if (title) this.textContent = title;
	});
}

async function spLoadOperationPartyTitles(listview) {
	const rows = listview.data || [];
	if (!rows.length || !listview.$result) return;
	const request = (spOperationTitleRequests.get(listview) || 0) + 1;
	spOperationTitleRequests.set(listview, request);
	const pending = rows.filter((row) => row?.name && !spOperationPartyTitles.has(row));
	const batches = spPartyTitleBatches(pending.map((row) => row.name));
	if (!batches.length) return;
	const rowByName = new Map(rows.map((row) => [row.name, row]));
	const stale = () => spOperationTitleRequests.get(listview) !== request || rows !== listview.data;
	for (const batch of batches) {
		if (stale()) return;
		try {
			// Sequential batches of at most 100 keep the server contract and avoid
			// a burst of connections on large lists.
			const result = await frappe.xcall(
				"smartprocess_erpnext_accounting.smartprocess_accounting.source_document_query.get_operation_list_party_titles",
				{document_names: batch},
			);
			if (stale()) return;
			spApplyOperationTitles(listview, rows, rowByName, result);
		} catch (_) {
			// A failed batch must not hide titles from successful batches or
			// replace the stored ID with guessed data.
		}
	}
}

// Curated operation-independent list columns. Applied only to this list's
// presentation and column chooser; shared metadata and other lists stay untouched.
const SP_DOCUMENT_LIST_DOCTYPE = "SmartProcess Accounting Document";
const SP_DOCUMENT_LIST_COLUMNS = [
	{ fieldname: "name", label: "شماره سند" },
	{ fieldname: "status_field", label: "وضعیت" },
	{ fieldname: "posting_date", label: "تاریخ ثبت" },
	{ fieldname: "operation_type", label: "نوع عملیات" },
	{ fieldname: "payer_party", label: "پرداخت‌کننده" },
	{ fieldname: "payer_account", label: "معین پرداخت‌کننده" },
	{ fieldname: "payer_total_amount", label: "مبلغ پرداخت‌کننده" },
	{ fieldname: "payer_currency", label: "ارز پرداخت‌کننده" },
	{ fieldname: "payer_exchange_rate", label: "نرخ ارز پرداخت‌کننده" },
	{ fieldname: "receiver_party", label: "دریافت‌کننده" },
	{ fieldname: "receiver_account", label: "معین دریافت‌کننده" },
	{ fieldname: "receiver_total_amount", label: "مبلغ دریافت‌کننده" },
	{ fieldname: "receiver_currency", label: "ارز دریافت‌کننده" },
	{ fieldname: "receiver_exchange_rate", label: "نرخ ارز دریافت‌کننده" },
	{ fieldname: "general_description", label: "شرح" },
	{ fieldname: "general_reference", label: "شماره مرجع", optional: true },
	{ fieldname: "company", label: "شرکت", optional: true },
	{ fieldname: "payment_fee_total", label: "کارمزد", optional: true },
];
const SP_DOCUMENT_LIST_ALLOWED = Object.fromEntries(SP_DOCUMENT_LIST_COLUMNS.map((column) => [column.fieldname, column]));
const SP_DOCUMENT_LIST_DEFAULT = SP_DOCUMENT_LIST_COLUMNS
	.filter((column) => !column.optional)
	.map((column) => ({ fieldname: column.fieldname, label: column.label }));

const spDocumentListColumns = {
	allowed: SP_DOCUMENT_LIST_COLUMNS,
	defaultFields() {
		return SP_DOCUMENT_LIST_DEFAULT.map((column) => ({ ...column }));
	},

	parseFields(value) {
		if (Array.isArray(value)) return value;
		if (typeof value !== "string" || !value) return [];
		try {
			const parsed = JSON.parse(value);
			return Array.isArray(parsed) ? parsed : [];
		} catch (_) {
			return [];
		}
	},

	cleanFields(fields) {
		const cleaned = [];
		const seen = new Set();
		for (const field of this.parseFields(fields)) {
			const fieldname = field?.fieldname;
			const allowed = SP_DOCUMENT_LIST_ALLOWED[fieldname];
			if (!allowed || seen.has(fieldname)) continue;
			seen.add(fieldname);
			const entry = { fieldname, label: allowed.label };
			if (field.width !== undefined && field.width !== null && field.width !== "") entry.width = field.width;
			if (field.type) entry.type = field.type;
			cleaned.push(entry);
		}
		if (!cleaned.length) return this.defaultFields();
		if (cleaned[0].fieldname !== "name") {
			cleaned.unshift({ fieldname: "name", label: SP_DOCUMENT_LIST_ALLOWED.name.label });
		}
		return cleaned;
	},

	currentFields(listview) {
		return this.cleanFields(listview.list_view_settings?.fields);
	},

	writeSettingsFields(listview, fields) {
		listview.list_view_settings = {
			...(listview.list_view_settings || {}),
			fields: JSON.stringify(fields),
		};
	},

	filteredMeta(meta) {
		if (!meta) return meta;
		const byName = new Map((meta.fields || []).map((field) => [field.fieldname, field]));
		const fields = SP_DOCUMENT_LIST_COLUMNS
			.filter((column) => !["name", "status_field"].includes(column.fieldname))
			.map((column) => {
				const field = byName.get(column.fieldname);
				return field ? { ...field, label: column.label } : null;
			})
			.filter(Boolean);
		return { ...meta, fields };
	},

	applyColumnLabels(listview) {
		const columns = (listview.columns || []).filter((column) => {
			if (column.type === "Tag") return true;
			if (column.type === "Status") return true;
			const fieldname = column.df?.fieldname;
			return fieldname === "name" || Boolean(SP_DOCUMENT_LIST_ALLOWED[fieldname]);
		});
		for (const column of columns) {
			if (column.type === "Tag") continue;
			if (column.type === "Status" || column.df?.fieldname === "status_field") {
				column.type = "Status";
				column.df = { ...(column.df || {}), fieldname: "status_field", label: SP_DOCUMENT_LIST_ALLOWED.status_field.label };
				continue;
			}
			const fieldname = column.df?.fieldname === "name" ? "name" : column.df?.fieldname;
			const allowed = SP_DOCUMENT_LIST_ALLOWED[fieldname];
			if (!allowed) continue;
			column.df = { ...(column.df || {}), fieldname, label: allowed.label };
			if (fieldname === "name") column.type = "Subject";
		}
		listview.columns = columns;
	},

	installSettingsDialog(listview) {
		if (typeof listview.show_list_settings !== "function" || listview.__spDocumentListSettings) return;
		const originalShow = listview.show_list_settings.bind(listview);
		listview.__spDocumentListSettings = true;
		listview.show_list_settings = (...args) => {
			const open = () => {
				const originalGetMeta = frappe.get_meta;
				const originalGetDocfield = frappe.meta?.get_docfield;
				const meta = spDocumentListColumns.filteredMeta(originalGetMeta.call(frappe, SP_DOCUMENT_LIST_DOCTYPE));
				frappe.get_meta = function (doctype, ...rest) {
					return doctype === SP_DOCUMENT_LIST_DOCTYPE ? meta : originalGetMeta.call(this, doctype, ...rest);
				};
				if (frappe.meta && originalGetDocfield) {
					frappe.meta.get_docfield = function (doctype, fieldname, name) {
						const allowed = doctype === SP_DOCUMENT_LIST_DOCTYPE && SP_DOCUMENT_LIST_ALLOWED[fieldname];
						if (!allowed) return originalGetDocfield.call(this, doctype, fieldname, name);
						const original = originalGetDocfield.call(this, doctype, fieldname, name);
						return { ...(original || {}), fieldname, label: allowed.label, ...(fieldname === "name" ? { fieldtype: "Data" } : {}) };
					};
				}
				try {
					return originalShow(...args);
				} finally {
					frappe.get_meta = originalGetMeta;
					if (frappe.meta && originalGetDocfield) frappe.meta.get_docfield = originalGetDocfield;
				}
			};
			if (frappe.model?.with_doctype) frappe.model.with_doctype("List View Settings", open);
			else open();
		};
	},

	install(listview) {
		if (!listview || listview.__spDocumentListColumns) return;
		listview.__spDocumentListColumns = true;
		const baseSetup = typeof listview.setup_columns === "function" ? listview.setup_columns.bind(listview) : null;
		if (baseSetup) {
			listview.setup_columns = (fieldsOverride = null) => {
				const override = Array.isArray(fieldsOverride) && fieldsOverride.length ? fieldsOverride : null;
				const fields = override ? this.cleanFields(override) : this.currentFields(listview);
				this.writeSettingsFields(listview, fields);
				const result = baseSetup(fields);
				this.applyColumnLabels(listview);
				this.writeSettingsFields(listview, fields);
				return result;
			};
		}
		this.installSettingsDialog(listview);
		if (baseSetup) {
			const pending = listview.setup_columns();
			if (pending && typeof pending.catch === "function") pending.catch(() => {});
			if (typeof listview.render_header === "function") listview.render_header(true);
		}
	},
};

frappe.listview_settings["SmartProcess Accounting Document"] = {
	column_policy: spDocumentListColumns,
	add_label: "افزودن رسید هوشمند",
	// Active documents are the default list; cancelled documents stay reachable
	// through the standard filters/views. Saved user filters keep priority in Frappe.
	filters: [["SmartProcess Accounting Document", "docstatus", "!=", 2]],
	refresh: spLoadOperationPartyTitles,

	// The list's Type filter. Historical conversion documents stay in the data
	// and open from any view, but the filter offers only the live operations
	// plus the unfiltered list.
	formatters: {
		operation_type(value) { return spOperationList.operationLabel(value); },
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
					{ value: "Transfer", label: __("تهاتر") },
					{ value: "Receipt", label: __("دریافت") },
					{ value: "Payment", label: __("پرداخت") },
					{ value: "Netting", label: __("انتقال") },
					{ value: "", label: __("همه عملیات") },
				],
			},
			spOperationList.docstatusFilter(),
		];
	},

	onload(listview) {
		if (typeof smartprocess !== "undefined") {
			smartprocess.operationList.install(listview);
			smartprocess.operationList.installDocstatusViews(listview, "SmartProcess Accounting Document");
		}
		spDocumentListColumns.install(listview);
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
