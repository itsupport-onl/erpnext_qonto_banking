// Copyright (c) 2026, itsupport.online and contributors
// For license information, please see license.txt

frappe.ui.form.on("Qonto Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Test Connection"), () => test_connection(frm));
		frm.add_custom_button(__("Link Bank Accounts"), () => link_bank_accounts(frm));
	},
});

function test_connection(frm) {
	if (frm.is_dirty()) {
		frappe.msgprint(__("Save the settings first, then test the connection."));
		return;
	}

	frappe.dom.freeze(__("Asking Qonto..."));
	frm.call("test_connection")
		.then((r) => {
			frappe.dom.unfreeze();
			if (!r.message) return;
			frappe.msgprint({
				title: __("Connected"),
				indicator: "green",
				message: __("Connected to {0}. Qonto reports {1} bank account(s).", [
					frappe.utils.escape_html(r.message.organization),
					r.message.accounts,
				]),
			});
		})
		.catch(() => frappe.dom.unfreeze());
}

function link_bank_accounts(frm) {
	if (frm.is_dirty()) {
		frappe.msgprint(__("Save the settings first, then link the accounts."));
		return;
	}

	frappe.dom.freeze(__("Reading your Qonto accounts..."));
	frm.call("link_bank_accounts")
		.then((r) => {
			frappe.dom.unfreeze();
			if (!r.message) return;
			frappe.msgprint({
				title: __("Bank accounts"),
				indicator: "blue",
				message: build_summary(r.message),
			});
		})
		.catch(() => frappe.dom.unfreeze());
}

function build_summary(result) {
	const sections = [
		[__("Newly created"), result.created],
		[__("Matched by IBAN"), result.linked],
		[__("Already linked"), result.existing],
	];

	const parts = sections
		.filter(([, names]) => names && names.length)
		.map(([title, names]) => {
			const items = names
				.map(
					(name) =>
						`<li><a href="/app/bank-account/${encodeURIComponent(name)}">` +
						`${frappe.utils.escape_html(name)}</a></li>`
				)
				.join("");
			return `<b>${title}</b><ul>${items}</ul>`;
		});

	if (!parts.length) {
		return __("Qonto returned no bank accounts.");
	}

	parts.push(
		`<p class="text-muted">${__(
			"Newly created accounts still need an account from your chart of accounts. " +
				"Open each one, pick the account and tick Is Company Account - " +
				"the automatic import stays off until then."
		)}</p>`
	);

	return parts.join("");
}
