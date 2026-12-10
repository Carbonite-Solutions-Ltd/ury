import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  AlertTriangle,
  Check,
  Pencil,
  Search,
  Star,
  Tractor,
  HelpCircle,
  Dog,
  X,
  Info,
  BookOpen,
  ChevronDown,
  ChevronRight,
} from 'lucide-react';
import { Card, CardContent } from '../ui';
import { formatCurrency, cn, extractFrappeServerError } from '../../lib/utils';
import { showToast } from '../ui/toast';
import {
  setItemPlateCost,
  type CostSource,
  type MenuClass,
  type MenuEngineeringItem,
  type MenuEngineeringResponse,
} from '../../lib/reports-api';

/**
 * Menu Engineering (Kasavana & Smith), built from the client's
 * "Menu Engineering" spreadsheet. Every column on that sheet is here,
 * plus the four-quadrant view the sheet's last column implies.
 */

const CLASS_META: Record<
  MenuClass,
  { label: string; tone: string; chip: string; icon: typeof Star; hint: string; axes: string }
> = {
  Star: {
    label: 'Stars',
    tone: 'border-green-200 bg-green-50',
    chip: 'bg-green-100 text-green-800',
    icon: Star,
    axes: 'Popular · High profit',
    hint: 'Keep them. Protect quality and portion, give them the best spot on the menu.',
  },
  Plowhorse: {
    label: 'Plowhorses',
    tone: 'border-blue-200 bg-blue-50',
    chip: 'bg-blue-100 text-blue-800',
    icon: Tractor,
    axes: 'Popular · Low profit',
    hint: 'People love them. Nudge the price up or trim the plate cost / portion.',
  },
  Puzzle: {
    label: 'Puzzles',
    tone: 'border-purple-200 bg-purple-50',
    chip: 'bg-purple-100 text-purple-800',
    icon: HelpCircle,
    axes: 'Unpopular · High profit',
    hint: 'Profitable but nobody orders them. Reposition, rename, or have staff suggest them.',
  },
  Dog: {
    label: 'Dogs',
    tone: 'border-red-200 bg-red-50',
    chip: 'bg-red-100 text-red-800',
    icon: Dog,
    axes: 'Unpopular · Low profit',
    hint: 'Candidates to remove or rework, unless they are needed to complete the menu.',
  },
};

const SOURCE_META: Record<CostSource, { label: string; title: string; chip: string }> = {
  plate: {
    label: 'Plate',
    title: 'Plate cost set by a manager',
    chip: 'bg-green-100 text-green-800',
  },
  actual: {
    label: 'Actual',
    title: 'Actual stock cost of the sales in this period',
    chip: 'bg-blue-100 text-blue-800',
  },
  recent: {
    label: 'Recent',
    title: 'Actual stock cost over the last 90 days',
    chip: 'bg-sky-100 text-sky-800',
  },
  valuation: {
    label: 'Valuation',
    title: 'Item valuation rate (least reliable — check it)',
    chip: 'bg-amber-100 text-amber-800',
  },
  none: { label: 'None', title: 'No cost found', chip: 'bg-gray-100 text-gray-700' },
};

/**
 * Plain-language explainers for the key numbers. Kept in one place so the
 * guide panel and the (i) tips can't drift apart.
 */
const EXPLAIN = {
  sold: 'Total portions sold of the items in this analysis, after returns. The spreadsheet calls this N.',
  revenue:
    'What the items brought in, without VAT and levies. Prices on the POS include tax, so the tax is taken out first — otherwise it would count as profit.',
  menuCost: 'Food cost × number sold, added up for every item. What the plates cost you to make.',
  foodCostPct:
    'Menu cost ÷ revenue. The share of every cedi of sales that goes on ingredients. Many restaurants aim for roughly 25–35%; above 40% is shown in red.',
  menuCm: 'Revenue − menu cost. The money left after ingredients, to pay staff, rent and profit.',
  avgCm:
    'Total contribution margin ÷ portions sold: what an average plate earns you. Any item earning at least this per plate counts as HIGH profit; below it is LOW.',
  threshold:
    'If every item sold equally, each would get 100% ÷ number of items. An item counts as POPULAR when its share of portions sold reaches at least 70% of that even share.',
  itemCm: 'Price − food cost. What one plate of this item earns you before staff, rent and other costs.',
  mix: "This item's share of all portions sold in the analysis.",
  foodCost: 'What one plate costs in ingredients. The coloured tag says where the number came from — hover it.',
  price: 'The average price customers actually paid per plate, without tax (discounts included).',
  menuCmCol: 'Item CM × number sold — the total margin this item earned in the period.',
  cmCat: "HIGH when this item's CM is at or above the average CM per plate.",
  mmCat: "HIGH when this item's share of portions sold is at or above the popularity threshold.",
  matrix:
    'Every item is placed by two questions: is it popular (sells at least 70% of an even share) and is it profitable (earns at least the average margin per plate). Tap a box to see only those items in the table.',
  suspect:
    'A food cost under 3% or over 100% of the price is almost always a wrong cost (for example a glass of whisky “costing” ₵0.01). Leaving these out stops a bad number from pulling the averages and the matrix. Fix the cost and the item joins the analysis.',
  source:
    'Each item uses the first cost it has: a plate cost a manager set here, then the actual stock cost of this period, then the stock cost over the last 90 days, then the item valuation rate (least reliable).',
};

/** Food cost % outside this band is almost always a costing mistake. */
const isSuspectFoodCost = (pct: number) => pct > 1 || pct < 0.03;

const pct = (v: number, digits = 1) => `${(v * 100).toFixed(digits)}%`;
const num = (v: number) =>
  Number.isInteger(v) ? v.toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 2 });

type SortKey = 'menu_cm' | 'qty' | 'item_cm' | 'food_cost_pct' | 'menu_revenue' | 'item_name';

interface Props {
  report: MenuEngineeringResponse | null;
  selectedGroups: string[];
  onGroupsChange: (groups: string[]) => void;
  onCostSaved: () => void;
  excludeSuspect: boolean;
  onExcludeSuspectChange: (v: boolean) => void;
}

export function MenuEngineeringView({
  report,
  selectedGroups,
  onGroupsChange,
  onCostSaved,
  excludeSuspect,
  onExcludeSuspectChange,
}: Props) {
  const [classFilter, setClassFilter] = useState<MenuClass | null>(null);
  const [query, setQuery] = useState('');
  const [sortKey, setSortKey] = useState<SortKey>('menu_cm');

  const rows = useMemo(() => {
    if (!report) return [];
    const q = query.trim().toLowerCase();
    const filtered = report.items.filter(
      (r) =>
        (!classFilter || r.classification === classFilter) &&
        (!q || r.item_name.toLowerCase().includes(q) || r.item_code.toLowerCase().includes(q))
    );
    const dir = sortKey === 'item_name' || sortKey === 'food_cost_pct' ? 1 : -1;
    return [...filtered].sort((a, b) => {
      const av = a[sortKey];
      const bv = b[sortKey];
      if (typeof av === 'string' && typeof bv === 'string') return av.localeCompare(bv) * dir;
      return ((av as number) - (bv as number)) * dir;
    });
  }, [report, classFilter, query, sortKey]);

  if (!report) return null;
  const t = report.totals;
  const canEdit = report.can_edit_cost === 1 && report.plate_cost_available === 1;

  const revenueByClass = (cls: MenuClass) =>
    report.items.filter((r) => r.classification === cls).reduce((s, r) => s + r.menu_revenue, 0);
  const suspectCount = report.items.filter((r) => isSuspectFoodCost(r.food_cost_pct)).length;

  const toggleGroup = (g: string) =>
    onGroupsChange(
      selectedGroups.includes(g) ? selectedGroups.filter((x) => x !== g) : [...selectedGroups, g]
    );

  return (
    <div className="max-w-7xl mx-auto space-y-5">
      <ReadingGuide />

      {/* Group filter: engineer food and drinks separately. */}
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-medium uppercase tracking-wide text-gray-500 mr-1">
          Analyse
        </span>
        <button
          onClick={() => onGroupsChange([])}
          className={cn(
            'px-3 py-1 rounded-full text-sm border',
            selectedGroups.length === 0
              ? 'bg-blue-600 text-white border-blue-600'
              : 'bg-white text-gray-700 border-gray-300 hover:border-gray-400'
          )}
        >
          All groups
        </button>
        {report.group_options.map((g) => (
          <button
            key={g}
            onClick={() => toggleGroup(g)}
            className={cn(
              'px-3 py-1 rounded-full text-sm border',
              selectedGroups.includes(g)
                ? 'bg-blue-600 text-white border-blue-600'
                : 'bg-white text-gray-700 border-gray-300 hover:border-gray-400'
            )}
          >
            {g}
          </button>
        ))}
      </div>
      <p className="text-xs text-gray-500 -mt-3">
        Items are only compared with the other items in the selection, so analyse food and drinks
        separately for a fair picture.
      </p>

      {/* Totals: the bottom rows of the spreadsheet. */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Stat label="Items analysed" value={num(t.item_count)} />
        <Stat label="Number sold (N)" value={num(t.total_qty)} info={EXPLAIN.sold} />
        <Stat
          label="Menu revenue ex-VAT (J)"
          value={formatCurrency(t.total_revenue)}
          info={EXPLAIN.revenue}
        />
        <Stat label="Menu cost (I)" value={formatCurrency(t.total_cost)} info={EXPLAIN.menuCost} />
        <Stat
          label="Food cost % (K = I / J)"
          value={pct(t.food_cost_pct)}
          tone={t.food_cost_pct > 0.4 ? 'text-red-600' : 'text-gray-900'}
          info={EXPLAIN.foodCostPct}
        />
        <Stat
          label="Menu contribution margin (M)"
          value={formatCurrency(t.total_cm)}
          info={EXPLAIN.menuCm}
        />
        <Stat
          label="Average CM per item sold (O = M / N)"
          value={formatCurrency(t.avg_cm)}
          note="An item's CM at or above this is High"
          info={EXPLAIN.avgCm}
        />
        <Stat
          label="Popularity threshold (Q)"
          value={pct(t.mm_threshold, 2)}
          note={`70% of an even share across ${t.item_count} items`}
          info={EXPLAIN.threshold}
        />
      </div>

      {/* The four quadrants. Rows: popularity. Columns: profit. */}
      <div>
        <div className="flex items-center justify-between mb-2">
          <h3 className="text-sm font-semibold text-gray-700 flex items-center gap-1.5">
            Menu matrix <InfoTip>{EXPLAIN.matrix}</InfoTip>
          </h3>
          {classFilter && (
            <button
              onClick={() => setClassFilter(null)}
              className="text-xs text-blue-600 hover:underline"
            >
              Show all classifications
            </button>
          )}
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {(['Plowhorse', 'Star', 'Dog', 'Puzzle'] as MenuClass[]).map((cls) => {
            const meta = CLASS_META[cls];
            const Icon = meta.icon;
            const items = report.items.filter((r) => r.classification === cls);
            const rev = revenueByClass(cls);
            return (
              <button
                key={cls}
                onClick={() => setClassFilter(classFilter === cls ? null : cls)}
                className={cn(
                  'text-left rounded-lg border p-4 transition-shadow hover:shadow-md',
                  meta.tone,
                  classFilter === cls && 'ring-2 ring-blue-500'
                )}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-2">
                    <Icon className="w-5 h-5 text-gray-700" />
                    <div>
                      <div className="font-semibold text-gray-900">
                        {meta.label}{' '}
                        <span className="text-gray-500 font-normal">({items.length})</span>
                      </div>
                      <div className="text-xs text-gray-600">{meta.axes}</div>
                    </div>
                  </div>
                  <div className="text-right">
                    <div className="text-sm font-semibold text-gray-900">{formatCurrency(rev)}</div>
                    <div className="text-xs text-gray-500">
                      {t.total_revenue ? pct(rev / t.total_revenue, 0) : '0%'} of revenue
                    </div>
                  </div>
                </div>
                <p className="text-xs text-gray-700 mt-2">{meta.hint}</p>
                {items.length > 0 && (
                  <p className="text-xs text-gray-600 mt-2 line-clamp-2">
                    {items
                      .slice(0, 5)
                      .map((r) => r.item_name)
                      .join(', ')}
                    {items.length > 5 ? ` +${items.length - 5} more` : ''}
                  </p>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Where the food cost came from — this decides how far to trust the matrix. */}
      <Card>
        <CardContent className="p-4 space-y-2">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span className="font-medium text-gray-700 flex items-center gap-1">
              Food cost source: <InfoTip>{EXPLAIN.source}</InfoTip>
            </span>
            {(Object.keys(SOURCE_META) as CostSource[])
              .filter((s) => s !== 'none' && report.cost_source_counts[s])
              .map((s) => (
                <span
                  key={s}
                  title={SOURCE_META[s].title}
                  className={cn('px-2 py-0.5 rounded text-xs', SOURCE_META[s].chip)}
                >
                  {SOURCE_META[s].label}: {report.cost_source_counts[s]}
                </span>
              ))}
          </div>
          <p className="text-xs text-gray-500">
            Each item uses the first cost it has, in this order: a plate cost a manager set here, the
            actual stock cost of this period's sales, the actual stock cost over the last 90 days, then
            the item's valuation rate. Recipe BOMs are not used — their quantities on this site don't
            match their units.
            {canEdit && ' Click a food cost to set the correct plate cost.'}
          </p>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <label className="inline-flex items-center gap-2 text-sm text-gray-800 cursor-pointer select-none">
              <button
                type="button"
                role="switch"
                aria-checked={excludeSuspect}
                onClick={() => onExcludeSuspectChange(!excludeSuspect)}
                className={cn(
                  'relative inline-flex h-5 w-9 shrink-0 rounded-full transition-colors',
                  excludeSuspect ? 'bg-blue-600' : 'bg-gray-300'
                )}
              >
                <span
                  className={cn(
                    'absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-transform',
                    excludeSuspect ? 'translate-x-4' : 'translate-x-0.5'
                  )}
                />
              </button>
              Leave out suspect costs
            </label>
            <InfoTip>{EXPLAIN.suspect}</InfoTip>
            {excludeSuspect && report.suspect.length > 0 && (
              <span className="text-xs text-amber-700">
                {report.suspect.length} item{report.suspect.length === 1 ? '' : 's'} set aside (
                {formatCurrency(report.suspect_revenue)} revenue) — listed below the table.
              </span>
            )}
          </div>
          {suspectCount > 0 && (
            <p className="text-xs text-amber-700 flex items-center gap-1">
              <AlertTriangle className="w-3.5 h-3.5" />
              {suspectCount} item{suspectCount === 1 ? ' has' : 's have'} a food cost below 3% or above
              100% of the price and {suspectCount === 1 ? 'is' : 'are'} still counted in the averages.
              They are marked in the table.
            </p>
          )}
        </CardContent>
      </Card>

      {/* The spreadsheet itself. */}
      <Card>
        <CardContent className="p-0">
          <div className="flex flex-wrap items-center gap-3 p-4 border-b border-gray-200">
            <div className="relative">
              <Search className="w-4 h-4 text-gray-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Find an item…"
                className="pl-8 pr-3 py-1.5 text-sm border border-gray-300 rounded-md w-56"
              />
            </div>
            <label className="text-sm text-gray-600 flex items-center gap-2">
              Sort by
              <select
                value={sortKey}
                onChange={(e) => setSortKey(e.target.value as SortKey)}
                className="text-sm border border-gray-300 rounded-md px-2 py-1"
              >
                <option value="menu_cm">Menu CM (high first)</option>
                <option value="qty">Number sold (high first)</option>
                <option value="item_cm">Item CM (high first)</option>
                <option value="menu_revenue">Revenue (high first)</option>
                <option value="food_cost_pct">Food cost % (low first)</option>
                <option value="item_name">Name</option>
              </select>
            </label>
            <span className="text-xs text-gray-500 ml-auto">
              {rows.length} of {report.items.length} items
              {classFilter ? ` · ${CLASS_META[classFilter].label} only` : ''}
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-gray-50 text-xs text-gray-600">
                <tr>
                  <Th left>Menu item</Th>
                  <Th>Sold (B)</Th>
                  <Th info={EXPLAIN.mix}>Mix % (C)</Th>
                  <Th info={EXPLAIN.foodCost}>Food cost (D)</Th>
                  <Th info={EXPLAIN.price}>Price (E)</Th>
                  <Th info={EXPLAIN.itemCm}>Item CM (F)</Th>
                  <Th>Menu cost (G)</Th>
                  <Th>Revenue (H)</Th>
                  <Th info={EXPLAIN.menuCmCol}>Menu CM (L)</Th>
                  <Th>Food cost %</Th>
                  <Th info={EXPLAIN.cmCat}>CM (P)</Th>
                  <Th info={EXPLAIN.mmCat}>MM (R)</Th>
                  <Th left>Class (S)</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {rows.map((r) => (
                  <ItemRow key={r.item_code} row={r} canEdit={canEdit} onCostSaved={onCostSaved} />
                ))}
                {rows.length === 0 && (
                  <tr>
                    <td colSpan={13} className="text-center text-gray-500 py-10">
                      No items match.
                    </td>
                  </tr>
                )}
              </tbody>
              {rows.length > 0 && !classFilter && !query && (
                <tfoot className="bg-gray-50 font-semibold text-gray-900">
                  <tr>
                    <td className="px-3 py-2">Total</td>
                    <Td>{num(t.total_qty)}</Td>
                    <Td>100%</Td>
                    <Td />
                    <Td />
                    <Td />
                    <Td>{formatCurrency(t.total_cost)}</Td>
                    <Td>{formatCurrency(t.total_revenue)}</Td>
                    <Td>{formatCurrency(t.total_cm)}</Td>
                    <Td>{pct(t.food_cost_pct)}</Td>
                    <td colSpan={3} />
                  </tr>
                </tfoot>
              )}
            </table>
          </div>
        </CardContent>
      </Card>

      {report.suspect.length > 0 && (
        <Card>
          <CardContent className="p-4">
            <h3 className="font-semibold text-gray-900 flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-amber-600" />
              Set aside — suspect food cost ({report.suspect.length} items,{' '}
              {formatCurrency(report.suspect_revenue)} revenue)
            </h3>
            <p className="text-xs text-gray-500 mt-1 mb-3">
              Their food cost is below {pct(report.suspect_band[0], 0)} or above{' '}
              {pct(report.suspect_band[1], 0)} of the price, which almost always means the cost is wrong.
              They are not in the totals or the matrix above.
              {canEdit && ' Set the correct plate cost and they join the analysis.'} Turn off “Leave out
              suspect costs” to include them anyway.
            </p>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-gray-50 text-xs text-gray-600">
                  <tr>
                    <Th left>Item</Th>
                    <Th left>Group</Th>
                    <Th>Sold</Th>
                    <Th>Price</Th>
                    <Th>Food cost</Th>
                    <Th>Food cost %</Th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {report.suspect.map((r) => (
                    <tr key={r.item_code}>
                      <td className="px-3 py-2">
                        <div className="text-gray-900">{r.item_name}</div>
                        <div className="text-xs text-gray-500">{r.item_code}</div>
                      </td>
                      <td className="px-3 py-2 text-gray-600">{r.item_group}</td>
                      <Td>{num(r.qty)}</Td>
                      <Td>{formatCurrency(r.selling_price)}</Td>
                      <Td>
                        <div className="flex items-center justify-end gap-1.5">
                          <span
                            title={SOURCE_META[r.cost_source].title}
                            className={cn(
                              'px-1.5 py-0.5 rounded text-[10px]',
                              SOURCE_META[r.cost_source].chip
                            )}
                          >
                            {SOURCE_META[r.cost_source].label}
                          </span>
                          {canEdit ? (
                            <CostEditor
                              itemCode={r.item_code}
                              initial={r.unit_cost}
                              onSaved={onCostSaved}
                              canClear={r.cost_source === 'plate'}
                            />
                          ) : (
                            formatCurrency(r.unit_cost)
                          )}
                        </div>
                      </Td>
                      <Td className="text-amber-700 font-medium">
                        {r.selling_price > 0 ? pct(r.food_cost_pct, 0) : 'no price'}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      )}

      {report.uncosted.length > 0 && (
        <Card>
          <CardContent className="p-4">
            <h3 className="font-semibold text-gray-900 flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-amber-600" />
              Left out — no food cost ({report.uncosted.length} items,{' '}
              {formatCurrency(report.uncosted_revenue)} revenue)
            </h3>
            <p className="text-xs text-gray-500 mt-1 mb-3">
              A zero cost would make these look like the most profitable items on the menu, so they are
              not classified until they have a cost.
              {canEdit && ' Set a plate cost and they join the analysis.'}
            </p>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-gray-50 text-xs text-gray-600">
                  <tr>
                    <Th left>Item</Th>
                    <Th left>Group</Th>
                    <Th>Sold</Th>
                    <Th>Revenue</Th>
                    <Th>Plate cost</Th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {report.uncosted.map((r) => (
                    <tr key={r.item_code}>
                      <td className="px-3 py-2">
                        <div className="text-gray-900">{r.item_name}</div>
                        <div className="text-xs text-gray-500">{r.item_code}</div>
                      </td>
                      <td className="px-3 py-2 text-gray-600">{r.item_group}</td>
                      <Td>{num(r.qty)}</Td>
                      <Td>{formatCurrency(r.revenue)}</Td>
                      <Td>
                        {canEdit ? (
                          <CostEditor itemCode={r.item_code} initial={0} onSaved={onCostSaved} />
                        ) : (
                          <span className="text-gray-400">—</span>
                        )}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function ItemRow({
  row,
  canEdit,
  onCostSaved,
}: {
  row: MenuEngineeringItem;
  canEdit: boolean;
  onCostSaved: () => void;
}) {
  const suspect = isSuspectFoodCost(row.food_cost_pct);
  const meta = CLASS_META[row.classification];
  const src = SOURCE_META[row.cost_source];
  return (
    <tr className="hover:bg-gray-50">
      <td className="px-3 py-2 min-w-[12rem]">
        <div className="text-gray-900">{row.item_name}</div>
        <div className="text-xs text-gray-500">
          {row.item_code} · {row.item_group}
        </div>
      </td>
      <Td>{num(row.qty)}</Td>
      <Td>{pct(row.menu_mix)}</Td>
      <Td>
        <div className="flex items-center justify-end gap-1.5">
          <span title={src.title} className={cn('px-1.5 py-0.5 rounded text-[10px]', src.chip)}>
            {src.label}
          </span>
          {canEdit ? (
            <CostEditor
              itemCode={row.item_code}
              initial={row.unit_cost}
              onSaved={onCostSaved}
              canClear={row.cost_source === 'plate'}
            />
          ) : (
            formatCurrency(row.unit_cost)
          )}
        </div>
      </Td>
      <Td>{formatCurrency(row.selling_price)}</Td>
      <Td className={row.item_cm < 0 ? 'text-red-600' : undefined}>{formatCurrency(row.item_cm)}</Td>
      <Td>{formatCurrency(row.menu_cost)}</Td>
      <Td>{formatCurrency(row.menu_revenue)}</Td>
      <Td className={row.menu_cm < 0 ? 'text-red-600' : undefined}>{formatCurrency(row.menu_cm)}</Td>
      <Td className={suspect ? 'text-amber-700 font-medium' : undefined}>
        <span className="inline-flex items-center gap-1" title={suspect ? 'Check this item’s cost' : undefined}>
          {suspect && <AlertTriangle className="w-3.5 h-3.5" />}
          {pct(row.food_cost_pct, 0)}
        </span>
      </Td>
      <Td>{row.cm_category}</Td>
      <Td>{row.mm_category}</Td>
      <td className="px-3 py-2">
        <span className={cn('px-2 py-0.5 rounded-full text-xs font-medium', meta.chip)}>
          {row.classification}
        </span>
      </td>
    </tr>
  );
}

function CostEditor({
  itemCode,
  initial,
  onSaved,
  canClear = false,
}: {
  itemCode: string;
  initial: number;
  onSaved: () => void;
  canClear?: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState('');
  const [saving, setSaving] = useState(false);

  const save = async (v: number | null) => {
    setSaving(true);
    try {
      await setItemPlateCost(itemCode, v);
      showToast.success(v ? 'Plate cost saved' : 'Plate cost cleared');
      setEditing(false);
      onSaved();
    } catch (err) {
      showToast.error(extractFrappeServerError(err, 'Could not save the plate cost').message);
    } finally {
      setSaving(false);
    }
  };

  if (!editing) {
    return (
      <button
        onClick={() => {
          setValue(initial ? String(Number(initial.toFixed(2))) : '');
          setEditing(true);
        }}
        className="inline-flex items-center gap-1 hover:text-blue-600 group"
        title="Set plate cost"
      >
        {initial ? formatCurrency(initial) : <span className="text-blue-600">Set cost</span>}
        <Pencil className="w-3 h-3 text-gray-400 group-hover:text-blue-600" />
      </button>
    );
  }

  return (
    <span className="inline-flex items-center gap-1">
      <input
        autoFocus
        type="number"
        min={0}
        step="0.01"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && Number(value) > 0) save(Number(value));
          if (e.key === 'Escape') setEditing(false);
        }}
        className="w-20 px-1.5 py-0.5 border border-gray-300 rounded text-right text-sm"
      />
      <button
        disabled={saving || !(Number(value) > 0)}
        onClick={() => save(Number(value))}
        className="p-0.5 text-green-700 disabled:text-gray-300"
        title="Save"
      >
        <Check className="w-4 h-4" />
      </button>
      {canClear && (
        <button
          disabled={saving}
          onClick={() => save(null)}
          className="px-1 text-[10px] text-red-600 hover:underline"
          title="Remove the plate cost and fall back to stock cost"
        >
          Clear
        </button>
      )}
      <button onClick={() => setEditing(false)} className="p-0.5 text-gray-500" title="Cancel">
        <X className="w-4 h-4" />
      </button>
    </span>
  );
}

function Stat({
  label,
  value,
  note,
  info,
  tone = 'text-gray-900',
}: {
  label: string;
  value: string;
  note?: string;
  info?: string;
  tone?: string;
}) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-xs font-medium text-gray-500 flex items-start gap-1">
          <span>{label}</span>
          {info && <InfoTip>{info}</InfoTip>}
        </p>
        <p className={cn('text-xl font-bold mt-1', tone)}>{value}</p>
        {note && <p className="text-[11px] text-gray-500 mt-0.5">{note}</p>}
      </CardContent>
    </Card>
  );
}

function Th({
  children,
  left = false,
  info,
}: {
  children: ReactNode;
  left?: boolean;
  info?: string;
}) {
  return (
    <th className={cn('px-3 py-2 font-medium whitespace-nowrap', left ? 'text-left' : 'text-right')}>
      {info ? (
        <span className="inline-flex items-center gap-1">
          {children}
          <InfoTip>{info}</InfoTip>
        </span>
      ) : (
        children
      )}
    </th>
  );
}

/**
 * Small (i) explainer. Opens on hover (desktop) and on tap (tablets have no
 * hover). The bubble is position:fixed so the table's horizontal scroller
 * can't clip it; it closes on scroll, resize or a tap elsewhere.
 * A span with role="button", not a <button>, because it sits inside the
 * quadrant cards, which are buttons themselves.
 */
function InfoTip({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [pos, setPos] = useState<{ left: number; top?: number; bottom?: number } | null>(null);
  const [pinned, setPinned] = useState(false);

  const place = () => {
    const el = ref.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const width = 288;
    const left = Math.min(Math.max(8, r.left + r.width / 2 - width / 2), window.innerWidth - width - 8);
    setPos(
      r.bottom > window.innerHeight * 0.6
        ? { left, bottom: window.innerHeight - r.top + 6 }
        : { left, top: r.bottom + 6 }
    );
  };
  const close = () => {
    setPos(null);
    setPinned(false);
  };

  useEffect(() => {
    if (!pos) return;
    const onDown = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) close();
    };
    window.addEventListener('scroll', close, true);
    window.addEventListener('resize', close);
    document.addEventListener('pointerdown', onDown);
    return () => {
      window.removeEventListener('scroll', close, true);
      window.removeEventListener('resize', close);
      document.removeEventListener('pointerdown', onDown);
    };
  }, [pos]);

  return (
    <span
      ref={ref}
      role="button"
      tabIndex={0}
      aria-label="What does this mean?"
      className="inline-flex shrink-0 cursor-help text-gray-400 hover:text-blue-600 focus:text-blue-600 outline-none normal-case font-normal"
      onMouseEnter={() => !pinned && place()}
      onMouseLeave={() => !pinned && setPos(null)}
      onFocus={place}
      onBlur={close}
      onClick={(e) => {
        e.stopPropagation();
        e.preventDefault();
        if (pinned) close();
        else {
          place();
          setPinned(true);
        }
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') close();
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          e.stopPropagation();
          if (pos) close();
          else place();
        }
      }}
    >
      <Info className="w-3.5 h-3.5" />
      {pos && (
        <span
          role="tooltip"
          style={{ position: 'fixed', left: pos.left, top: pos.top, bottom: pos.bottom, width: 288 }}
          className="z-50 rounded-md bg-gray-900 px-3 py-2 text-xs leading-relaxed text-white shadow-lg text-left whitespace-normal"
        >
          {children}
        </span>
      )}
    </span>
  );
}

const GUIDE_KEY = 'ury_menu_engineering_guide_open';

/**
 * "How to read this report". Open the first time, then remembers whether the
 * user collapsed it, so regulars aren't made to scroll past it every time.
 */
function ReadingGuide() {
  const [open, setOpen] = useState(() => localStorage.getItem(GUIDE_KEY) !== '0');
  const toggle = () => {
    localStorage.setItem(GUIDE_KEY, open ? '0' : '1');
    setOpen(!open);
  };
  return (
    <Card>
      <CardContent className="p-0">
        <button
          onClick={toggle}
          className="w-full flex items-center gap-2 px-4 py-3 text-left text-sm font-semibold text-gray-800"
        >
          <BookOpen className="w-4 h-4 text-blue-600" />
          How to read this report
          {open ? (
            <ChevronDown className="w-4 h-4 ml-auto text-gray-500" />
          ) : (
            <ChevronRight className="w-4 h-4 ml-auto text-gray-500" />
          )}
        </button>
        {open && (
          <div className="px-4 pb-4 grid gap-4 md:grid-cols-2 text-sm text-gray-700">
            <div className="space-y-2">
              <p>
                Menu engineering asks two questions about every item:{' '}
                <b>Is it popular?</b> and <b>Does it make good money per plate?</b> The answers put each
                item in one of four boxes, so you know what to keep, push, reprice or drop.
              </p>
              <p>
                <b>Contribution margin (CM)</b> is the price minus the food cost: what one plate earns
                before staff and rent. An item is <b>high profit</b> when its CM is at least the{' '}
                <b>average CM per plate</b>.
              </p>
              <p>
                An item is <b>popular</b> when it sells at least <b>70% of an even share</b>. With 50
                items an even share is 2% of portions sold, so the line is 1.4%.
              </p>
              <p className="text-xs text-gray-500">
                Tip: tap the <Info className="w-3 h-3 inline -mt-0.5" /> next to any number for what it
                means.
              </p>
            </div>
            <div className="space-y-2">
              <ul className="space-y-1.5">
                {(['Star', 'Plowhorse', 'Puzzle', 'Dog'] as MenuClass[]).map((c) => {
                  const m = CLASS_META[c];
                  const Icon = m.icon;
                  return (
                    <li key={c} className="flex gap-2">
                      <Icon className="w-4 h-4 mt-0.5 text-gray-600 shrink-0" />
                      <span>
                        <b>{m.label}</b> <span className="text-gray-500">({m.axes})</span> — {m.hint}
                      </span>
                    </li>
                  );
                })}
              </ul>
              <p className="text-xs text-gray-500">
                The result is only as good as the food costs. Check the coloured tag on each cost, look
                at what is set aside below the table, and compare food with food and drinks with drinks
                using the group buttons. A month or more of sales gives a steadier picture than a few
                days.
              </p>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function Td({ children, className }: { children?: ReactNode; className?: string }) {
  return <td className={cn('px-3 py-2 text-right whitespace-nowrap', className)}>{children}</td>;
}

const esc = (s: unknown) =>
  String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

/** Print / Save-as-PDF, same print-window approach as the other reports. */
export function printMenuEngineeringReport(report: MenuEngineeringResponse) {
  const t = report.totals;
  const w = window.open('', '_blank');
  if (!w) {
    showToast.error('Allow pop-ups to print the report');
    return;
  }
  const fc = (v: number) => esc(formatCurrency(v));
  const rows = report.items
    .map(
      (r, i) => `<tr>
        <td>${i + 1}</td><td class="l">${esc(r.item_name)}</td>
        <td>${num(r.qty)}</td><td>${pct(r.menu_mix)}</td>
        <td>${fc(r.unit_cost)} <small>${esc(SOURCE_META[r.cost_source].label)}</small></td>
        <td>${fc(r.selling_price)}</td><td>${fc(r.item_cm)}</td>
        <td>${fc(r.menu_cost)}</td><td>${fc(r.menu_revenue)}</td><td>${fc(r.menu_cm)}</td>
        <td>${r.cm_category}</td><td>${r.mm_category}</td><td class="l"><b>${r.classification}</b></td>
      </tr>`
    )
    .join('');
  const counts = (['Star', 'Plowhorse', 'Puzzle', 'Dog'] as MenuClass[])
    .map((c) => `${CLASS_META[c].label}: ${t.classification_counts[c] ?? 0}`)
    .join(' &nbsp;·&nbsp; ');
  const scope = report.item_groups.length ? report.item_groups.join(', ') : 'All item groups';
  w.document.write(`<!DOCTYPE html><html><head><title>Menu Engineering</title>
  <style>
    body{font-family:Arial,sans-serif;font-size:11px;color:#111;margin:16px}
    h1{font-size:18px;margin:0}.sub{color:#555;margin:2px 0 10px}
    table{width:100%;border-collapse:collapse;margin-top:8px}
    th,td{border:1px solid #ccc;padding:4px 6px;text-align:right}
    th{background:#f2f2f2}.l{text-align:left}small{color:#777}
    tfoot td{font-weight:bold;background:#fafafa}
    .k{display:flex;gap:18px;flex-wrap:wrap;margin:6px 0}
  </style></head><body>
  <h1>Menu Engineering</h1>
  <div class="sub">${esc(report.branch)} · ${esc(report.from_date)} to ${esc(report.to_date)} · ${esc(scope)}</div>
  <div class="k">
    <span>Items: <b>${t.item_count}</b></span>
    <span>Sold (N): <b>${num(t.total_qty)}</b></span>
    <span>Food cost % (K): <b>${pct(t.food_cost_pct)}</b></span>
    <span>Avg CM (O): <b>${fc(t.avg_cm)}</b></span>
    <span>Popularity threshold (Q): <b>${pct(t.mm_threshold, 2)}</b></span>
  </div>
  <div>${counts}</div>
  <table><thead><tr>
    <th>#</th><th class="l">Menu item</th><th>Sold (B)</th><th>Mix % (C)</th><th>Food cost (D)</th>
    <th>Price (E)</th><th>Item CM (F)</th><th>Menu cost (G)</th><th>Revenue (H)</th><th>Menu CM (L)</th>
    <th>CM (P)</th><th>MM (R)</th><th class="l">Class (S)</th>
  </tr></thead><tbody>${rows}</tbody>
  <tfoot><tr><td></td><td class="l">Total</td><td>${num(t.total_qty)}</td><td></td><td></td><td></td><td></td>
    <td>${fc(t.total_cost)}</td><td>${fc(t.total_revenue)}</td><td>${fc(t.total_cm)}</td><td colspan="3"></td></tr></tfoot>
  </table>
  ${
    report.uncosted.length
      ? `<p><b>Not classified (no food cost):</b> ${report.uncosted.map((r) => esc(r.item_name)).join(', ')}</p>`
      : ''
  }
  ${
    report.suspect.length
      ? `<p><b>Set aside (suspect food cost, under ${pct(report.suspect_band[0], 0)} or over ${pct(report.suspect_band[1], 0)} of price):</b> ${report.suspect.map((r) => esc(r.item_name)).join(', ')}</p>`
      : ''
  }
  <p class="sub">Prices and revenue exclude VAT. Food cost source per item: Plate (set by a manager),
  Actual / Recent (stock ledger), Valuation (item valuation rate).</p>
  <script>window.onload=function(){window.print();window.onafterprint=function(){window.close()}}</script>
  </body></html>`);
  w.document.close();
}
