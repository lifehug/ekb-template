const DEFAULT_ACCESS_LEVEL = 'general';
const EXECUTIVE_ACCESS_LEVEL = 'executive';

const FALLBACK_CONTENT_LEVELS = [
  DEFAULT_ACCESS_LEVEL,
  'finance',
  'tech',
  'marketing',
  EXECUTIVE_ACCESS_LEVEL,
  'ai',
];

const FALLBACK_GRANT_LEVELS = [
  DEFAULT_ACCESS_LEVEL,
  EXECUTIVE_ACCESS_LEVEL,
];

function addLevel(levels, seen, value) {
  if (typeof value !== 'string') return;
  const level = value.trim();
  if (!/^[a-z][a-z0-9_-]*$/.test(level) || seen.has(level)) return;
  seen.add(level);
  levels.push(level);
}

function configuredAccessLevelNames(config = {}) {
  const levels = [];
  const seen = new Set();

  for (const level of FALLBACK_CONTENT_LEVELS) addLevel(levels, seen, level);

  if (config && typeof config._levels === 'object' && config._levels) {
    for (const level of Object.keys(config._levels)) addLevel(levels, seen, level);
  }

  if (config && typeof config._team_tiers === 'object' && config._team_tiers) {
    for (const [team, level] of Object.entries(config._team_tiers)) {
      if (team.startsWith('_')) continue;
      addLevel(levels, seen, level);
    }
  }

  if (config && typeof config._path_tiers === 'object' && config._path_tiers) {
    for (const [prefix, level] of Object.entries(config._path_tiers)) {
      if (prefix.startsWith('_')) continue;
      addLevel(levels, seen, level);
    }
  }

  if (Array.isArray(config?._default)) {
    for (const level of config._default) addLevel(levels, seen, level);
  }

  if (config && typeof config.users === 'object' && config.users) {
    for (const userLevels of Object.values(config.users)) {
      if (!Array.isArray(userLevels)) continue;
      for (const level of userLevels) addLevel(levels, seen, level);
    }
  }

  return levels.length ? levels : [DEFAULT_ACCESS_LEVEL];
}

function configuredGrantLevelNames(config = {}) {
  const levels = [];
  const seen = new Set();
  for (const level of FALLBACK_GRANT_LEVELS) addLevel(levels, seen, level);

  if (Array.isArray(config?._grant_levels)) {
    for (const level of config._grant_levels) addLevel(levels, seen, level);
  }

  if (!seen.has(DEFAULT_ACCESS_LEVEL)) levels.unshift(DEFAULT_ACCESS_LEVEL);
  if (!seen.has(EXECUTIVE_ACCESS_LEVEL)) levels.push(EXECUTIVE_ACCESS_LEVEL);
  return levels;
}

function labelForLevel(level) {
  if (level === 'ai') return 'AI';
  return level
    .replace(/[-_]/g, ' ')
    .replace(/\b\w/g, letter => letter.toUpperCase());
}

function accessRoleDefinitions(config = {}) {
  const descriptions = (config && typeof config._levels === 'object' && config._levels) ? config._levels : {};
  return configuredGrantLevelNames(config).map((level, index) => ({
    level,
    label: labelForLevel(level),
    description: level === EXECUTIVE_ACCESS_LEVEL
      ? (
        typeof descriptions[level] === 'string'
          ? descriptions[level]
          : 'Access to all non-general private content tiers.'
      )
      : (typeof descriptions[level] === 'string' ? descriptions[level] : ''),
    order: index,
    grantable: level !== DEFAULT_ACCESS_LEVEL,
  }));
}

function sanitizeAccessLevels(raw, validLevels) {
  if (!Array.isArray(raw)) return [DEFAULT_ACCESS_LEVEL];
  const valid = new Set(validLevels || FALLBACK_CONTENT_LEVELS);
  const cleaned = [];
  const seen = new Set();

  for (const value of raw) {
    if (typeof value !== 'string') continue;
    const level = value.trim();
    if (!valid.has(level) || seen.has(level)) continue;
    seen.add(level);
    cleaned.push(level);
  }

  return cleaned.length ? cleaned : [DEFAULT_ACCESS_LEVEL];
}

function sanitizeGrantLevels(raw, contentLevels, grantLevels) {
  if (!Array.isArray(raw)) return [DEFAULT_ACCESS_LEVEL];
  const content = new Set(contentLevels || FALLBACK_CONTENT_LEVELS);
  const grants = new Set(grantLevels || FALLBACK_GRANT_LEVELS);
  const cleaned = [];
  const seen = new Set();
  let sawRestrictedContentLevel = false;

  for (const value of raw) {
    if (typeof value !== 'string') continue;
    const level = value.trim();
    if (level === DEFAULT_ACCESS_LEVEL && !seen.has(DEFAULT_ACCESS_LEVEL)) {
      seen.add(DEFAULT_ACCESS_LEVEL);
      cleaned.push(DEFAULT_ACCESS_LEVEL);
      continue;
    }
    if (level === EXECUTIVE_ACCESS_LEVEL || (content.has(level) && level !== DEFAULT_ACCESS_LEVEL)) {
      sawRestrictedContentLevel = true;
      continue;
    }
    if (grants.has(level) && !seen.has(level)) {
      seen.add(level);
      cleaned.push(level);
    }
  }

  if (sawRestrictedContentLevel && !seen.has(EXECUTIVE_ACCESS_LEVEL)) {
    seen.add(EXECUTIVE_ACCESS_LEVEL);
    cleaned.push(EXECUTIVE_ACCESS_LEVEL);
  }
  if (!seen.has(DEFAULT_ACCESS_LEVEL)) cleaned.unshift(DEFAULT_ACCESS_LEVEL);
  return cleaned;
}

function expandAccessLevels(grantLevels, contentLevels) {
  const grants = sanitizeGrantLevels(grantLevels, contentLevels);
  const content = configuredAccessLevelNames({ _levels: Object.fromEntries((contentLevels || FALLBACK_CONTENT_LEVELS).map(level => [level, ''])) });
  if (!grants.includes(EXECUTIVE_ACCESS_LEVEL)) return [DEFAULT_ACCESS_LEVEL];

  const expanded = [];
  const seen = new Set();
  for (const level of content) addLevel(expanded, seen, level);
  if (!seen.has(DEFAULT_ACCESS_LEVEL)) expanded.unshift(DEFAULT_ACCESS_LEVEL);
  return expanded;
}

module.exports = {
  DEFAULT_ACCESS_LEVEL,
  EXECUTIVE_ACCESS_LEVEL,
  FALLBACK_CONTENT_LEVELS,
  FALLBACK_ACCESS_LEVELS: FALLBACK_CONTENT_LEVELS,
  accessRoleDefinitions,
  configuredAccessLevelNames,
  configuredGrantLevelNames,
  expandAccessLevels,
  sanitizeAccessLevels,
  sanitizeGrantLevels,
};
