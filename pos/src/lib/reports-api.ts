import { call } from './frappe-sdk';

/**
 * Reports endpoints (2026-04-16 — batch 1).
 *
 * Three admin-only cross-cashier reports + one everyone-sees
 * my-shift summary. All scoping / branch / role checks happen
 * server-side; these helpers just wrap the whitelisted calls.
 */

export interface ReportTotals {
  grand_total?: number;
  total_amount?: number;
  invoice_count?: number;
  /** Money left on customers' accounts across the report (2026-08-24). */
  on_account?: number;
}

export interface SalesByCashierRow {
  /** Money left on customers' accounts, not collected (2026-08-24). */
  on_account?: number;
  /** Amount taken by this person per mode of payment. */
  payments?: Record<string, number>;
  user: string;
  full_name: string;
  invoice_count: number;
  sale_count: number;
  return_count: number;
  grand_total: number;
  net_total: number;
  return_amount: number;
  discount_amount: number;
  average_order_value: number;
}

export type StaffGrouping = 'cashier' | 'waiter';

/** Send this as `payment_mode` to filter Sales by Staff down to bills
 *  with money left on a customer's account. On Account is the ABSENCE
 *  of a tender, so it is not a real Mode of Payment and cannot be
 *  matched against a payment row. Mirrors ON_ACCOUNT_PAYMENT_FILTER in
 *  ury/ury_pos/api.py — keep the two in step. */
export const ON_ACCOUNT_PAYMENT_FILTER = '__on_account__';

/** Human label for an active payment-mode filter — the On Account
 *  sentinel must never reach a heading or a printout raw. */
export function paymentModeLabel(mode: string | null | undefined): string {
  if (!mode) return '';
  return mode === ON_ACCOUNT_PAYMENT_FILTER ? 'On Account' : mode;
}

export interface SalesByCashierResponse {
  from_date: string;
  to_date: string;
  branch: string;
  terminal: string | null;
  /** Which member of staff the rows are grouped on. */
  group_by: StaffGrouping;
  /** 0 when the caller is a plain cashier — rows are their own only. */
  is_admin: 0 | 1;
  /** Active mode-of-payment filter, if any. */
  payment_mode: string | null;
  /** Modes seen in the CURRENT (filtered) result — drives the columns. */
  payment_modes: string[];
  /** Modes available in the window ignoring the filter — drives the
   *  dropdown, so options don't disappear as you use them. */
  payment_mode_options?: string[];
  /** 1 when the window has any on-account money, i.e. offer the option. */
  has_on_account?: 0 | 1;
  /** Sentinel to send as `payment_mode` to filter to on-account bills.
   *  On Account is the ABSENCE of a tender, so it is not a real Mode of
   *  Payment and needs its own value. */
  on_account_filter_value?: string;
  /** Total taken per mode across the whole window. */
  payment_totals: Record<string, number>;
  rows: SalesByCashierRow[];
  totals: ReportTotals;
}

// ── Covers: sales by menu course, with item drill-down ──────────────

export interface CourseSalesItem {
  item_code: string;
  item_name: string;
  /** How many separate bills this item appeared on. */
  bill_count: number;
  qty: number;
  amount: number;
}

export interface CourseSalesRow {
  course: string;
  /** Bills containing at least one item of this course (DISTINCT). */
  bill_count: number;
  qty: number;
  amount: number;
  item_count: number;
  percentage: number;
  items: CourseSalesItem[];
}

export interface CourseSalesResponse {
  from_date: string;
  to_date: string;
  branch: string;
  terminal: string | null;
  courses: CourseSalesRow[];
  totals: { amount: number; qty: number; course_count: number };
}

export async function getCourseSales(
  range: ReportDateRange = {}
): Promise<CourseSalesResponse> {
  const params: Record<string, unknown> = {};
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  const res = await call.get<{ message: CourseSalesResponse }>(
    'ury.ury_pos.api.get_course_sales',
    params
  );
  return res.message;
}

export interface SalesByCategoryRow {
  department: string;
  total_amount: number;
  total_qty: number;
  invoice_count: number;
  percentage: number;
}

export interface SalesByCategoryResponse {
  from_date: string;
  to_date: string;
  branch: string;
  terminal: string | null;
  rows: SalesByCategoryRow[];
  totals: ReportTotals;
}

export interface TopBottomItem {
  item_code: string;
  item_name: string;
  total_qty: number;
  total_amount: number;
  order_count: number;
}

export interface TopBottomItemsResponse {
  from_date: string;
  to_date: string;
  branch: string;
  terminal: string | null;
  limit: number;
  top: TopBottomItem[];
  bottom: TopBottomItem[];
}

export interface ShiftSummaryPayment {
  mode_of_payment: string;
  opening_amount: number;
  expected_amount: number;
  closing_amount: number;
}

export interface ShiftSummaryResponse {
  has_open_shift: 0 | 1;
  user: string;
  full_name?: string;
  opening_entry?: string;
  period_start_date?: string;
  period_end_date?: string;
  pos_profile?: string;
  paid_count?: number;
  draft_count?: number;
  grand_total?: number;
  net_total?: number;
  total_qty?: number;
  total_tax?: number;
  draft_grand_total?: number;
  payments?: ShiftSummaryPayment[];
  terminal?: string | null;
}

/** Reports are scoped by BRANCH and date only. There is deliberately no
 *  terminal here: the same report used to read differently depending on
 *  which till the browser was registered to. See the backend's
 *  _NO_TERMINAL_SCOPE note. */
export interface ReportDateRange {
  from_date?: string;
  to_date?: string;
}

export async function getSalesByCashier(
  range: ReportDateRange = {},
  groupBy: StaffGrouping = 'cashier',
  paymentMode?: string | null
): Promise<SalesByCashierResponse> {
  const params: Record<string, unknown> = { group_by: groupBy };
  if (paymentMode) params.payment_mode = paymentMode;
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  const res = await call.get<{ message: SalesByCashierResponse }>(
    'ury.ury_pos.api.get_sales_by_cashier',
    params
  );
  return res.message;
}

export async function getSalesByCategory(
  range: ReportDateRange = {}
): Promise<SalesByCategoryResponse> {
  const params: Record<string, unknown> = {};
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  const res = await call.get<{ message: SalesByCategoryResponse }>(
    'ury.ury_pos.api.get_sales_by_category',
    params
  );
  return res.message;
}

export async function getTopBottomItems(
  range: ReportDateRange & { limit?: number } = {}
): Promise<TopBottomItemsResponse> {
  const params: Record<string, unknown> = {};
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  if (range.limit) params.limit = range.limit;
  const res = await call.get<{ message: TopBottomItemsResponse }>(
    'ury.ury_pos.api.get_top_bottom_items',
    params
  );
  return res.message;
}

export async function getMyShiftSummary(): Promise<ShiftSummaryResponse> {
  const res = await call.get<{ message: ShiftSummaryResponse }>(
    'ury.ury_pos.api.get_my_shift_summary',
    {}
  );
  return res.message;
}

// ---------------------------------------------------------------
// Shift history (closed POS Closing Entry rows in a date window)
// ---------------------------------------------------------------

export interface ShiftHistoryPayment {
  mode_of_payment: string;
  opening_amount: number;
  expected_amount: number;
  closing_amount: number;
  difference: number;
}

export interface ShiftHistoryRow {
  name: string;
  user: string;
  full_name: string;
  pos_opening_entry: string;
  pos_profile: string;
  period_start_date: string;
  period_end_date: string;
  posting_date: string;
  grand_total: number;
  net_total: number;
  total_quantity: number;
  invoice_count: number;
  payments: ShiftHistoryPayment[];
}

export interface ShiftHistoryResponse {
  from_date: string;
  to_date: string;
  branch: string;
  terminal: string | null;
  scope: 'user' | 'branch';
  shifts: ShiftHistoryRow[];
  summary: {
    shift_count: number;
    grand_total: number;
    net_total: number;
    by_mode: ShiftHistoryPayment[];
  };
}

export async function getShiftHistory(
  range: ReportDateRange = {}
): Promise<ShiftHistoryResponse> {
  const params: Record<string, unknown> = {};
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  const res = await call.get<{ message: ShiftHistoryResponse }>(
    'ury.ury_pos.api.get_shift_history',
    params
  );
  return res.message;
}

// ---------------------------------------------------------------
// Shift schedule (Mon→Sun roster from URY Shift / HRMS Shift Type)
// ---------------------------------------------------------------

export interface ShiftScheduleCell {
  shift_name: string;
  shift: string;
  start_time: string; // HH:MM
  end_time: string;
  assignment: string | null;
}

export interface ShiftScheduleRow {
  user: string;
  full_name: string;
  is_me: boolean;
  assignments: Record<string, ShiftScheduleCell>; // keyed by day name
}

export interface ShiftScheduleDay {
  day_name: string;
  date: string; // yyyy-MM-dd
}

export interface ShiftScheduleResponse {
  mode: 'URY Shift' | 'HRMS Shift Type' | 'Disabled';
  branch: string;
  pos_profile: string | null;
  week_start: string;
  week_end: string;
  days: ShiftScheduleDay[];
  rows: ShiftScheduleRow[];
  current_user: string;
}

export async function getShiftSchedule(
  weekStart?: string,
  terminal?: string | null
): Promise<ShiftScheduleResponse> {
  const params: Record<string, unknown> = {};
  if (weekStart) params.week_start = weekStart;
  if (terminal) params.terminal = terminal;
  const res = await call.get<{ message: ShiftScheduleResponse }>(
    'ury.ury_pos.api.get_shift_schedule',
    params
  );
  return res.message;
}

// ---------------------------------------------------------------
// Merge report + Transfer report (admin only)
// ---------------------------------------------------------------

export interface OrderMergeRow {
  name: string;
  master_invoice: string;
  status: 'Active' | 'Unmerged';
  merged_at: string;
  merged_by: string;
  merged_by_full_name: string;
  unmerged_at: string | null;
  unmerged_by: string | null;
  unmerged_by_full_name: string | null;
  notes: string | null;
  source_count: number;
  sources_total: number;
}

export interface TableMergeRow {
  name: string;
  master_table: string;
  status: 'Active' | 'Unmerged';
  merged_at: string;
  merged_by: string;
  merged_by_full_name: string;
  unmerged_at: string | null;
  unmerged_by: string | null;
  unmerged_by_full_name: string | null;
  merged_orders: number;
  notes: string | null;
  source_count: number;
}

export interface MergeReportResponse {
  from_date: string;
  to_date: string;
  branch: string;
  terminal: string | null;
  order_merges: OrderMergeRow[];
  table_merges: TableMergeRow[];
  summary: {
    order_merge_count: number;
    order_merge_active: number;
    table_merge_count: number;
    table_merge_active: number;
  };
}

export interface TransferRow {
  name: string;
  new_cashier: string;
  new_cashier_full_name: string;
  from_cashier: string | null;
  from_cashier_full_name: string | null;
  opening_entry: string | null;
  transfer_time: string;
  status: string;
  docstatus: number;
  grand_total: number;
  customer: string | null;
  customer_name: string | null;
  restaurant_table: string | null;
  posting_date: string;
  custom_terminal: string | null;
}

// One per-invoice row nested under a TransferEvent.
export interface TransferEventInvoice {
  name: string;
  customer: string | null;
  customer_name: string | null;
  restaurant_table: string | null;
  posting_date: string;
  status: string;
  docstatus: number;
  grand_total: number;
  custom_terminal: string | null;
}

// One row per shift-close transfer event (grouped by opening_entry +
// from/to pair). Backend serves these alongside the flat `rows` for
// backwards compat; the Reports UI renders the grouped events with
// an expandable details list inside.
export interface TransferEvent {
  opening_entry: string | null;
  from_cashier: string | null;
  from_cashier_full_name: string | null;
  to_cashier: string;
  to_cashier_full_name: string;
  transfer_time: string;
  count: number;
  total_amount: number;
  custom_terminal: string | null;
  invoices: TransferEventInvoice[];
}

export interface TransferReportResponse {
  from_date: string;
  to_date: string;
  branch: string;
  terminal: string | null;
  events: TransferEvent[];
  rows: TransferRow[];
  summary: {
    event_count: number;
    count: number;
    total_amount: number;
    distinct_pairs: number;
  };
}

// ---------------------------------------------------------------
// Payment Splits report (admin only)
// ---------------------------------------------------------------

export interface PaymentSplitPaymentRow {
  mode_of_payment: string;
  amount: number;
}

export interface PaymentSplitRow {
  name: string;
  posting_date: string;
  posting_time: string;
  owner: string;
  owner_full_name: string;
  customer: string | null;
  customer_name: string | null;
  grand_total: number;
  restaurant_table: string | null;
  custom_terminal: string | null;
  is_return: number;
  payment_count: number;
  payments: PaymentSplitPaymentRow[];
}

export interface PaymentSplitsResponse {
  from_date: string;
  to_date: string;
  branch: string;
  terminal: string | null;
  rows: PaymentSplitRow[];
  summary: {
    count: number;
    total_amount: number;
    by_mode: Array<{
      mode_of_payment: string;
      amount: number;
      count: number;
    }>;
  };
}

export async function getPaymentSplitsReport(
  range: ReportDateRange = {}
): Promise<PaymentSplitsResponse> {
  const params: Record<string, unknown> = {};
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  const res = await call.get<{ message: PaymentSplitsResponse }>(
    'ury.ury_pos.api.get_payment_splits_report',
    params
  );
  return res.message;
}

export async function getMergeReport(
  range: ReportDateRange = {}
): Promise<MergeReportResponse> {
  const params: Record<string, unknown> = {};
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  const res = await call.get<{ message: MergeReportResponse }>(
    'ury.ury_pos.api.get_merge_report',
    params
  );
  return res.message;
}

export async function getTransferReport(
  range: ReportDateRange = {}
): Promise<TransferReportResponse> {
  const params: Record<string, unknown> = {};
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  const res = await call.get<{ message: TransferReportResponse }>(
    'ury.ury_pos.api.get_transfer_report',
    params
  );
  return res.message;
}

// ---------------------------------------------------------------
// Dashboard response shape (extended 2026-04-16 batch 2)
// ---------------------------------------------------------------

export interface DashboardOrderTypeRow {
  order_type: string;
  count: number;
  amount: number;
}

export interface DashboardPaymentModeRow {
  mode_of_payment: string;
  amount: number;
}

export interface DashboardActiveCashierRow {
  user: string;
  full_name: string;
  invoice_count: number;
  grand_total: number;
}

export interface DashboardStatsExtended {
  is_admin: 0 | 1;
  scope: 'user' | 'branch';
  date: string;
  total_sales: number;
  total_orders: number;
  total_customers: number;
  average_order_value: number;
  returns_count: number;
  returns_amount: number;
  top_selling_items: Array<{
    item_name: string;
    quantity: number;
    total_amount: number;
  }>;
  // Admin-only (omitted when is_admin === 0).
  order_type_breakdown?: DashboardOrderTypeRow[];
  payment_mode_breakdown?: DashboardPaymentModeRow[];
  active_cashiers?: DashboardActiveCashierRow[];
}

// ── Sales by Staff drill-down ───────────────────────────────────────

export interface StaffInvoiceRow {
  /** Payment-method drill-down only: amount settled IN THAT MODE, which
   *  differs from grand_total on a split bill. */
  paid_in_mode?: number;
  name: string;
  posting_date: string;
  posting_time: string;
  customer_name: string | null;
  restaurant_table: string | null;
  grand_total: number;
  net_total: number;
  is_return: number;
  status: string;
}

export interface ReportInvoiceItem {
  item_code: string;
  item_name: string;
  qty: number;
  rate: number;
  amount: number;
}

/** Invoices behind one staff row. Same scope as the row it expands. */
export async function getStaffInvoices(
  staff: string,
  range: ReportDateRange = {},
  groupBy: StaffGrouping = 'cashier',
  paymentMode?: string | null
): Promise<StaffInvoiceRow[]> {
  const params: Record<string, unknown> = { staff, group_by: groupBy };
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  if (paymentMode) params.payment_mode = paymentMode;
  const res = await call.get<{ message: StaffInvoiceRow[] }>(
    'ury.ury_pos.api.get_staff_invoices',
    params
  );
  return res.message || [];
}

/** Line items on one invoice — the second level of the drill-down. */
export async function getInvoiceItemsForReport(
  invoice: string
): Promise<ReportInvoiceItem[]> {
  const res = await call.get<{ message: ReportInvoiceItem[] }>(
    'ury.ury_pos.api.get_invoice_items_for_report',
    { invoice }
  );
  return res.message || [];
}

// ── Sales by Payment Method ─────────────────────────────────────────

export interface PaymentModeRow {
  mode: string;
  /** Distinct bills that took money in this mode. Does NOT sum across
   *  modes — a split bill counts under each tender it used. */
  bill_count: number;
  amount: number;
  percentage: number;
}

export interface PaymentMethodResponse {
  /** Not a tender — money put on customers' accounts. Shown apart from
   *  `modes` so it never reads as cash in a drawer. */
  on_account?: { amount: number; bill_count: number };
  from_date: string;
  to_date: string;
  branch: string;
  terminal: string | null;
  is_admin: 0 | 1;
  modes: PaymentModeRow[];
  totals: { amount: number; total_bills: number; mode_count: number };
}

export async function getSalesByPaymentMethod(
  range: ReportDateRange = {}
): Promise<PaymentMethodResponse> {
  const params: Record<string, unknown> = {};
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  const res = await call.get<{ message: PaymentMethodResponse }>(
    'ury.ury_pos.api.get_sales_by_payment_method',
    params
  );
  return res.message;
}

export async function getPaymentModeInvoices(
  mode: string,
  range: ReportDateRange = {}
): Promise<StaffInvoiceRow[]> {
  const params: Record<string, unknown> = { mode };
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  const res = await call.get<{ message: StaffInvoiceRow[] }>(
    'ury.ury_pos.api.get_payment_mode_invoices',
    params
  );
  return res.message || [];
}

// ── Meal Period report — Breakfast / Lunch / Dinner (2026-08-24) ────
//
// TIME-based: a bill belongs to a service because of when it was rung,
// not what was on it. Bucketing is on posting_time, which URY stamps at
// draft creation, so it is when the order was PLACED.
//
// Because the bucket is per invoice, each bill lands in exactly one
// period — so unlike most of the other reports here, the rows DO add up
// to the totals.

export interface MealPeriodItemRow {
  item_code: string;
  item_name: string;
  qty: number;
  amount: number;
  /** Covers on the bills that included this item. */
  covers: number;
  bill_count: number;
}

export interface MealPeriodOrderTypeRow {
  order_type: string;
  amount: number;
  qty: number;
  covers: number;
  bill_count: number;
  items: MealPeriodItemRow[];
}

export interface MealPeriodRow {
  period: string;
  display_order: number;
  /** "06:00:00" — blank for the Outside-service-hours bucket. */
  start_time: string;
  end_time: string;
  amount: number;
  qty: number;
  covers: number;
  bill_count: number;
  order_types: MealPeriodOrderTypeRow[];
}

export interface MealPeriodWindow {
  period: string;
  start_time: string;
  end_time: string;
  display_order: number;
}

export interface MealPeriodResponse {
  from_date: string;
  to_date: string;
  branch: string | null;
  terminal: string | null;
  is_admin: 0 | 1;
  periods: MealPeriodRow[];
  totals: {
    amount: number;
    total_bills: number;
    total_covers: number;
  };
  /** The windows in force, so the UI can show them and flag the fallback. */
  windows: MealPeriodWindow[];
  /** 0 means no ExPOS Meal Period records exist and the built-in
   *  defaults are being used. */
  configured_periods: number;
  outside_present: boolean;
}

export async function getMealPeriodSales(
  range: ReportDateRange
): Promise<MealPeriodResponse> {
  const res = await call.get<{ message: MealPeriodResponse }>(
    'ury.ury_pos.api.get_meal_period_sales',
    {
      from_date: range.from_date,
      to_date: range.to_date,
    }
  );
  return res.message;
}

// ── Menu Engineering (2026-12-10) ─────────────────────────────────────
// Kasavana-Smith analysis: each item classified Star / Plowhorse /
// Puzzle / Dog by contribution margin vs menu mix. Admin reports only.

export type MenuClass = 'Star' | 'Plowhorse' | 'Puzzle' | 'Dog';
/** Where an item's food cost came from, most to least trustworthy. */
export type CostSource = 'plate' | 'actual' | 'recent' | 'valuation' | 'none';

export interface MenuEngineeringItem {
  item_code: string;
  item_name: string;
  item_group: string;
  qty: number;
  revenue: number;
  unit_cost: number;
  cost_source: CostSource;
  selling_price: number;
  item_cm: number;
  menu_cost: number;
  menu_revenue: number;
  menu_cm: number;
  menu_mix: number;
  food_cost_pct: number;
  cm_category: 'High' | 'Low';
  mm_category: 'High' | 'Low';
  classification: MenuClass;
}

export interface MenuEngineeringResponse {
  from_date: string;
  to_date: string;
  branch: string;
  item_groups: string[];
  group_options: string[];
  items: MenuEngineeringItem[];
  totals: {
    item_count: number;
    total_qty: number;
    total_cost: number;
    total_revenue: number;
    total_cm: number;
    avg_cm: number;
    mm_threshold: number;
    food_cost_pct: number;
    classification_counts: Record<MenuClass, number>;
  };
  uncosted: Array<{
    item_code: string;
    item_name: string;
    item_group: string;
    qty: number;
    revenue: number;
  }>;
  uncosted_revenue: number;
  /** 1 when items with an implausible food cost were left out. */
  exclude_suspect: number;
  /** Items left out because their food cost is outside `suspect_band`. */
  suspect: Array<{
    item_code: string;
    item_name: string;
    item_group: string;
    qty: number;
    revenue: number;
    unit_cost: number;
    cost_source: CostSource;
    selling_price: number;
    food_cost_pct: number;
  }>;
  suspect_revenue: number;
  /** [low, high] food cost share of price, e.g. [0.03, 1]. */
  suspect_band: [number, number];
  cost_source_counts: Partial<Record<CostSource, number>>;
  can_edit_cost: number;
  plate_cost_available: number;
}

export async function getMenuEngineering(
  range: ReportDateRange & { item_groups?: string[]; exclude_suspect?: boolean } = {}
): Promise<MenuEngineeringResponse> {
  const params: Record<string, unknown> = {
    exclude_suspect: range.exclude_suspect === false ? 0 : 1,
  };
  if (range.from_date) params.from_date = range.from_date;
  if (range.to_date) params.to_date = range.to_date;
  if (range.item_groups?.length)
    params.item_groups = JSON.stringify(range.item_groups);
  const res = await call.get<{ message: MenuEngineeringResponse }>(
    'ury.ury.api.ury_menu_engineering.get_menu_engineering',
    params
  );
  return res.message;
}

export async function setItemPlateCost(
  itemCode: string,
  plateCost: number | null
): Promise<void> {
  await call.post('ury.ury.api.ury_menu_engineering.set_item_plate_cost', {
    item_code: itemCode,
    plate_cost: plateCost ?? '',
  });
}
