"""How an order's items are routed to kitchen screens (URY Production Unit).

One place decides it, so tickets, screens, printing, cancellation, the bar
stock report and the Settings check cannot disagree.

POS Profile "KDS Routing Mode" picks what a production unit is matched on:

- URY Production Unit: the item's Item Group, against the unit's Item Groups.
- Menu Course: the item's menu course, against the unit's Menu Courses.

Either way the order is split into one ticket per unit, and an item no unit
claims gets no ticket (Settings > Kitchen / Bar Routing lists those).

A Menu Course branch where NO unit has any menu course yet keeps the older
behaviour: one ticket per order, shown on the Food / Drinks / Other / All
screens by the course's department.
"""

import frappe

MODE_UNIT = "URY Production Unit"
MODE_COURSE = "Menu Course"

BY_ITEM_GROUP = "item_group"
BY_MENU_COURSE = "menu_course"

# match_by -> (child doctype on the production unit, its link field)
_UNIT_TABLES = {
	BY_ITEM_GROUP: ("URY Production Item Groups", "item_group"),
	BY_MENU_COURSE: ("URY Production Menu Course", "menu_course"),
}


# ── Pure rules ─────────────────────────────────────────────────────


def match_by_for(mode, branch_has_unit_courses):
	"""What units are matched on, or None for the department screens."""
	if mode == MODE_UNIT:
		return BY_ITEM_GROUP
	return BY_MENU_COURSE if branch_has_unit_courses else None


def split_items_by_unit(items, key_by_item, keys_by_unit):
	"""``([(unit, items)], unmatched_items)``.

	An item goes to every unit that claims its key. Units with nothing to
	make are left out.
	"""
	routed = []
	matched = set()
	for unit, keys in keys_by_unit.items():
		mine = [
			i
			for i in items
			if key_by_item.get(i["item_code"]) and key_by_item[i["item_code"]] in keys
		]
		if mine:
			routed.append((unit, mine))
			matched.update(i["item_code"] for i in mine)
	return routed, [i for i in items if i["item_code"] not in matched]


def pick_courses(rows, menus):
	"""``{item: course}`` from menu rows, the earliest menu in ``menus`` winning.

	A blank course never wins: the next menu that has one is used.
	"""
	rank = {menu: i for i, menu in enumerate(menus)}
	best = {}
	for row in rows:
		if not row.get("course") or row.get("parent") not in rank:
			continue
		position = rank[row["parent"]]
		if row["item"] not in best or position < best[row["item"]][0]:
			best[row["item"]] = (position, row["course"])
	return {item: course for item, (_position, course) in best.items()}


# ── Routing lookups ────────────────────────────────────────────────


def branch_units(branch):
	return frappe.get_all("URY Production Unit", filters={"branch": branch}, pluck="name")


def unit_keys(branch, match_by):
	"""``{unit: set of item groups or menu courses}`` for the branch."""
	doctype, field = _UNIT_TABLES[match_by]
	keys = {unit: set() for unit in branch_units(branch)}
	if keys:
		for row in frappe.get_all(
			doctype,
			filters={"parent": ("in", list(keys)), "parenttype": "URY Production Unit"},
			fields=["parent", field],
		):
			if row.get(field):
				keys[row.parent].add(row.get(field))
	return keys


def match_by(pos_profile):
	"""How this POS Profile routes: BY_ITEM_GROUP, BY_MENU_COURSE or None."""
	row = (
		frappe.db.get_value(
			"POS Profile", pos_profile, ["branch", "custom_kds_routing_mode"], as_dict=True
		)
		if pos_profile
		else None
	)
	if not row:
		return None
	mode = row.custom_kds_routing_mode or MODE_COURSE
	if mode == MODE_UNIT:
		return BY_ITEM_GROUP
	return match_by_for(mode, any(unit_keys(row.branch, BY_MENU_COURSE).values()))


def branch_match_by(branch):
	"""Same, for a kitchen screen, which knows its branch and not a till."""
	return match_by(frappe.db.get_value("POS Profile", {"branch": branch}, "name"))


def unit_has_kot_printers(unit):
	return bool(
		unit
		and frappe.db.exists(
			"URY Printer Settings",
			{"parent": unit, "parenttype": MODE_UNIT, "custom_kot_print": 1},
		)
	)


# ── Item -> course ─────────────────────────────────────────────────


def menus_for_order(branch, restaurant_table=None, order_type=None):
	"""The branch's menus, the one this order was rung from first.

	Same precedence the POS loads a menu with (room, order type, active menu),
	then the restaurant's other menus so an item is never left without a
	course just because of which menu happened to be asked.
	"""
	from ury.ury.hooks.ury_pos_profile import _collect_menus_for_restaurant

	restaurant = room = None
	if restaurant_table:
		restaurant, room = frappe.db.get_value(
			"URY Table", restaurant_table, ["restaurant", "restaurant_room"]
		) or (None, None)
	restaurant = restaurant or frappe.db.get_value("URY Restaurant", {"branch": branch}, "name")
	if not restaurant:
		return []

	config = frappe.db.get_value(
		"URY Restaurant",
		restaurant,
		["room_wise_menu", "order_type_wise_menu", "active_menu"],
		as_dict=True,
	)
	menus = []
	if config.room_wise_menu and room:
		menus.append(
			frappe.db.get_value("Menu for Room", {"parent": restaurant, "room": room}, "menu")
		)
	if config.order_type_wise_menu and order_type:
		menus.append(
			frappe.db.get_value(
				"Order Type Menu", {"parent": restaurant, "order_type": order_type}, "menu"
			)
		)
	menus.append(config.active_menu)
	menus.extend(sorted(_collect_menus_for_restaurant(restaurant)))
	return list(dict.fromkeys(m for m in menus if m))


def item_courses(item_codes, menus):
	"""``{item_code: course}`` for the items that have one on these menus."""
	item_codes = list({c for c in item_codes if c})
	if not item_codes or not menus:
		return {}
	rows = frappe.get_all(
		"URY Menu Item",
		filters={"parenttype": "URY Menu", "parent": ("in", menus), "item": ("in", item_codes)},
		fields=["item", "parent", "course"],
		order_by="idx asc",
	)
	return pick_courses(rows, menus)


def order_item_courses(pos_invoice, item_codes):
	"""``{item_code: course}`` for the items of one order."""
	branch = pos_invoice.get("branch") or frappe.db.get_value(
		"POS Profile", pos_invoice.pos_profile, "branch"
	)
	return item_courses(
		item_codes,
		menus_for_order(branch, pos_invoice.get("restaurant_table"), pos_invoice.get("order_type")),
	)


def route_items(pos_invoice, items, by):
	"""Split an order's items over the branch's units. See split_items_by_unit."""
	branch = frappe.db.get_value("POS Profile", pos_invoice.pos_profile, "branch")
	codes = [i["item_code"] for i in items]
	if by == BY_MENU_COURSE:
		key_by_item = order_item_courses(pos_invoice, codes)
	else:
		key_by_item = dict(
			frappe.get_all(
				"Item", filters={"name": ("in", codes)}, fields=["name", "item_group"], as_list=True
			)
		)
	return split_items_by_unit(items, key_by_item, unit_keys(branch, by))


def unit_course_items(unit):
	"""Item codes on the unit's branch menus whose course the unit makes."""
	courses = {r.menu_course for r in unit.get("menu_courses") or [] if r.menu_course}
	menus = menus_for_order(unit.branch)
	if not courses or not menus:
		return []
	return list(
		set(
			frappe.get_all(
				"URY Menu Item",
				filters={
					"parenttype": "URY Menu",
					"parent": ("in", menus),
					"course": ("in", list(courses)),
				},
				pluck="item",
			)
		)
	)
