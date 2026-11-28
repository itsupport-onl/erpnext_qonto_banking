// Copyright (c) 2026, itsupport.online and contributors
// For license information, please see license.txt

frappe.ui.form.on("Bank Integration Account", {
	refresh(frm) {
		if (frm.doc.connection_doctype && frm.doc.connection) {
			frm.add_custom_button(__("Open {0}", [__(frm.doc.connection_doctype)]), () =>
				frappe.set_route("Form", frm.doc.connection_doctype, frm.doc.connection)
			);
		}
	},
});
