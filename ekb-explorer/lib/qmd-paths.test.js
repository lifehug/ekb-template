const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { normalizeQmdResultPath, qmdResultPage } = require('./qmd-paths');

const kbRoot = '/app';

function levelForPath(relPath) {
  const match = relPath.match(/^teams\/([^/]+)\//);
  if (!match) return 'general';
  return { cfo: 'finance', ceo: 'executive', ai: 'ai' }[match[1]] || 'general';
}

const pageIndexByPath = new Map([
  ['wiki/entities/companies/canton.md', {
    id: 'canton',
    path: 'wiki/entities/companies/canton.md',
    title: 'Canton Public',
    type: 'company',
  }],
  ['teams/cfo/wiki/entities/companies/canton.md', {
    id: 'canton',
    path: 'teams/cfo/wiki/entities/companies/canton.md',
    title: 'Canton Finance',
    type: 'company',
  }],
]);

test('resolves private collection-relative QMD paths to their team tier path', () => {
  const hit = qmdResultPage(
    { file: 'qmd://ekb-finance/wiki/entities/companies/canton.md' },
    { kbRoot, pageIndexByPath, levelForPath }
  );

  assert.equal(hit.relPath, 'teams/cfo/wiki/entities/companies/canton.md');
  assert.equal(hit.title, 'Canton Finance');
  assert.equal(hit.level, 'finance');
});

test('resolves general collection-relative wiki paths without confusing same-basename private pages', () => {
  const hit = qmdResultPage(
    { file: 'qmd://ekb-general/entities/companies/canton.md' },
    { kbRoot, pageIndexByPath, levelForPath }
  );

  assert.equal(hit.relPath, 'wiki/entities/companies/canton.md');
  assert.equal(hit.title, 'Canton Public');
  assert.equal(hit.level, 'general');
});

test('normalizes absolute paths inside the KB root', () => {
  assert.equal(
    normalizeQmdResultPath({ file: 'file:///app/teams/cfo/wiki/entities/companies/canton.md' }, kbRoot),
    'teams/cfo/wiki/entities/companies/canton.md'
  );
});

test('rejects QMD paths outside the KB root', () => {
  assert.equal(normalizeQmdResultPath({ file: 'file:///etc/passwd' }, kbRoot), null);
  assert.equal(normalizeQmdResultPath({ file: 'qmd://ekb-finance/../../wiki/public.md' }, kbRoot), null);
});

test('derives collection roots for added teams from access config', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'ekb-qmd-'));
  fs.mkdirSync(path.join(root, 'config'));
  fs.writeFileSync(path.join(root, 'config/access.json'), JSON.stringify({
    _team_tiers: { partnerships: 'marketing' },
  }));

  assert.equal(
    normalizeQmdResultPath({ file: 'qmd://kb-partnerships/docs/research/foo.md' }, root),
    'teams/partnerships/docs/research/foo.md'
  );
});

test('derives collection roots for unlisted team directories', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'ekb-qmd-'));
  fs.mkdirSync(path.join(root, 'config'), { recursive: true });
  fs.mkdirSync(path.join(root, 'teams', 'sales'), { recursive: true });
  fs.writeFileSync(path.join(root, 'config/access.json'), JSON.stringify({ _team_tiers: {} }));

  assert.equal(
    normalizeQmdResultPath({ file: 'qmd://ekb-sales/docs/notes/foo.md' }, root),
    'teams/sales/docs/notes/foo.md'
  );
});
