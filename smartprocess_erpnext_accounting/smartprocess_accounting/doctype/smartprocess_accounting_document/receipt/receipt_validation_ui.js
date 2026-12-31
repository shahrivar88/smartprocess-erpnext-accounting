// Receipt validation UX. Checks run only at Add Row and Save/Submit, use the
// server preview contract, and show one message per check.
const spReceiptGuardedGrids = new WeakSet();

const spReceiptValidation = {
	// Frappe metadata is authoritative; fallback lists keep cold/test forms
	// deterministic. Numeric fields keep zero as empty/default; text fields
	// count every non-whitespace value, including zero-only identifiers.
	isNumericField(name) {
		const doctype = spReceiptConfig.CHILD_DOCTYPE;
		const df = frappe?.meta?.docfield_map?.[doctype]?.[name]
			?? (typeof frappe?.meta?.get_docfield === "function" ? frappe.meta.get_docfield(doctype, name) : null);
		const fieldtype = df?.fieldtype || (spReceiptConfig.ROW_NUMERIC_FIELDS.includes(name) ? "Currency" : "Data");
		return ["Currency", "Float", "Int", "Percent", "Check"].includes(fieldtype);
	},

	hasTextContent(value) {
		return value !== null && value !== undefined && String(value).trim() !== "";
	},

	hasNumericContent(value) {
		if (value === null || value === undefined) return false;
		if (typeof value === "string" && value.trim() === "") return false;
		return Number(value) !== 0;
	},

	hasFieldContent(name, value) {
		return this.isNumericField(name) ? this.hasNumericContent(value) : this.hasTextContent(value);
	},

	// Automatic row defaults (type, mirrored currency, posting date, base/header
	// rate, zero amount/fee, suggested account/currency, company amount) are not
	// user content. Intentional non-default rates, accounting values, fees and
	// optional details are.
	hasNonDefaultRate(row, doc) {
		const name = spReceiptConfig.rowField(doc, "exchange_rate");
		const value = row?.[name];
		if (!this.hasNumericContent(value)) return false;
		const autoRate = doc && spReceiptConfig.isBasePayer(doc)
			? 1
			: (doc && spReceiptConfig.isSameCurrency(doc) && doc.receipt_payer_exchange_rate
				? Number(doc.receipt_payer_exchange_rate) : null);
		return !(autoRate !== null && Number(value) === autoRate);
	},

	isAutoPlaceholderRow(row) {
		const baseline = row?.__sp_auto_baseline;
		if (!baseline) return false;
		return Object.keys(baseline).every((name) => {
			const current = row[name] ?? null;
			const original = baseline[name] ?? null;
			if (this.isNumericField(name)) return Number(current || 0) === Number(original || 0);
			return String(current ?? "") === String(original ?? "");
		});
	},

	autoPlaceholderBaseline(row, doc) {
		const field = (name) => spReceiptConfig.rowField(doc, name);
		const names = [
			"receipt_recipient", field("account"), field("amount"), field("description"), "payment_fee",
			field("exchange_rate"), ...spReceiptConfig.ROW_DETAIL_FIELDS,
		];
		return Object.fromEntries(names.map((name) => [name, row?.[name] ?? null]));
	},

	rowHasUserContent(row, doc = null) {
		if (!row) return false;
		if (this.isAutoPlaceholderRow(row)) return false;
		const field = (name) => spReceiptConfig.rowField(doc, name);
		if (
			this.hasFieldContent("receipt_recipient", row.receipt_recipient)
			|| this.hasFieldContent(field("account"), row[field("account")])
			|| this.hasFieldContent(field("amount"), row[field("amount")])
			|| this.hasFieldContent(field("description"), row[field("description")])
			|| this.hasFieldContent("payment_fee", row.payment_fee)
			|| this.hasNonDefaultRate(row, doc)
		) {
			return true;
		}
		return spReceiptConfig.ROW_DETAIL_FIELDS.some((name) =>
			this.hasFieldContent(name, row?.[name]),
		);
	},

	rowIssues(preview, number) {
		return (preview?.issues || []).filter((issue) => issue.row === number);
	},

	plainText(message) {
		return String(message ?? "").replace(/<[^>]*>/g, "");
	},

	messageLines(issues, escape = (value) => frappe.utils.escape_html(value)) {
		const lines = [];
		for (const issue of issues) {
			const text = escape(this.plainText(issue.message));
			const line = issue.row ? `ردیف ${issue.row}: ${text}` : text;
			if (!lines.includes(line)) {
				lines.push(line);
			}
		}
		return lines;
	},

	show(title, issues) {
		frappe.msgprint({
			title,
			indicator: "orange",
			message: this.messageLines(issues).join("<br>"),
		});
	},

	// Grid offers no before-add hook; Add Row and Duplicate both go through
	// add_new_row, so the last row is checked there.
	installAddRowGuard(frm) {
		const grid = frm.fields_dict[spReceiptConfig.TABLE]?.grid;
		if (!grid || spReceiptGuardedGrids.has(grid)) {
			return;
		}
		spReceiptGuardedGrids.add(grid);
		const addNewRow = grid.add_new_row;
		grid.add_new_row = function (...args) {
			const rows = this.frm.doc[spReceiptConfig.TABLE] || [];
			const last = rows[rows.length - 1];
			const state = spReceiptForm.state(this.frm);
			const markEnterRow = (added) => {
				if (state.nextRowAutoPlaceholder && added && typeof added === "object") {
					added.__sp_auto_placeholder = true;
					state.nextRowAutoPlaceholder = false;
				}
				return added;
			};
			if (!spReceiptConfig.isFlow(this.frm.doc) || !spReceiptValidation.rowHasUserContent(last, this.frm.doc)) {
				return markEnterRow(addNewRow.apply(this, args));
			}
			return spReceiptValidation.addAfterCheck(this.frm, rows.length, () => {
				const added = markEnterRow(addNewRow.apply(this, args));
				if (state.skipAddRowFocus) {
					state.skipAddRowFocus = false;
				} else {
					this.set_focus_on_row?.();
				}
				return added;
			});
		};
	},

	async addAfterCheck(frm, number, addRow) {
		const state = spReceiptForm.state(frm);
		if (state.addingRow) {
			return;
		}
		state.addingRow = true;
		try {
			const issues = this.rowIssues(await spReceiptSummary.refreshNow(frm), number);
			if (issues.length) {
				this.show(__("ردیف {0} کامل نیست", [number]), issues);
				return;
			}
			return addRow();
		} finally {
			state.addingRow = false;
		}
	},

	// Untouched placeholder rows are dropped while real rows exist; the server
	// stays the authority for the complete check.
	dropPlaceholderRows(frm) {
		const rows = frm.doc[spReceiptConfig.TABLE] || [];
		const placeholders = rows.filter((row) => !this.rowHasUserContent(row, frm.doc));
		if (!placeholders.length || placeholders.length === rows.length) {
			return;
		}
		for (const row of placeholders) {
			frappe.model.clear_doc(row.doctype, row.name);
		}
		frm.refresh_field(spReceiptConfig.TABLE);
	},

	async validateSave(frm) {
		this.dropPlaceholderRows(frm);
		const preview = await spReceiptSummary.refreshNow(frm);
		if (!preview || preview.ready) {
			return;
		}
		frappe.validated = false;
		this.show(__(spFlowText.of(frm.doc).incomplete), preview.issues || []);
	},
};

if (typeof module === "object" && module.exports) {
	module.exports = spReceiptValidation;
}
