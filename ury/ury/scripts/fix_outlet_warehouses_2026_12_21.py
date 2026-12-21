"""One-off data fix for the 2026-12-21 outlet-warehouse bug (Landing Restaurant).

_pick_outlet_warehouse treated the company root ("All Warehouses") as a stock
category, so items whose Default Warehouse sits straight under the root
(Finished Menu WH - <outlet>, Bar Floor WH - <outlet>) were redirected to the
first outlet-tagged warehouse under the root: WIP - Food Preparation - (Sitout -)
Chinese. The code is fixed in ury_order.py; this repairs the data that can
still be repaired cleanly.

0. Finished Menu WH / Bar Floor WH (both outlets) get their outlet's cost
   centre tag. gh_erp decides which outlet's ingredients a production uses
   from the tag on the warehouse the sale posted to; these four had none
   (sales used to land on the tagged WIP warehouse instead).
1. Sitout menu stock items with no Default Warehouse, or one pointing at an
   Airport Finished Menu / Bar Floor warehouse, get the Sitout one.
2. Every UNCONSOLIDATED Sitout / Airport POS Invoice line (drafts and paid
   bills of the shift still open) sitting on a WIP warehouse is moved to the
   warehouse the item resolves to now. A POS Invoice posts no stock of its own;
   stock posts from these lines when the shift closes, so this is safe until
   then. Consolidated history is NOT touched (that needs an accounting fix).

Dry run first, then apply, AFTER the code fix is deployed and restarted:

    bench --site <site> execute ury.ury.scripts.fix_outlet_warehouses_2026_12_21.run
    bench --site <site> execute ury.ury.scripts.fix_outlet_warehouses_2026_12_21.run --kwargs "{'apply': 1}"

Idempotent: a second run changes nothing.
"""

import frappe

from ury.ury.doctype.ury_order.ury_order import _get_warehouse_tree, _pick_outlet_warehouse

COMPANY = "Landing Restaurant"
SITOUT_MENU = "Sitout Menu"
FOOD = "Finished Menu WH - Sitout - LR"
BAR = "Bar Floor WH - Sitout - LR"
AIRPORT_TO_SITOUT = {
    "Finished Menu WH - Airport - LR": FOOD,
    "Bar Floor WH - Airport - LR": BAR,
}
PROFILES = ("Sitout", "Airport")
OUTLET_TAGS = {
    "Finished Menu WH - Sitout - LR": "300 - Sitout - LR",
    "Bar Floor WH - Sitout - LR": "300 - Sitout - LR",
    "Finished Menu WH - Airport - LR": "200 - Airport - LR",
    "Bar Floor WH - Airport - LR": "200 - Airport - LR",
}
NOTE = "outlet warehouse fix 2026-12-21"


def _plan_item_defaults():
    plan = []
    items = frappe.db.sql(
        """SELECT DISTINCT mi.item, i.item_group
           FROM `tabURY Menu Item` mi JOIN `tabItem` i ON i.name = mi.item
           WHERE mi.parent = %s AND IFNULL(mi.disabled, 0) = 0 AND i.is_stock_item = 1""",
        (SITOUT_MENU,),
        as_dict=True,
    )
    for r in items:
        row = frappe.db.get_value(
            "Item Default",
            {"parent": r.item, "parenttype": "Item", "company": COMPANY},
            ["name", "default_warehouse"],
            as_dict=True,
        )
        current = row.default_warehouse if row else None
        if current in AIRPORT_TO_SITOUT:
            target = AIRPORT_TO_SITOUT[current]
        elif not current:
            group = (r.item_group or "").upper()
            target = BAR if ("DRINK" in group or "WATER" in group) else FOOD
        else:
            continue
        plan.append(frappe._dict(item=r.item, row=row.name if row else None, current=current, target=target))
    return plan


def run(apply=0):
    apply = int(apply or 0)
    print("APPLYING" if apply else "DRY RUN (nothing is written)")

    # ---- 0. Outlet tags on the sale warehouses ---------------------------
    tagged = 0
    for wh, cc in OUTLET_TAGS.items():
        current = frappe.db.get_value("Warehouse", wh, "custom_cost_center")
        if current == cc or not frappe.db.exists("Warehouse", wh):
            continue
        print(f"TAG  {wh} {current or 'blank'} -> {cc}")
        tagged += 1
        if apply:
            frappe.db.set_value("Warehouse", wh, "custom_cost_center", cc, update_modified=False)

    # ---- 1. Item defaults ------------------------------------------------
    item_plan = _plan_item_defaults()
    planned = {p.item: p.target for p in item_plan}
    for p in item_plan:
        print(f"ITEM {p.item:8} {p.current or 'blank'} -> {p.target}")
        if not apply:
            continue
        if p.row:
            frappe.db.set_value("Item Default", p.row, "default_warehouse", p.target, update_modified=False)
        else:
            frappe.get_doc({
                "doctype": "Item Default", "parent": p.item, "parenttype": "Item",
                "parentfield": "item_defaults", "company": COMPANY, "default_warehouse": p.target,
            }).db_insert()
        frappe.get_doc({
            "doctype": "Comment", "comment_type": "Info",
            "reference_doctype": "Item", "reference_name": p.item,
            "content": f"Default Warehouse for {COMPANY}: {p.current or 'blank'} -> {p.target} ({NOTE})",
        }).insert(ignore_permissions=True)

    # ---- 2. Open invoice lines ---------------------------------------------
    profile_cc = {p: frappe.db.get_value("POS Profile", p, "cost_center") for p in PROFILES}
    tree = _get_warehouse_tree(COMPANY)
    if not apply:  # resolve as if the tags were already set
        for wh, cc in OUTLET_TAGS.items():
            if wh in tree:
                tree[wh]["cost_center"] = cc
    lines = frappe.db.sql(
        """SELECT pii.name, pii.parent, pii.item_code, pii.warehouse, pi.status, pi.pos_profile
           FROM `tabPOS Invoice Item` pii JOIN `tabPOS Invoice` pi ON pi.name = pii.parent
           WHERE pi.pos_profile IN %s AND pi.docstatus < 2
             AND IFNULL(pi.consolidated_invoice, '') = '' AND pi.status != 'Consolidated'
             AND pii.warehouse LIKE 'WIP%%'""",
        (PROFILES,),
        as_dict=True,
    )
    moved = 0
    for ln in lines:
        default = planned.get(ln.item_code) or frappe.db.get_value(
            "Item Default", {"parent": ln.item_code, "parenttype": "Item", "company": COMPANY}, "default_warehouse"
        )
        target = _pick_outlet_warehouse(default, profile_cc.get(ln.pos_profile), tree)
        if not target or target == ln.warehouse:
            continue
        print(f"LINE {ln.pos_profile:7} {ln.parent:10} {ln.status:9} {ln.item_code:8} {ln.warehouse} -> {target}")
        moved += 1
        if apply:
            frappe.db.set_value("POS Invoice Item", ln.name, "warehouse", target, update_modified=False)

    if apply:
        frappe.db.commit()
    summary = {"tags": tagged, "items": len(item_plan), "lines": moved, "applied": apply}
    print("SUMMARY", summary)
    return summary
