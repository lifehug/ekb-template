const path = require('path');
const fs = require('fs');

const COLLECTION_ROOT_FOR_NAME = {
  'ekb-general': '',
  'ekb-finance': 'teams/cfo',
  'ekb-tech': 'teams/cto',
  'ekb-marketing': 'teams/cmo',
  'ekb-executive': 'teams/ceo',
  'ekb-ai': 'teams/ai',
  'ekb-wiki': 'wiki',
  'ekb-shared': 'shared',
  'ekb-cfo': 'teams/cfo',
  'ekb-cto': 'teams/cto',
  'ekb-cmo': 'teams/cmo',
  'ekb-ceo': 'teams/ceo',
  'ekb-sales': 'teams/sales',
  'kb-shared': 'shared',
  'kb-cfo': 'teams/cfo',
  'kb-cto': 'teams/cto',
  'kb-cmo': 'teams/cmo',
  'kb-ceo': 'teams/ceo',
  'kb-sales': 'teams/sales',
};

const FALLBACK_TEAM_TIERS = {
  cfo: 'finance',
  cto: 'tech',
  cmo: 'marketing',
  ceo: 'executive',
  ai: 'ai',
};

function loadTeamTiers(kbRoot) {
  try {
    const cfg = JSON.parse(fs.readFileSync(path.join(kbRoot, 'config/access.json'), 'utf8'));
    return { ...FALLBACK_TEAM_TIERS, ...(cfg._team_tiers || {}) };
  } catch {
    return { ...FALLBACK_TEAM_TIERS };
  }
}

function collectionRootForName(collection, kbRoot) {
  if (!collection) return null;
  if (Object.prototype.hasOwnProperty.call(COLLECTION_ROOT_FOR_NAME, collection)) {
    return COLLECTION_ROOT_FOR_NAME[collection];
  }

  const m = String(collection).match(/^(?:ekb|kb)-(.+)$/);
  if (!m) return null;
  const key = m[1];
  if (key === 'general') return '';
  if (key === 'shared') return 'shared';
  if (key === 'wiki') return 'wiki';
  if (fs.existsSync(path.join(kbRoot, 'teams', key))) return `teams/${key}`;

  const tiers = loadTeamTiers(kbRoot);
  if (Object.prototype.hasOwnProperty.call(tiers, key)) return `teams/${key}`;
  const teamForTier = Object.entries(tiers).find(([, tier]) => tier === key);
  return teamForTier ? `teams/${teamForTier[0]}` : null;
}

function decodePathComponent(value) {
  try { return decodeURIComponent(value); }
  catch { return value; }
}

function normalizeQmdResultPath(result, kbRoot) {
  const rawValue = result && (result.path || result.file || result.source || '');
  if (!rawValue) return null;

  let raw = String(rawValue).trim();
  let collection = null;

  const qmdUri = raw.match(/^qmd:\/\/([^/]+)\/(.+)$/);
  if (qmdUri) {
    collection = qmdUri[1];
    raw = qmdUri[2];
  }

  raw = decodePathComponent(raw.replace(/^file:\/\//, ''))
    .replace(/\\/g, '/')
    .replace(/^\.\/+/, '');

  const fragmentIndex = raw.indexOf('#');
  if (fragmentIndex >= 0) raw = raw.slice(0, fragmentIndex);
  const queryIndex = raw.indexOf('?');
  if (queryIndex >= 0) raw = raw.slice(0, queryIndex);

  let relPath;
  if (path.isAbsolute(raw)) {
    const root = path.resolve(kbRoot);
    const abs = path.resolve(raw);
    const relative = path.relative(root, abs);
    if (!relative || relative.startsWith('..') || path.isAbsolute(relative)) return null;
    relPath = relative.split(path.sep).join('/');
  } else {
    relPath = path.posix.normalize(raw);
    if (relPath === '.' || relPath === '..' || relPath.startsWith('../') || path.posix.isAbsolute(relPath)) {
      return null;
    }

    const collectionRoot = collectionRootForName(collection, kbRoot);
    if (collectionRoot && !relPath.startsWith(`${collectionRoot}/`) && !relPath.startsWith('teams/')) {
      relPath = `${collectionRoot}/${relPath}`;
    }
  }

  return relPath;
}

function qmdResultPage(result, { kbRoot, pageIndexByPath, levelForPath }) {
  let relPath = normalizeQmdResultPath(result, kbRoot);
  if (!relPath) return null;

  let page = pageIndexByPath.get(relPath) || null;
  if (!page && !relPath.startsWith('teams/')) {
    page = pageIndexByPath.get(`wiki/${relPath}`) || pageIndexByPath.get(`shared/${relPath}`) || null;
    if (page) relPath = page.path;
  }

  const filename = path.basename(relPath, '.md');
  return {
    relPath,
    page,
    id: page ? page.id : filename,
    title: page ? page.title : (result.title || filename.replace(/-/g, ' ')),
    type: page ? page.type : 'document',
    level: levelForPath(relPath),
  };
}

module.exports = {
  COLLECTION_ROOT_FOR_NAME,
  collectionRootForName,
  normalizeQmdResultPath,
  qmdResultPage,
};
