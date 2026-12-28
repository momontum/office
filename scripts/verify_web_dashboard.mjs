// Replay the actual inline dashboard script without external dependencies.
// No browser or physical device is implied by this source-level test.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const root = fileURLToPath(new URL('..', import.meta.url));
const python = spawnSync('python', ['-c',
  'from web_dashboard import render_readonly_dashboard_html; import sys; sys.stdout.buffer.write(render_readonly_dashboard_html().encode("utf-8"))'
], { cwd: root, encoding: 'utf8' });
assert.equal(python.status, 0, python.stderr);
const script = python.stdout.split('<script>')[1].split('</script>')[0];
assert.ok(script.includes('refreshAll();\nstartSse();'));
const core = script.slice(0, script.lastIndexOf('refreshAll();\nstartSse();'));
const elements = new Map();
const element = () => {
  const classes = new Set();
  return {
    textContent: '', value: '', className: '', children: [],
    classList: { add: c => classes.add(c), remove: c => classes.delete(c), contains: c => classes.has(c) },
    replaceChildren() { this.children = []; },
    append(...children) { this.children.push(...children); }
  };
};
const get = id => {
  if (!elements.has(id)) elements.set(id, element());
  return elements.get(id);
};
const requests = [];
const context = vm.createContext({
  document: { getElementById: get, createElement: element },
  AbortController, setTimeout, clearTimeout,
  fetch: (url, options) => new Promise(resolve => requests.push({ url, options, resolve }))
});
vm.runInContext(core, context);
const reply = (request, payload, type = 'application/json', ok = true) => {
  request.resolve({ok, headers: {get: () => type}, json: async () => payload, text: async () => payload});
};
const invoke = name => vm.runInContext(name + '()', context);
const status = {
  ok: true, total_schedulers: 5, running_count: 2,
  schedulers: {
    patrol: {running: true, last_run_at: '2026-12-23T12:34:56Z'},
    backup: {running: false, last_backup_at: null, backup_dir: 'private-dir'},
    federation_sync: {running: true, last_sync_at: '<img src=bad>'},
    alert_escalation: {running: false, last_scan_at: null},
    report_archive: {running: false, last_run_at: null}
  }
};
let run = invoke('refreshSchedulerStatus');
assert.equal(requests[0].url, '/api/v1/system/schedulers');
assert.equal(requests[0].options.cache, 'no-store');
reply(requests.shift(), status);
await run;
assert.equal(get('scheduler-count').textContent, '2/5 运行中');
assert.equal(get('scheduler-grid').children.length, 5);
assert.match(get('scheduler-grid').children[2].children[1].textContent, /<img src=bad>/);
assert.ok(!JSON.stringify(get('scheduler-grid')).includes('private-dir'));
run = invoke('refreshSchedulerStatus');
reply(requests.shift(), {...status, running_count: 9});
await run;
assert.match(get('scheduler-count').textContent, /不可用/);
assert.equal(get('scheduler-grid').children.length, 0);
let old = invoke('refreshSchedulerStatus');
let latest = invoke('refreshSchedulerStatus');
const [oldReq, latestReq] = requests.splice(0);
assert.equal(oldReq.options.signal.aborted, true);
reply(latestReq, status);
await latest;
reply(oldReq, {...status, running_count: 9});
await old;
assert.equal(get('scheduler-count').textContent, '2/5 运行中');
get('periodic-report-period').value = 'weekly';
old = invoke('openPeriodicDrawer');
assert.equal(requests[0].url, '/api/v1/reports/periodic?period=weekly&format=markdown');
get('periodic-report-period').value = 'monthly';
latest = invoke('loadPeriodicReport');
const [weekly, monthly] = requests.splice(0);
assert.equal(weekly.options.signal.aborted, true);
assert.equal(monthly.url, '/api/v1/reports/periodic?period=monthly&format=markdown');
reply(monthly, '# 月报 <script>invalid</script>', 'text/markdown; charset=utf-8');
await latest;
reply(weekly, '# 周报', 'text/markdown');
await old;
assert.equal(get('periodic-report-content').textContent, '# 月报 <script>invalid</script>');
run = invoke('loadPeriodicReport');
const closing = requests.shift();
invoke('closeDrawers');
assert.equal(closing.options.signal.aborted, true);
reply(closing, 'late report', 'text/markdown');
await run;
assert.equal(get('periodic-report-content').textContent, '');
run = invoke('openPeriodicDrawer');
reply(requests.shift(), 'unauthorized', 'application/json', false);
await run;
assert.match(get('periodic-report-content').textContent, /无法读取/);
console.log('P412 dashboard: scheduler validation, privacy, stale response isolation, report switching and failures passed');
