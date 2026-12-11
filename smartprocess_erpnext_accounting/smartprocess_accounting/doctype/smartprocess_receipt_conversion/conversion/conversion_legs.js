// Conversion client helpers. Pure functions: amounts are calculated on the server only.
const spConversionLegs = {
	API: "smartprocess_erpnext_accounting.smartprocess_accounting",
	CONVERSION: "SmartProcess Receipt Conversion",
	LEG: "SmartProcess Receipt Conversion Leg",
	TABLE: "legs",
	// Only submitted Receipts, Payments and Transfers are sources; the server checks each one.
	SOURCE_FILTERS: { operation_type: ["in", ["Receipt", "Payment", "Transfer"]], docstatus: 1 },
	PARTY_TYPES: ["Customer", "Supplier", "Employee", "SmartProcess Financial Intermediary", "Shareholder"],
	PARTY_ACCOUNT_TYPES: {
		Customer: "Receivable",
		"SmartProcess Financial Intermediary": "Receivable",
		Supplier: "Payable",
		Employee: "Payable",
		Shareholder: ["in", ["Receivable", "Payable"]],
	},
	documentPartyTypes() {
		const flags = (typeof frappe !== "undefined" && frappe.boot?.smartprocess_accounting?.shareholder_accounting) || {};
		if (Number(flags.enabled) && Number(flags.show_in_smart_document)) {
			return this.PARTY_TYPES;
		}
		return this.PARTY_TYPES.filter((name) => name !== "Shareholder");
	},
	SIDE_LABELS: { Receiver: "دریافت‌کننده", Payer: "پرداخت‌کننده" },
	SOURCE_FIELDS: [
		"source_pair",
		"source_side",
		"source_posting",
		"source_account",
		"source_party_type",
		"source_party",
		"company_currency",
		"original_amount",
		"already_converted",
		"remaining_amount",
	],
	SUGGESTION_FIELDS: ["target_party_type", "target_party", "target_account"],
	_titles: {},

	method(path) {
		return `${this.API}.${path}`;
	},

	key(leg) {
		return `${leg.source_pair}|${leg.source_side}`;
	},

	keys(legs) {
		return new Set((legs || []).map((leg) => this.key(leg)));
	},

	// Only missing Receipt sides that still have convertible remaining. Fully
	// converted sides stay on the form if the user already loaded them.
	restorable(existing, fresh) {
		const present = this.keys(existing);
		return (fresh || []).filter((leg) => {
			if (!leg.source_pair || !this.SIDE_LABELS[leg.source_side] || present.has(this.key(leg))) {
				return false;
			}
			return Number(leg.remaining_amount) > 0;
		});
	},

	// Fresh server legs for the selected currency. Every existing row keeps its
	// own Conversion Amount, so one source side may stay split across rows; the
	// targets start again because they belong to the new currency.
	mergeLegs(existing, fresh, targetCurrency) {
		if (!existing?.length) {
			return (fresh || []).map((leg) => this.rowFrom(leg, targetCurrency, 0));
		}
		const sources = new Map((fresh || []).map((leg) => [this.key(leg), leg]));
		return existing
			.map((current) => {
				const source = sources.get(this.key(current));
				return source ? this.rowFrom(source, targetCurrency, current.conversion_amount) : null;
			})
			.filter(Boolean);
	},

	rowFrom(source, targetCurrency, conversionAmount) {
		const row = { target_currency: targetCurrency || "", conversion_amount: conversionAmount || 0 };
		for (const fieldname of [...this.SOURCE_FIELDS, ...this.SUGGESTION_FIELDS]) {
			if (source[fieldname] !== null && source[fieldname] !== undefined) {
				row[fieldname] = source[fieldname];
			}
		}
		return row;
	},

	// Rates and user-edited targets count as input; prefilled suggestions do not.
	hasTargetInput(legs, touched) {
		return (touched?.size || 0) > 0 || (legs || []).some((leg) => Number(leg.target_rate) > 0);
	},

	clearedTargets() {
		return { target_party_type: "", target_party: "", target_account: "", target_rate: null, target_amount: null };
	},

	currencyFilters(companyCurrency) {
		return { enabled: 1, name: ["!=", companyCurrency || ""] };
	},

	// A chosen Party narrows the Account to its native type; the server still validates.
	accountFilters(company, currency, partyType, party) {
		const filters = { company: company || "", disabled: 0, is_group: 0, account_currency: currency || "" };
		const accountType = party ? this.PARTY_ACCOUNT_TYPES[partyType] : null;
		if (accountType) {
			filters.account_type = accountType;
		}
		return filters;
	},

	isPartyAccountType(accountType) {
		return ["Receivable", "Payable"].includes(accountType);
	},

	previewPayload(legs) {
		return (legs || []).map((leg) => {
			const payload = {
				name: leg.name,
				conversion_amount: leg.conversion_amount,
				target_rate: leg.target_rate,
			};
			if (leg.source_side !== undefined) {
				for (const fieldname of ["source_side", "source_party_type", "target_party_type", "target_party", "target_account"]) {
					if (leg[fieldname] !== undefined) {
						payload[fieldname] = leg[fieldname];
					}
				}
			}
			return payload;
		});
	},

	setTitles(parent, titles) {
		if (parent) {
			this._titles[parent] ||= {};
			for (const [type, entries] of Object.entries(titles || {})) {
				Object.assign(this._titles[parent][type] ||= {}, entries);
				for (const [name, title] of Object.entries(entries)) frappe.utils?.add_link_title?.(type, name, title);
			}
		}
	},

	partyTitle(prefix, row) {
		if (!row) {
			return "";
		}
		const party_type = row[`${prefix}_party_type`];
		const party = row[`${prefix}_party`];
		const titles = this._titles[row.parent] || {};
		return (party_type && party && titles[party_type]?.[party]) || frappe.utils?.get_link_title?.(party_type, party) || party || "";
	},

	escape(value) {
		if (value === null || value === undefined) {
			return "";
		}
		if (typeof frappe !== "undefined" && frappe.utils?.escape_html) {
			return frappe.utils.escape_html(String(value));
		}
		return String(value)
			.replaceAll("&", "&amp;")
			.replaceAll("<", "&lt;")
			.replaceAll(">", "&gt;")
			.replaceAll('"', "&quot;");
	},

	previewValue(amount) {
		return amount === null || amount === undefined ? null : Number(amount);
	},

	hasPositiveAmount(legs) {
		return (legs || []).some((leg) => Number(leg.conversion_amount) > 0);
	},

	sideLabel(side) {
		return this.SIDE_LABELS[side] || side || "";
	},

};

if (typeof module === "object" && module.exports) {
	module.exports = spConversionLegs;
}
