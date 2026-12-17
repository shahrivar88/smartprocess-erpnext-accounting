const spNetting = {
	sides: ["source", "target"],

	active(frm) {
		return frm.doc.operation_type === "Netting";
	},

	field(side, name) {
		return `netting_${side}_${name}`;
	},

	details(frm, side) {
		return Object.fromEntries(["party_type", "party", "account"].map((name) =>
			[name, frm.doc[this.field(side, name)] || ""]
		));
	},

	setup(frm) {
		for (const side of this.sides) {
			const field = (name) => this.field(side, name);
			frm.set_query(field("party_type"), () => ({
				filters: { name: ["in", [...spReceiptConfig.documentPartyTypes(), "Account"]] },
			}));
			frm.set_query(field("party"), () => ({
				query: spReceiptConfig.method("v2_api.party_currency_query"),
				filters: { company: frm.doc.company, currency: frm.doc.netting_currency, party_type: frm.doc[field("party_type")] },
			}));
			frm.set_query(field("account"), () => {
				const type = frm.doc[field("party_type")];
				const filters = spReceiptConfig.accountFilters(
					frm.doc.company, frm.doc.netting_currency, spReceiptConfig.partyAccountType(type)
				);
				if (!frm.doc.company || !type) {
					filters.name = ["in", []];
				} else if (type === "Account") {
					filters.root_type = ["in", ["Asset", "Liability", "Equity"]];
					filters.account_type = ["not in", ["Bank", "Cash", "Receivable", "Payable", "Stock"]];
				}
				return { filters };
			});
		}
	},

	async preview(frm) {
		const wrapper = frm.fields_dict.netting_preview?.$wrapper;
		if (!wrapper || !this.active(frm)) return;
		const token = Symbol("netting preview");
		frm.__sp_netting_request = token;
		wrapper.empty();
		if (frm.doc.docstatus !== 0) {
			const row = frm.doc.operational_pairs?.[0];
			if (row) {
				const source = this.details(frm, "source");
				const sourceDebit = row.debit_account === source.account &&
					(row.debit_party || "") === source.party &&
					(row.debit_party_type || "Account") === source.party_type;
				this.render(frm, wrapper, {
					source: { amount: frm.doc.netting_source_before },
					target: { amount: frm.doc.netting_target_before },
				}, sourceDebit);
			}
			return;
		}
		const sides = {};
		for (const side of this.sides) {
			const details = this.details(frm, side);
			if (details.account && (details.party_type === "Account" || details.party)) sides[side] = details;
		}
		if (!Object.keys(sides).length || !frm.doc.company || !frm.doc.posting_date || !frm.doc.netting_currency) return;
		try {
			const result = await frappe.xcall(spReceiptConfig.method("netting.preview_balances"), {
				company: frm.doc.company,
				posting_date: frm.doc.posting_date,
				currency: frm.doc.netting_currency,
				sides,
			});
			if (frm.__sp_netting_request === token && this.active(frm)) this.render(frm, wrapper, result);
		} catch (_) {
			if (frm.__sp_netting_request === token && this.active(frm)) {
				wrapper.text(__("خواندن مانده ممکن نبود. معین، ارز و دسترسی دفتر کل را بررسی کنید."));
			}
		}
	},

	render(frm, wrapper, balances, savedSourceDebit) {
		const currency = frm.doc.netting_currency;
		const amount = Number(frm.doc.netting_amount || 0);
		const source = Number(balances.source?.amount || 0);
		const target = Number(balances.target?.amount || 0);
		const sourceDebit = savedSourceDebit ?? source < 0;
		const sign = sourceDebit ? 1 : -1;
		const offset = frm.doc.netting_mode === "Offset Balances";
		const limit = offset ? (source * target < 0 ? Math.min(Math.abs(source), Math.abs(target)) : 0) : Math.abs(source);
		const showAfter = balances.source && balances.target && amount > 0 && (frm.doc.docstatus !== 0 || amount <= limit);
		const displayAmount = (value, unit = currency) => `${new Intl.NumberFormat("fa-IR", {
			maximumFractionDigits: 9,
		}).format(Math.abs(value))} ${unit}`;
		const displayBalance = (value) => `${displayAmount(value)} ${value === 0 ? __("تسویه") : value > 0 ? __("بدهکار") : __("بستانکار")}`;

		const section = $("<div>").addClass("border rounded p-3").appendTo(wrapper);
		for (const side of this.sides) {
			const balance = balances[side];
			if (!balance || balance.amount === undefined) continue;
			const label = side === "source" ? __("مبدأ") : __("مقصد");
			const before = Number(balance.amount);
			let text = `${label} · ${__("مانده قبل از ثبت")}: ${displayBalance(before)}`;
			if (balance.base !== undefined && balances.company_currency !== currency) {
				text += ` (${displayAmount(Number(balance.base), balances.company_currency)} ${__("به ارز پایه")})`;
			}
			if (showAfter) {
				const delta = (side === "source" ? sign : -sign) * amount;
				text += ` ← ${__("پس از ثبت")}: ${displayBalance(before + delta)}`;
			}
			$("<div>").text(text).appendTo(section);
		}
		if (frm.doc.docstatus === 0 && balances.source && (!offset || balances.target)) {
			const row = $("<div>").addClass("text-muted mt-2").text(`${__("حداکثر مبلغ")}: ${displayAmount(limit)} `).appendTo(section);
			if (limit > 0 && frm.perm?.[0]?.write) {
				$("<button>").attr("type", "button").addClass("btn btn-default btn-xs")
					.text(__("استفاده از حداکثر"))
					.on("click", () => frm.set_value("netting_amount", limit)).appendTo(row);
			}
		}
		if (showAfter) {
			const debit = sourceDebit ? __("مبدأ") : __("مقصد");
			const credit = sourceDebit ? __("مقصد") : __("مبدأ");
			$("<div>").addClass("mt-2").text(
				`${__("بدهکار")}: ${debit} · ${__("بستانکار")}: ${credit} · ${displayAmount(amount)}`
			).appendTo(section);
		}
	},

	async partyChanged(frm, side) {
		if (!this.active(frm)) return;
		const field = (name) => this.field(side, name);
		await frm.set_value(field("account"), null);
		const { party_type, party } = this.details(frm, side);
		const { company, netting_currency: currency } = frm.doc;
		if (!party_type || party_type === "Account" || !party || !company || !currency) return;
		const account = await frappe.xcall(spReceiptConfig.method("v2_api.get_receipt_party_account_suggestion"), {
			party_type, party, company, currency,
		}).catch(() => null);
		const current = this.details(frm, side);
		if (account && this.active(frm) && current.party === party && current.party_type === party_type
			&& !current.account && frm.doc.netting_currency === currency && frm.doc.company === company) {
			await frm.set_value(field("account"), account);
		}
	},
};

const nettingEvents = {
	setup: (frm) => spNetting.setup(frm),
	refresh: (frm) => spNetting.preview(frm),
	operation_type: (frm) => spNetting.preview(frm),
	posting_date: (frm) => spNetting.preview(frm),
	netting_mode: (frm) => spNetting.preview(frm),
	netting_amount: (frm) => spNetting.preview(frm),
};

for (const trigger of ["netting_currency", "company"]) {
	nettingEvents[trigger] = async (frm) => {
		if (!spNetting.active(frm)) return;
		for (const side of spNetting.sides) {
			await frm.set_value(spNetting.field(side, "account"), null);
		}
		await frm.set_value("netting_exchange_rate", null);
		return spNetting.preview(frm);
	};
}
for (const side of spNetting.sides) {
	nettingEvents[spNetting.field(side, "party_type")] = async (frm) => {
		if (!spNetting.active(frm)) return;
		await frm.set_value(spNetting.field(side, "party"), null);
		await frm.set_value(spNetting.field(side, "account"), null);
	};
	nettingEvents[spNetting.field(side, "party")] = (frm) => spNetting.partyChanged(frm, side);
	nettingEvents[spNetting.field(side, "account")] = (frm) => spNetting.preview(frm);
}
frappe.ui.form.on("SmartProcess Accounting Document", nettingEvents);
