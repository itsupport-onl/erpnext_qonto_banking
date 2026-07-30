// Copyright (c) 2026, itsupport.online and contributors
// For license information, please see license.txt

frappe.ui.form.on("Qonto Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Test Connection"), () => test_connection(frm));
		frm.add_custom_button(__("Link Bank Accounts"), () => link_bank_accounts(frm));
	},
});

// Both actions read the secret through get_password() on the server, so the
// document has to be on disk first. Saving here rather than telling the user to
// save keeps a fresh setup from getting stuck.
function saved(frm) {
	return frm.is_dirty() ? frm.save() : Promise.resolve();
}

function run(frm, method, busy_message, show_result) {
	return saved(frm)
		.then(() => {
			frappe.dom.freeze(busy_message);
			return frm.call(method);
		})
		.then((r) => {
			frappe.dom.unfreeze();
			if (r && r.message) show_result(r.message);
		})
		.catch(() => frappe.dom.unfreeze());
}

function test_connection(frm) {
	run(frm, "test_connection", __("Asking Qonto..."), (result) => {
		frappe.msgprint({
			title: __("Connected"),
			indicator: "green",
			message: __("Connected to {0}. Qonto reports {1} bank account(s).", [
				frappe.utils.escape_html(result.organization),
				result.accounts,
			]),
		});
	});
}

function link_bank_accounts(frm) {
	run(frm, "link_bank_accounts", __("Reading your Qonto accounts..."), (result) => {
		frappe.msgprint({
			title: __("Bank accounts"),
			indicator: "blue",
			message: build_summary(result),
		});
	});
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
