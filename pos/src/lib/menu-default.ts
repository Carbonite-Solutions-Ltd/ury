/**
 * Which menu Settings -> Menu & Prices opens on (2026-12-21).
 *
 * The menu of the branch the user is trading on right now, so a manager on
 * the Sitout till lands on Sitout's prices, not whichever menu sorts first.
 * Order of preference within that branch: the restaurant's ACTIVE menu (what
 * the POS actually loads), then an enabled menu, then any. A branch with no
 * menu - or no known branch - falls back to the first menu, as before.
 *
 * Pure and dependency-free so it can be unit-tested without a DOM.
 */
export interface DefaultableMenu {
  name: string;
  branch?: string | null;
  enabled?: number;
  is_active_menu?: number;
}

export function pickDefaultMenu(
  menus: ReadonlyArray<DefaultableMenu> | null | undefined,
  branch: string | null | undefined
): string {
  const list = menus ?? [];
  if (!list.length) return '';
  const mine = branch ? list.filter((m) => m.branch === branch) : [];
  const best =
    mine.find((m) => m.is_active_menu) ||
    mine.find((m) => m.enabled) ||
    mine[0] ||
    list[0];
  return best.name;
}
