"""Tests for the Menu Engineering report.

Run:  bench --site <site> execute ury.ury.api.test_ury_menu_engineering.run_menu_engineering_tests
"""

import unittest

import frappe

from ury.ury.api.ury_menu_engineering import (
	classify_menu_engineering,
	get_menu_engineering,
	is_suspect_food_cost,
	pick_unit_cost,
)
from ury.ury.api.test_report_scope import (
	_pin_session_to_the_branch_with_the_data,
	_unpin_session,
)

WINDOW = ("2026-11-01", "2026-11-30")

# The client's spreadsheet ("Menu Engineering 2.csv"), verbatim.
# (name, sold, food cost, price, expected CM cat, MM cat, classification)
SHEET = [
	("Beef Stew", 300, 4.10, 10.00, "Low", "High", "Plowhorse"),
	("Chow Mein", 250, 4.40, 11.25, "Low", "High", "Plowhorse"),
	("Ham Cheese Sandwich", 100, 4.80, 10.50, "Low", "Low", "Dog"),
	("BLT Sandwich", 350, 4.90, 12.50, "High", "High", "Star"),
	("Hamburger Platter", 120, 4.45, 11.45, "High", "Low", "Puzzle"),
	("Chicken Sandwich", 350, 2.75, 8.50, "Low", "High", "Plowhorse"),
	("Chicken Bake", 250, 6.00, 15.00, "High", "High", "Star"),
]


def _row(name, qty, cost, price):
	return {"item_code": name, "item_name": name, "qty": qty,
	        "revenue": qty * price, "unit_cost": cost}


def _sheet_rows():
	return [_row(n, q, c, p) for n, q, c, p, *_ in SHEET]


class TestSpreadsheetParity(unittest.TestCase):
	"""Every figure on the client's sheet must come out the same."""

	@classmethod
	def setUpClass(cls):
		cls.result = classify_menu_engineering(_sheet_rows())
		cls.by_name = {r["item_name"]: r for r in cls.result["items"]}

	def test_totals_match_the_sheet(self):
		t = self.result["totals"]
		self.assertEqual(t["total_qty"], 1720)                 # N
		self.assertAlmostEqual(t["total_cost"], 7521.50, 2)    # I
		self.assertAlmostEqual(t["total_revenue"], 19336.50, 2)  # J
		self.assertAlmostEqual(t["total_cm"], 11815.00, 2)     # M
		self.assertAlmostEqual(t["food_cost_pct"], 0.389, 3)   # K = 0.39
		self.assertAlmostEqual(t["avg_cm"], 6.87, 2)           # O
		self.assertAlmostEqual(t["mm_threshold"], 0.10, 3)     # Q = 10%

	def test_each_row_classifies_like_the_sheet(self):
		for name, _q, _c, _p, cm, mm, cls in SHEET:
			r = self.by_name[name]
			self.assertEqual(r["cm_category"], cm, name)
			self.assertEqual(r["mm_category"], mm, name)
			self.assertEqual(r["classification"], cls, name)

	def test_row_columns(self):
		r = self.by_name["Beef Stew"]
		self.assertAlmostEqual(r["menu_mix"], 0.174, 3)
		self.assertAlmostEqual(r["item_cm"], 5.90, 2)
		self.assertAlmostEqual(r["menu_cost"], 1230.00, 2)
		self.assertAlmostEqual(r["menu_revenue"], 3000.00, 2)
		self.assertAlmostEqual(r["menu_cm"], 1770.00, 2)

	def test_counts(self):
		self.assertEqual(
			self.result["totals"]["classification_counts"],
			{"Star": 2, "Plowhorse": 3, "Puzzle": 1, "Dog": 1},
		)

	def test_sorted_by_menu_cm_descending(self):
		cms = [r["menu_cm"] for r in self.result["items"]]
		self.assertEqual(cms, sorted(cms, reverse=True))


class TestEdgeCases(unittest.TestCase):
	def test_empty(self):
		res = classify_menu_engineering([])
		self.assertEqual(res["items"], [])
		self.assertEqual(res["totals"]["item_count"], 0)
		self.assertEqual(res["totals"]["avg_cm"], 0)
		self.assertEqual(res["totals"]["mm_threshold"], 0)

	def test_single_item_is_a_star(self):
		res = classify_menu_engineering([_row("A", 10, 2, 5)])
		self.assertEqual(res["items"][0]["classification"], "Star")
		self.assertAlmostEqual(res["totals"]["mm_threshold"], 0.7)

	def test_net_zero_or_negative_qty_is_dropped(self):
		res = classify_menu_engineering(
			[_row("A", 10, 2, 5), _row("B", 0, 1, 5), _row("C", -2, 1, 5)]
		)
		self.assertEqual([r["item_code"] for r in res["items"]], ["A"])

	def test_exactly_on_the_average_cm_is_high(self):
		# Both items have CM 3 -> both equal the average -> High.
		res = classify_menu_engineering([_row("A", 10, 2, 5), _row("B", 10, 7, 10)])
		self.assertEqual({r["cm_category"] for r in res["items"]}, {"High"})

	def test_exactly_on_the_mm_threshold_is_high(self):
		# 10 items, threshold 7%. 7 of 100 sold = exactly 7%.
		rows = [_row("A", 7, 1, 2)] + [_row(f"X{i}", 93 / 9, 1, 2) for i in range(9)]
		res = classify_menu_engineering(rows)
		a = next(r for r in res["items"] if r["item_code"] == "A")
		self.assertEqual(a["mm_category"], "High")

	def test_selling_price_is_average_realised(self):
		# 4 sold for 38 total (a discount on one) -> price 9.5.
		res = classify_menu_engineering([{"item_code": "A", "qty": 4, "revenue": 38, "unit_cost": 3}])
		self.assertAlmostEqual(res["items"][0]["selling_price"], 9.5)
		self.assertAlmostEqual(res["items"][0]["item_cm"], 6.5)

	def test_negative_margin_item_is_low_cm(self):
		res = classify_menu_engineering([_row("A", 50, 12, 10), _row("B", 50, 2, 10)])
		a = next(r for r in res["items"] if r["item_code"] == "A")
		self.assertLess(a["item_cm"], 0)
		self.assertEqual(a["cm_category"], "Low")

	def test_input_not_mutated(self):
		rows = _sheet_rows()
		before = [dict(r) for r in rows]
		classify_menu_engineering(rows)
		self.assertEqual(rows, before)


class TestCostResolution(unittest.TestCase):
	def test_plate_wins(self):
		self.assertEqual(pick_unit_cost(5, 6, 7, 8), (5, "plate"))

	def test_actual_before_recent_and_valuation(self):
		self.assertEqual(pick_unit_cost(0, 6, 7, 8), (6, "actual"))

	def test_recent_before_valuation(self):
		self.assertEqual(pick_unit_cost(None, None, 7, 8), (7, "recent"))

	def test_valuation_last(self):
		self.assertEqual(pick_unit_cost(None, 0, None, 8), (8, "valuation"))

	def test_nothing(self):
		self.assertEqual(pick_unit_cost(None, 0, None, 0), (0, "none"))

	def test_negative_values_are_ignored(self):
		self.assertEqual(pick_unit_cost(-1, None, None, 3), (3, "valuation"))


class TestSuspectFoodCost(unittest.TestCase):
	# price 100 in every case: qty 2, revenue 200
	def test_normal_cost_is_fine(self):
		self.assertFalse(is_suspect_food_cost(30, 2, 200))

	def test_near_zero_cost_is_suspect(self):
		self.assertTrue(is_suspect_food_cost(0.01, 2, 200))

	def test_cost_above_price_is_suspect(self):
		self.assertTrue(is_suspect_food_cost(150, 2, 200))

	def test_band_edges_are_kept(self):
		self.assertFalse(is_suspect_food_cost(3, 2, 200))    # exactly 3%
		self.assertFalse(is_suspect_food_cost(100, 2, 200))  # exactly 100%

	def test_just_outside_the_band(self):
		self.assertTrue(is_suspect_food_cost(2.9, 2, 200))
		self.assertTrue(is_suspect_food_cost(100.5, 2, 200))

	def test_no_selling_price_is_suspect(self):
		self.assertTrue(is_suspect_food_cost(5, 2, 0))
		self.assertTrue(is_suspect_food_cost(5, 0, 0))


class TestLiveReport(unittest.TestCase):
	"""Read-only run against whatever data the site holds."""

	@classmethod
	def setUpClass(cls):
		cls.branch = _pin_session_to_the_branch_with_the_data()

	@classmethod
	def tearDownClass(cls):
		_unpin_session()

	def test_fixture_is_not_vacuous(self):
		res = get_menu_engineering(*WINDOW)
		self.assertEqual(res["branch"], self.branch)
		self.assertGreater(len(res["items"]), 0)

	def test_report_reconciles(self):
		res = get_menu_engineering(*WINDOW)
		t = res["totals"]
		self.assertAlmostEqual(t["total_qty"], sum(r["qty"] for r in res["items"]), 3)
		self.assertAlmostEqual(t["total_cm"], t["total_revenue"] - t["total_cost"], 2)
		for r in res["items"]:
			self.assertNotEqual(r["cost_source"], "none")
			self.assertGreater(r["unit_cost"], 0)
		for r in res["uncosted"]:
			self.assertEqual(r["cost_source"], "none")
		self.assertEqual(sum(t["classification_counts"].values()), t["item_count"])

	def test_group_filter_is_a_subset_and_options_do_not_shrink(self):
		full = get_menu_engineering(*WINDOW)
		self.assertTrue(full["group_options"])
		g = full["group_options"][0]
		part = get_menu_engineering(*WINDOW, [g])
		self.assertTrue(all(r["item_group"] == g for r in part["items"] + part["uncosted"]))
		self.assertEqual(part["group_options"], full["group_options"])

	def test_suspect_switch_partitions_the_items(self):
		on = get_menu_engineering(*WINDOW)
		off = get_menu_engineering(*WINDOW, exclude_suspect=0)
		self.assertEqual(on["exclude_suspect"], 1)
		self.assertEqual(off["exclude_suspect"], 0)
		self.assertEqual(off["suspect"], [])
		# every costed item is either classified or set aside, never both or lost
		on_codes = {r["item_code"] for r in on["items"]}
		sus_codes = {r["item_code"] for r in on["suspect"]}
		self.assertFalse(on_codes & sus_codes)
		self.assertEqual(on_codes | sus_codes, {r["item_code"] for r in off["items"]})
		self.assertAlmostEqual(
			on["totals"]["total_revenue"] + on["suspect_revenue"],
			off["totals"]["total_revenue"],
			2,
		)
		low, high = on["suspect_band"]
		for r in on["items"]:
			self.assertTrue(low - 1e-9 <= r["food_cost_pct"] <= high + 1e-9)
		for r in on["suspect"]:
			self.assertNotEqual(r["cost_source"], "none")

	def test_cashier_is_refused(self):
		user = frappe.db.sql(
			"""SELECT hr.parent FROM `tabHas Role` hr WHERE hr.role='URY Cashier'
			   AND hr.parenttype='User' AND hr.parent NOT IN (
			     SELECT parent FROM `tabHas Role` WHERE role IN
			     ('System Manager','URY Manager','URY Captain','Administrator'))
			   LIMIT 1"""
		)
		if not user:
			self.skipTest("no plain cashier on this site")
		frappe.set_user(user[0][0])
		try:
			with self.assertRaises(frappe.PermissionError):
				get_menu_engineering(*WINDOW)
		finally:
			frappe.set_user("Administrator")
			frappe.session.sid = "ury-report-scope-test"

	def test_plate_cost_overrides_and_clears(self):
		from ury.ury.api.ury_menu_engineering import set_item_plate_cost
		# switch off: the 12.34 test cost could land outside the plausible
		# band for whichever item is picked, which is not what this tests
		res = get_menu_engineering(*WINDOW, exclude_suspect=0)
		item = next(r for r in res["items"] if r["cost_source"] != "plate")
		original = frappe.db.get_value("Item", item["item_code"], "custom_plate_cost")
		try:
			set_item_plate_cost(item["item_code"], 12.34)
			after = {r["item_code"]: r for r in get_menu_engineering(*WINDOW, exclude_suspect=0)["items"]}
			self.assertEqual(after[item["item_code"]]["cost_source"], "plate")
			self.assertAlmostEqual(after[item["item_code"]]["unit_cost"], 12.34)
			set_item_plate_cost(item["item_code"], "")
			cleared = {r["item_code"]: r for r in get_menu_engineering(*WINDOW, exclude_suspect=0)["items"]}
			self.assertEqual(cleared[item["item_code"]]["cost_source"], item["cost_source"])
			with self.assertRaises(frappe.ValidationError):
				set_item_plate_cost(item["item_code"], -1)
		finally:
			frappe.db.rollback()
			frappe.db.set_value("Item", item["item_code"], "custom_plate_cost", original or 0)


def run_menu_engineering_tests():
	suite = unittest.TestSuite()
	loader = unittest.TestLoader()
	for case in (TestSpreadsheetParity, TestEdgeCases, TestCostResolution, TestSuspectFoodCost, TestLiveReport):
		suite.addTests(loader.loadTestsFromTestCase(case))
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return {"run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors)}
