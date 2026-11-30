// 034: trend model versions without a feature set (contracts/model-version.md "시계열 모델"), called from erd-v03.mjs inside the same disposable cluster.
// erd034_upgrade: every file before 034 + a model row with a feature set, then 034 as one string: only feature_set_id nullability and one
//   named CHECK change, existing row kept, NULL feature set rejected for frame row / no frame key (23514) and accepted for frame trend,
//   re-run gives the same catalog and the same verdicts, remaining migrations, DBML parity.
// erd034_fresh: every file as fresh, same CHECK definition as the upgrade path. Small fixture rows only.
import assert from 'node:assert/strict';
import { catalog, delta, nameOf } from './erd-v03-detect-v04.mjs';

const TABLE = 'ml_config_models';
const CHECK = 'ml_config_models_feature_set_frame_check';

export async function trendModel034({ connection, check, failures, migrations, migrationNames, parity, insert }) {
  const idx = migrationNames.findIndex(n => n.startsWith('034_'));
  assert(idx > 0, '034 migration must be present');
  const fail = (label, detail) => { failures.push(label); console.log(`FAIL ${label}${detail ? ': '+detail : ''}`); };
  const verdict = (ok, label, detail) => ok ? check(label) : fail(label, detail);
  const attempt = async (c, run) => {
    await c.query('SAVEPOINT trend_model_case');
    try { await run(); return null; }
    catch (e) { return e; }
    finally { await c.query('ROLLBACK TO SAVEPOINT trend_model_case'); await c.query('RELEASE SAVEPOINT trend_model_case'); }
  };
  const checkDef = async c => (await c.query(`SELECT convalidated,pg_get_constraintdef(oid) AS def FROM pg_constraint
    WHERE conrelid='${TABLE}'::regclass AND conname=$1`, [CHECK])).rows;
  let keyNo = 0;
  const model = (c, config, featureSet, settings) => insert(c, TABLE, { config_version_id: config, model_key: `qa034-${keyNo++}`,
    feature_set_id: featureSet, training_settings: settings });
  // NULL + frame row → 23514, NULL + no frame key → 23514, NULL + frame trend → accepted, feature set + no frame → accepted.
  const verdicts = async (c, db, config, featureSet, phase) => {
    await c.query('BEGIN');
    try {
      for (const [label, settings] of [['frame row', { frame: 'row' }], ['no frame key', {}], ['frame null', { frame: null }], ['frame TREND', { frame: 'TREND' }]]) {
        const e = await attempt(c, () => model(c, config, null, settings));
        verdict(e?.code === '23514' && e?.constraint === CHECK, `${db}: ${phase} NULL feature set + ${label} rejected (23514 ${CHECK})`, e ? `${e.code} ${e.constraint ?? ''} ${e.message}` : 'accepted');
      }
      for (const [label, featureSetId, settings] of [['NULL feature set + frame trend', null, { frame: 'trend' }], ['feature set + no frame key', featureSet, {}]]) {
        const e = await attempt(c, () => model(c, config, featureSetId, settings));
        verdict(e === null, `${db}: ${phase} ${label} accepted`, e ? `${e.code} ${e.message}` : '');
      }
    } finally { await c.query('ROLLBACK'); }
  };
  const admin = connection('postgres'); await admin.connect();
  try { for (const db of ['erd034_upgrade', 'erd034_fresh']) await admin.query(`CREATE DATABASE ${db}`); } finally { await admin.end(); }

  let upgraded;
  const db = 'erd034_upgrade';
  const c = connection(db); await c.connect();
  try {
    for (const sql of migrations.slice(0, idx)) await c.query(sql);
    const source = await insert(c, 'ops_sources', { dataset_key: `qa034-source` });
    const config = (await insert(c, 'ml_config_versions', { source_id: source.id })).id;
    const featureSet = (await insert(c, 'ml_feature_sets', {})).id;
    await model(c, config, featureSet, { frame: 'row' });
    await c.query('BEGIN');
    try {
      const e = await attempt(c, () => model(c, config, null, { frame: 'trend' }));
      verdict(e?.code === '23502', `${db}: before 034 a NULL feature set is rejected (23502)`, e ? `${e.code} ${e.message}` : 'accepted');
    } finally { await c.query('ROLLBACK'); }
    const rows = async () => (await c.query(`SELECT row_to_json(x)::text AS r FROM ${TABLE} x ORDER BY model_key`)).rows.map(r => r.r);
    const before = await catalog(c), rowsBefore = await rows();

    await c.query(migrations[idx]);
    check(`${db}: 001 through ${migrationNames[idx - 1]} + a model row, then ${migrationNames[idx]} applies as one string`);
    const after = await catalog(c);
    const con = delta(before.constraints, after.constraints), col = delta(before.columns, after.columns);
    assert.deepEqual([con.removed.map(nameOf), con.added.map(nameOf)], [[], [`${TABLE}.${CHECK}`]], JSON.stringify(con));
    assert.deepEqual([col.removed.map(nameOf), col.added.map(nameOf)], [[`public.${TABLE}.feature_set_id`], [`public.${TABLE}.feature_set_id`]], JSON.stringify(col));
    assert.ok(col.added[0].includes(':uuid:YES:'), col.added[0]);
    for (const key of ['enums', 'triggers', 'indexes']) assert.deepEqual(after[key], before[key], `034 leaves ${key} unchanged`);
    assert.deepEqual(after.functions.map(f => [f.name, f.body]), before.functions.map(f => [f.name, f.body]), '034 leaves functions unchanged');
    check(`${db}: only ${TABLE}.feature_set_id becomes nullable and ${CHECK} is added; enums, triggers, indexes and functions unchanged`);
    upgraded = await checkDef(c);
    // PostgreSQL은 IS NOT DISTINCT FROM을 NOT (… IS DISTINCT FROM …)으로 바꿔 저장한다(뜻은 같음 — 키 없음·null도 거절, 아래 판정으로 확인).
    verdict(upgraded.length === 1 && upgraded[0].convalidated && /NOT \(\(training_settings ->> 'frame'::text\) IS DISTINCT FROM 'trend'::text\)/.test(upgraded[0].def),
      `${db}: ${CHECK} validated and is a NULL-safe comparison with 'trend'`, JSON.stringify(upgraded));
    verdict(JSON.stringify(await rows()) === JSON.stringify(rowsBefore), `${db}: existing model row unchanged`);
    await verdicts(c, db, config, featureSet, 'after 034:');

    await c.query(migrations[idx]);
    assert.deepEqual(await catalog(c), after, 're-run 034 gives the same catalog');
    check(`${db}: re-running 034 succeeds and leaves the same catalog`);
    await verdicts(c, db, config, featureSet, 'after re-run:');
    for (const sql of migrations.slice(idx + 1)) await c.query(sql);
    await parity(c);
    check(`${db}: remaining migrations apply and DBML parity holds`);
  } finally { await c.end(); }

  const f = connection('erd034_fresh'); await f.connect();
  try {
    for (const sql of migrations) await f.query(sql);
    const fresh = await checkDef(f);
    verdict(JSON.stringify(fresh) === JSON.stringify(upgraded), 'erd034_fresh: fresh 001 through last gives the same CHECK definition as the upgrade path', JSON.stringify(fresh));
    await parity(f);
  } finally { await f.end(); }
}
