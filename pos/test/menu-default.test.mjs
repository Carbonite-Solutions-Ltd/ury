// Settings -> Menu & Prices opens on the current branch's menu (2026-12-21).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { transformSync } from 'esbuild';

const src = readFileSync(new URL('../src/lib/menu-default.ts', import.meta.url), 'utf8');
const { code } = transformSync(src, { loader: 'ts', format: 'esm' });
const { pickDefaultMenu } = await import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`);

const M = (name, branch, extra = {}) => ({ name, branch, enabled: 1, ...extra });
const MENUS = [
  M('Airport Menu', 'Airport', { is_active_menu: 1 }),
  M('Sitout Menu', 'Sitout', { is_active_menu: 1 }),
];

test('opens on the current branch menu, not the first in the list', () => {
  assert.equal(pickDefaultMenu(MENUS, 'Sitout'), 'Sitout Menu');
  assert.equal(pickDefaultMenu(MENUS, 'Airport'), 'Airport Menu');
});

test("prefers the branch's active menu over its other menus", () => {
  const menus = [
    M('Sitout Breakfast', 'Sitout'),
    M('Sitout Room Service', 'Sitout'),
    M('Sitout Menu', 'Sitout', { is_active_menu: 1 }),
  ];
  assert.equal(pickDefaultMenu(menus, 'Sitout'), 'Sitout Menu');
});

test('no active menu on the branch: an enabled one, then any', () => {
  assert.equal(
    pickDefaultMenu([M('Old', 'Sitout', { enabled: 0 }), M('New', 'Sitout')], 'Sitout'),
    'New'
  );
  assert.equal(pickDefaultMenu([M('Old', 'Sitout', { enabled: 0 })], 'Sitout'), 'Old');
});

test('branch with no menu, or no branch known, falls back to the first', () => {
  assert.equal(pickDefaultMenu(MENUS, 'Nowhere'), 'Airport Menu');
  assert.equal(pickDefaultMenu(MENUS, null), 'Airport Menu');
  assert.equal(pickDefaultMenu(MENUS, undefined), 'Airport Menu');
});

test('another branch active menu never wins over this branch', () => {
  assert.equal(
    pickDefaultMenu([M('Airport Menu', 'Airport', { is_active_menu: 1 }), M('Sitout Menu', 'Sitout')], 'Sitout'),
    'Sitout Menu'
  );
});

test('empty and missing list give no selection', () => {
  assert.equal(pickDefaultMenu([], 'Sitout'), '');
  assert.equal(pickDefaultMenu(null, 'Sitout'), '');
});
