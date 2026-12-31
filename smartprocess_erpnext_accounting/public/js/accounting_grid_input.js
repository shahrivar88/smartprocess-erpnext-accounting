// Scoped to the app's own forms; never change Frappe prototypes or accounting values.
;(function (root) {
	const numericTypes = new Set(["Currency", "Float", "Int", "Percent"]);
	const controls = new WeakSet(), rows = new WeakSet(), forms = new WeakSet();
	const own = frm => /^SmartProcess (Accounting |Receipt Conversion$|Currency Conversion$|Financial Intermediary$)/.test(frm?.doctype || "");
	function prepare(control, frm) {
		const numeric = root.smartprocessAccounting?.numeric;
		if (!numeric || !numericTypes.has(control?.df?.fieldtype) || typeof control.format_for_input !== "function") return;
		if (!controls.has(control)) {
			controls.add(control);
			const original = control.format_for_input;
			control.format_for_input = function (value) {
				const text = original.call(this, value);
				if (!numeric.trailingZerosEnabledFor(frm.doctype, "")) return text;
				const currency = this.df.fieldtype === "Currency" ? root.frappe.meta.get_field_currency(this.df, this.doc || frm.doc) : null;
				return numeric.compactFormattedNumber(text, root.get_number_format_info(root.get_number_format(currency)).decimal_str);
			};
			if (control.$input && typeof control.set_formatted_input === "function") {
				control.set_formatted_input(typeof control.get_value === "function" ? control.get_value() : control.value);
			}
		}
		numeric.liveNumberSeparator.attach(control, () => numeric.liveSeparatorConfigFor(frm.doctype, ""));
	}
	function prepareRow(row, frm) {
		if (!row) return;
		if (!rows.has(row) && typeof row.make_control === "function") {
			rows.add(row);
			const original = row.make_control;
			row.make_control = function (column, ...args) {
				const result = original.call(this, column, ...args);
				prepare(column?.field, frm);
				return result;
			};
		}
		for (const control of [...Object.values(row.on_grid_fields_dict || {}), ...Object.values(row.grid_form?.fields_dict || {})]) prepare(control, frm);
	}
	function usable(input) {
		return input && !input.disabled && !input.readOnly && !["hidden", "checkbox", "button", "submit", "radio"].includes(input.type) && input.getClientRects().length > 0;
	}
	function nextField(fields, current) {
		const index = fields.indexOf(current);
		return index < 0 ? undefined : fields.slice(index + 1).find(field => field.editable);
	}
	function enter(event, frm) {
		if (frm.doc.docstatus !== 0 || event.key !== "Enter" || event.isComposing || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey || event.defaultPrevented) return;
		const input = event.target;
		if (!input?.matches?.("input:not([type=checkbox]):not([type=button]), select") || !usable(input)) return;
		const rowElement = input.closest(".grid-row");
		const cell = input.closest("[data-fieldname]");
		if (!rowElement || !cell || input.getAttribute("aria-expanded") === "true" || cell.querySelector(".awesomplete ul:not([hidden])")?.getClientRects().length) return;
		const gridRow = root.jQuery?.(rowElement)?.data("grid_row");
		if (!gridRow || gridRow.grid?.frm !== frm) return;
		const expanded = input.closest(".grid-form");
		if (typeof frm.__sp_amountEnter === "function" && frm.__sp_amountEnter(event, { input, rowElement, cell, gridRow, expanded })) return;
		const scope = expanded || rowElement;
		const existing = Array.from(scope.querySelectorAll("input, select, textarea")).filter(usable);
		const index = existing.indexOf(input);
		let destination = index >= 0 ? existing[index + 1] : null;
		// Inline grid cells are built lazily. Follow the actual grid column order,
		// not the RTL screen coordinates; the native click activates the next control.
		let nextCell;
		if (!expanded) {
			const fields = Array.from(rowElement.querySelectorAll(".data-row [data-fieldname]"))
				.filter(element => element.getClientRects().length && !element.parentElement?.closest("[data-fieldname]")?.closest(".data-row"))
				.map(element => {
					const name = element.dataset.fieldname;
					const df = gridRow.columns?.[name]?.df || gridRow.docfields?.find(field => field.fieldname === name);
					return { element, name, editable: df && !Number(df.read_only) && !Number(df.hidden) && !["Button", "Check", "HTML"].includes(df.fieldtype) };
				});
			const current = fields.find(field => field.name === cell.dataset.fieldname);
			nextCell = nextField(fields, current)?.element;
			if (nextCell) destination = nextCell.querySelector("input, select, textarea");
		}
		if (!usable(destination) && !nextCell) return;
		event.preventDefault();
		event.stopPropagation();
		input.blur(); // standard Frappe change/validation on blur, no manual model write
		if (!usable(destination) && nextCell) {
			nextCell.click();
			destination = nextCell.querySelector("input, select, textarea");
		}
		if (usable(destination)) {
			destination.focus();
			if (destination.tagName === "INPUT" && ["text", "search", "tel", "url", "password"].includes(destination.type)) destination.select?.();
		}
	}
	function install(frm) {
		if (!own(frm)) return;
		const wrapper = frm.wrapper?.get?.(0) || frm.wrapper;
		if (wrapper && !forms.has(frm)) {
			forms.add(frm);
			wrapper.addEventListener("keydown", event => enter(event, frm), true);
			root.jQuery?.(frm.wrapper).on("grid-row-render", (_event, row) => prepareRow(row, frm));
			// Expanded row forms and recycled controls are also prepared on focus.
			wrapper.addEventListener("focusin", event => {
				const row = root.jQuery?.(event.target.closest(".grid-row"))?.data("grid_row");
				prepareRow(row, frm);
			}, true);
		}
		for (const field of Object.values(frm.fields_dict || {})) {
			prepare(field, frm);
			for (const row of field.grid?.grid_rows || []) prepareRow(row, frm);
		}
	}
	const api = {own, prepare, prepareRow, nextField, enter, install};
	if (typeof module === "object" && module.exports && !root.document) module.exports = api;
	if (root.frappe?.ui?.form?.on) root.frappe.ui.form.on("*", {refresh: install});
})(typeof window !== "undefined" ? window : globalThis);
