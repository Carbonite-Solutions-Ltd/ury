"""Menu Engineering report (Kasavana & Smith), for the POS Reports page.

Mirrors the client's "Menu Engineering" spreadsheet column for column:

    B  Number sold (MM)          C  Menu mix %  (B / N)
    D  Item food cost            E  Item selling price
    F  Item CM  (E - D)          G  Menu cost   (D * B)
    H  Menu revenue (E * B)      L  Menu CM     (H - G)
    P  CM category   High when F >= O, O = M / N (weighted average CM)
    R  MM% category  High when C >= Q, Q = (100% / items) * 70%
    S  Classification: Star (High/High), Plowhorse (Low CM, High MM),
       Puzzle (High CM, Low MM), Dog (Low/Low)
    K  Food cost %  = I / J  (total menu cost / total menu revenue)

The selling price is the AVERAGE realised price ex-VAT (net_amount / qty):
POS taxes on this app are price-inclusive, so the gross `amount` would put
VAT into the margin.

Food cost is the hard part. On real data none of the "obvious" sources is
complete, so each item's unit cost is resolved in order and the source is
reported next to it so a manager can see how much to trust each row:

    plate      Item.custom_plate_cost, set by a manager (from the report)
    actual     stock-ledger COGS on the consolidated Sales Invoices in the
               report window (only rows that carried a value -- zero-
               valuation rows are a data gap, not a free plate)
    recent     the same, over the 90 days before the window ends
    valuation  Item.valuation_rate
    none       no cost anywhere -> the item is left OUT of the analysis and
               listed separately, because a zero cost would make it look
               like the most profitable dish on the menu.

Recipe BOMs are deliberately NOT a source: on the client's site their
quantities are entered in grams against kilogram UOMs, which prices a plate
of fried rice at ~22,000.
"""

import frappe
from frappe import _
from frappe.utils import flt, add_days

from ury.ury_pos.api import (
	_reports_date_range,
	_user_can_manage_settings,
	_user_can_see_admin_reports,
	getBranch,
)

# Popularity threshold factor: an item is "popular" when its share of the
# menu mix is at least 70% of an even share.
MM_THRESHOLD_FACTOR = 0.7
COST_LOOKBACK_DAYS = 90
_EPS = 1e-9

# A food cost outside this band (as a share of the selling price) is almost
# always a costing error on this data -- a glass of whisky "costing" 0.01, or
# a coffee costing 7x its price -- not a real margin. Such items are left out
# of the classification by default (exclude_suspect=1) so they can't drag the
# average CM and the food cost % around.
SUSPECT_LOW_FOOD_COST = 0.03
SUSPECT_HIGH_FOOD_COST = 1.0


def is_suspect_food_cost(unit_cost, qty, revenue):
	"""True when an item's food cost is implausible against its price.
	An item with no positive selling price can't be judged, so it counts as
	suspect too (its food cost % is undefined)."""
	qty = flt(qty)
	price = flt(revenue) / qty if qty else 0.0
	if price <= 0:
		return True
	pct = flt(unit_cost) / price
	return pct < SUSPECT_LOW_FOOD_COST - _EPS or pct > SUSPECT_HIGH_FOOD_COST + _EPS


def classify_menu_engineering(rows):
	"""Pure Kasavana-Smith calculation. No database access.

	`rows`: iterable of dicts with item_code, item_name, qty, revenue,
	unit_cost (and anything else, which is carried through untouched).
	Rows with qty <= 0 are dropped (net of returns, nothing was sold).

	Returns {"items": [...], "totals": {...}} with every column of the
	spreadsheet on each item.
	"""
	items = [dict(r) for r in rows if flt(r.get("qty")) > 0]
	count = len(items)
	total_qty = sum(flt(r["qty"]) for r in items)

	for r in items:
		qty = flt(r["qty"])
		revenue = flt(r.get("revenue"))
		cost = flt(r.get("unit_cost"))
		price = revenue / qty if qty else 0.0
		r["selling_price"] = price
		r["item_cm"] = price - cost
		r["menu_cost"] = cost * qty
		r["menu_revenue"] = revenue
		r["menu_cm"] = revenue - cost * qty
		r["menu_mix"] = qty / total_qty if total_qty else 0.0

	total_cost = sum(r["menu_cost"] for r in items)
	total_revenue = sum(r["menu_revenue"] for r in items)
	total_cm = sum(r["menu_cm"] for r in items)
	avg_cm = total_cm / total_qty if total_qty else 0.0
	mm_threshold = (1.0 / count) * MM_THRESHOLD_FACTOR if count else 0.0

	for r in items:
		cm_high = r["item_cm"] >= avg_cm - _EPS
		mm_high = r["menu_mix"] >= mm_threshold - _EPS
		r["cm_category"] = "High" if cm_high else "Low"
		r["mm_category"] = "High" if mm_high else "Low"
		if cm_high and mm_high:
			r["classification"] = "Star"
		elif mm_high:
			r["classification"] = "Plowhorse"
		elif cm_high:
			r["classification"] = "Puzzle"
		else:
			r["classification"] = "Dog"
		r["food_cost_pct"] = (
			r["menu_cost"] / r["menu_revenue"] if r["menu_revenue"] else 0.0
		)

	items.sort(key=lambda r: (-r["menu_cm"], r.get("item_name") or ""))

	counts = {k: 0 for k in ("Star", "Plowhorse", "Puzzle", "Dog")}
	for r in items:
		counts[r["classification"]] += 1

	return {
		"items": items,
		"totals": {
			"item_count": count,
			"total_qty": total_qty,
			"total_cost": total_cost,
			"total_revenue": total_revenue,
			"total_cm": total_cm,
			"avg_cm": avg_cm,
			"mm_threshold": mm_threshold,
			"food_cost_pct": total_cost / total_revenue if total_revenue else 0.0,
			"classification_counts": counts,
		},
	}


def pick_unit_cost(plate, actual, recent, valuation):
	"""Resolve one item's unit cost. Returns (cost, source)."""
	for value, source in (
		(plate, "plate"),
		(actual, "actual"),
		(recent, "recent"),
		(valuation, "valuation"),
	):
		if flt(value) > 0:
			return flt(value), source
	return 0.0, "none"


def _ledger_unit_costs(item_codes, branch, from_date, to_date):
	"""{item_code: average valued COGS per unit} from the stock ledger of
	the branch's consolidated Sales Invoices, between the two dates."""
	if not item_codes:
		return {}
	rows = frappe.db.sql(
		"""
		SELECT sle.item_code,
		       SUM(-sle.actual_qty) AS qty,
		       SUM(-sle.stock_value_difference) AS value
		FROM `tabStock Ledger Entry` sle
		INNER JOIN `tabSales Invoice` si ON si.name = sle.voucher_no
		INNER JOIN `tabPOS Profile` pp ON pp.name = si.pos_profile
		WHERE sle.voucher_type = 'Sales Invoice'
		  AND sle.is_cancelled = 0
		  AND sle.stock_value_difference < 0
		  AND sle.actual_qty < 0
		  AND si.docstatus = 1
		  AND pp.branch = %(branch)s
		  AND sle.posting_date BETWEEN %(from_date)s AND %(to_date)s
		  AND sle.item_code IN %(items)s
		GROUP BY sle.item_code
		""",
		{
			"branch": branch,
			"from_date": from_date,
			"to_date": to_date,
			"items": tuple(item_codes),
		},
		as_dict=True,
	)
	return {
		r.item_code: flt(r.value) / flt(r.qty)
		for r in rows
		if flt(r.qty) > 0 and flt(r.value) > 0
	}


def _resolve_unit_costs(item_codes, branch, from_date, to_date):
	if not item_codes:
		return {}
	fields = ["name", "valuation_rate"]
	has_plate = frappe.db.has_column("Item", "custom_plate_cost")
	if has_plate:
		fields.append("custom_plate_cost")
	masters = {
		r.name: r
		for r in frappe.get_all(
			"Item", filters={"name": ["in", list(item_codes)]}, fields=fields
		)
	}
	actual = _ledger_unit_costs(item_codes, branch, from_date, to_date)
	recent = _ledger_unit_costs(
		item_codes, branch, add_days(to_date, -COST_LOOKBACK_DAYS), to_date
	)
	out = {}
	for code in item_codes:
		m = masters.get(code) or frappe._dict()
		out[code] = pick_unit_cost(
			m.get("custom_plate_cost") if has_plate else 0,
			actual.get(code),
			recent.get(code),
			m.get("valuation_rate"),
		)
	return out


def _parse_groups(item_groups):
	if not item_groups:
		return []
	if isinstance(item_groups, str):
		item_groups = frappe.parse_json(item_groups) if item_groups.startswith("[") else [item_groups]
	return [g for g in item_groups if g]


@frappe.whitelist()
def get_menu_engineering(from_date=None, to_date=None, item_groups=None, exclude_suspect=1):
	"""Menu Engineering over a date range for the caller's branch. Admin
	reports only (Administrator / System Manager / URY Manager / URY Captain).

	`item_groups`: optional list (or JSON list) of Item Groups to analyse.
	The classification is computed WITHIN the selection, which is the
	intended use -- food and drinks should be engineered separately.

	`exclude_suspect` (default 1): leave items whose food cost is under 3% or
	over 100% of their price out of the classification and list them
	separately, so a bad cost can't distort the averages.
	"""
	if not _user_can_see_admin_reports():
		frappe.throw(
			_("You don't have permission to see cross-cashier reports."),
			frappe.PermissionError,
		)
	from_date, to_date = _reports_date_range(from_date, to_date)
	branch = getBranch()
	groups = _parse_groups(item_groups)

	sold = frappe.db.sql(
		"""
		SELECT pii.item_code,
		       MAX(pii.item_name) AS item_name,
		       MAX(i.item_group) AS item_group,
		       SUM(pii.qty) AS qty,
		       SUM(pii.base_net_amount) AS revenue
		FROM `tabPOS Invoice` pi
		INNER JOIN `tabPOS Invoice Item` pii ON pii.parent = pi.name
		INNER JOIN `tabItem` i ON i.name = pii.item_code
		WHERE pi.docstatus = 1
		  AND pi.branch = %(branch)s
		  AND pi.posting_date BETWEEN %(from_date)s AND %(to_date)s
		  AND (pi.custom_merged_into IS NULL OR pi.custom_merged_into = '')
		GROUP BY pii.item_code
		""",
		{"branch": branch, "from_date": from_date, "to_date": to_date},
		as_dict=True,
	)

	# Every group that sold something, regardless of the filter, so the
	# filter chips never shrink to whatever is currently selected.
	group_options = sorted({r.item_group for r in sold if r.item_group and flt(r.qty) > 0})

	if groups:
		sold = [r for r in sold if r.item_group in groups]
	sold = [r for r in sold if flt(r.qty) > 0]

	costs = _resolve_unit_costs([r.item_code for r in sold], branch, from_date, to_date)

	exclude_suspect = int(flt(exclude_suspect))
	costed, uncosted, suspect = [], [], []
	for r in sold:
		cost, source = costs.get(r.item_code, (0.0, "none"))
		row = {
			"item_code": r.item_code,
			"item_name": r.item_name,
			"item_group": r.item_group,
			"qty": flt(r.qty),
			"revenue": flt(r.revenue),
			"unit_cost": cost,
			"cost_source": source,
		}
		if source == "none":
			uncosted.append(row)
		elif exclude_suspect and is_suspect_food_cost(cost, row["qty"], row["revenue"]):
			row["selling_price"] = row["revenue"] / row["qty"] if row["qty"] else 0.0
			row["food_cost_pct"] = (
				cost / row["selling_price"] if row["selling_price"] > 0 else 0.0
			)
			suspect.append(row)
		else:
			costed.append(row)

	result = classify_menu_engineering(costed)
	uncosted.sort(key=lambda r: -r["revenue"])
	suspect.sort(key=lambda r: -r["revenue"])

	source_counts = {}
	for r in result["items"]:
		source_counts[r["cost_source"]] = source_counts.get(r["cost_source"], 0) + 1

	return {
		"from_date": from_date,
		"to_date": to_date,
		"branch": branch,
		"item_groups": groups,
		"group_options": group_options,
		"items": result["items"],
		"totals": result["totals"],
		"uncosted": uncosted,
		"uncosted_revenue": sum(r["revenue"] for r in uncosted),
		"exclude_suspect": exclude_suspect,
		"suspect": suspect,
		"suspect_revenue": sum(r["revenue"] for r in suspect),
		"suspect_band": [SUSPECT_LOW_FOOD_COST, SUSPECT_HIGH_FOOD_COST],
		"cost_source_counts": source_counts,
		"can_edit_cost": int(_user_can_manage_settings()),
		"plate_cost_available": int(frappe.db.has_column("Item", "custom_plate_cost")),
	}


@frappe.whitelist(methods=["POST"])
def set_item_plate_cost(item_code, plate_cost=None):
	"""Set (or clear, with a blank / 0) an item's standard plate cost.
	Administrator / System Manager / URY Manager only."""
	if not _user_can_manage_settings():
		frappe.throw(
			_("Only a manager can set an item's plate cost."),
			frappe.PermissionError,
		)
	if not frappe.db.has_column("Item", "custom_plate_cost"):
		frappe.throw(
			_("The Plate Cost field is not installed yet. Run bench migrate."),
			title=_("Migration Needed"),
		)
	if not frappe.db.exists("Item", item_code):
		frappe.throw(_("Item {0} not found").format(item_code))
	value = flt(plate_cost) if plate_cost not in (None, "") else 0
	if value < 0:
		frappe.throw(_("Plate cost cannot be negative."))
	old = flt(frappe.db.get_value("Item", item_code, "custom_plate_cost"))
	# db.set_value: a full Item save would re-run Item validation (and URY's
	# add-on hook) just to change one reporting number.
	frappe.db.set_value("Item", item_code, "custom_plate_cost", value)
	if old != value:
		frappe.get_doc("Item", item_code).add_comment(
			"Info",
			_("Plate cost changed from {0} to {1} (Menu Engineering)").format(old, value),
		)
	return {"item_code": item_code, "plate_cost": value}
