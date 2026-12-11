// Only these two forms use this opt-in action. The server makes every decision.
const spCancelledDeletion = {
	api: "smartprocess_erpnext_accounting.smartprocess_accounting.audit_trail",
	label: "حذف کنترل‌شده سند لغوشده",
	async refresh(frm) {
		if (Number(frm.doc.docstatus) !== 2) return;
		const doc = frm.doc;
		const selector = `[data-label="${encodeURIComponent(__("Delete"))}"]`;
		frm.page.menu?.find(selector).hide();
		const args = { doctype: doc.doctype, name: doc.name };
		try {
			const result = await frappe.xcall(`${this.api}.can_delete_cancelled`, args);
			if (frm.doc !== doc || Number(doc.docstatus) !== 2) return;
			if (result?.allowed) {
				frm.page.add_menu_item(this.label, () => this.ask(frm, args), true);
			} else {
				frm.page.add_menu_item("علت عدم امکان حذف", () => frappe.msgprint({
					title: "حذف سند لغوشده", message: frappe.utils.escape_html(result?.reason || "حذف مجاز نیست."),
				}), true);
			}
		} catch (_) {
			// Fail closed; no delete action is exposed on a failed permission check.
		}
	},
	ask(frm, args) {
		frappe.prompt([{fieldname: "reason", fieldtype: "Small Text", label: "دلیل حذف", reqd: 1}],
			({reason}) => frappe.confirm("این سند لغوشده حذف شود؟", async () => {
				await frappe.xcall(`${this.api}.delete_cancelled`, {...args, reason});
				frappe.set_route("List", args.doctype);
			}), this.label, "ادامه");
	},
};
if (typeof module !== "undefined") module.exports = spCancelledDeletion;
