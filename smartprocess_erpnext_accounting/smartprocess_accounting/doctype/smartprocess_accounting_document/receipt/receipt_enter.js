// Enter in an amount cell moves to the next existing row amount, or adds one
// row through the existing Add Row/inheritance path. No accounting values here.
const spReceiptEnter = {
	fieldName(doc) {
		return spReceiptConfig.rowField(doc, "amount");
	},

	normalizeDigits(value) {
		return String(value ?? "")
			.replace(/[\u06F0-\u06F9]/g, (char) => String(char.charCodeAt(0) - 0x06F0))
			.replace(/[\u0660-\u0669]/g, (char) => String(char.charCodeAt(0) - 0x0660));
	},

	numberFormat(frm) {
		let info = null;
		try {
			const format = typeof get_number_format === "function" ? get_number_format() : null;
			if (format && typeof get_number_format_info === "function") info = get_number_format_info(format);
		} catch (_) {
			info = null;
		}
		const live = globalThis.smartprocessAccounting?.numeric?.liveSeparatorConfigFor?.(frm?.doctype || "", "") || {};
		return {
			decimal: info?.decimal_str || live.decimal_str || ".",
			groups: new Set([info?.group_sep, live.group_str, live.separator].filter(Boolean)),
		};
	},

	parseAmount(value, frm) {
		if (value === null || value === undefined) return null;
		let text = this.normalizeDigits(String(value).trim());
		if (!text) return null;
		const { decimal, groups } = this.numberFormat(frm);
		text = text.replace(/\u066C/g, "").replace(/\u066B/g, decimal);
		for (const group of groups) {
			if (group && group !== decimal) text = text.split(group).join("");
		}
		if (decimal !== ".") text = text.split(decimal).join(".");
		text = text.replace(/\s+/g, "");
		if (!/^\d+(?:\.\d+)?$/.test(text)) return null;
		const amount = Number(text);
		return Number.isFinite(amount) && amount > 0 ? amount : null;
	},

	controlInput(control) {
		const $input = control?.$input;
		if (!$input) return null;
		return typeof $input.get === "function" ? $input.get(0) : $input;
	},

	controlFor(gridRow, fieldname) {
		return gridRow?.on_grid_fields_dict?.[fieldname]
			|| gridRow?.grid_form?.fields_dict?.[fieldname]
			|| gridRow?.columns?.[fieldname]?.field
			|| null;
	},

	focusable(input) {
		if (!input || input.disabled || input.readOnly || typeof input.focus !== "function") return false;
		if (typeof input.getClientRects === "function" && !input.getClientRects().length) return false;
		return true;
	},

	async commitInput(input, control, frm) {
		if (!input) return;
		if (typeof input.value === "string" && /[\u06F0-\u06F9\u0660-\u0669\u066B\u066C]/.test(input.value)) {
			const { decimal } = this.numberFormat(frm);
			input.value = this.normalizeDigits(input.value).replace(/\u066C/g, "").replace(/\u066B/g, decimal);
		}
		if (control && typeof control.parse_validate_and_set_in_model === "function") {
			const value = typeof control.get_input_value === "function" ? control.get_input_value() : input.value;
			await control.parse_validate_and_set_in_model(value);
		} else if (control && typeof control.set_value === "function") {
			await control.set_value(input.value);
		} else if (typeof input.blur === "function") {
			input.blur();
		}
		if (typeof input.blur === "function") input.blur();
	},

	nextFrame() {
		const raf = globalThis.requestAnimationFrame;
		return new Promise((resolve) => (typeof raf === "function" ? raf(() => resolve()) : setTimeout(resolve, 0)));
	},

	async focusRowAmount(frm, grid, rowName) {
		if (!grid || frm.doc.docstatus !== 0 || !spReceiptConfig.isFlow(frm.doc)) return false;
		const fieldname = this.fieldName(frm.doc);
		const rows = frm.doc[spReceiptConfig.TABLE] || [];
		const index = rows.findIndex((row) => row.name === rowName);
		for (let attempt = 0; attempt < 4; attempt += 1) {
			const gridRow = (grid.grid_rows || []).find((row) => row.doc?.name === rowName)
				|| (index >= 0 ? grid.grid_rows?.[index] : null);
			if (gridRow) {
				if (typeof gridRow.toggle_editable_row === "function"
					&& (typeof grid.allow_on_grid_editing !== "function" || grid.allow_on_grid_editing())) {
					gridRow.toggle_editable_row(true);
				} else if (typeof gridRow.toggle_view === "function") {
					gridRow.toggle_view(true);
				}
				const control = this.controlFor(gridRow, fieldname);
				let input = this.controlInput(control);
				if (!this.focusable(input)) {
					const rowElement = gridRow.row?.get?.(0) || gridRow.row;
					const cell = rowElement?.querySelector?.(`[data-fieldname="${fieldname}"]`);
					input = cell?.querySelector?.("input, textarea, select") || input;
				}
				if (this.focusable(input)) {
					input.focus();
					if (typeof input.select === "function" && input.value) input.select();
					return true;
				}
			}
			if (attempt < 3) await this.nextFrame();
		}
		return false;
	},

	async waitForRowReady(row, frm) {
		if (!row) return;
		for (let i = 0; i < 8; i += 1) {
			if (row.__sp_row_add_ready) {
				await row.__sp_row_add_ready.catch(() => {});
				return;
			}
			if (!row.__sp_auto_placeholder && i > 0) break;
			await Promise.resolve();
		}
		if (!row.__sp_auto_placeholder) {
			row.__sp_auto_placeholder = true;
			row.__sp_auto_baseline = spReceiptValidation.autoPlaceholderBaseline(row, frm.doc);
		}
		if (row.__sp_auto_placeholder && !row.__sp_auto_baseline) {
			row.__sp_auto_baseline = spReceiptValidation.autoPlaceholderBaseline(row, frm.doc);
		}
	},

	async addNextRow(frm, grid, input, control) {
		const state = spReceiptForm.state(frm);
		try {
			await this.commitInput(input, control, frm);
			if (frm.doc.docstatus !== 0 || !spReceiptConfig.isFlow(frm.doc)) return null;
			const rows = frm.doc[spReceiptConfig.TABLE] || [];
			const before = new Set(rows.map((candidate) => candidate.name));
			state.skipAddRowFocus = true;
			state.nextRowAutoPlaceholder = true;
			let added;
			try {
				added = await grid.add_new_row(null, null, true);
			} finally {
				state.nextRowAutoPlaceholder = false;
			}
			const newRow = added && typeof added === "object"
				? added
				: (frm.doc[spReceiptConfig.TABLE] || []).find((candidate) => !before.has(candidate.name));
			if (!newRow) return null;
			await this.waitForRowReady(newRow, frm);
			if (frm.doc.docstatus !== 0) return newRow;
			await this.focusRowAmount(frm, grid, newRow.name);
			return newRow;
		} finally {
			state.skipAddRowFocus = false;
			state.nextRowAutoPlaceholder = false;
		}
	},

	handle(frm, event, context) {
		if (!spReceiptConfig.isFlow(frm?.doc) || frm.doc.docstatus !== 0) return false;
		if (!event || (event.key !== "Enter" && event.keyCode !== 13)) return false;
		if (event.isComposing || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey || event.defaultPrevented) return false;
		const { input, cell, gridRow } = context || {};
		const fieldname = this.fieldName(frm.doc);
		const cellField = cell?.dataset?.fieldname || cell?.getAttribute?.("data-fieldname");
		if (!input || cellField !== fieldname) return false;
		const grid = gridRow?.grid || frm.fields_dict?.[spReceiptConfig.TABLE]?.grid;
		if (!grid || grid.frm !== frm) return false;
		if (typeof grid.is_editable === "function" && !grid.is_editable()) return false;
		const rows = frm.doc[spReceiptConfig.TABLE] || [];
		const index = rows.findIndex((row) => row.name === gridRow?.doc?.name);
		if (index < 0) return false;
		const state = spReceiptForm.state(frm);
		if (state.enterBusy || event.repeat) {
			event.preventDefault();
			event.stopPropagation();
			return true;
		}
		const control = this.controlFor(gridRow, fieldname);
		if (index < rows.length - 1) {
			event.preventDefault();
			event.stopPropagation();
			void this.commitInput(input, control, frm);
			void this.focusRowAmount(frm, grid, rows[index + 1].name);
			return true;
		}
		if (!this.parseAmount(input.value, frm)) return false;
		event.preventDefault();
		event.stopPropagation();
		state.enterBusy = true;
		const pending = this.addNextRow(frm, grid, input, control);
		state.enterPromise = pending;
		void pending.finally(() => {
			if (state.enterPromise === pending) {
				state.enterBusy = false;
				state.enterPromise = null;
			}
		}).catch(() => {});
		return true;
	},

	install(frm) {
		if (!frm) return;
		frm.__sp_amountEnter = (event, context) => this.handle(frm, event, context);
	},
};

if (typeof module === "object" && module.exports) {
	module.exports = spReceiptEnter;
}
