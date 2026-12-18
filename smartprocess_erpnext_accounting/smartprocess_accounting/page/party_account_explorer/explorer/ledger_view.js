// HTML for the two explorer tables. Every column has a stable key and a default
// width (overridable per user). `sortable` columns sort on the server; ledger
// balances stay the chronological balances whatever the display order. Plain columns
// show the GL company-currency amounts, «ارزی» columns the GL account-currency amounts.
const pae_ledger_view = {
	columns(context) {
		return [
			{ key: "number", label: __("ردیف"), width: 64, sortable: true, help: __("ترتیب زمانی ثبت در دفتر کل") },
			{ key: "date", label: __("تاریخ"), width: 104, sortable: true },
			{ key: "document", label: __("نوع برگه"), width: 230, sortable: true },
			{ key: "description", label: __("شرح"), width: 300, sortable: true },
			{ key: "qty", label: __("مقدار"), width: 80, numeric: true },
			{ key: "rate_base", label: __("فی"), width: 130, numeric: true },
			{ key: "debit_base", label: __("بدهکار"), width: 140, numeric: true, sortable: true },
			{ key: "credit_base", label: __("بستانکار"), width: 140, numeric: true, sortable: true },
			{ key: "balance_base", label: __("مانده"), width: 150, numeric: true, sortable: true },
			{
				key: "exchange_rate",
				label: __("نرخ ارز"),
				width: 120,
				numeric: true,
				sortable: true,
				help: __("نرخ ثبت‌شده در دفتر کل: هر ۱ {0} برابر چند {1}", [context.currency, context.company_currency]),
			},
			{ key: "rate", label: __("فی ارزی"), width: 120, numeric: true },
			{ key: "debit", label: __("بدهکار ارزی"), width: 130, numeric: true, sortable: true },
			{ key: "credit", label: __("بستانکار ارزی"), width: 130, numeric: true, sortable: true },
			{ key: "balance", label: __("مانده ارزی"), width: 140, numeric: true, sortable: true },
			{ key: "actions", label: __("جزئیات"), width: 420, sortable: true, help: __("حساب معین و سندی که این ردیف دفتر کل را ثبت کرده است") },
		];
	},

	identity(context, type_label) {
		const party_type = context.by_account ? "" : type_label || (context.party_type ? __(context.party_type) : "");
		const meta = (label, value) => `<span class="sp-meta-item"><span class="sp-meta-label">${label}</span><bdi>${value}</bdi></span>`;
		const groups = [
			`<span class="sp-ledger-party">${pae_format.text(party_type)}${party_type ? " " : ""}<bdi>${pae_format.text(context.party_name)}</bdi></span>`,
			meta(__("شرکت"), pae_format.text(context.company)),
			meta(__("ارز حساب"), pae_format.text(context.currency)),
		];
		if (context.account && !context.by_account) {
			groups.push(meta(__("حساب"), pae_format.text(context.account)));
		}
		return groups.join('<span class="sp-identity-sep" aria-hidden="true">·</span>');
	},

	warning(summary) {
		return summary.other_currency_rows
			? `<div class="sp-ledger-warning">${__(
					"{0} ردیف با ارزی غیر از ارز حساب ثبت شده است. همه ردیف‌ها نمایش داده می‌شوند و این ردیف‌ها برچسب «ارز ثبت» دارند.",
					[summary.other_currency_rows]
			  )}</div>`
			: "";
	},

	toolbar(filters) {
		const side = (value, label) => `<option value="${value}" ${filters.side === value ? "selected" : ""}>${label}</option>`;
		return `<div class="sp-ledger-toolbar">
			<input type="search" class="form-control input-xs sp-ledger-search" value="${pae_format.text(filters.search || "")}" placeholder="${__("جستجو در شماره، نوع برگه، شرح، کالا، سند ثبت…")}">
			<select class="form-control input-xs sp-ledger-side">
				${side("", __("همه ردیف‌ها"))}${side("debit", __("فقط بدهکار"))}${side("credit", __("فقط بستانکار"))}
			</select>
			<span class="sp-ledger-status text-muted small"></span>
		</div>`;
	},

	// Filtering runs on the whole period server-side; shown balances remain the real
	// chronological balances after each row.
	status(filters, totals, currency, company_currency, sorted) {
		if (!pae_ledger_rows.is_filtered(filters) || !totals) {
			return sorted ? __("ترتیب ردیف‌ها مرتب‌سازی نمایشی است؛ مانده هر ردیف، مانده واقعی پس از آن ردیف به ترتیب زمانی است.") : "";
		}
		const base = company_currency || currency;
		return `${__("{0} ردیف دفتر کل مطابق فیلتر", [totals.row_count])} ·
			${__("بدهکار")} ${pae_format.amount(totals.debit_base, base, true)} ·
			${__("بستانکار")} ${pae_format.amount(totals.credit_base, base, true)} ·
			${__("بدهکار ارزی")} ${pae_format.amount(totals.debit, currency, true)} ·
			${__("بستانکار ارزی")} ${pae_format.amount(totals.credit, currency, true)} ·
			${__("مانده هر ردیف، مانده واقعی پس از آن ردیف به ترتیب زمانی است")}
			<button class="btn btn-link btn-xs sp-clear-view">${__("حذف فیلتر")}</button>`;
	},

	colgroup(columns, prefs, table) {
		return `<colgroup>${columns.map((column) => `<col data-col="${column.key}" style="width:${prefs.width(table, column.key, column.width)}px">`).join("")}</colgroup>`;
	},

	// `sort`: { key, order } of the active server sort, or null.
	head(columns, sort) {
		return columns
			.map((column) => {
				const help = column.help ? ` title="${pae_format.text(column.help)}"` : "";
				if (!column.sortable) {
					return `<th data-col="${column.key}" data-default-width="${column.width}"${help}>${pae_format.text(column.label)}</th>`;
				}
				const order = sort && sort.key === column.key ? sort.order : "";
				const aria = order === "asc" ? "ascending" : order === "desc" ? "descending" : "none";
				const icon = order === "asc" ? "▲" : order === "desc" ? "▼" : "↕";
				return `<th class="sp-sortable${order ? " sp-sorted" : ""}" data-col="${column.key}" data-sort-key="${column.key}" data-default-width="${column.width}" aria-sort="${aria}"${help}>${pae_format.text(column.label)}<span class="sp-sort-icon">${icon}</span></th>`;
			})
			.join("");
	},

	// Header click: ascending, then descending, then back to the default order.
	next_sort(sort, key) {
		if (!sort || sort.key !== key) {
			return { key, order: "asc" };
		}
		return sort.order === "asc" ? { key, order: "desc" } : null;
	},

	voucher(voucher) {
		const number = pae_format.link(voucher.doctype, voucher.name, voucher.number);
		const detail = voucher.detail ? `<span class="sp-voucher-detail">${pae_format.text(voucher.detail)}</span>` : "";
		return `${number}${detail}`;
	},

	// «جزئیات»: the GL line's own account and posting voucher, and the drill-down button.
	details(row) {
		if (!row.first) {
			return "<td></td>";
		}
		const account = row.account ? `<span class="sp-detail-account" title="${pae_format.text(row.account)}">${pae_format.text(row.account)}</span>` : "";
		return `<td class="sp-details-cell"><div class="sp-detail-line">
			${account}
			<span class="sp-voucher">${pae_ledger_view.voucher(row.voucher)}</span>
			<button class="btn btn-default btn-xs sp-detail-btn">${__("جزئیات")}</button>
		</div></td>`;
	},

	cell(key, row, context) {
		const currency = context.currency;
		const base = context.company_currency;
		switch (key) {
			case "number":
				return `<td class="text-muted sp-cell-number">${pae_format.text(row.number)}</td>`;
			case "date":
				return `<td>${pae_format.date(row.date)}</td>`;
			case "document":
				return `<td>${pae_format.document(row.doc)}</td>`;
			case "description":
				return `<td class="sp-remarks">${pae_format.text(row.description)}${pae_ledger_view.badges(row.badges)}</td>`;
			case "qty":
				return `<td>${pae_format.number(row.qty)}</td>`;
			case "rate_base":
				return `<td>${pae_format.amount(row.rate_base, base)}</td>`;
			case "exchange_rate":
				return row.kind === "reference" ? "<td></td>" : `<td class="sp-exchange-rate">${pae_format.exchange_rate(row.exchange_rate)}</td>`;
			case "rate":
				return `<td>${pae_format.amount(row.rate, currency)}</td>`;
			case "debit_base":
			case "credit_base":
				return `<td>${pae_format.amount(row[key], base)}</td>`;
			case "debit":
			case "credit":
				return `<td>${pae_format.amount(row[key], currency)}</td>`;
			case "balance_base":
				return `<td class="sp-strong">${pae_format.amount(row.balance_base, base, true)}</td>`;
			case "balance":
				return `<td class="sp-strong">${pae_format.amount(row.balance, currency, true)}</td>`;
			case "actions":
				return pae_ledger_view.details(row);
			default:
				return "<td></td>";
		}
	},

	badges(badges) {
		return (badges || [])
			.map((badge) =>
				badge.type === "posted"
					? `<span class="sp-badge sp-badge-warn">${__("ارز ثبت")}: ${pae_format.text(badge.currency)}</span>`
					: `<span class="sp-badge">${__("ارز سند")}: ${pae_format.text(badge.currency)} ${pae_format.amount(badge.amount, badge.currency, true)}</span>`
			)
			.join("");
	},

	group_rows(group, columns, context) {
		return group.rows
			.map((row) => {
				const css = ["sp-gl-row", `sp-kind-${row.kind}`, row.first ? "sp-group-first" : "", row.last ? "sp-group-last" : ""].join(" ");
				return `<tr class="${css}" data-gl="${pae_format.text(row.gl_entry)}">${columns.map((column) => pae_ledger_view.cell(column.key, row, context)).join("")}</tr>`;
			})
			.join("");
	},

	// Opening / carry-forward / totals rows: a label in the document column, amounts in place.
	balance_row(css, columns, context, values) {
		const base_keys = ["debit_base", "credit_base", "balance_base"];
		const label_key = columns.find((column) => column.key === "document")?.key || columns[0]?.key;
		const cell_value = (key) => {
			if (key === "date") {
				return pae_format.date(values.date);
			}
			if (key in values && (base_keys.includes(key) || ["debit", "credit", "balance"].includes(key))) {
				return pae_format.amount(values[key], base_keys.includes(key) ? context.company_currency : context.currency, true);
			}
			return "";
		};
		const cells = columns.map((column) => {
			const value = cell_value(column.key);
			if (column.key === label_key) {
				const nature = values.nature ? ` <span class="sp-kpi-nature">${pae_format.text(values.nature)}</span>` : "";
				return `<td class="sp-strong">${pae_format.text(values.label)}${nature}${value ? ` ${value}` : ""}</td>`;
			}
			return value && column.key !== "date" ? `<td class="sp-strong">${value}</td>` : `<td>${value}</td>`;
		});
		return `<tr class="${css}">${cells.join("")}</tr>`;
	},

	// Every page 1 column sorts on the server. `by_account`: one row per Account.
	overview_columns(by_account, mixed) {
		const columns = [];
		if (mixed) {
			columns.push({ key: "ledger_kind", label: __("نوع حساب"), width: 160, sortable: true });
		}
		columns.push(
			{ key: "party", label: by_account && !mixed ? __("حساب") : __("طرف حساب"), width: 240, sortable: true },
			{ key: "currency", label: __("ارز حساب"), width: 110, sortable: true },
			{ key: "period_debit_base", label: __("گردش بدهکار"), width: 150, numeric: true, sortable: true },
			{ key: "period_credit_base", label: __("گردش بستانکار"), width: 150, numeric: true, sortable: true },
			{ key: "closing_base", label: __("مانده"), width: 160, numeric: true, sortable: true },
			{ key: "period_debit", label: __("گردش بدهکار ارزی"), width: 150, numeric: true, sortable: true },
			{ key: "period_credit", label: __("گردش بستانکار ارزی"), width: 150, numeric: true, sortable: true },
			{ key: "closing", label: __("مانده ارزی"), width: 160, numeric: true, sortable: true },
		);
		return columns;
	},

	// One overview cell; `row` is a party row or a per-currency total row.
	overview_cell(key, row, company_currency) {
		switch (key) {
			case "ledger_kind":
				return `<td>${pae_format.text(row.ledger_label || "")}</td>`;
			case "party":
				return `<td><span class="sp-party-name">${pae_format.text(row.party_name)}</span></td>`;
			case "currency":
				return `<td>${pae_ledger_view.currency_cell(row.currency, row.other_currency_rows)}</td>`;
			case "period_debit_base":
			case "period_credit_base":
				return `<td>${pae_format.amount(row[key], company_currency, true)}</td>`;
			case "closing_base":
				return `<td class="sp-strong">${pae_format.amount(row.closing_base, company_currency, true)}</td>`;
			case "period_debit":
			case "period_credit":
				return `<td>${pae_format.amount(row[key], row.currency, true)}</td>`;
			case "closing":
				return `<td class="sp-strong">${pae_format.amount(row.closing, row.currency, true)}</td>`;
			default:
				return "<td></td>";
		}
	},

	currency_cell(currency, other_currency_rows) {
		const badge = other_currency_rows
			? ` <span class="sp-badge sp-badge-warn" title="${__("این ردیف‌ها نمایش داده می‌شوند؛ فقط ارز ثبت آن‌ها با ارز حساب فرق دارد.")}">${__("{0} ردیف با ارز دیگر", [other_currency_rows])}</span>`
			: "";
		return `${pae_format.text(currency)}${badge}`;
	},
};

if (typeof module === "object" && module.exports) {
	module.exports = { pae_ledger_view };
}
