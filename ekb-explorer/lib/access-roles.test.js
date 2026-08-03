const test = require('node:test');
const assert = require('node:assert/strict');

const {
  accessRoleDefinitions,
  configuredAccessLevelNames,
  configuredGrantLevelNames,
  expandAccessLevels,
  sanitizeAccessLevels,
  sanitizeGrantLevels,
} = require('./access-roles');

test('keeps internal content levels for path filtering', () => {
  assert.deepEqual(
    configuredAccessLevelNames({}),
    ['general', 'finance', 'tech', 'marketing', 'executive', 'ai']
  );
});

test('discovers newly configured internal content levels from access config', () => {
  const levels = configuredAccessLevelNames({
    _levels: {
      partnerships: 'Partner team private notes',
    },
    _team_tiers: {
      _comment: 'Directory → tier map',
      partnerships: 'partnerships',
      research: 'research',
    },
    _path_tiers: {
      _comment: 'Path override map',
      'teams/legal-open/': 'legal-review',
    },
  });

  assert.deepEqual(levels, [
    'general',
    'finance',
    'tech',
    'marketing',
    'executive',
    'ai',
    'partnerships',
    'research',
    'legal-review',
  ]);
});

test('dashboard exposes only general and executive grants', () => {
  const roles = accessRoleDefinitions({
    _levels: {
      ai: 'AI synthesis',
      executive: 'Private access',
      partnerships: 'Partner team private notes',
    },
  });

  assert.deepEqual(roles.map(role => role.level), ['general', 'executive']);
  assert.equal(roles.find(role => role.level === 'general').grantable, false);
  assert.equal(roles.find(role => role.level === 'executive').grantable, true);
  assert.equal(roles.find(role => role.level === 'executive').description, 'Private access');
});

test('sanitizes internal content levels against dynamic names', () => {
  assert.deepEqual(
    sanitizeAccessLevels(['general', 'partnerships', 'bogus', 'partnerships'], ['general', 'partnerships']),
    ['general', 'partnerships']
  );
});

test('collapses legacy restricted grants to executive', () => {
  assert.deepEqual(
    sanitizeGrantLevels(
      ['general', 'finance', 'ai', 'bogus'],
      ['general', 'finance', 'tech', 'marketing', 'executive', 'ai'],
      configuredGrantLevelNames({})
    ),
    ['general', 'executive']
  );
});

test('executive grant expands to all internal content levels', () => {
  assert.deepEqual(
    expandAccessLevels(['general', 'executive'], ['general', 'finance', 'executive', 'ai']),
    ['general', 'finance', 'tech', 'marketing', 'executive', 'ai']
  );
  assert.deepEqual(
    expandAccessLevels(['general'], ['general', 'finance', 'executive', 'ai']),
    ['general']
  );
});
