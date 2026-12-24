// Frappe concatenates doctype_js files in app order without a statement
// separator. On Quotation, CRM's script ends with form.on(...) without a
// semicolon and SmartProcess Logistics' script begins with an IIFE, so
// without this boundary they chain into form.on(...)(...) and Quotation
// cannot load. Keep the explicit semicolon in this app's slot.
;
