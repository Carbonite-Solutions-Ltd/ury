import { useMemo, useState, type ReactNode } from 'react';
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
}

export function MenuEngineeringView({ report, selectedGroups, onGroupsChange, onCostSaved }: Props) {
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
        <Stat label="Number sold (N)" value={num(t.total_qty)} />
        <Stat label="Menu revenue ex-VAT (J)" value={formatCurrency(t.total_revenue)} />
        <Stat label="Menu cost (I)" value={formatCurrency(t.total_cost)} />
        <Stat
          label="Food cost % (K = I / J)"
          value={pct(t.food_cost_pct)}
          tone={t.food_cost_pct > 0.4 ? 'text-red-600' : 'text-gray-900'}
        />
        <Stat label="Menu contribution margin (M)" value={formatCurrency(t.total_cm)} />
        <Stat
          label="Average CM per item sold (O = M / N)"
          value={formatCurrency(t.avg_cm)}
          note="An item's CM at or above this is High"
        />
        <Stat
          label="Popularity threshold (Q)"
          value={pct(t.mm_threshold, 2)}
          note={`70% of an even share across ${t.item_count} items`}
        />
      </div>

      {/* The four quadrants. Rows: popularity. Columns: profit. */}
      <div>
        <div className="flex items-center justify-between mb-2">
          <h3 className="text-sm font-semibold text-gray-700">Menu matrix</h3>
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
            <span className="font-medium text-gray-700">Food cost source:</span>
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
          {suspectCount > 0 && (
            <p className="text-xs text-amber-700 flex items-center gap-1">
              <AlertTriangle className="w-3.5 h-3.5" />
              {suspectCount} item{suspectCount === 1 ? ' has' : 's have'} a food cost below 3% or above
              100% of the price — almost certainly a wrong cost. They are marked in the table.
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
                  <Th>Mix % (C)</Th>
                  <Th>Food cost (D)</Th>
                  <Th>Price (E)</Th>
                  <Th>Item CM (F)</Th>
                  <Th>Menu cost (G)</Th>
                  <Th>Revenue (H)</Th>
                  <Th>Menu CM (L)</Th>
                  <Th>Food cost %</Th>
                  <Th>CM (P)</Th>
                  <Th>MM (R)</Th>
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
  tone = 'text-gray-900',
}: {
  label: string;
  value: string;
  note?: string;
  tone?: string;
}) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-xs font-medium text-gray-500">{label}</p>
        <p className={cn('text-xl font-bold mt-1', tone)}>{value}</p>
        {note && <p className="text-[11px] text-gray-500 mt-0.5">{note}</p>}
      </CardContent>
    </Card>
  );
}

function Th({ children, left = false }: { children: ReactNode; left?: boolean }) {
  return (
    <th className={cn('px-3 py-2 font-medium whitespace-nowrap', left ? 'text-left' : 'text-right')}>
      {children}
    </th>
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
  <p class="sub">Prices and revenue exclude VAT. Food cost source per item: Plate (set by a manager),
  Actual / Recent (stock ledger), Valuation (item valuation rate).</p>
  <script>window.onload=function(){window.print();window.onafterprint=function(){window.close()}}</script>
  </body></html>`);
  w.document.close();
}
