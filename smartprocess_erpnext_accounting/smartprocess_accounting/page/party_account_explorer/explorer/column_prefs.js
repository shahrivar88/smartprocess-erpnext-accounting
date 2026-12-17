// Keep widths and column layouts in Frappe's per-user settings.
const PAE_SETTINGS_KEY = "Party Account Explorer";
const PAE_MIN_WIDTH = 40;
const PAE_MAX_WIDTH = 900;

class PaeColumnPrefs {
	constructor(store) {
		this.store = store;
		this.widths = {};
		this.layouts = {};
		this.loaded = null;
		this.timer = null;
		this.pending_save = Promise.resolve();
	}

	load() {
		if (!this.loaded) {
			this.loaded = Promise.resolve(this.store.get(PAE_SETTINGS_KEY))
				.then((settings) => {
					settings = settings || {};
					// save() diffs against this cache; filling it keeps other tables' widths.
					this.store[PAE_SETTINGS_KEY] = settings;
					this.widths = PaeColumnPrefs.clean(settings.column_widths);
					this.layouts = settings.column_layouts || {};
				})
				.catch(() => {
					this.widths = {};
				});
		}
		return this.loaded;
	}

	static clean(stored) {
		const out = {};
		Object.entries(stored && typeof stored === "object" ? stored : {}).forEach(([table, columns]) => {
			if (!columns || typeof columns !== "object") {
				return;
			}
			out[table] = {};
			Object.entries(columns).forEach(([column, width]) => {
				const value = PaeColumnPrefs.clamp(width);
				if (value) {
					out[table][column] = value;
				}
			});
		});
		return out;
	}

	static clamp(width) {
		const value = Math.round(Number(width));
		if (!Number.isFinite(value) || value <= 0) {
			return null;
		}
		return Math.min(Math.max(value, PAE_MIN_WIDTH), PAE_MAX_WIDTH);
	}

	width(table, column, fallback) {
		return (this.widths[table] && this.widths[table][column]) || fallback;
	}

	layout(table, columns) {
		const available = new Map(columns.map((column) => [column.key, column]));
		const entries = Array.isArray(this.layouts[table]) ? this.layouts[table] : [];
		const layout = [];
		for (const entry of entries) {
			if (!entry || !available.has(entry.key)) {
				continue;
			}
			layout.push({ ...available.get(entry.key), visible: entry.visible !== false });
			available.delete(entry.key);
		}
		return layout.concat(Array.from(available.values(), (column) => ({ ...column, visible: true })));
	}

	visible_columns(table, columns) {
		const visible = this.layout(table, columns).filter((column) => column.visible);
		return visible.length ? visible : columns;
	}

	configure(table, columns, render) {
		const dialog = new frappe.ui.Dialog({
			title: __("تنظیم ستون‌ها"),
			fields: [
				{
					fieldname: "columns",
					fieldtype: "Table",
					label: __("ستون‌ها"),
					in_place_edit: true,
					cannot_add_rows: true,
					cannot_delete_rows: true,
					data: this.layout(table, columns).map((column) => ({
						column_key: column.key,
						label: column.label,
						visible: Number(column.visible),
					})),
					fields: [
						{ fieldname: "column_key", fieldtype: "Data", hidden: 1 },
						{ fieldname: "label", label: __("ستون"), fieldtype: "Data", read_only: 1, in_list_view: 1, columns: 7 },
						{ fieldname: "visible", label: __("نمایش"), fieldtype: "Check", in_list_view: 1, columns: 2 },
					],
				},
			],
			primary_action_label: __("ذخیره"),
			primary_action: ({ columns: rows }) => {
				const layout = rows.map((row) => ({ key: row.column_key, visible: Boolean(Number(row.visible)) }));
				if (!layout.some((column) => column.visible)) {
					frappe.msgprint(__("حداقل یک ستون را انتخاب کنید."));
					return;
				}
				// The overview's ledger-kind column only exists in mixed mode.
				const current_keys = new Set(columns.map((column) => column.key));
				const previous = Array.isArray(this.layouts[table]) ? this.layouts[table] : [];
				previous.forEach((entry, index) => {
					if (entry && !current_keys.has(entry.key)) {
						layout.splice(index, 0, entry);
					}
				});
				return this.save("column_layouts", { [table]: layout }).then(() => {
					this.layouts[table] = layout;
					dialog.hide();
					render();
				});
			},
		});
		dialog.show();
	}

	save(key, value) {
		// Frappe writes the whole user-settings record. Serialize saves from both views.
		this.pending_save = this.pending_save.catch(() => {}).then(() => this.store.save(PAE_SETTINGS_KEY, key, value));
		return this.pending_save;
	}

	remember(table, column, width) {
		const value = PaeColumnPrefs.clamp(width);
		this.widths[table] = { ...(this.widths[table] || {}) };
		if (value) {
			this.widths[table][column] = value;
		} else {
			delete this.widths[table][column];
		}
		clearTimeout(this.timer);
		this.timer = setTimeout(() => this.persist(table), 400);
	}

	persist(table) {
		return this.save("column_widths", { [table]: this.widths[table] });
	}

	// Drag the handle at a header cell's end edge; double-click restores the default.
	attach($table, table) {
		const rtl = $table.css("direction") === "rtl";
		$table.find("th[data-col]").each((_index, th) => {
			const $handle = $('<span class="sp-col-resizer"></span>').appendTo(th);
			$handle.on("mousedown", (event) => this.drag(event, $table, $(th), table, rtl));
			$handle.on("click", (event) => event.stopPropagation());
			$handle.on("dblclick", (event) => {
				event.stopPropagation();
				const column = $(th).attr("data-col");
				const fallback = cint($(th).attr("data-default-width"));
				$table.find(`col[data-col="${column}"]`).css("width", `${fallback}px`);
				this.remember(table, column, null);
			});
		});
	}

	drag(event, $table, $th, table, rtl) {
		event.preventDefault();
		event.stopPropagation();
		const column = $th.attr("data-col");
		const $col = $table.find(`col[data-col="${column}"]`);
		const start_x = event.pageX;
		const start_width = $th.outerWidth();
		$("body").addClass("sp-col-resizing");
		const move = (e) => {
			const delta = rtl ? start_x - e.pageX : e.pageX - start_x;
			$col.css("width", `${PaeColumnPrefs.clamp(start_width + delta)}px`);
		};
		const stop = () => {
			$(document).off("mousemove.sp_resize mouseup.sp_resize");
			$("body").removeClass("sp-col-resizing");
			this.remember(table, column, parseFloat($col.css("width")));
		};
		$(document).on("mousemove.sp_resize", move).on("mouseup.sp_resize", stop);
	}
}

if (typeof module === "object" && module.exports) {
	module.exports = { PaeColumnPrefs, PAE_SETTINGS_KEY };
}
