import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';

const client = readFileSync('harmonyos/entry/src/main/ets/network/OpsGovernanceClient.ets', 'utf8');
const source = client.slice(client.indexOf('function validCount('), client.indexOf('export class OpsGovernanceClient'));
const compiled = stripTypeScriptTypes(source);
const { validPeriodic, validCabinetSla } = await import('data:text/javascript;base64,' +
  Buffer.from(compiled + '\nexport { validPeriodic, validCabinetSla };').toString('base64'));
const activity = { period: 'weekly', start: '2026-12-21T00:00:00Z', end: '2026-12-24T00:00:00Z',
  patrol_runs: 2, tickets_created: 3, tickets_resolved: 1 };
const report = { ok: true, period: 'weekly', activity };
assert(validPeriodic(report, 'weekly'));
assert(!validPeriodic(report, 'monthly'));
assert(!validPeriodic({ ...report, activity: { ...activity, tickets_created: -1 } }, 'weekly'));
assert(!validPeriodic({ ...report, activity: { ...activity, start: 'invalid' } }, 'weekly'));
const item = { cabinet: 'A', online_cameras: 1, total_cameras: 2, availability_pct: 50, mttr_minutes: 0, sla_grade: 'C' };
const sla = { ok: true, generated_at: activity.end, cabinet_count: 1, overall_availability_pct: 50,
  overall_mttr_minutes: 0, items: [item] };
assert(validCabinetSla(sla));
assert(!validCabinetSla({ ...sla, cabinet_count: 2 }));
assert(!validCabinetSla({ ...sla, items: [{ ...item, online_cameras: 3 }] }));
assert(!validCabinetSla({ ...sla, overall_availability_pct: 101 }));
assert(validCabinetSla({ ...sla, cabinet_count: 0, items: [] }));
console.log('P413 HarmonyOS response validators passed (source-level, not ArkTS build)');
