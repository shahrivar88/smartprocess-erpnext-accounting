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
		this.sortable = null;
		this.dragging = false;
		this.last_drag_end = 0;
	}

	load() {
		if (!this.loaded) {
			this.loaded = Promise.resolve(this.store.get(PAE_SETTINGS_KEY))
				.then((settings) => {
					settings = settings || {};
					// save() diffs against this cache; filling it keeps other tables' widths.
					this.store[PAE_SETTINGS_KEY] = settings;
					this.widths = PaeColumnPrefs.clean(settings.column_widths);
					this.layouts = PaeColumnPrefs.clean_layouts(settings.column_layouts);
				})
				.catch(() => {
					this.widths = {};
					this.layouts = {};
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

	static clean_layouts(stored) {
		const out = {};
		if (!stored || typeof stored !== "object") {
			return out;
		}
		Object.entries(stored).forEach(([table, entries]) => {
			if (!Array.isArray(entries)) {
				return;
			}
			const seen = new Set();
			const clean = [];
			entries.forEach((entry) => {
				if (!entry || typeof entry.key !== "string" || !entry.key || seen.has(entry.key)) {
					return;
				}
				seen.add(entry.key);
				const hidden = entry.visible === false || entry.visible === 0 || entry.visible === "0";
				clean.push({ key: entry.key, visible: !hidden });
			});
			out[table] = clean;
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

	_layout_entries(table) {
		return Array.isArray(this.layouts[table]) ? this.layouts[table] : [];
	}

	layout(table, columns) {
		const available = new Map(columns.map((column) => [column.key, column]));
		const entries = this._layout_entries(table);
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

	// Save the current order/visibility while keeping columns that are only
	// available in another mode (for example the mixed-overview ledger kind).
	merge_layout(table, current_rows) {
		const previous = this._layout_entries(table);
		const current_keys = new Set(current_rows.map((row) => row.key));
		const layout = current_rows.map((row) => ({ key: row.key, visible: row.visible !== false }));
		const missing = previous.filter((entry) => entry && entry.key && !current_keys.has(entry.key));
		missing.forEach((entry) => {
			const old_index = previous.indexOf(entry);
			let inserted = false;
			for (let index = old_index - 1; index >= 0; index--) {
				const target = layout.findIndex((row) => row.key === previous[index].key);
				if (target >= 0) {
					layout.splice(target + 1, 0, { key: entry.key, visible: entry.visible !== false });
					inserted = true;
					break;
				}
			}
			if (!inserted) {
				for (let index = old_index + 1; index < previous.length; index++) {
					const target = layout.findIndex((row) => row.key === previous[index].key);
					if (target >= 0) {
						layout.splice(target, 0, { key: entry.key, visible: entry.visible !== false });
						inserted = true;
						break;
					}
				}
			}
			if (!inserted) {
				layout.push({ key: entry.key, visible: entry.visible !== false });
			}
		});
		return layout;
	}

	destroy_sortable() {
		if (this.sortable) {
			try {
				this.sortable.destroy();
			} catch (error) {
				// The dialog DOM may already be gone.
			}
			this.sortable = null;
		}
	}

	configure(table, columns, render) {
		if (!columns || !columns.length) {
			return;
		}
		const layout = this.layout(table, columns);
		let wrapper = null;
		const dialog = new frappe.ui.Dialog({
			title: __("ستون‌ها"),
			fields: [
				{
					fieldname: "columns_html",
					fieldtype: "HTML",
				},
			],
			primary_action_label: __("ذخیره"),
			primary_action: () => {
				if (!wrapper) {
					return;
				}
				const rows = Array.from(wrapper.querySelectorAll(".sp-columns-row")).map((row) => ({
					key: row.getAttribute("data-column-key"),
					visible: Boolean(row.querySelector(".sp-columns-check").checked),
				}));
				if (!rows.some((row) => row.visible)) {
					frappe.msgprint(__("حداقل یک ستون را نمایش دهید."));
					return;
				}
				const next_layout = this.merge_layout(table, rows);
				return this.save("column_layouts", { [table]: next_layout }).then(() => {
					this.layouts[table] = next_layout;
					this.destroy_sortable();
					dialog.hide();
					if (typeof render === "function") {
						render();
					}
				});
			},
		});
		dialog.$wrapper.addClass("sp-pae-columns-dialog");
		dialog.set_secondary_action(() => dialog.hide());
		dialog.set_secondary_action_label(__("انصراف"));

		const fields_html = dialog.get_field("columns_html");
		wrapper = fields_html.$wrapper[0];
		const grip = frappe.utils.icon ? frappe.utils.icon("grip", "xs") : "⋮⋮";
		const rows = layout
			.map(
				(column) => `<div class="sp-columns-row sortable form-control${column.visible ? "" : " sp-column-hidden"}" data-column-key="${pae_format.text(column.key)}">
					<span class="sortable-handle sp-columns-grip" title="${__("برای جابه‌جایی بکشید")}">${grip}</span>
					<label class="sp-columns-option">
						<input type="checkbox" class="sp-columns-check" ${column.visible ? "checked" : ""}>
						<span class="sp-columns-name">${pae_format.text(column.label)}</span>
					</label>
				</div>`
			)
			.join("");
		fields_html.html(`
			<div class="sp-columns-dialog">
				<p class="text-muted small sp-columns-help">${__("برای تغییر ترتیب، دسته هر ستون را بکشید. ستون‌های دلخواه را نمایش دهید یا مخفی کنید.")}</p>
				<div class="sp-columns-head">
					<span></span>
					<span>${__("ستون")}</span>
				</div>
				<div class="sp-columns-list">${rows}</div>
			</div>
		`);
		wrapper.querySelectorAll(".sp-columns-check").forEach((input) => {
			input.addEventListener("change", () => {
				const row = input.closest(".sp-columns-row");
				row.classList.toggle("sp-column-hidden", !input.checked);
			});
		});
		const list = wrapper.querySelector(".sp-columns-list");
		const SortableCtor =
			(typeof window !== "undefined" && window.Sortable) ||
			(typeof Sortable !== "undefined" ? Sortable : null);
		if (list && SortableCtor) {
			this.sortable = new SortableCtor(list, {
				handle: ".sortable-handle",
				draggable: ".sortable",
				animation: 150,
			});
		}
		dialog.on_hide = () => this.destroy_sortable();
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

	is_resizing() {
		return this.dragging || Date.now() - this.last_drag_end < 250;
	}

	// Drag the handle at a header cell's inline-end edge; double-click restores the default.
	attach($table, table) {
		const direction = $table.css("direction");
		const rtl = direction === "rtl";
		$table.find("th[data-col]").each((_index, th) => {
			const $th = $(th);
			if ($th.children(".sp-col-resizer").length) {
				return;
			}
			const $handle = $('<span class="sp-col-resizer" role="separator" aria-orientation="vertical"></span>')
				.attr("aria-label", __("تغییر عرض ستون"))
				.appendTo(th);
			$handle.on("mousedown", (event) => this.drag(event, $table, $th, table, rtl));
			$handle.on("click", (event) => {
				event.preventDefault();
				event.stopImmediatePropagation();
			});
			$handle.on("dblclick", (event) => {
				event.preventDefault();
				event.stopImmediatePropagation();
				this.reset_width($table, $th, table);
			});
		});
	}

	reset_width($table, $th, table) {
		const column = $th.attr("data-col");
		const fallback = cint($th.attr("data-default-width"));
		if (!fallback) {
			return;
		}
		$table.find(`col[data-col="${column}"]`).css("width", `${fallback}px`);
		this.remember(table, column, null);
	}

	drag(event, $table, $th, table, rtl) {
		const button = event.button !== undefined ? event.button : event.originalEvent && event.originalEvent.button;
		if (button !== undefined && button !== 0) {
			return;
		}
		event.preventDefault();
		event.stopImmediatePropagation();
		if (event.originalEvent) {
			event.originalEvent.stopPropagation();
		}
		const column = $th.attr("data-col");
		const $col = $table.find(`col[data-col="${column}"]`);
		if (!$col.length) {
			return;
		}
		const start_x = event.pageX;
		const start_width = $th.get(0).getBoundingClientRect().width || $th.outerWidth();
		let final_width = PaeColumnPrefs.clamp(start_width);
		this.dragging = true;
		this.last_drag_end = 0;
		$("body").addClass("sp-col-resizing");
		const move = (e) => {
			e.preventDefault();
			const delta = rtl ? start_x - e.pageX : e.pageX - start_x;
			const width = PaeColumnPrefs.clamp(start_width + delta);
			if (width) {
				final_width = width;
				$col.css("width", `${width}px`);
			}
		};
		const stop = () => {
			$(document).off("mousemove.sp_resize mouseup.sp_resize");
			$("body").removeClass("sp-col-resizing");
			this.dragging = false;
			this.last_drag_end = Date.now();
			this.remember(table, column, final_width);
		};
		$(document).on("mousemove.sp_resize", move).on("mouseup.sp_resize", stop);
	}
}

if (typeof module === "object" && module.exports) {
	module.exports = { PaeColumnPrefs, PAE_SETTINGS_KEY };
}
