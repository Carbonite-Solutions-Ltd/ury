"""Tests for kitchen-screen routing (ury_kds_routing).

Run: bench --site <site> execute ury.ury.api.test_ury_kds_routing.run_kds_routing_tests

The live tests put a real branch into Menu Course mode, raise real tickets on
a real order, and roll everything back.
"""

import unittest
from unittest.mock import patch

import frappe

from ury.ury.api import ury_kds_routing as routing
from ury.ury.api import ury_kot_display as display
from ury.ury.api.ury_kot_generate import process_items_for_cancel_kot, process_items_for_kot


def _items(*codes):
	return [{"item_code": c, "item_name": c, "qty": 1, "comments": ""} for c in codes]


def _codes(items):
	return [i["item_code"] for i in items]


class MatchByTests(unittest.TestCase):
	def test_production_unit_mode_uses_item_groups(self):
		for has_courses in (True, False):
			self.assertEqual(
				routing.match_by_for("URY Production Unit", has_courses), "item_group"
			)

	def test_menu_course_mode_uses_courses(self):
		self.assertEqual(routing.match_by_for("Menu Course", True), "menu_course")

	def test_menu_course_mode_before_setup_keeps_department_screens(self):
		self.assertIsNone(routing.match_by_for("Menu Course", False))


class SplitTests(unittest.TestCase):
	keys = {"Kitchen": {"Continental", "Buffet"}, "Bar": {"Drinks"}, "Empty": set()}

	def test_each_unit_gets_its_own_items(self):
		routed, left = routing.split_items_by_unit(
			_items("rice", "coke", "eba"),
			{"rice": "Continental", "coke": "Drinks", "eba": "Buffet"},
			self.keys,
		)
		self.assertEqual({u: _codes(i) for u, i in routed}, {"Kitchen": ["rice", "eba"], "Bar": ["coke"]})
		self.assertEqual(left, [])

	def test_unclaimed_and_unknown_items_are_unmatched(self):
		routed, left = routing.split_items_by_unit(
			_items("cake", "mystery"), {"cake": "Pastries"}, self.keys
		)
		self.assertEqual(routed, [])
		self.assertEqual(_codes(left), ["cake", "mystery"])

	def test_item_claimed_by_two_units_goes_to_both(self):
		routed, left = routing.split_items_by_unit(
			_items("coke"), {"coke": "Drinks"}, {"Bar": {"Drinks"}, "Pool Bar": {"Drinks"}}
		)
		self.assertEqual([u for u, _i in routed], ["Bar", "Pool Bar"])
		self.assertEqual(left, [])

	def test_same_item_on_two_lines_keeps_both(self):
		routed, _left = routing.split_items_by_unit(
			_items("coke", "coke"), {"coke": "Drinks"}, self.keys
		)
		self.assertEqual(len(routed[0][1]), 2)

	def test_no_items_or_no_units(self):
		self.assertEqual(routing.split_items_by_unit([], {}, self.keys), ([], []))
		routed, left = routing.split_items_by_unit(_items("coke"), {"coke": "Drinks"}, {})
		self.assertEqual((routed, _codes(left)), ([], ["coke"]))


class PickCourseTests(unittest.TestCase):
	def row(self, menu, course, item="coke"):
		return {"item": item, "parent": menu, "course": course}

	def test_the_orders_own_menu_wins(self):
		rows = [self.row("Active", "Bar"), self.row("Room", "Drinks")]
		self.assertEqual(routing.pick_courses(rows, ["Room", "Active"]), {"coke": "Drinks"})

	def test_blank_course_falls_through_to_the_next_menu(self):
		rows = [self.row("Room", None), self.row("Active", "Drinks")]
		self.assertEqual(routing.pick_courses(rows, ["Room", "Active"]), {"coke": "Drinks"})

	def test_other_menus_are_ignored(self):
		self.assertEqual(routing.pick_courses([self.row("Elsewhere", "Drinks")], ["Room"]), {})

	def test_no_course_anywhere(self):
		self.assertEqual(routing.pick_courses([self.row("Room", "")], ["Room"]), {})


class LiveCourseUnitTests(unittest.TestCase):
	"""One real branch, two units, courses A and B; everything rolled back."""

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		self.committed = patch.object(frappe.db, "commit", lambda *a, **k: None)
		self.committed.start()
		self._pick_fixture()
		self._mode("Menu Course")
		self._courses(self.kitchen, [self.food_course])
		self._courses(self.bar, [self.drink_course])

	def tearDown(self):
		self.committed.stop()
		frappe.db.rollback()
		frappe.clear_document_cache("POS Profile", self.profile)
		for unit in (self.kitchen, self.bar):
			frappe.clear_document_cache("URY Production Unit", unit)

	def _pick_fixture(self):
		for unit in frappe.get_all(
			"URY Production Unit", filters={"branch": ("is", "set")}, fields=["branch"], order_by="name"
		):
			self.branch = unit.branch
			self.profile = frappe.db.get_value("POS Profile", {"branch": self.branch}, "name")
			units = routing.branch_units(self.branch)
			menus = routing.menus_for_order(self.branch)
			invoice = frappe.db.get_value(
				"POS Invoice",
				{"pos_profile": self.profile, "restaurant_table": ("is", "set")},
				"name",
				order_by="creation desc",
			)
			if len(units) < 2 or not menus or not invoice:
				continue
			by_course = {}
			for row in frappe.get_all(
				"URY Menu Item",
				filters={"parent": menus[0], "parenttype": "URY Menu", "course": ("is", "set")},
				fields=["item", "course"],
			):
				by_course.setdefault(row.course, []).append(row.item)
			if "Drinks" not in by_course or len(by_course) < 3:
				continue
			rest = sorted(c for c in by_course if c != "Drinks")
			self.kitchen, self.bar = sorted(units)[:2]
			self.food_course, self.drink_course, self.spare_course = rest[0], "Drinks", rest[1]
			self.food, self.drink, self.spare = (
				by_course[c][0] for c in (self.food_course, self.drink_course, self.spare_course)
			)
			self.invoice = invoice
			return
		self.skipTest("needs a branch with two units, a menu with three courses and a table order")

	def _mode(self, mode):
		frappe.db.set_value("POS Profile", self.profile, "custom_kds_routing_mode", mode)

	def _courses(self, unit, courses):
		doc = frappe.get_doc("URY Production Unit", unit)
		doc.set("menu_courses", [{"menu_course": c} for c in courses])
		doc.save(ignore_permissions=True)

	def _order(self, *codes, cancel=False):
		"""Raise tickets for these items; {production: ticket doc}."""
		before = set(frappe.get_all("URY KOT", filters={"invoice": self.invoice}, pluck="name"))
		args = [self.invoice, None, None, _items(*codes), "", self.profile]
		if cancel:
			process_items_for_cancel_kot(*args, "CNCL-KT-.#####", "Partially cancelled", _items(*codes))
		else:
			process_items_for_kot(*args, "KT-.#####", "New Order")
		after = frappe.get_all("URY KOT", filters={"invoice": self.invoice}, pluck="name")
		docs = [frappe.get_doc("URY KOT", n) for n in after if n not in before]
		return {d.production: d for d in docs}

	def _board(self, target):
		# "All" and the departments resolve to the viewer's branch.
		with patch.object(display, "kds_branch", return_value=self.branch):
			result = display.kot_list(target)
		self.assertFalse(result.get("error"), result.get("error"))
		return {k["name"]: k for k in result["KOT"]}

	def test_order_splits_by_menu_course(self):
		tickets = self._order(self.food, self.drink)
		self.assertEqual(set(tickets), {self.kitchen, self.bar})
		self.assertEqual([r.item for r in tickets[self.kitchen].kot_items], [self.food])
		self.assertEqual([r.item for r in tickets[self.bar].kot_items], [self.drink])

	def test_table_order_ticket_carries_the_course(self):
		"""Rooms without their own menu used to get a blank course."""
		tickets = self._order(self.food, self.drink)
		self.assertEqual(tickets[self.kitchen].kot_items[0].course, self.food_course)
		self.assertEqual(tickets[self.bar].kot_items[0].course, self.drink_course)

	def test_each_screen_shows_only_its_tickets(self):
		tickets = self._order(self.food, self.drink)
		kitchen, bar = tickets[self.kitchen].name, tickets[self.bar].name
		# The KDS draws a card only when its production is the screen's own.
		drawn = {n for n, k in self._board(self.kitchen).items() if k["production"] == self.kitchen}
		self.assertIn(kitchen, drawn)
		self.assertNotIn(bar, drawn)
		every = self._board("All")
		self.assertTrue({kitchen, bar} <= set(every))
		self.assertEqual({k["production"] for k in every.values()}, {"All"})

	def test_unclaimed_course_gets_no_ticket_and_is_reported(self):
		self.assertEqual(self._order(self.spare), {})
		with patch("ury.ury_pos.api.getBranch", return_value=self.branch):
			audit = frappe.get_attr("ury.ury_pos.api.get_kot_coverage_audit")()
		rows = {g["item_group"]: g for g in audit["item_groups"]}
		self.assertEqual(audit["match_by"], "menu_course")
		self.assertEqual(audit["drops_unmatched_items"], 1)
		self.assertEqual(rows[self.spare_course]["covered"], 0)
		self.assertEqual(rows[self.food_course]["productions"], [self.kitchen])

	def test_item_groups_are_ignored_in_menu_course_mode(self):
		self._courses(self.kitchen, [self.drink_course])
		self._courses(self.bar, [self.food_course])
		tickets = self._order(self.food, self.drink)
		self.assertEqual([r.item for r in tickets[self.kitchen].kot_items], [self.drink])

	def test_cancelled_items_go_back_to_the_same_unit(self):
		self._order(self.food, self.drink)
		self.assertEqual(set(self._order(self.drink, cancel=True)), {self.bar})

	def test_served_and_removed_lists_stay_on_their_unit(self):
		tickets = self._order(self.food, self.drink)
		bar = tickets[self.bar].name
		now = frappe.utils.now_datetime()
		frappe.db.set_value("URY KOT", bar, {"order_status": "Served", "served_at": now})
		self.assertIn(bar, [k["name"] for k in display.served_kot_list(self.bar)["KOT"]])
		self.assertNotIn(bar, [k["name"] for k in display.served_kot_list(self.kitchen)["KOT"]])
		name = tickets[self.bar].kot_items[0].item_name
		self.assertIn(name, [i["item_name"] for i in display.get_served_summary(self.bar)["items"]])
		self.assertNotIn(
			name, [i["item_name"] for i in display.get_served_summary(self.kitchen)["items"]]
		)
		frappe.db.set_value("URY KOT", bar, "order_status", display.DELETED_ORDER)
		self.assertIn(bar, [d["kot"] for d in display.get_removed_orders(self.bar)["deleted"]])
		self.assertNotIn(bar, [d["kot"] for d in display.get_removed_orders(self.kitchen)["deleted"]])

	def test_new_ticket_pings_its_unit_and_the_all_screen(self):
		sent = []
		with patch.object(
			frappe, "publish_realtime", lambda event=None, message=None, *a, **k: sent.append((event, message))
		):
			self._order(self.drink)
		pings = {e: m for e, m in sent if e and e.startswith("kot_update_")}
		unit, every = f"kot_update_{self.branch}_{self.bar}", f"kot_update_{self.branch}_All"
		self.assertEqual(set(pings), {unit, every})
		self.assertEqual(pings[unit]["kot"]["production"], self.bar)
		self.assertEqual(pings[every]["kot"]["production"], "All")

	def test_held_bar_ticket_does_not_hide_the_kitchens_from_printing(self):
		from ury.ury_pos import api

		tickets = self._order(self.food, self.drink)
		kitchen, bar = tickets[self.kitchen], tickets[self.bar]
		rows = [
			frappe._dict(name=k.name, kot_printed=0, creation=k.creation) for k in (bar, kitchen)
		]
		job = {"printer": "P", "department": "Food", "html": ""}

		def jobs_for(kot, *_a, **_k):
			return ([job], [job]) if kot.name == kitchen.name else ([], [])

		with patch.object(routing, "unit_has_kot_printers", return_value=False), patch.object(
			api, "_department_print_jobs", jobs_for
		):
			found = api._latest_course_unit_kot(self.profile, rows, "localhost")
			self.assertEqual(found["kot_name"], kitchen.name)
			self.assertEqual(found["production_unit_mode"], 0)
			# ...but an old unprinted one must not surface mid-service.
			rows[1].creation = frappe.utils.add_to_date(kitchen.creation, hours=-2)
			self.assertNotIn(
				"kot_name", api._latest_course_unit_kot(self.profile, rows, "localhost")
			)

	def test_unit_with_its_own_printers_uses_them(self):
		from ury.ury_pos import api

		bar = self._order(self.drink)[self.bar]
		rows = [frappe._dict(name=bar.name, kot_printed=0, creation=bar.creation)]
		job = {"printer": "Bar", "department": self.bar, "html": "", "kot_name": bar.name}
		with patch.object(routing, "unit_has_kot_printers", return_value=True), patch.object(
			api, "_build_pu_print_jobs_for_kot", return_value=([job], None)
		):
			found = api._latest_course_unit_kot(self.profile, rows, "localhost")
			pending = api.print_pending_kots_for_invoice(self.invoice)
		self.assertEqual((found["print_jobs"], found["production_unit_mode"]), ([job], 1))
		self.assertEqual(pending["production_unit_mode"], 1)
		self.assertIn(job, pending["print_jobs"])

	def test_bar_stock_lists_the_units_course_items(self):
		from ury.ury.api.ury_bar_stock import _unit_item_codes

		unit = frappe.get_doc("URY Production Unit", self.bar)
		listed = {r.item_code for r in _unit_item_codes(unit)}
		self.assertTrue(listed)
		courses = routing.item_courses(listed, routing.menus_for_order(self.branch))
		self.assertEqual(set(courses.values()), {self.drink_course})

	def test_picker_offers_units_not_departments(self):
		from ury.ury.api.ury_kds_access import get_my_production_units

		frappe.db.set_value(
			"POS Profile", {"name": ("!=", self.profile)}, "custom_kds_routing_mode", "URY Production Unit"
		)
		result = get_my_production_units()
		self.assertEqual(result["departments"], [])
		self.assertTrue({self.kitchen, self.bar} <= {u["name"] for u in result["units"]})

	def test_duplicate_courses_dropped_on_save(self):
		self._courses(self.bar, [self.drink_course, self.drink_course])
		doc = frappe.get_doc("URY Production Unit", self.bar)
		self.assertEqual([r.menu_course for r in doc.menu_courses], [self.drink_course])

	def test_without_unit_courses_the_department_screens_still_work(self):
		for unit in routing.branch_units(self.branch):
			self._courses(unit, [])
		tickets = self._order(self.food, self.drink)
		self.assertEqual(set(tickets), {None})
		self.assertEqual(len(tickets[None].kot_items), 2)
		drinks = self._board("Drinks")[tickets[None].name]
		self.assertEqual([r["item"] for r in drinks["kot_items"]], [self.drink])

	def test_production_unit_mode_still_uses_item_groups(self):
		self._mode("URY Production Unit")
		groups = routing.unit_keys(self.branch, routing.BY_ITEM_GROUP)
		group = frappe.db.get_value("Item", self.drink, "item_group")
		expected = {u for u, g in groups.items() if group in g}
		self.assertTrue(expected, "fixture drink is on no unit")
		self.assertEqual(set(self._order(self.drink)), expected)


def run_kds_routing_tests():
	suite = unittest.TestSuite()
	loader = unittest.TestLoader()
	for case in (MatchByTests, SplitTests, PickCourseTests, LiveCourseUnitTests):
		suite.addTests(loader.loadTestsFromTestCase(case))
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return {
		"run": result.testsRun,
		"failures": len(result.failures),
		"errors": len(result.errors),
		"skipped": len(result.skipped),
	}
