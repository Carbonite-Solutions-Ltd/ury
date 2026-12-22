// Copyright (c) 2023, Tridz Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

// Show only the table the POS Profile's KDS Routing Mode uses: Item Groups in
// Production Unit mode, Menu Courses in Menu Course mode. The mode is read
// live rather than stored on the unit, so changing it on the profile takes
// effect here at once. Rows in the hidden table are kept, so switching back
// loses nothing.
function show_routing_table(frm) {
	const apply = (mode) => {
		frm.toggle_display('item_groups', !mode || mode === 'URY Production Unit');
		frm.toggle_display('menu_courses', !mode || mode === 'Menu Course');
	};
	const profile = frm.doc.pos_profile;
	if (!profile) {
		apply(null);
		return;
	}
	frappe.db.get_value('POS Profile', profile, 'custom_kds_routing_mode').then((r) => {
		if (frm.doc.pos_profile !== profile) return;
		apply((r.message && r.message.custom_kds_routing_mode) || 'Menu Course');
	});
}

frappe.ui.form.on('URY Production Unit', {
	refresh: function (frm) {
		show_routing_table(frm);
		if (frm.is_new() || !frm.doc.production) return;
		frm.add_custom_button(__('Open Kitchen Display'), () => {
			const url = `/Mosaic/${encodeURIComponent(frm.doc.production)}`;
			window.open(url, '_blank', 'noopener');
		});
	},
	pos_profile: show_routing_table,
});
