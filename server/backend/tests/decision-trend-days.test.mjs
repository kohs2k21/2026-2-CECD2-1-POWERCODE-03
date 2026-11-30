// GET /api/operations/decision-trend 기간 검사(DB 없음): 기본 3일, 1~90일, 그 밖 null(400 invalid_days).
import test from 'node:test';
import assert from 'node:assert/strict';
import { DECISION_TREND_DEFAULT_DAYS, DECISION_TREND_MAX_DAYS, parseTrendDays } from '../dist/services/decisionTrendDays.js';

test('decision-trend days: default, bounds, format', () => {
  assert.equal(DECISION_TREND_DEFAULT_DAYS, 3);
  assert.equal(DECISION_TREND_MAX_DAYS, 90);
  assert.equal(parseTrendDays(undefined), 3);
  for (const [value, days] of [['1', 1], ['14', 14], ['15', 15], ['30', 30], ['90', 90]]) assert.equal(parseTrendDays(value), days, value);
  for (const value of ['0', '91', '100', '07', '-1', '1.5', '', ' 3', '3a', 'abc']) assert.equal(parseTrendDays(value), null, JSON.stringify(value));
  assert.equal(parseTrendDays(['3']), null, 'repeated query key');
  assert.equal(parseTrendDays(30), null, 'only query strings');
});
