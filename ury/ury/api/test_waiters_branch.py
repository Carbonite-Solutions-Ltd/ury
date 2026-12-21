"""Waiters are listed per branch (2026-12-21).

URY Waiter has no branch field, so the Waiters page and the Orders page's
"Pick a Waiter" list showed every waiter of every branch. They now show a
branch's waiters only: linked user on the Branch's ExPOS Users table, or
orders served on that branch.

    bench --site <site> execute \
        ury.ury.api.test_waiters_branch.run_waiters_branch_tests

Read-only.
"""

import unittest

import frappe

from ury.ury_pos import api
from ury.ury_pos.api import ACTIVE_BRANCH_CACHE, filter_waiters_for_branch

TEST_SID = "ury-test-waiters-branch"

W = lambda name, user=None: {"name": name, "user": user, "full_name": name}


class FilterRuleTests(unittest.TestCase):
    def test_linked_user_on_the_branch_is_kept(self):
        got = filter_waiters_for_branch([W("Beauty", "b@x"), W("Edith", "e@x")], {"b@x"}, set())
        self.assertEqual([w["name"] for w in got], ["Beauty"])

    def test_orders_on_the_branch_keep_a_waiter_even_if_unlinked(self):
        got = filter_waiters_for_branch([W("Akua"), W("Edith", "e@x")], set(), {"Akua"})
        self.assertEqual([w["name"] for w in got], ["Akua"])

    def test_a_waiter_on_neither_is_dropped(self):
        self.assertEqual(filter_waiters_for_branch([W("Akua"), W("Ilona", "i@x")], {"b@x"}, {"Beauty"}), [])

    def test_a_blank_user_never_matches_a_blank_branch_user(self):
        self.assertEqual(filter_waiters_for_branch([W("Akua", "")], {""}, set()), [])

    def test_order_is_preserved_and_input_untouched(self):
        src = [W("B", "b@x"), W("A", "a@x")]
        got = filter_waiters_for_branch(src, {"a@x", "b@x"}, set())
        self.assertEqual([w["name"] for w in got], ["B", "A"])
        self.assertEqual(len(src), 2)

    def test_empty_inputs(self):
        self.assertEqual(filter_waiters_for_branch([], None, None), [])


class LiveBranchTests(unittest.TestCase):
    """Each branch's waiters must be exactly its own, with no overlap from
    another branch's linked users, and no pending order may be orphaned."""

    @classmethod
    def setUpClass(cls):
        frappe.set_user("Administrator")
        frappe.session.sid = TEST_SID
        cls.branches = frappe.db.sql_list(
            """SELECT DISTINCT b.branch FROM `tabURY User` uu
               JOIN `tabBranch` b ON b.name = uu.parent
               JOIN `tabURY Waiter` w ON w.user = uu.user AND w.disabled = 0"""
        )

    @classmethod
    def tearDownClass(cls):
        frappe.cache.hdel(ACTIVE_BRANCH_CACHE, TEST_SID)

    def _page(self, branch):
        api._set_active_branch(branch)
        return api.get_waiters_with_pending_orders(include_empty=1)

    def test_the_fixture_is_not_vacuous(self):
        self.assertGreaterEqual(len(self.branches), 2, "need two branches with linked waiters")

    def test_each_branch_shows_only_its_linked_or_serving_waiters(self):
        for br in self.branches:
            users = set(frappe.db.sql_list(
                "SELECT uu.user FROM `tabURY User` uu JOIN `tabBranch` b ON b.name = uu.parent WHERE b.branch = %s",
                (br,)))
            served = set(frappe.db.sql_list(
                "SELECT DISTINCT custom_waiter FROM `tabPOS Invoice` WHERE branch = %s AND IFNULL(custom_waiter,'') != ''",
                (br,)))
            for w in self._page(br):
                user = frappe.db.get_value("URY Waiter", w["name"], "user")
                self.assertTrue(user in users or w["name"] in served, f"{w['name']} shown on {br}")

    def test_no_branch_shows_every_waiter(self):
        pages = {br: {w["name"] for w in self._page(br)} for br in self.branches}
        for br, names in sorted(pages.items()):
            print(f"\n  {br}: {sorted(names)}")
        all_active = set(frappe.get_all("URY Waiter", filters={"disabled": 0}, pluck="name"))
        for br, names in pages.items():
            self.assertLess(len(names), len(all_active), f"{br} still shows every waiter")

    def test_no_pending_order_is_left_without_its_waiter(self):
        for br in self.branches:
            page = self._page(br)
            shown = {w["name"] for w in page}
            pending = set(frappe.db.sql_list(
                """SELECT DISTINCT custom_waiter FROM `tabPOS Invoice`
                   WHERE branch = %s AND docstatus = 0 AND status = 'Draft'
                     AND IFNULL(custom_waiter,'') != ''
                     AND IFNULL(custom_charge_to_room,0) = 0 AND IFNULL(custom_on_hold,0) = 0
                     AND IFNULL(custom_merged_into,'') = ''""", (br,)))
            self.assertTrue(pending <= shown, f"{br}: {pending - shown}")

    def test_orders_page_waiter_list_matches_the_branch(self):
        for br in self.branches:
            term = frappe.db.get_value("URY POS Terminal", {"branch": br, "disabled": 0}, "name")
            if not term:
                continue
            listed = {r["user"].split(":", 1)[1] for r in api.get_cashier_users_for_terminal(term) if r["kind"] == "waiter"}
            expected = {w["name"] for w in api._waiters_for_branch(br)}
            self.assertEqual(listed, expected, br)


def run_waiters_branch_tests():
    """bench run-tests is blocked by the pre-existing ERPNext bootstrap
    issue on this site, so drive unittest directly (CLAUDE.md rule 6)."""
    suite = unittest.TestSuite()
    load = unittest.TestLoader().loadTestsFromTestCase
    for case in (FilterRuleTests, LiveBranchTests):
        suite.addTests(load(case))
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    print(
        "\n%d run, %d failures, %d errors, %d skipped"
        % (res.testsRun, len(res.failures), len(res.errors), len(res.skipped))
    )
    return not (res.failures or res.errors)
