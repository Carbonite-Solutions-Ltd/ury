"""Tests for the Orders page Terminal filter (2026-12-21).

The Orders list used to be narrowed to the device's own terminal. It now
shows every terminal of the branch by default, and a captain can pick one
from the sidebar (``terminal_filter``). The device terminal is still sent,
but only so the staff scope can find the branch.

    bench --site <site> execute \
        ury.ury.api.test_orders_terminal_filter.run_orders_terminal_filter_tests

Read-only: nothing is created or changed.
"""

import unittest

import frappe

from ury.ury_pos import api
from ury.ury_pos.api import ACTIVE_BRANCH_CACHE, orders_terminal_clause

TEST_SID = "ury-test-orders-terminal-filter"


# ── pure: the clause ────────────────────────────────────────────────


class TerminalClauseTests(unittest.TestCase):
    def test_blank_and_all_mean_every_terminal(self):
        for value in (None, "", "   ", "all", "ALL", "All"):
            self.assertIsNone(orders_terminal_clause(value), value)

    def test_a_terminal_matches_only_that_terminal(self):
        clause, params = orders_terminal_clause("Bar")
        self.assertEqual(clause, "pi.custom_terminal = %s")
        self.assertEqual(params, ["Bar"])

    def test_the_value_is_trimmed_and_passed_as_a_parameter(self):
        clause, params = orders_terminal_clause("  Bar'; DROP  ")
        self.assertNotIn("Bar", clause)
        self.assertEqual(params, ["Bar'; DROP"])

    def test_waiters_are_never_terminal_filtered(self):
        where, params = [], []
        api._append_terminal_filter(where, params, "Bar", is_waiter=True)
        self.assertEqual((where, params), ([], []))
        api._append_terminal_filter(where, params, "Bar", is_waiter=False)
        self.assertEqual(where, ["pi.custom_terminal = %s"])
        self.assertEqual(params, ["Bar"])


# ── live: against the restored client data ──────────────────────────


class LiveTerminalFilterTests(unittest.TestCase):
    """Uses a real day on which orders were rung on two or more tills of
    one branch, as Administrator with the "All Staff" scope."""

    @classmethod
    def setUpClass(cls):
        frappe.set_user("Administrator")
        frappe.session.sid = TEST_SID
        row = frappe.db.sql(
            """SELECT branch, posting_date, status
               FROM `tabPOS Invoice`
               WHERE IFNULL(custom_terminal, '') != ''
                 AND IFNULL(custom_merged_into, '') = ''
               GROUP BY branch, posting_date, status
               HAVING COUNT(DISTINCT custom_terminal) >= 2
               ORDER BY posting_date DESC LIMIT 1""",
            as_dict=True,
        )
        cls.day = row[0] if row else None
        if not cls.day:
            return
        api._set_active_branch(cls.day.branch)
        cls.device = frappe.db.get_value(
            "URY POS Terminal", {"branch": cls.day.branch, "disabled": 0}, "name"
        )
        cls.tills = [
            r[0]
            for r in frappe.db.sql(
                """SELECT DISTINCT custom_terminal FROM `tabPOS Invoice`
                   WHERE branch = %s AND posting_date = %s AND status = %s
                     AND IFNULL(custom_terminal, '') != ''""",
                (cls.day.branch, cls.day.posting_date, cls.day.status),
            )
        ]

    @classmethod
    def tearDownClass(cls):
        frappe.cache.hdel(ACTIVE_BRANCH_CACHE, TEST_SID)

    def _list(self, terminal_filter=None, terminal=None):
        res = api.getPosInvoice(
            self.day.status,
            1000,
            0,
            terminal=terminal or self.device,
            posting_date=str(self.day.posting_date),
            cashier="all",
            terminal_filter=terminal_filter,
        )
        return res["data"]

    def test_the_fixture_is_not_vacuous(self):
        self.assertIsNotNone(self.day, "no day with orders on two tills")
        self.assertGreaterEqual(len(self.tills), 2)
        self.assertGreater(len(self._list()), 0)

    def test_default_shows_every_terminal(self):
        seen = {r.custom_terminal for r in self._list() if r.custom_terminal}
        self.assertEqual(seen, set(self.tills))

    def test_all_is_the_same_as_no_filter(self):
        names = lambda rows: sorted(r.name for r in rows)
        self.assertEqual(names(self._list("all")), names(self._list()))

    def test_the_device_terminal_no_longer_narrows_the_list(self):
        # The till the browser is registered to must not decide what a
        # captain sees: the same list from any till of the branch.
        others = frappe.get_all(
            "URY POS Terminal",
            filters={"branch": self.day.branch, "disabled": 0},
            pluck="name",
        )
        base = sorted(r.name for r in self._list())
        for t in others:
            self.assertEqual(sorted(r.name for r in self._list(terminal=t)), base, t)

    def test_picking_a_terminal_shows_only_its_orders(self):
        everything = self._list()
        total = 0
        for till in self.tills:
            rows = self._list(till)
            self.assertGreater(len(rows), 0, till)
            self.assertTrue(all(r.custom_terminal == till for r in rows), till)
            total += len(rows)
        tagged = [r for r in everything if r.custom_terminal]
        # Every tagged order appears under exactly one till.
        self.assertEqual(total, len(tagged))

    def test_a_terminal_with_no_orders_shows_nothing(self):
        self.assertEqual(self._list("No Such Till"), [])

    def test_pending_kot_badge_accepts_the_filter(self):
        everything = api.get_pending_kot_count(
            terminal=self.device, cashier="all"
        )["count"]
        for till in self.tills:
            one = api.get_pending_kot_count(
                terminal=self.device, cashier="all", terminal_filter=till
            )["count"]
            self.assertLessEqual(one, everything)


def run_orders_terminal_filter_tests():
    """bench run-tests is blocked by the pre-existing ERPNext bootstrap
    issue on this site, so drive unittest directly (CLAUDE.md rule 6)."""
    suite = unittest.TestSuite()
    load = unittest.TestLoader().loadTestsFromTestCase
    for case in (TerminalClauseTests, LiveTerminalFilterTests):
        suite.addTests(load(case))
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    print(
        "\n%d run, %d failures, %d errors, %d skipped"
        % (res.testsRun, len(res.failures), len(res.errors), len(res.skipped))
    )
    return not (res.failures or res.errors)
