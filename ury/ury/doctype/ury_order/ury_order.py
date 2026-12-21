# Copyright (c) 2023, Tridz Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import json
import frappe
from frappe import _
from frappe.utils import flt, get_time, getdate, nowdate
from frappe.model.document import Document
from erpnext.controllers.queries import item_query
from ury.ury_pos.api import getBranch, _VALID_ORDER_TYPES
from ury.ury.api.ury_kot_generate import kot_execute
from ury.ury.api.ury_kot_generate import process_items_for_cancel_kot

from frappe import cache


class URYOrder(Document):
    pass


# ── Offline order queue idempotency (Phase B, 2026-07-21) ──────────────
def _find_invoice_by_idempotency_key(idempotency_key):
    """Name of an existing POS Invoice carrying this offline-queue
    idempotency key, or None. A non-empty key that matches means the order
    was already created (a replay of a queued order)."""
    if not idempotency_key:
        return None
    return frappe.db.get_value(
        "POS Invoice", {"custom_idempotency_key": idempotency_key}, "name"
    )


def _should_stamp_idempotency(idempotency_key, existing_key_on_invoice):
    """Pure decision (unit-tested): stamp the client key on this invoice
    only when a key was supplied AND the invoice doesn't already carry one.
    Never overwrite an existing key (a reused draft keeps its identity)."""
    return bool(idempotency_key) and not existing_key_on_invoice


@frappe.whitelist()
def get_order_invoice(table=None, invoiceNo=None, order_type=None, is_payment=None):
    """returns the active invoice linked to the given table"""

    if table:
        if is_payment == "Payments":
            invoice_name = frappe.get_value(
                "POS Invoice", dict(restaurant_table=table, docstatus=0, name=invoiceNo)
            )
            
        else:
            if invoiceNo:
                invoice_name = frappe.get_value(
                    "POS Invoice",
                    dict(restaurant_table=table, docstatus=0, name=invoiceNo),
                )
               
            else:
                invoice_name = frappe.get_value(
                    "POS Invoice",
                    dict(restaurant_table=table, docstatus=0, invoice_printed=0),
                )
                
        # invoice_name = frappe.get_value("POS Invoice", dict(restaurant_table=table, docstatus=0, invoice_printed=0))
        branch, menu_name, restaurant = get_restaurant_and_menu_name(table)

        if invoice_name:
            invoice = frappe.get_doc("POS Invoice", invoice_name)

        else:
            invoice = frappe.new_doc("POS Invoice")

            invoice.naming_series = frappe.db.get_value(
                "URY Restaurant", restaurant, "invoice_series_prefix"
            )

            invoice.is_pos = 1
            invoice.update_stock = 1
            invoice.restaurant = restaurant
            invoice.branch = branch

            is_take_away = frappe.db.get_value("URY Table", table, "is_take_away")
            if is_take_away == 1:
                invoice.order_type = "Take Away"
            else:
                invoice.order_type= "Dine In"

        invoice.taxes_and_charges = frappe.db.get_value(
            "URY Restaurant", restaurant, "default_tax_template"
        )

        invoice.selling_price_list = frappe.db.get_value(
            "Price List", dict(restaurant_menu=menu_name, enabled=1)
        )

    else:

        if is_payment == "Payments":
            invoice_name = frappe.get_value(
                "POS Invoice", dict(restaurant_table=table, docstatus=0, name=invoiceNo)
            )
            
        else:
            invoice_name = frappe.get_value(
                "POS Invoice", dict(docstatus=0, name=invoiceNo)
            )
            
        if invoice_name:
            invoice = frappe.get_doc("POS Invoice", invoice_name)
            

        else:
            invoice = frappe.new_doc("POS Invoice")
            invoice.is_pos = 1
            invoice.update_stock = 1
        
        branch = getBranch()
        restaurant = frappe.db.get_value("URY Restaurant", {"branch": branch}, "name")
   
        menu=get_menu_name(order_type)
 
        if (order_type == "Aggregators" and frappe.db.get_value("Branch", branch, "custom_no_taxes") == 0) or order_type != "Aggregators":
            invoice.taxes_and_charges = frappe.db.get_value("URY Restaurant", restaurant, "default_tax_template")
        
        invoice.selling_price_list = frappe.db.get_value(
            "Price List", dict(restaurant_menu=menu, enabled=1)
        )
        
        

    return invoice


def _pick_outlet_warehouse(default_warehouse, cost_center, warehouses):
    """Resolve the warehouse a sale should deduct from. PURE — unit-tested.

    An item's Default Warehouse names the *category* of stock (Beverage Stores,
    Food Warehouse …). The till's cost centre names the *outlet* (Airport,
    Sitout, HO). One product can be sold at several outlets — a Fanta rung at
    the Airport till must come out of the Airport beverage store, the same
    Fanta at Sitout out of Sitout's. A single Item Default cannot express that,
    because Item Default is keyed on (item, company) and there is one company.

    So the two are combined: take the category group the item's default
    warehouse belongs to, then pick the child of that group tagged with the
    till's cost centre (`Warehouse.custom_cost_center`).

    Falls back to the item's own default warehouse when there is no cost centre
    on the till, or the group has no warehouse for that outlet — never guesses
    at some other outlet's stock. If the fallback warehouse then has no stock,
    ERPNext's own POS check raises "Item has no stock in warehouse X", which is
    the error the cashier should see.

    `warehouses` maps name -> {is_group, parent_warehouse, cost_center}.
    """
    if not default_warehouse:
        return None
    if not cost_center:
        return default_warehouse

    meta = warehouses.get(default_warehouse)
    if not meta:
        return default_warehouse

    # Already the right outlet's warehouse — nothing to redirect.
    if meta.get("cost_center") == cost_center:
        return default_warehouse

    # The category group is the default warehouse itself when an admin pointed
    # the item at the group node, otherwise its parent.
    group = default_warehouse if meta.get("is_group") else meta.get("parent_warehouse")
    if not group:
        return default_warehouse

    # The company's root ("All Warehouses") is not a stock category. A
    # warehouse that sits straight under it (Finished Menu WH - Sitout, Bar
    # Floor WH - Sitout …) has no outlet siblings to choose between, so it is
    # used as is. Treating the root as the category picked "the first
    # warehouse anywhere tagged with this outlet", which on Landing sent every
    # Sitout sale to WIP - Food Preparation - Sitout - Chinese. 2026-12-21.
    group_meta = warehouses.get(group)
    if not group_meta or not group_meta.get("parent_warehouse"):
        return default_warehouse

    for name, info in warehouses.items():
        if (
            not info.get("is_group")
            and info.get("parent_warehouse") == group
            and info.get("cost_center") == cost_center
        ):
            return name

    return default_warehouse


def _get_warehouse_tree(company):
    """{name: {is_group, parent_warehouse, cost_center}} for a company."""
    rows = frappe.get_all(
        "Warehouse",
        filters={"company": company, "disabled": 0},
        fields=["name", "is_group", "parent_warehouse", "custom_cost_center"],
    )
    return {
        r.name: {
            "is_group": int(r.is_group or 0),
            "parent_warehouse": r.parent_warehouse,
            "cost_center": r.custom_cost_center,
        }
        for r in rows
    }


def _resolve_item_warehouse(item_code, company, cost_center=None):
    """The warehouse this item should post stock to for this sale.

    Used in item-warehouse mode (POS Profile `custom_use_pos_warehouse` OFF).
    Without a cost centre this is the item's own Default Warehouse, exactly as
    before. With one, the outlet is resolved too — see _pick_outlet_warehouse.
    """
    if not item_code or not company:
        return None

    default_warehouse = frappe.db.get_value(
        "Item Default",
        {"parent": item_code, "company": company},
        "default_warehouse",
    )
    if not default_warehouse or not cost_center:
        return default_warehouse

    return _pick_outlet_warehouse(
        default_warehouse, cost_center, _get_warehouse_tree(company)
    )


def _apply_pos_profile_taxes(invoice, pos_profile_name):
    """Fetch the tax template + tax category from the POS Profile onto the
    POS Invoice when they're configured there, and populate the tax rows
    from the template if they're empty.

    The POS Profile is URY's per-terminal tax source of truth. Previously
    taxes were only set from URY Restaurant.default_tax_template (often left
    blank), so orders went out untaxed even when the POS Profile had VAT
    configured. The profile takes precedence; profiles that leave these
    blank keep whatever get_order_invoice set. Called from sync_order (order
    creation) and make_invoice (payment, to cover drafts created before this
    was wired up). See CLAUDE.md "Fixes log" 2026-06-05.
    """
    if not pos_profile_name:
        return
    row = frappe.db.get_value(
        "POS Profile",
        pos_profile_name,
        ["taxes_and_charges", "tax_category"],
        as_dict=True,
    )
    if not row:
        return
    if row.taxes_and_charges:
        invoice.taxes_and_charges = row.taxes_and_charges
    if row.tax_category:
        invoice.tax_category = row.tax_category
    # Populate tax rows from the template now when empty. ERPNext's
    # set_taxes() only auto-fills for brand-new docs, so this guarantees the
    # tax applies on the first save AND fixes a re-synced older draft.
    # Guarded against double-appending.
    if row.taxes_and_charges and not invoice.get("taxes"):
        invoice.append_taxes_from_master()


def preserve_original_order_date(invoice):
    """Keep a carried-over order on the day it was actually rung.

    ⚠ ERPNext RE-DATES ON EVERY SAVE. `validate_posting_time`
    (utilities/transaction_base.py) does:

        if not getattr(self, "set_posting_time", None):
            now = now_datetime()
            self.posting_date = now.strftime("%Y-%m-%d")

    and `set_posting_time` is 0 on every POS Invoice this app creates. So
    a draft rung yesterday and settled today is silently stamped TODAY the
    moment it is saved — which is why an invoice created on 14 Aug was
    found carrying a 26 Aug posting date having never been deliberately
    backdated.

    That is wrong for this business. The money was taken at the table
    yesterday; on a card or on account it left the customer yesterday. The
    bill only failed to go through because of a system problem (no stock
    on the item, say), and the cashier already books the cash as an
    overage that night and reconciles it when the bill is finally settled.
    So the sale belongs to the day it was served, not the day the
    blockage was cleared.

    Applies ONLY when the order was opened on an earlier day — an order
    rung today is left completely alone. `creation` is used rather than
    `posting_date` because creation is immutable, whereas posting_date is
    exactly the value that drifts.

    NOTE: this backdates into an already-closed day. That is intended and
    is what makes the consolidated Sales Invoice land in the right day's
    revenue. It will be refused if the period is frozen
    (Stock Settings `stock_frozen_upto` / Accounts Settings
    `acc_frozen_upto`) — neither is set on this client's site. 2026-08-26.
    """
    created = invoice.get("creation")
    if not created:
        # Brand-new document — there is nothing to preserve.
        return False

    order_date = getdate(created)
    if order_date >= getdate(nowdate()):
        return False

    invoice.set_posting_time = 1
    invoice.posting_date = order_date
    try:
        invoice.posting_time = get_time(created)
    except Exception:
        pass
    return True


def _apply_pos_profile_cost_center(invoice, pos_profile_name):
    """Copy ``cost_center`` (and ``write_off_cost_center``) from the POS
    Profile onto the POS Invoice HEADER.

    URY already stamps ``cost_center`` on every item row (see the
    ``invoice.append("items", ...)`` call in ``sync_order``), but never on
    the header — it stayed NULL on every order. That is not cosmetic:
    ERPNext uses the *header* cost center for all the postings that are
    not item rows, notably

      * the debtor / receivable entry  (``make_customer_gl_entry``)
      * the POS cash & bank payment entries (``make_pos_gl_entries``)
      * the write-off and rounding-adjustment entries

    With the header blank those legs fall back to the COMPANY default
    cost center, so part of every sale is booked against the wrong one.
    Per-item reporting still looks right, which is exactly why this hides
    well — and it is invisible on any site whose company default happens
    to equal the profile's cost center.

    Why ERPNext doesn't do it for us: ``POSInvoice.set_pos_fields`` copies
    ``cost_center`` from the profile only under ``if not for_validate``.
    URY builds the invoice with ``frappe.new_doc`` and then ``save()``,
    and the save path runs ``set_missing_values(for_validate=True)`` — so
    that copy is skipped every time.

    Profile is the source of truth here, matching
    ``_apply_pos_profile_taxes``. Blank profile fields are left alone
    rather than clearing an existing value. Called from both
    ``sync_order`` (creation) and ``make_invoice`` (payment), so drafts
    created before this shipped are corrected when they are settled.
    """
    if not pos_profile_name:
        return
    row = frappe.db.get_value(
        "POS Profile",
        pos_profile_name,
        ["cost_center", "write_off_cost_center"],
        as_dict=True,
    )
    if not row:
        return
    if row.cost_center:
        invoice.cost_center = row.cost_center
    if row.write_off_cost_center:
        invoice.write_off_cost_center = row.write_off_cost_center


def _is_billing_user(pos_profile_doc):
    """Is the session user allowed to bill on this POS Profile?

    ``role_allowed_for_billing`` is an OPT-IN restriction, so an EMPTY table
    means "no restriction configured", NOT "nobody may bill". The previous
    `any(...)` over an empty list evaluated to False for *every* user —
    Administrator included — which silently armed the two guards below
    against everyone. On a profile with no billing roles set (the default),
    that made an already-printed order impossible to edit and reported
    success while discarding the change. See CLAUDE.md "Fixes log"
    2026-08-26. This is the same empty-list-means-deny-all trap already
    fixed on the frontend's `checkAccess` on 2026-04-08.
    """
    roles = frappe.get_roles()
    if frappe.session.user == "Administrator" or "System Manager" in roles:
        return True
    allowed = [r.role for r in (pos_profile_doc.role_allowed_for_billing or []) if r.role]
    if not allowed:
        return True
    return any(role in roles for role in allowed)


@frappe.whitelist()
def sync_order(
    items,
    cashier,
    mode_of_payment,
    customer,
    no_of_pax,
    last_invoice,
    waiter,
    pos_profile,
    owner=None,
    last_modified_time=None,
    table=None,
    invoice=None,
    comments=None,
    order_type=None,
    aggregator_id=None,
    room=None,
    terminal=None,
    hotel_room=None,
    selected_waiter=None,
    idempotency_key=None,
    contact_name=None,
    contact_mobile=None,
):
    # `owner` is optional. The frontend deliberately omits it when
    # updating an existing order so we don't overwrite the original
    # cashier on the audit trail (only stamps it on creation). The
    # `db_set("owner", owner)` call later in this function is gated on
    # `owner` being non-None.
    #
    # `hotel_room` is an optional iHotel intent — when the cashier
    # picked a hotel guest's room for this order, we stamp the
    # `custom_hotel_room` field on the draft so the intent survives a
    # page reload. The `custom_charge_to_room` flag is NOT set here —
    # that happens at `charge_invoice_to_room` time once the cashier
    # hits the Payment dialog's Charge to Room tab. See CLAUDE.md
    # "Fixes log" 2026-04-12.
    
    # Offline order queue idempotency (Phase B, 2026-07-21). If this exact
    # order was already created (same client-generated key), return it
    # instead of creating a duplicate. The offline outbox can replay a
    # queued order more than once on a flaky reconnect; table orders are
    # incidentally deduped by the restaurant_table lookup in
    # get_order_invoice, but Take Away / Aggregator orders are NOT — so
    # without this a replay double-creates (and double-fires KOTs). The key
    # is stamped on the invoice below so this lookup finds it on a replay.
    if idempotency_key:
        existing = _find_invoice_by_idempotency_key(idempotency_key)
        if existing:
            return frappe.get_doc("POS Invoice", existing).as_dict()

    _assert_not_pending_cancellation(invoice)

    posprofile = frappe.get_doc("POS Profile", pos_profile)
    billing_user = _is_billing_user(posprofile)

    # Check if the last invoice was already billed
    if (
        last_invoice
        and frappe.db.get_value("POS Invoice", last_invoice, "invoice_printed") == 1
        and (not billing_user)
    ):
        # THROW, never msgprint+return. A `{"status": "Failure"}` return is
        # indistinguishable from success to the caller — the POS discarded it
        # and toasted "Order updated successfully" while the edit was dropped
        # on the floor. See CLAUDE.md "Fixes log" 2026-08-26.
        frappe.throw(
            _(
                "This order's bill has already been printed, so it can no "
                "longer be changed here. Ask a cashier to reprint it, or "
                "reload the page to see the current order."
            ),
            title=_("Invoice Already Billed"),
        )

    invoice = get_order_invoice(table, invoice,order_type)

    if last_invoice and last_modified_time:
        lastModifiedTime = invoice.modified
        from datetime import datetime

        if isinstance(last_modified_time, str):
            try:
                last_modified_time = datetime.strptime(
                    last_modified_time, "%Y-%m-%d %H:%M:%S.%f"
                )
            except ValueError:
                last_modified_time = datetime.strptime(
                    last_modified_time, "%Y-%m-%d %H:%M:%S"
                )
        if isinstance(lastModifiedTime, str):
            try:
                lastModifiedTime = datetime.strptime(
                    lastModifiedTime, "%Y-%m-%d %H:%M:%S.%f"
                )
            except ValueError:
                lastModifiedTime = datetime.strptime(
                    lastModifiedTime, "%Y-%m-%d %H:%M:%S"
                )
        if lastModifiedTime != last_modified_time:
            frappe.throw(
                _(
                    "Someone else changed this order while you had it open. "
                    "Reload the page to pick up their edits, then try again."
                ),
                title=_("Order Has Been Modified"),
            )
    else:
        # Only block when this is a brand-new order (no last_invoice).
        # Updates to an existing draft (last_invoice set) must be
        # allowed through — the cashier explicitly opened the existing
        # invoice from the Table page and is editing it. The previous
        # version of this check fired on EVERY non-billing-user update
        # and silently returned `{"status": "Failure"}` without raising,
        # so the React POS showed "Order updated successfully" while
        # the items never persisted.
        if (
            not last_invoice
            and invoice.name
            and invoice.invoice_printed == 0
            and not billing_user
        ):
            frappe.throw(
                _(
                    "{0} already has an open order. Reload the page and open "
                    "that order to add to it."
                ).format(table),
                title=_("Table Occupied"),
            )

    if not customer:
        frappe.throw("Please enter valid customer details")
    else:
        invoice.customer = customer

    if order_type:
        # Guard against a corrupt order_type (e.g. a phone number leaking
        # into the field) reaching the DB. An out-of-range value silently
        # breaks the shift close later — ERPNext's consolidation rejects
        # the merged Sales Invoice (order_type is a Select). Only write a
        # recognised option; log + skip anything else so the order still
        # goes through with its computed default. See CLAUDE.md "Fixes
        # log" 2026-06-05.
        if order_type in _VALID_ORDER_TYPES:
            invoice.order_type = order_type
        else:
            try:
                frappe.log_error(
                    message=f"Ignored invalid order_type {order_type!r} for "
                    f"invoice {invoice.name or '(new)'} / customer {customer}",
                    title="URY: invalid order_type rejected at sync_order",
                )
            except Exception:
                pass

    customerdoc = frappe.get_doc("Customer", customer)
    invoice.mobile_number = customerdoc.mobile_number
    if comments:
        invoice.custom_comments = comments
    invoice.no_of_pax = no_of_pax
    # Take-away / delivery contact (2026-07-30). Optional by design — the
    # POS prompts for it on the first submit and the cashier can skip.
    # Only stamped when a value is actually supplied, so a later update
    # that doesn't carry the contact can't wipe one already recorded (the
    # Orders page edits it through `update_order_contact` instead).
    if contact_name is not None and str(contact_name).strip():
        invoice.custom_order_contact_name = str(contact_name).strip()
    if contact_mobile is not None and str(contact_mobile).strip():
        invoice.custom_order_contact_mobile = str(contact_mobile).strip()
    invoice.pos_profile = pos_profile
    # Pull the tax template + tax category from the POS Profile (if set
    # there) onto the draft at creation time. See _apply_pos_profile_taxes.
    _apply_pos_profile_taxes(invoice, pos_profile)
    # Same for the header cost center — ERPNext skips its own copy on the
    # save path, leaving the debtor and POS payment GL legs on the company
    # default. See _apply_pos_profile_cost_center.
    _apply_pos_profile_cost_center(invoice, pos_profile)
    invoice.waiter = waiter
    # Self-serve waiter (2026-07-14): if the ringing user is a URY Waiter
    # linked to a URY Waiter record, force HER waiter regardless of what the
    # client sent — she can't ring orders for anyone else. Non-waiters
    # (cashier/captain/manager/admin) get None here and keep the picked one.
    from ury.ury_pos.api import _get_self_waiter_for_user

    _self_waiter = _get_self_waiter_for_user()
    if _self_waiter:
        selected_waiter = _self_waiter.get("name")
    # Cashier attribution (2026-07-16): a self-serve waiter must NOT be
    # recorded as the cashier — she only PLACES the order. The cashier field
    # ("who took the sale") is stamped when a real cashier PRINTS/bills it
    # (qz_print_update). So only stamp it here for a non-waiter; on a waiter's
    # order it stays blank until a cashier bills it.
    if not _self_waiter:
        invoice.cashier = cashier
    # Waiter feature (2026-06-10): the picked URY Waiter. Only stamp it when
    # supplied (use_waiter on + first-order pick); never clear an existing
    # waiter on a later update where the frontend doesn't send one.
    if selected_waiter:
        invoice.custom_waiter = selected_waiter
    invoice.custom_aggregator_id = aggregator_id
    invoice.custom_restaurant_room = room
    invoice.restaurant_table = table
    # iHotel intent — stamp the hotel room on the draft so it
    # survives reloads. The Payment dialog reads this and
    # auto-activates the Charge to Room tab when present. The actual
    # charge (folio write, custom_charge_to_room=1, table free) fires
    # when the cashier confirms the Charge to Room action.
    if hotel_room is not None:
        invoice.custom_hotel_room = hotel_room or None
    # Stamp the originating terminal so the invoice can be filtered/
    # reported by physical till. Only trusts terminals tied to the
    # session's branch — a spoofed terminal name from a different
    # branch is silently ignored.
    #
    # IMPORTANT: on a freshly-created POS Invoice, `invoice.branch` is
    # still None at this point because ERPNext's `fetch_from` hooks
    # haven't run yet (they fire during validate/save). Comparing
    # against `invoice.branch` directly always fails for new invoices,
    # which means `custom_terminal` was silently dropped on every
    # fresh order. Fall back to looking up the POS Profile's branch
    # directly. See CLAUDE.md "Fixes log" 2026-04-09.
    if terminal:
        terminal_branch = frappe.db.get_value(
            "URY POS Terminal", terminal, "branch"
        )
        invoice_branch = invoice.branch or frappe.db.get_value(
            "POS Profile", pos_profile, "branch"
        )
        if terminal_branch and invoice_branch and terminal_branch == invoice_branch:
            invoice.custom_terminal = terminal

    # Stamp the offline-queue idempotency key on the invoice so a later
    # replay of the same queued order is caught by the lookup at the top of
    # this function and returned instead of re-created.
    if _should_stamp_idempotency(idempotency_key, invoice.get("custom_idempotency_key")):
        invoice.custom_idempotency_key = idempotency_key

    if order_type == "Aggregators":
        price_list = frappe.db.get_value("Aggregator Settings",{"customer": customer, "parent": invoice.branch, "parenttype": "Branch"},"price_list",)
        
        if not price_list:
            frappe.throw(f"Price list for customer {customer} in branch {invoice.branch} not found in Aggregator Settings.")
    else:
        price_list = invoice.selling_price_list

    # dummy payment
    if invoice.invoice_created == 0:
        invoice.append(
            "payments",
            dict(mode_of_payment=mode_of_payment, amount=invoice.grand_total),
        )
        invoice.invoice_created = 1

    past_item = []
    for item in invoice.items:
        previous_item = {
            "item_code": item.item_code,
            "item_name": item.item_name,
            "qty": item.qty,
            "comments": "",
        }
        past_item.append(previous_item)
        

    # Conditional checking for 'items' type:
    # - 'ury': JSON passed, hence using isinstance
    # - 'ury_pos': Already formatted list, hence using else
    if isinstance(items, str):
        items = json.loads(items)
    invoice.items = []

    # Warehouse mode (2026-06-11). When the POS Profile has
    # `custom_use_pos_warehouse` OFF, each item posts stock to its OWN
    # Default Warehouse (Item Defaults for the company) instead of the
    # single profile warehouse. We stamp each item row's warehouse here and
    # clear the header set_warehouse so ERPNext doesn't force one. Items
    # with no default warehouse get a blank warehouse — that's caught at
    # shift close by _validate_item_warehouses with a clear, item-named
    # error so a manager fixes the item.
    _raw_use_wh = (
        frappe.db.get_value("POS Profile", pos_profile, "custom_use_pos_warehouse")
        if pos_profile
        else None
    )
    # Default ON (single warehouse) when the field is unset, for back-compat.
    use_pos_warehouse = 1 if _raw_use_wh is None else int(_raw_use_wh or 0)
    invoice_company = (
        frappe.db.get_value("POS Profile", pos_profile, "company")
        if pos_profile
        else None
    )
    # The till's cost centre identifies the OUTLET. In item-warehouse mode it
    # selects which of the category's per-outlet warehouses the sale deducts
    # from — see _resolve_item_warehouse. Fetched once, not per item row.
    invoice_cost_center = (
        frappe.db.get_value("POS Profile", pos_profile, "cost_center")
        if pos_profile
        else None
    )
    if not use_pos_warehouse:
        invoice.set_warehouse = None

    menu = frappe.db.get_value("URY Menu", {"branch": invoice.branch}, "name")

    for d in items:

        course = frappe.db.get_value("URY Menu Item", {"item": d.get("item"),"parent":menu}, "course")

        item_prices = frappe.db.get_list(
            "Item Price",
            filters={"item_code": d.get("item"), "price_list": price_list},
            fields=["price_list_rate"],
        )

        # "Price Not Set" branded error — covers both (a) no Item Price
        # row for the (item, price_list) pair and (b) a row exists but
        # rate is 0/null. The frontend matches on title="Price Not Set"
        # to render a rich actionable toast with a "Set Price" button
        # (admin/captain/manager only). See CLAUDE.md "Fixes log"
        # 2026-04-08.
        has_valid_price = bool(item_prices and float(item_prices[0].price_list_rate or 0) > 0)
        if not has_valid_price:
            friendly_name = d.get("item_name") or d.get("item")
            frappe.throw(
                _(
                    "No price is set for '{0}' in the active menu. "
                    "An admin needs to open '{1}' in the desk and set a "
                    "rate for this item before it can be ordered."
                ).format(friendly_name, _("ExPOS Menu")),
                title=_("Price Not Set"),
            )

        invoice.append(
            "items",
            dict(
                item_code=d.get("item"),
                item_name=d.get("item_name"),
                qty=d.get("qty"),
                **({"custom_course": course} if course else {}),
                **(
                    {
                        "warehouse": _resolve_item_warehouse(
                            d.get("item"), invoice_company, invoice_cost_center
                        )
                    }
                    if not use_pos_warehouse
                    else {}
                ),
                comment=d.get("comment"),
                rate=item_prices[0].price_list_rate,
                price_list_rate=item_prices[0].price_list_rate,
                base_price_list_rate=item_prices[0].price_list_rate,
                cost_center=invoice_cost_center,
            ),
        )

    # Let ERPNext's ValidationErrors propagate unwrapped — they already
    # carry a title, raise_exception flag and indicator. Wrapping them in
    # `frappe.throw(f"Error while updating order: {e}")` destroyed the
    # title, stripped the raise_exception flag on the re-raise, and
    # prepended a noisy "Error while updating order:" prefix that made
    # the frontend's error-picking logic misbehave. See CLAUDE.md
    # "Fixes log" 2026-04-08.
    #
    # Editing a bill that was opened on an earlier day must not silently
    # re-date it to today — ERPNext would otherwise stamp `posting_date`
    # with now on this very save. See preserve_original_order_date.
    preserve_original_order_date(invoice)

    invoice.save()


    try:
        kot_execute(invoice.name, customer, table, items, past_item, comments)

    except Exception as e:
        # If an exception occurs (e.g., "kot" app not found), it will be caught here without affect the code execution.
        error_msg = f"KOT Creation Failes {str(e)}"            
        frappe.log_error(error_msg, "KOT Error")

    # table status
    if invoice.invoice_printed == 0:
        frappe.db.set_value(
            "URY Table", table, {"occupied": 1, "latest_invoice_time": invoice.creation}
        )

    if owner:
        invoice.db_set("owner", owner)
    return invoice.as_dict()


@frappe.whitelist()
def item_query_restaurant(
    doctype="Item",
    txt="",
    searchfield="name",
    start=0,
    page_len=20,
    filters=None,
    as_dict=False,
):
    """Return items that are selected in active menu of the restaurant"""
    restaurant, menu = get_restaurant_and_menu_name(filters["table"])
    items = frappe.db.get_all("URY Menu Item", ["item"], dict(parent=menu, disabled=0))
    del filters["table"]
    filters["name"] = ("in", [d.item for d in items])

    return item_query("Item", txt, searchfield, start, page_len, filters, as_dict)


@frappe.whitelist()
def get_restaurant_and_menu_name(table):
    if not table:
        frappe.throw(_("Please select a table"))

    restaurant, branch, room, is_take_away = frappe.get_value(
        "URY Table",
        table,
        ["restaurant", "branch", "restaurant_room", "is_take_away"],
    )

    rest = frappe.db.get_value(
        "URY Restaurant",
        restaurant,
        ["room_wise_menu", "order_type_wise_menu", "active_menu"],
        as_dict=True,
    ) or {}

    # Resolve the menu with the full fallback chain so a restaurant set up
    # with ANY menu mode works: room-wise → order-type-wise → default
    # active_menu. Previously this only checked room-wise / active_menu,
    # so a dine-in table order on a restaurant that uses per-order-type
    # menus (no default active_menu) threw "Please set an active menu".
    # That's the path a waiter hits ringing on tables. 2026-07-15.
    menu = None
    if rest.get("room_wise_menu") and room:
        menu = frappe.db.get_value(
            "Menu for Room", {"parent": restaurant, "room": room}, "menu"
        )
    if not menu and rest.get("order_type_wise_menu"):
        order_type = "Take Away" if is_take_away == 1 else "Dine In"
        menu = frappe.db.get_value(
            "Order Type Menu",
            {"parent": restaurant, "order_type": order_type},
            "menu",
        )
    if not menu:
        menu = rest.get("active_menu")

    if not menu:
        frappe.throw(
            _("Please set an active menu for Restaurant {0}").format(restaurant)
        )

    return branch, menu, restaurant

@frappe.whitelist()
def get_menu_name(order_type):
    branch = getBranch()
    restaurant = frappe.get_value(
        "URY Restaurant",
        {"branch": branch},
        "name",
    )
    order_type_wise_menu = frappe.db.get_value(
            "URY Restaurant", restaurant, "order_type_wise_menu"
        )
    
    if order_type_wise_menu:
        menu = frappe.db.get_value(
            "Order Type Menu",
            {"parent": restaurant, "order_type": order_type},
            "menu"
        )
        if not menu:
            menu = frappe.db.get_value("URY Restaurant", restaurant, "active_menu")
    else:
        menu = frappe.db.get_value("URY Restaurant", restaurant, "active_menu")   
    return menu  
    

@frappe.whitelist()
def cancel_order(invoice_id, reason):
    # Only captains / managers / admins may cancel an order. Cashiers don't
    # see the cancel button; this enforces it server-side too (2026-06-11).
    roles = set(frappe.get_roles(frappe.session.user))
    if frappe.session.user != "Administrator" and not (
        roles & {"System Manager", "URY Manager", "URY Captain"}
    ):
        frappe.throw(
            _("Only a captain or manager can cancel an order."),
            title=_("Not Permitted"),
        )

    from ury.ury.api.ury_kot_display import (
        _live_kots_for_invoice,
        _kot_needs_kitchen_ack,
        request_order_cancellation,
    )

    if frappe.db.get_value("POS Invoice", invoice_id, "custom_cancel_pending"):
        frappe.throw(
            _(
                "A cancellation for this order is already with the kitchen. "
                "It clears once they accept it. If the kitchen can't, a "
                "manager can Delete the order instead."
            ),
            title=_("Already Pending"),
        )

    # ── grace window decides who is in charge (2026-07-31) ──
    # Inside it the food has not started, so the ticket is simply
    # deleted. Past it the kitchen may already be cooking, so they get
    # asked and the order stays live until they accept. The two are
    # evaluated PER TICKET: an order whose bar chit is 30s old and whose
    # kitchen chit is 10min old deletes the former and asks about the
    # latter, rather than making the bar acknowledge a drink it never
    # started pouring.
    kots = _live_kots_for_invoice(invoice_id)
    now = frappe.utils.now_datetime()
    needs_ack = [k for k in kots if _kot_needs_kitchen_ack(k, now=now)]
    within_grace = [k for k in kots if k not in needs_ack]

    _delete_kots_within_grace(within_grace, reason)

    if needs_ack:
        # Order is NOT cancelled here. It is locked until the kitchen
        # signs off, at which point kitchen_accept_cancellation finishes
        # the job. Returning early is the whole point of the handshake.
        return request_order_cancellation(invoice_id, reason, kots=needs_ack)

    pos_invoice = frappe.get_doc("POS Invoice", invoice_id)

    # Update table status
    frappe.db.set_value(
        "URY Table",
        pos_invoice.restaurant_table,
        {"occupied": 0, "latest_invoice_time": None},
    )

    # Update invoice status
    frappe.db.sql("""
        UPDATE `tabPOS Invoice Item`
        SET docstatus = 2
        WHERE parent = %s
    """, (invoice_id,))

    frappe.db.set_value("POS Invoice", invoice_id, "docstatus", 2)
    frappe.db.set_value("POS Invoice", invoice_id, "status", "Cancelled")
    frappe.db.set_value("POS Invoice", invoice_id, "cancel_reason", reason)
    return {"invoice": invoice_id, "mode": "delete", "order_cancelled": 1}


# Delete vs Cancel (2026-09-19). Cancel asks the kitchen once the grace
# window has closed; Delete never does. That makes Delete the easy way to
# make a served order disappear, so it sits one level above Cancel.
DELETE_ORDER_ROLES = frozenset({"System Manager", "URY Manager"})


def can_delete_orders(user, roles):
    """Managers and admins may delete an order outright. Pure, for tests."""
    if user == "Administrator":
        return True
    return bool(set(roles or ()) & DELETE_ORDER_ROLES)


@frappe.whitelist(methods=["POST"])
def delete_order(invoice_id, reason=None):
    """Delete an unpaid order without asking the kitchen.

    Its tickets leave every kitchen screen at once, with no chit and no
    Accept, and land on the kitchen's Deleted list. The order is kept -
    cancelled and flagged Deleted, with who, when and why - rather than
    erased, so the desk and the kitchen can still account for it.

    This is also the way out for an order locked by a cancellation the
    kitchen never answered: the pending request is overwritten.
    """
    user = frappe.session.user
    if not can_delete_orders(user, frappe.get_roles(user)):
        frappe.throw(
            _(
                "Only a manager can delete an order. A captain can Cancel it "
                "instead, which asks the kitchen first."
            ),
            frappe.PermissionError,
            title=_("Not Permitted"),
        )

    reason = (reason or "").strip()
    if not reason:
        frappe.throw(
            _("Give a reason for deleting this order."),
            title=_("Reason Required"),
        )

    row = frappe.db.get_value(
        "POS Invoice", invoice_id, ["docstatus", "status"], as_dict=True
    )
    if not row:
        frappe.throw(_("Order {0} was not found.").format(invoice_id), title=_("Not Found"))
    if row.docstatus == 2:
        frappe.throw(
            _("Order {0} is already cancelled.").format(invoice_id),
            title=_("Already Cancelled"),
        )
    if row.docstatus != 0:
        frappe.throw(
            _(
                "Only an unpaid order can be deleted. A paid bill has to be "
                "returned instead."
            ),
            title=_("Already Paid"),
        )

    from ury.ury.api.ury_kot_display import (
        _finalize_invoice_cancellation,
        delete_invoice_kots,
    )

    removed = delete_invoice_kots(invoice_id, reason)
    _finalize_invoice_cancellation(invoice_id, reason)

    stamp = {
        "custom_deleted": 1,
        "custom_deleted_by": user,
        "custom_deleted_at": frappe.utils.now(),
    }
    if frappe.db.has_column("POS Invoice", "custom_on_hold"):
        stamp["custom_on_hold"] = 0
    frappe.db.set_value("POS Invoice", invoice_id, stamp, update_modified=False)

    return {"invoice": invoice_id, "mode": "deleted", "kots_removed": removed}


def _assert_not_pending_cancellation(invoice):
    """Refuse to touch an order whose cancellation is with the kitchen.

    Deliberately hard-gated with NO override (confirmed 2026-07-31). The
    point is that the POS and the kitchen can never disagree about what
    was served, and an override is exactly the hole through which they
    would. The trade-off is real and worth knowing: if the KDS is
    offline or unattended, this bill cannot be settled from the POS at
    all. The escape hatch is the desk - clear `cancel_status` on the
    URY KOT - which is why the message says so.
    """
    if not invoice:
        return
    if not frappe.db.has_column("POS Invoice", "custom_cancel_pending"):
        return
    if not frappe.db.get_value("POS Invoice", invoice, "custom_cancel_pending"):
        return
    frappe.throw(
        _(
            "This order is waiting for the kitchen to accept a cancellation, "
            "so it can't be changed or paid right now. Ask the kitchen to "
            "accept it on their screen, or have a manager Delete the order."
        ),
        title=_("Cancellation Pending"),
    )


def _delete_kots_within_grace(kots, reason=None):
    """Take still-fresh tickets straight off the board.

    No "CNCL-" chit is raised for these: nothing was started, so there
    is nothing to tell anyone to stop doing, and the old behaviour of
    always raising one is exactly what left a cancelled order sitting on
    the kitchen display. The chit is still raised for tickets that were
    physically PRINTED, because a cook holding paper needs paper to
    cancel it - a card vanishing off a screen they cannot see does not
    reach them.
    """
    for kot in kots or []:
        printed = frappe.db.get_value("URY KOT", kot["name"], "kot_printed")
        # Who, when and why, so the kitchen's Cancelled list can show a
        # ticket that was pulled before anyone had to accept it
        # (2026-09-19). Before, only the status changed.
        frappe.db.set_value(
            "URY KOT",
            kot["name"],
            {
                "order_status": "Cancelled by Captain",
                "cancel_scope": "Order",
                "cancel_reason": (reason or "").strip() or None,
                "cancel_requested_by": frappe.session.user,
                "cancel_requested_at": frappe.utils.now(),
            },
            update_modified=False,
        )
        if printed:
            try:
                _raise_cancel_chit(kot["name"])
            except Exception:
                # A failed courtesy chit must never block the
                # cancellation itself. Logged rather than swallowed -
                # the bare `except: pass` this replaces is what made the
                # original bug invisible for so long.
                frappe.log_error(
                    frappe.get_traceback(), "URY: cancel chit failed"
                )


def _raise_cancel_chit(kot_name):
    """Print-mode courtesy: a paper 'this is cancelled' ticket."""
    kot = frappe.get_doc("URY KOT", kot_name)
    chit = frappe.copy_doc(kot)
    chit.type = "Cancelled"
    chit.order_status = "Ready For Prepare"
    chit.kot_printed = 0
    chit.cancel_status = ""
    chit.original_kot = kot_name
    chit.insert(ignore_permissions=True)
    chit.submit()


# Method for URY POS

def _resolve_billing_cashier(requested):
    """Who to stamp as the cashier on a bill being settled.

    Normally the person taking the payment — the session user. An
    ADMINISTRATOR / System Manager may override it, because an owner who
    settles a bill at the back office should be able to attribute it to
    the cashier who actually served it rather than to themselves, which
    would quietly distort the Sales by Staff report.

    The override is refused for anyone else, and for a target that is not
    a real enabled user, so a hand-crafted request cannot attribute a
    sale to an arbitrary string. 2026-08-06.
    """
    me = frappe.session.user
    requested = (requested or "").strip()
    if not requested or requested == me:
        return me

    roles = set(frappe.get_roles(me))
    if me != "Administrator" and not (roles & {"System Manager"}):
        return me

    if not frappe.db.exists("User", {"name": requested, "enabled": 1}):
        return me
    return requested


def _default_payment_mode(pos_profile):
    """A mode of payment to hang the inert zero-amount row on.

    Prefers the profile's own default, then its first configured mode,
    then plain Cash. Only ever used for a 100%-on-account bill, where the
    row exists solely to satisfy ERPNext's "at least one mode of payment"
    rule and posts nothing.
    """
    rows = frappe.get_all(
        "POS Payment Method",
        filters={"parent": pos_profile, "parenttype": "POS Profile"},
        fields=["mode_of_payment", "`default`"],
        order_by="idx asc",
    )
    for r in rows:
        if r.get("default"):
            return r["mode_of_payment"]
    if rows:
        return rows[0]["mode_of_payment"]
    return "Cash"


def _customer_mobile(customer):
    """The number to text about an on-account charge, or None.

    Prefers URY's own `mobile_number` (which ury_customer.py already
    makes mandatory when a customer is created from the POS) and falls
    back to ERPNext's `mobile_no` for customers created in the desk.
    """
    if not customer:
        return None
    row = frappe.db.get_value(
        "Customer", customer, ["mobile_number", "mobile_no"], as_dict=True
    ) or {}
    for key in ("mobile_number", "mobile_no"):
        value = (row.get(key) or "").strip()
        if value:
            return value
    return None


def _send_on_account_sms(invoice_doc, customer, amount):
    """Tell the customer their account was charged (2026-08-25).

    THIS IS A FRAUD CONTROL, not a courtesy. Without it a waiter can put
    food on a real customer's account and nobody finds out until the
    statement. The customer getting a text the moment it happens is what
    makes that visible.

    Best-effort ON PURPOSE: an SMS gateway outage must not strand a guest
    at the till mid-service, so a failure never blocks the sale. But it is
    never silent either -- the outcome is stamped on the invoice
    (`custom_on_account_sms_sent`) and failures reach the Error Log, so
    "which charges was nobody told about?" is a desk filter rather than an
    unanswerable question.

    ⚠ WHY THIS DOESN'T JUST `try: send_sms(); return True`. Frappe's
    `send_sms` does NOT raise when the gateway is unconfigured -- it
    msgprints "Please Update SMS Settings" and returns normally. Its
    `send_via_gateway` also swallows per-recipient HTTP failures, only
    collecting the 2xx ones. So "no exception" proves nothing, and the
    naive version reported every charge as alerted on a site with no
    gateway at all. The gateway is therefore checked up front, and the
    SMS Log row Frappe writes on success is used as confirmation where
    that doctype still exists (it has been removed in newer Frappe).

    Returns True only when the message was actually handed to a gateway.
    """
    mobile = _customer_mobile(customer)
    if not mobile:
        return False

    if not frappe.db.get_single_value("SMS Settings", "sms_gateway_url"):
        # The commonest failure by far: nobody ever set the gateway up.
        # Say so once, loudly, rather than recording a phantom "sent".
        frappe.log_error(
            f"No SMS gateway is configured, so the customer was NOT told about "
            f"the on-account charge on {invoice_doc.name}. Set it up in SMS "
            f"Settings, or on-account charges go out unannounced.",
            "URY: on-account SMS not configured",
        )
        return False

    company = invoice_doc.get("company") or ""
    outlet = invoice_doc.get("branch") or company or "our restaurant"
    message = _(
        "{0}: {1} has been charged to your account on {2} (bill {3}). "
        "If this was not you, please contact us."
    ).format(
        outlet,
        frappe.utils.fmt_money(amount, currency=invoice_doc.get("currency")),
        frappe.utils.formatdate(invoice_doc.get("posting_date")),
        invoice_doc.name,
    )

    can_confirm = bool(frappe.db.exists("DocType", "SMS Log"))
    before = frappe.db.count("SMS Log") if can_confirm else 0

    try:
        from frappe.core.doctype.sms_settings.sms_settings import send_sms

        # success_msg=False: this runs inside the payment request, and a
        # green "SMS sent" toast on the cashier's screen is noise -- the
        # alert is for the CUSTOMER, not for them.
        send_sms([mobile], message, success_msg=False)
    except Exception:
        frappe.log_error(
            frappe.get_traceback(),
            f"URY: on-account SMS failed for {invoice_doc.name} -> {mobile}",
        )
        return False

    if can_confirm:
        # Frappe only writes an SMS Log when the gateway returned 2xx, so
        # a new row is the one trustworthy "it actually went" signal.
        if frappe.db.count("SMS Log") > before:
            return True
        frappe.log_error(
            f"The SMS gateway did not accept the on-account alert for "
            f"{invoice_doc.name} ({mobile}). The customer was NOT told.",
            "URY: on-account SMS rejected by gateway",
        )
        return False

    # No SMS Log on this Frappe version: the best that can be claimed is
    # that a configured gateway accepted the call without raising.
    return True


def ensure_on_account_payment_row(invoice_name, pos_profile=None):
    """Put back the inert zero-amount payment row after submit.

    ⚠ WHY THIS EXISTS. ERPNext demands at least one payment row on a POS
    Invoice (`validate_mode_of_payment`, pos_invoice.py) — but
    `clear_unallocated_mode_of_payments`, which runs in `on_submit`,
    DELETES every row with amount 0 straight from the database:

        frappe.qb.from_(sip).delete().where(sip.parent == self.name)
                                     .where(sip.amount == 0).run()

    So a 100%-on-account bill submits happily and is then left with NO
    payment rows. Nothing notices until the shift close, where
    consolidation re-saves each POS Invoice, `validate` runs again, and
    the whole close dies on "At least one mode of payment is required
    for POS invoice." The bill is fine, the money is fine, and the
    cashier simply cannot close the day.

    Re-inserting the row directly (bypassing the document lifecycle, so
    `clear_unallocated_mode_of_payments` does not fire again) satisfies
    every later validation. It stays inert: `make_pos_gl_entries` skips
    rows with a falsy `base_amount`, so it posts nothing. 2026-08-26.
    """
    if frappe.db.exists(
        "Sales Invoice Payment",
        {"parent": invoice_name, "parenttype": "POS Invoice"},
    ):
        return False

    if not pos_profile:
        pos_profile = frappe.db.get_value("POS Invoice", invoice_name, "pos_profile")
    mode = _default_payment_mode(pos_profile)
    company = frappe.db.get_value("POS Invoice", invoice_name, "company")
    account = frappe.db.get_value(
        "Mode of Payment Account",
        {"parent": mode, "company": company},
        "default_account",
    )

    row = frappe.new_doc("Sales Invoice Payment")
    row.parent = invoice_name
    row.parenttype = "POS Invoice"
    row.parentfield = "payments"
    row.idx = 1
    row.mode_of_payment = mode
    row.account = account
    row.amount = 0
    row.base_amount = 0
    # The parent is already SUBMITTED, so the child must be too. A row
    # left at docstatus 0 under a submitted parent is malformed, and it
    # is silently skipped when the merge log re-reads the invoice during
    # consolidation — which put the consolidated Sales Invoice back at
    # zero payment rows and threw all over again.
    row.docstatus = frappe.db.get_value("POS Invoice", invoice_name, "docstatus") or 0
    row.db_insert()

    # ⚠ MUST invalidate the document cache. `db_insert` bypasses the
    # document lifecycle, so the cached copy of this invoice still has no
    # payment rows — and consolidation reads it with
    # `frappe.get_cached_doc` (pos_invoice_merge_log.py:117), not from the
    # database. Without this the row is genuinely in the DB, loads fine
    # via get_doc, and the merge still builds a consolidated Sales Invoice
    # with zero payments that throws on submit. That is exactly what made
    # this look unfixable on 2026-08-26.
    frappe.clear_document_cache("POS Invoice", invoice_name)
    return True


def _assert_can_sell_on_account(invoice, pos_profile, customer, amount):
    """Guard the on-account path (2026-08-24).

    The load-bearing check is the walk-in one. Putting a bill on the
    profile's default "Cash Customer" creates a receivable against a
    shared placeholder that nobody can ever collect from, and quietly
    corrupts the AR ledger. Everything else here is arithmetic.
    """
    profile = frappe.db.get_value(
        "POS Profile",
        pos_profile,
        ["custom_enable_on_account", "customer", "allow_partial_payment"],
        as_dict=True,
    ) or {}

    if not profile.get("custom_enable_on_account"):
        frappe.throw(
            _("Selling on account is not enabled for this POS Profile."),
            title=_("Not Enabled"),
        )

    if not customer:
        frappe.throw(
            _("Pick the customer whose account this bill goes to."),
            title=_("Customer Required"),
        )

    # The walk-in placeholder is not a real debtor.
    default_customer = (profile.get("customer") or "").strip()
    if default_customer and customer == default_customer:
        frappe.throw(
            _(
                "'{0}' is this till's walk-in customer, so a bill cannot be put on "
                "its account — the balance would be owed by nobody. Pick the guest's "
                "own customer record first."
            ).format(customer),
            title=_("Walk-in Customer"),
        )

    # A number is REQUIRED, and this is the point of the whole feature.
    # The customer's text is what stops a waiter quietly putting food on
    # someone's account, so an account with no way to reach its owner is
    # not one we will charge. Blocking here is deliberate: it is a data
    # problem the cashier can fix in seconds, unlike a silent charge
    # nobody ever hears about.
    if not _customer_mobile(customer):
        frappe.throw(
            _(
                "{0} has no mobile number, so they cannot be told about this charge. "
                "Add one to the customer record before putting a bill on their account."
            ).format(customer),
            title=_("No Mobile Number"),
        )

    total = flt(invoice.rounded_total) or flt(invoice.grand_total)
    if amount < 0:
        frappe.throw(_("The on-account amount cannot be negative."), title=_("Invalid Amount"))
    if amount - total > 0.01:
        frappe.throw(
            _("The on-account amount ({0}) is more than the bill total ({1}).").format(
                amount, total
            ),
            title=_("Invalid Amount"),
        )

    # ERPNext refuses an under-tendered POS Invoice without this. It is
    # ticked automatically on migrate for profiles that enable on-account
    # selling (see install.py `_sync_allow_partial_payment`), so reaching
    # here means someone un-ticked it by hand.
    if not profile.get("allow_partial_payment"):
        frappe.throw(
            _(
                "'Allow Partial Payment' is switched off on POS Profile {0}, so a bill "
                "cannot be left partly unpaid. Tick it on the profile, or run "
                "bench migrate to have it set automatically."
            ).format(pos_profile),
            title=_("Partial Payment Disabled"),
        )


@frappe.whitelist()
def make_invoice(customer, payments, cashier, pos_profile, owner, additionalDiscount=None, table=None, invoice=None, transaction_id=None, on_account_amount=None):
    _assert_not_pending_cancellation(invoice)
    order_type = invoice_name = frappe.get_value("POS Invoice", invoice, "order_type")
    invoice = get_order_invoice(table, invoice, order_type, "Payments")

    if table:
        restaurant = get_restaurant_and_menu_name(table)
        invoice.restaurant = restaurant

    invoice.customer = customer
    invoice.pos_profile = pos_profile
    # Ensure the POS Profile's tax template + category are applied even if
    # the draft predates this config or was never re-synced after it was
    # set, so the tax is included in the totals below.
    _apply_pos_profile_taxes(invoice, pos_profile)
    # Likewise the header cost center, so a draft rung before this fix
    # shipped is corrected at payment time rather than posting its
    # receivable and cash legs to the company default.
    _apply_pos_profile_cost_center(invoice, pos_profile)
    # Stamp who is taking the money. This param existed but was never
    # used, which is why `cashier` was only ever set later by
    # qz_print_update — so a bill settled without a physical print had no
    # cashier at all and fell into the report's "Unassigned" bucket.
    #
    # ...but NOT for a self-serve waiter (2026-08-19). `sync_order` and
    # `qz_print_update` both already skip the stamp for her; this third
    # site did not, so a waiter who reached the payment call ended up in
    # BOTH `custom_waiter` and `cashier` and appeared twice on the
    # printed bill and in Sales by Staff — once under each grouping.
    # A waiter places the order; she never "takes the sale".
    from ury.ury_pos.api import _get_self_waiter_for_user

    if not _get_self_waiter_for_user():
        invoice.cashier = _resolve_billing_cashier(cashier)

    # A bill opened on an earlier day keeps that day, even though it is
    # being settled now. See preserve_original_order_date.
    preserve_original_order_date(invoice)

    invoice.additional_discount_percentage = additionalDiscount
    invoice.calculate_taxes_and_totals()

    # Clear any existing tender before rebuilding it.
    #
    # This used to be `for pay in invoice.payments: pay.delete(...)`, which
    # was wrong twice over: `Document.delete()`'s first positional is
    # `ignore_permissions`, so the mode name was being passed as that; and
    # deleting the row from the DB does NOT remove it from the in-memory
    # `invoice.payments` list. The stale row therefore survived into
    # calculate_paid_amount and was counted AGAIN alongside the new one.
    #
    # Invisible in the normal flow, because a draft has no payment rows and
    # the loop is a no-op. It only bites on a RETRY after a failed payment
    # attempt (out of stock, stale opening entry...), where the second try
    # silently recorded double the tender. Found 2026-08-24 while testing
    # on-account sales: a 20.00 cash tender came out as paid_amount 40.00.
    invoice.set("payments", [])

    for d in payments:
        invoice.append(
            "payments", dict(mode_of_payment=d["mode_of_payment"], amount=d["amount"])
        )

    # ------------------------------------------------------------------
    # Sell on account (2026-08-24)
    #
    # On-account is the ABSENCE of a tender, never a Mode of Payment.
    # ERPNext has no credit payment type, the GL never reads
    # `Mode of Payment.type`, and a mode pointing at Debtors throws
    # "Customer is required against Receivable account" because the
    # payment leg carries no party — the exact misconfiguration behind
    # the 2026-04-10 incident. URY's own close pre-flight rejects it too.
    #
    # So we simply tender less than the total and let ERPNext leave the
    # residual on the customer: make_customer_gl_entry debits the FULL
    # grand total to the receivable, make_pos_gl_entries credits back
    # only what was actually paid, and set_outstanding_amount records the
    # difference. No new GL code.
    # ------------------------------------------------------------------
    on_account = flt(on_account_amount)
    if on_account:
        _assert_can_sell_on_account(invoice, pos_profile, customer, on_account)
        invoice.custom_on_account_amount = on_account
        # ERPNext demands at least one payment row on a POS Invoice
        # (validate_mode_of_payment). A bill that is 100% on account has
        # nothing tendered, so give it a single ZERO row: make_pos_gl_entries
        # skips rows with a falsy base_amount, so it posts nothing and is
        # inert — it exists purely to satisfy that validation.
        if not invoice.get("payments"):
            invoice.append(
                "payments",
                dict(mode_of_payment=_default_payment_mode(pos_profile), amount=0),
            )
    else:
        invoice.custom_on_account_amount = 0

    # Optional transaction / reference id for non-cash payments (2026-07-16).
    if transaction_id:
        invoice.custom_transaction_id = transaction_id

    # Don't set owner - it's a read-only field set at document creation
    # invoice.owner = owner  # REMOVE THIS LINE
    
    invoice.save()
    # Do NOT wrap submit() in try/except: frappe.throw(f"...{e}").
    # That pattern strips ERPNext's error title, indicator, and
    # raise_exception flag, leaving the frontend with a generic
    # "There was an error" wrapper instead of the real diagnostic
    # ("Item Out of Stock", "Insufficient Permission", etc.). Let
    # the original ValidationError propagate cleanly so the React
    # POS's extractFrappeServerError() can pick out the title and
    # render an actionable rich toast. Same surgery already done
    # on sync_order — see CLAUDE.md "Fixes log" 2026-04-08.
    invoice.submit()

    # Tell the customer their account was charged (2026-08-25).
    #
    # AFTER submit, never before: texting someone about a bill that then
    # fails to submit would be worse than not texting at all. The send is
    # best-effort and its outcome is recorded, so a gateway outage costs
    # the alert but not the sale -- see _send_on_account_sms.
    if on_account:
        # ERPNext strips the inert zero row during on_submit; put it back
        # or the shift close dies on this invoice. See the docstring.
        ensure_on_account_payment_row(invoice.name, pos_profile)
        sent = _send_on_account_sms(invoice, customer, on_account)
        frappe.db.set_value(
            "POS Invoice",
            invoice.name,
            "custom_on_account_sms_sent",
            1 if sent else 0,
            update_modified=False,
        )
        frappe.db.commit()


def _user_can_split_orders():
    """Return (can_split, is_captain).

    Any URY billing role can split an item bill. Captains / managers /
    admins can split ANY cashier's order; a plain cashier can only split
    their own (the caller enforces that against invoice.owner).
    """
    user = frappe.session.user
    roles = set(frappe.get_roles(user))
    captain_roles = {"Administrator", "System Manager", "URY Manager", "URY Captain"}
    is_captain = user == "Administrator" or bool(roles & captain_roles)
    if is_captain:
        return True, True
    if "URY Cashier" in roles:
        return True, False
    return False, False


def _plan_item_split(item_qtys, bills):
    """Pure allocation planner for an item split — no frappe calls, so
    it's fully unit-testable.

    ``item_qtys``: {row_name: total_qty}. ``bills``: list of dicts each
    with an 'allocations' list of {source_row, qty}.

    Returns ``(errors, remaining, leftover_rows)``:
      - ``errors``: list of ``(bill_index, code, row_name)`` tuples, one
        per bad allocation. ``code`` in {"empty", "unknown",
        "nonpositive", "over"}.
      - ``remaining``: {row_name: qty still unallocated after all bills}.
      - ``leftover_rows``: row_names with remaining qty > 0 (i.e. not
        fully allocated). 1e-6 tolerance for decimal-qty float noise.
    """
    remaining = {k: float(v or 0) for k, v in item_qtys.items()}
    errors = []
    for idx, bill in enumerate(bills):
        allocations = bill.get("allocations") or []
        if not allocations:
            errors.append((idx, "empty", None))
            continue
        for alloc in allocations:
            row_name = alloc.get("source_row")
            qty = float(alloc.get("qty") or 0)
            if row_name not in remaining:
                errors.append((idx, "unknown", row_name))
                continue
            if qty <= 0:
                errors.append((idx, "nonpositive", row_name))
                continue
            if qty > remaining[row_name] + 1e-6:
                errors.append((idx, "over", row_name))
                continue
            remaining[row_name] -= qty
    leftover_rows = [k for k, v in remaining.items() if abs(v) > 1e-6]
    return errors, remaining, leftover_rows


@frappe.whitelist()
def split_invoice_by_item(source_invoice, bills, table=None):
    """Split a draft POS Invoice's items into N separate submitted
    invoices, settling each with its own customer + payments.

    ``bills`` is a JSON list (or already-parsed list). Each entry:
        {
          "customer": <name>,
          "allocations": [{"source_row": <POS Invoice Item.name>,
                           "qty": <number>}, ...],
          "payments": [{"mode_of_payment": <mode>, "amount": <number>}, ...],
          "additional_discount_percentage": <number, optional>
        }

    Approach (see CLAUDE.md "Fixes log" 2026-06-05): cancel the source
    draft and create N brand-new submitted POS Invoices. This is
    symmetric (one loop builds every bill), naturally idempotent (the
    cancelled source is the lock against a double-split — a second call
    sees docstatus != 0 and throws), and gives KOT re-pointing one
    deterministic target.

    Everything runs in ONE request → a single implicit commit. Any
    failure (stock, payment mismatch, validation) rolls the whole split
    back and leaves the source draft intact. ERPNext ValidationErrors
    propagate unwrapped so the React POS can render the real message.

    Returns ``{source_invoice, bills: [<new names>], table_freed}``.
    """
    if isinstance(bills, str):
        bills = json.loads(bills)
    if not isinstance(bills, list) or len(bills) < 2:
        frappe.throw(
            _("An item split needs at least two bills."),
            title=_("Invalid Split"),
        )

    if not frappe.db.exists("POS Invoice", source_invoice):
        frappe.throw(
            _("POS Invoice '{0}' not found.").format(source_invoice),
            frappe.DoesNotExistError,
        )

    source = frappe.get_doc("POS Invoice", source_invoice)

    # --- Guard rails -------------------------------------------------
    if source.docstatus != 0:
        frappe.throw(
            _(
                "Only a draft order can be split. '{0}' is already "
                "submitted or cancelled."
            ).format(source_invoice),
            title=_("Cannot Split"),
        )
    if source.get("custom_merged_into"):
        frappe.throw(
            _(
                "'{0}' has been merged into another order and can't be split."
            ).format(source_invoice),
            title=_("Cannot Split"),
        )
    if int(source.get("custom_charge_to_room") or 0):
        frappe.throw(
            _(
                "'{0}' is charged to a hotel room and can't be split."
            ).format(source_invoice),
            title=_("Cannot Split"),
        )

    # Permission: cashier may split their own order; captain any order.
    can_split, is_captain = _user_can_split_orders()
    if not can_split:
        frappe.throw(
            _("You don't have permission to split orders."),
            frappe.PermissionError,
            title=_("Not Allowed"),
        )
    if not is_captain and source.owner != frappe.session.user:
        frappe.throw(
            _(
                "You can only split your own orders. Ask a captain to split "
                "this one."
            ),
            frappe.PermissionError,
            title=_("Not Allowed"),
        )

    # --- Allocation validation (no writes yet) -----------------------
    # The math lives in the pure `_plan_item_split` helper so it can be
    # unit-tested without a real invoice. Here we just map its result to
    # friendly, item-named error messages.
    src_rows = {row.name: row for row in source.items}
    item_qtys = {row.name: float(row.qty or 0) for row in source.items}
    errors, _remaining, leftover_rows = _plan_item_split(item_qtys, bills)

    if errors:
        idx, code, row_name = errors[0]
        label = (
            src_rows[row_name].item_name
            if row_name in src_rows
            else (row_name or _("item"))
        )
        if code == "empty":
            frappe.throw(
                _("Bill {0} has no items.").format(idx + 1),
                title=_("Invalid Split"),
            )
        if code == "unknown":
            frappe.throw(
                _(
                    "Bill {0} references an item that isn't on this order."
                ).format(idx + 1),
                title=_("Invalid Split"),
            )
        if code == "nonpositive":
            frappe.throw(
                _(
                    "Bill {0}: quantity for {1} must be greater than zero."
                ).format(idx + 1, label),
                title=_("Invalid Split"),
            )
        # code == "over"
        frappe.throw(
            _(
                "Bill {0}: you allocated more {1} than the order has left "
                "to split."
            ).format(idx + 1, label),
            title=_("Invalid Split"),
        )

    if leftover_rows:
        leftovers = ", ".join(
            src_rows[r].item_name for r in leftover_rows if r in src_rows
        )
        frappe.throw(
            _(
                "Every item must be fully allocated across the bills. "
                "Unallocated: {0}."
            ).format(leftovers),
            title=_("Incomplete Split"),
        )

    # --- Build + submit each bill ------------------------------------
    restaurant_table = source.get("restaurant_table")
    new_names = []
    for idx, bill in enumerate(bills):
        new_inv = frappe.new_doc("POS Invoice")
        new_inv.is_pos = 1
        new_inv.update_stock = 1
        new_inv.naming_series = source.naming_series
        new_inv.company = source.company
        new_inv.restaurant = source.get("restaurant")
        new_inv.branch = source.branch
        new_inv.restaurant_table = restaurant_table
        new_inv.order_type = source.order_type
        new_inv.pos_profile = source.pos_profile
        new_inv.taxes_and_charges = source.taxes_and_charges
        new_inv.selling_price_list = source.selling_price_list
        # Split bills are brand-new invoices, so they need the header cost
        # center applied too — otherwise splitting an order silently moves
        # its receivable and cash legs back onto the company default.
        _apply_pos_profile_cost_center(new_inv, source.pos_profile)
        new_inv.custom_terminal = source.get("custom_terminal")
        new_inv.waiter = source.get("waiter")
        new_inv.cashier = source.get("cashier")
        new_inv.no_of_pax = source.get("no_of_pax")
        new_inv.customer = bill.get("customer") or source.customer
        cust_mobile = frappe.db.get_value(
            "Customer", new_inv.customer, "mobile_number"
        )
        if cust_mobile:
            new_inv.mobile_number = cust_mobile

        for alloc in bill.get("allocations"):
            src = src_rows[alloc["source_row"]]
            new_inv.append(
                "items",
                dict(
                    item_code=src.item_code,
                    item_name=src.item_name,
                    qty=float(alloc["qty"]),
                    uom=src.get("uom"),
                    conversion_factor=src.get("conversion_factor") or 1,
                    rate=src.rate,
                    price_list_rate=src.get("price_list_rate"),
                    base_price_list_rate=src.get("base_price_list_rate"),
                    cost_center=src.get("cost_center"),
                    warehouse=src.get("warehouse"),
                    **(
                        {"custom_course": src.get("custom_course")}
                        if src.get("custom_course")
                        else {}
                    ),
                    **(
                        {"comment": src.get("comment")}
                        if src.get("comment")
                        else {}
                    ),
                ),
            )

        disc = bill.get("additional_discount_percentage")
        if disc:
            new_inv.additional_discount_percentage = disc

        new_inv.calculate_taxes_and_totals()

        # Two ways to settle each bill:
        #   (a) explicit `payments` [{mode_of_payment, amount}] — the sum
        #       must match the backend grand total within 1c (the backend
        #       total is authoritative); or
        #   (b) a single `payment_mode` string — the backend auto-creates
        #       one payment row for the full grand total. This is what the
        #       item-split UI uses, since the frontend can't compute the
        #       per-bill tax to fill an exact amount.
        grand = float(new_inv.grand_total or 0)
        new_inv.set("payments", [])
        payments = bill.get("payments") or []
        if payments:
            pay_total = sum(float(p.get("amount") or 0) for p in payments)
            if abs(pay_total - grand) > 0.01:
                frappe.throw(
                    _(
                        "Bill {0}: payments ({1}) don't match the bill total "
                        "({2})."
                    ).format(idx + 1, pay_total, grand),
                    title=_("Payment Mismatch"),
                )
            for p in payments:
                new_inv.append(
                    "payments",
                    dict(
                        mode_of_payment=p["mode_of_payment"],
                        amount=float(p["amount"]),
                    ),
                )
        else:
            mode = bill.get("payment_mode")
            if not mode:
                frappe.throw(
                    _("Bill {0}: pick a payment method.").format(idx + 1),
                    title=_("Payment Required"),
                )
            new_inv.append(
                "payments", dict(mode_of_payment=mode, amount=grand)
            )

        new_inv.insert()
        new_inv.submit()
        new_names.append(new_inv.name)

    # --- Re-point KOTs to the last bill (no re-fire) -----------------
    # The food already went to the kitchen at order time. Do NOT fire a
    # CNCL KOT and do NOT re-fire — just re-home the existing KOT rows so
    # they don't dangle on the about-to-be-cancelled source. The last
    # bill is a deterministic single target (a physical KOT represents
    # what the kitchen fired, not what each payer owes).
    last_bill = new_names[-1]
    frappe.db.sql(
        """UPDATE `tabURY KOT` SET invoice=%s
           WHERE invoice=%s AND docstatus != 2""",
        (last_bill, source_invoice),
    )

    # --- Free the table once (after the last bill) -------------------
    table_freed = False
    if restaurant_table:
        frappe.db.set_value(
            "URY Table",
            restaurant_table,
            {"occupied": 0, "latest_invoice_time": None},
        )
        table_freed = True

    # --- Cancel the source draft last --------------------------------
    # Mirror cancel_order's direct-SQL cancel: the source never reached
    # docstatus=1 so there's no GL/stock to reverse; flipping it to
    # Cancelled removes it from the Orders page and locks against a
    # double-split.
    frappe.db.sql(
        "UPDATE `tabPOS Invoice Item` SET docstatus = 2 WHERE parent = %s",
        (source_invoice,),
    )
    frappe.db.set_value("POS Invoice", source_invoice, "docstatus", 2)
    frappe.db.set_value("POS Invoice", source_invoice, "status", "Cancelled")

    return {
        "source_invoice": source_invoice,
        "bills": new_names,
        "table_freed": table_freed,
    }


@frappe.whitelist()
def get_order_items_for_split(invoice):
    """Return a draft POS Invoice's items (with row names) for the
    item-split allocator. Row names are needed so the frontend can map
    each allocation back to a specific POS Invoice Item row.
    """
    if not frappe.db.exists("POS Invoice", invoice):
        frappe.throw(
            _("POS Invoice '{0}' not found.").format(invoice),
            frappe.DoesNotExistError,
        )
    doc = frappe.get_doc("POS Invoice", invoice)
    if doc.docstatus != 0:
        frappe.throw(
            _("Only a draft order can be split."),
            title=_("Cannot Split"),
        )
    items = [
        {
            "row_name": row.name,
            "item_code": row.item_code,
            "item_name": row.item_name,
            "qty": float(row.qty or 0),
            "rate": float(row.rate or 0),
            "uom": row.get("uom"),
        }
        for row in doc.items
    ]
    return {
        "invoice": doc.name,
        "table": doc.get("restaurant_table"),
        "customer": doc.customer,
        "customer_name": doc.customer_name,
        "grand_total": float(doc.grand_total or 0),
        "items": items,
    }


# Cancel KOT Doc Creation
def cancel_kot(invoice_id):

    pos_invoice = frappe.get_doc("POS Invoice", invoice_id)
    pos_profile_id = pos_invoice.pos_profile
    pos_profile = frappe.get_doc("POS Profile", pos_profile_id)
    kot_naming_series = pos_profile.custom_kot_naming_series
    cancel_kot_naming_series = "CNCL-" + kot_naming_series

    items = []
    # Create a list of items for the canceled KOT
    for item in pos_invoice.items:
        order_item = {
            "item_code": item.get("item", item.get("item_code")),
            "qty": item.qty,
            "item_name": item.item_name,
        }
        items.append(order_item)

    if pos_invoice.restaurant_table:
        restaurant_table = pos_invoice.restaurant_table
    else:
        restaurant_table = None

    # Process items for a canceled KOT
    process_items_for_cancel_kot(
        invoice_id,
        pos_invoice.customer,
        restaurant_table,
        items,
        "",
        pos_profile_id,
        cancel_kot_naming_series,
        "Cancelled",
        items,
    )

    # Set the KOTs associated with the invoice as canceled
    kot_list = frappe.db.get_list(
        "URY KOT",
        filters={
            "invoice": invoice_id,
            "type": ("in", ("New Order", "Order Modified")),
            "docstatus": 1,
        },
        fields=("*"),
    )

    for item in kot_list:
        kot_doc = frappe.get_doc("URY KOT", item.name)
        kot_doc.docstatus = 2
        kot_doc.save()


def change_table_in_kot(invoice, new_table, branch):
    # Get a list of KOTs associated with the POS Invoice
    kot_list = frappe.get_all(
        "URY KOT",
        filters={
            "invoice": invoice,
            "docstatus": 1,
            "order_status": "Ready For Prepare",
            "verified": 0,
        },
    )

    # Update each KOT's restaurant_table and send a real-time update
    for kot in kot_list:
        frappe.db.set_value("URY KOT", kot.name, "restaurant_table", new_table)
        production = frappe.db.get_value("URY KOT", kot.name, "production")
        kot_channel = "{}_{}_{}".format("kot_update", branch, production)
        frappe.publish_realtime(kot_channel)


@frappe.whitelist()
def update_order_contact(invoice, contact_name=None, contact_mobile=None):
    """Set or clear the take-away / delivery contact on an existing order.

    Backs the "edit it later" half of the feature: the prompt at order
    time is skippable, so a cashier must be able to add or correct the
    name and number afterwards — for a delivery that is often the only
    time the number is known.

    Both values are optional and a blank string CLEARS the field, so a
    mistyped number can be removed rather than only overwritten.

    Works on paid invoices as well as drafts (both fields are
    `allow_on_submit`) because a delivery is usually already settled by
    the time someone chases the phone number. Cancelled invoices are
    rejected — there is nothing to contact about. This writes only two
    non-financial Data fields via `db.set_value`, so it never re-runs
    invoice validation or touches totals.
    """
    if not invoice:
        frappe.throw(_("Invoice is required."), title=_("Invalid Request"))

    row = frappe.db.get_value(
        "POS Invoice", invoice, ["name", "docstatus"], as_dict=True
    )
    if not row:
        frappe.throw(
            _("Order {0} not found.").format(invoice), title=_("Not Found")
        )
    if row.docstatus == 2:
        frappe.throw(
            _("This order has been cancelled — its contact details can't be changed."),
            title=_("Order Cancelled"),
        )

    updates = {
        "custom_order_contact_name": (contact_name or "").strip() or None,
        "custom_order_contact_mobile": (contact_mobile or "").strip() or None,
    }
    frappe.db.set_value("POS Invoice", invoice, updates, update_modified=True)
    frappe.db.commit()
    return {
        "invoice": invoice,
        "contact_name": updates["custom_order_contact_name"],
        "contact_mobile": updates["custom_order_contact_mobile"],
    }
