"""P268 + P278 + P288: 局域网零安装轻量只读 Web 运维大盘 v3.3.0（新增巡检日报阅读与审计日志摘要抽屉）"""
from __future__ import annotations


DASHBOARD_CSP = (
    "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
)


from app_version import APP_VERSION

def render_readonly_dashboard_html(version: str = APP_VERSION) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>momontum/office 局域网只读运维大盘 ({version})</title>
<style>
  :root {{ --bg:#0f172a; --card:#1e293b; --text:#e2e8f0; --muted:#94a3b8; --ok:#22c55e; --warn:#f59e0b; --crit:#ef4444; --accent:#38bdf8; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,"Segoe UI",sans-serif; background:var(--bg); color:var(--text); }}
  header {{ display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; padding:14px 20px; background:#020617; border-bottom:1px solid #334155; }}
  header h1 {{ margin:0; font-size:18px; }}
  .badge {{ padding:4px 10px; border-radius:999px; font-size:12px; font-weight:600; background:#14532d; color:#86efac; }}
  .badge-tls {{ background:#1e3a8a; color:#93c5fd; }}
  .badge-grade {{ background:#312e81; color:#c7d2fe; }}
  main {{ max-width:1360px; margin:16px auto; padding:0 16px; display:grid; gap:16px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; }}
  .card {{ background:var(--card); border:1px solid #334155; border-radius:10px; padding:14px; }}
  .kpi-label {{ font-size:12px; color:var(--muted); }}
  .kpi-val {{ font-size:22px; font-weight:700; margin-top:4px; }}
  .grid-2 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); gap:16px; }}
  .card-head {{ display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:10px; flex-wrap:wrap; }}
  h2 {{ margin:0; font-size:15px; color:var(--accent); }}
  input[type=search], select {{ background:#0f172a; color:var(--text); border:1px solid #475569; border-radius:6px; padding:5px 8px; font-size:12px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ padding:7px 8px; border-bottom:1px solid #334155; text-align:left; }}
  th {{ color:var(--muted); font-weight:600; }}
  .alert-ok {{ color:var(--ok); }} .alert-warn {{ color:var(--warn); font-weight:700; }} .alert-crit {{ color:var(--crit); font-weight:700; }}
  #sse-feed {{ max-height:195px; overflow-y:auto; font-family:ui-monospace,monospace; font-size:12px; line-height:1.5; }}
  .feed-row {{ padding:4px 6px; border-left:3px solid var(--accent); margin-bottom:5px; background:#0f172a; }}
  .mcp-bar {{ display:flex; gap:14px; flex-wrap:wrap; font-size:12px; color:var(--muted); align-items:center; }}
  .mcp-bar strong {{ color:var(--text); }}
  button {{ background:#0284c7; color:#fff; border:none; border-radius:6px; padding:6px 12px; cursor:pointer; font-size:12px; }}
  button.secondary {{ background:#334155; }}
  .drawer {{ position:fixed; top:0; right:0; width:min(580px,96vw); height:100vh; background:#0b1220; border-left:1px solid #475569; z-index:99; padding:16px; display:none; flex-direction:column; gap:10px; box-shadow:-8px 0 24px rgba(0,0,0,0.45); }}
  .drawer.open {{ display:flex; }}
  .scheduler-strip {{ display:flex; flex-wrap:wrap; gap:12px; align-items:center; }}
  .scheduler-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:9px; margin-top:10px; }}
  .scheduler-item {{ padding:8px; border:1px solid #334155; border-radius:6px; background:#0f172a; font-size:12px; overflow-wrap:anywhere; }}
  .scheduler-item small {{ display:block; color:var(--muted); margin-top:5px; }}
  .drawer pre {{ flex:1; overflow:auto; background:#020617; border:1px solid #334155; border-radius:8px; padding:12px; font-size:12px; white-space:pre-wrap; margin:0; }}
</style>
</head>
<body>
<header>
  <h1>momontum/office 局域网只读运维大盘 <small style="color:#94a3b8;">v{version}</small></h1>
  <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
    <span id="tls-badge" class="badge badge-tls">传输协议检测中...</span>
    <span id="health-badge" class="badge badge-grade">全站体检: -</span>
    <span id="ready-badge" class="badge">检测中...</span>
    <button class="secondary" onclick="openPatrolDrawer()">巡检日报阅读</button>
    <button class="secondary" onclick="openPeriodicDrawer()">周报 / 月报预览</button>
    <button class="secondary" onclick="openAuditDrawer()">安全审计摘要</button>
    <button class="secondary" onclick="openEscalationDrawer()">SLA 升级记录</button>
    <button class="secondary" onclick="openFirmwarePlanDrawer()">固件整改计划</button>
    <button class="secondary" onclick="openReportArchivesDrawer()">历史归档检索</button>
    <button class="secondary" onclick="openCabinetSlaDrawer()">屏柜 SLA/MTTR</button>
    <button class="secondary" onclick="downloadGrafanaV4()">下载 Grafana v4</button>
    <button onclick="refreshAll()">立即刷新</button>
  </div>
</header>
<main>
  <section class="kpis">
    <div class="card"><div class="kpi-label">全站健康评分 (A-D)</div><div class="kpi-val" id="kpi-health">-</div></div>
    <div class="card"><div class="kpi-label">治理 API 契约端点</div><div class="kpi-val" id="kpi-routes">-</div></div>
    <div class="card"><div class="kpi-label">摄像头在线 / 总数</div><div class="kpi-val" id="kpi-cams">-</div></div>
    <div class="card"><div class="kpi-label">越限红外点位</div><div class="kpi-val" id="kpi-ir">-</div></div>
    <div class="card"><div class="kpi-label">未闭环告警工单</div><div class="kpi-val" id="kpi-tickets">-</div></div>
    <div class="card"><div class="kpi-label">外发通道 / 自动热备</div><div class="kpi-val" id="kpi-ops-auto">-</div></div>
    <div class="card"><div class="kpi-label">合规总览 / 字段违规</div><div class="kpi-val" id="kpi-compliance">-</div></div>
    <div class="card"><div class="kpi-label">联邦主备首选节点</div><div class="kpi-val" id="kpi-failover">-</div></div>
    <div class="card"><div class="kpi-label">当前值班 / 固件合规率</div><div class="kpi-val" id="kpi-oncall-fw">-</div></div>
  </section>

  <section class="card">
    <div class="mcp-bar" id="mcp-cap-bar">
      <span>Streamable HTTP MCP 协议能力：</span>
      <span>Tools: <strong id="mcp-tools-cnt">-</strong></span>
      <span>Resources: <strong id="mcp-res-cnt">-</strong></span>
      <span>Prompts: <strong id="mcp-prompts-cnt">-</strong></span>
      <span>协议版本: <strong id="mcp-proto-ver">2025-03-26</strong></span>
      <span>快照磁盘: <strong id="kpi-storage">-</strong></span>
    </div>
  </section>

  <section class="card" aria-labelledby="scheduler-heading">
    <div class="scheduler-strip">
      <h2 id="scheduler-heading">后台调度器</h2>
      <span id="scheduler-count" role="status" aria-live="polite">状态检测中…</span>
      <button class="secondary" onclick="refreshSchedulerStatus()">刷新状态</button>
    </div>
    <div class="scheduler-grid" id="scheduler-grid"></div>
  </section>

  <section class="grid-2">
    <div class="card">
      <div class="card-head"><h2>红外测温 Top-5 热点</h2></div>
      <table><thead><tr><th>汇集屏柜</th><th>点位名称</th><th>最高温</th><th>阈值</th><th>状态</th></tr></thead>
      <tbody id="tbl-hotspots"></tbody></table>
    </div>
    <div class="card">
      <div class="card-head"><h2>实时告警推送流 (SSE /api/v1/events/stream)</h2></div>
      <div id="sse-feed"><div class="feed-row">正在建立局域网 SSE 长连接...</div></div>
    </div>
  </section>

  <section class="grid-2">
    <div class="card">
      <div class="card-head">
        <h2>摄像头台账概览</h2>
        <div style="display:flex;gap:6px;">
          <input id="cam-search-input" type="search" placeholder="搜索屏柜 / 通道 / 名称 / IP..." oninput="renderCameraTable()">
          <select id="cam-tag-filter" onchange="onCamTagFilterChange()">
            <option value="">全部标签</option>
          </select>
          <select id="cam-status-filter" onchange="renderCameraTable()">
            <option value="">全部状态</option>
            <option value="online">仅看在线</option>
            <option value="offline">仅看离线</option>
          </select>
        </div>
      </div>
      <table><thead><tr><th>汇集屏柜</th><th>通道号</th><th>名称</th><th>IP</th><th>状态</th></tr></thead>
      <tbody id="tbl-cameras"></tbody></table>
    </div>
    <div class="card">
      <div class="card-head"><h2>Alertmanager 告警工单</h2></div>
      <table><thead><tr><th>ID</th><th>状态</th><th>告警名称</th><th>屏柜</th><th>摘要</th></tr></thead>
      <tbody id="tbl-tickets"></tbody></table>
    </div>
  </section>
</main>

<!-- P412: 周报/月报只读预览 -->
<aside id="periodic-report-drawer" class="drawer" aria-labelledby="periodic-report-heading">
  <div class="card-head">
    <h2 id="periodic-report-heading">周期运维报告</h2>
    <button class="secondary" onclick="closeDrawers()">关闭</button>
  </div>
  <div class="scheduler-strip">
    <label for="periodic-report-period">报告周期</label>
    <select id="periodic-report-period" onchange="loadPeriodicReport()">
      <option value="weekly">本周（UTC）</option>
      <option value="monthly">本月（UTC）</option>
    </select>
    <button class="secondary" onclick="loadPeriodicReport()">刷新预览</button>
  </div>
  <pre id="periodic-report-content" role="status" aria-live="polite">选择报告周期</pre>
</aside>

<!-- P288: 最新巡检日报在线阅读抽屉 -->
<aside id="patrol-report-drawer" class="drawer">
  <div class="card-head">
    <h2>最新巡检日报（只读在线阅读）</h2>
    <button class="secondary" onclick="closeDrawers()">关闭</button>
  </div>
  <pre id="patrol-report-content">加载中...</pre>
</aside>

<!-- P403: 汇集屏柜 SLA 可用率与 MTTR 报表抽屉 -->
<aside id="cabinet-sla-drawer" class="drawer">
  <div class="card-head">
    <h2>汇集屏柜 SLA 可用率与工单 MTTR 报表</h2>
    <button class="secondary" onclick="closeDrawers()">关闭</button>
  </div>
  <div id="cab-sla-meta" style="font-size:12px;color:#94a3b8;margin-bottom:8px;">正在计算...</div>
  <div style="flex:1;overflow:auto;">
    <table><thead><tr><th>汇集屏柜</th><th>在线/总数</th><th>可用率</th><th>MTTR(分)</th><th>等级</th></tr></thead>
    <tbody id="tbl-cab-sla-drawer"></tbody></table>
  </div>
</aside>

<!-- P397: 历史运维报告归档检索抽屉 -->
<aside id="report-archives-drawer" class="drawer">
  <div class="card-head">
    <h2>历史运维报告归档检索</h2>
    <button class="secondary" onclick="closeDrawers()">关闭</button>
  </div>
  <div style="display:flex;gap:6px;margin-bottom:8px;">
    <input id="arc-search-input" type="search" placeholder="按标题/周期/正文检索..." style="flex:1;">
    <select id="arc-type-filter">
      <option value="">全部类型</option>
      <option value="ops_digest">ops_digest</option>
      <option value="firmware_plan">firmware_plan</option>
      <option value="patrol">patrol</option>
      <option value="custom">custom</option>
    </select>
    <button class="secondary" onclick="loadReportArchives()">检索</button>
  </div>
  <div style="max-height:42%;overflow:auto;margin-bottom:8px;">
    <table><thead><tr><th>ID</th><th>类型</th><th>标题</th><th>周期</th><th>归档时间</th></tr></thead>
    <tbody id="tbl-arc-drawer"></tbody></table>
  </div>
  <pre id="arc-detail-preview" style="flex:1;overflow:auto;background:#0f172a;padding:10px;border-radius:8px;font-size:12px;">点击上方归档记录查看 Markdown 正文</pre>
</aside>

<!-- P388: 摄像头固件与配置基线升级整改计划抽屉 -->
<aside id="firmware-plan-drawer" class="drawer">
  <div class="card-head">
    <h2>摄像头固件升级整改计划（按汇集屏柜分批）</h2>
    <button class="secondary" onclick="closeDrawers()">关闭</button>
  </div>
  <div id="fw-plan-meta" style="font-size:12px;color:#94a3b8;margin-bottom:8px;">正在加载...</div>
  <div style="flex:1;overflow:auto;">
    <table><thead><tr><th>优先级</th><th>汇集屏柜</th><th>目标基线</th><th>台数</th><th>建议窗口(m)</th></tr></thead>
    <tbody id="tbl-fw-plan-drawer"></tbody></table>
  </div>
</aside>

<!-- P368: 告警工单 SLA 升级历史抽屉 -->
<aside id="escalation-logs-drawer" class="drawer">
  <div class="card-head">
    <h2>告警工单 SLA 超时升级记录（最近 30 条）</h2>
    <button class="secondary" onclick="closeDrawers()">关闭</button>
  </div>
  <div style="flex:1;overflow:auto;">
    <table><thead><tr><th>工单</th><th>级别</th><th>告警名</th><th>超时(m)</th><th>目标通道</th></tr></thead>
    <tbody id="tbl-escalation-drawer"></tbody></table>
  </div>
</aside>

<!-- P288: 持久化安全审计日志只读摘要抽屉 -->
<aside id="audit-logs-drawer" class="drawer">
  <div class="card-head">
    <h2>持久化安全审计日志摘要（最近 30 条）</h2>
    <button class="secondary" onclick="closeDrawers()">关闭</button>
  </div>
  <div style="flex:1;overflow:auto;">
    <table><thead><tr><th>操作者</th><th>动作</th><th>目标</th><th>结果</th><th>详情</th></tr></thead>
    <tbody id="tbl-audit-drawer"></tbody></table>
  </div>
</aside>

<script>
let cachedCameras = [];
let activeTagCameraIds = null;
let schedulerRequest = null;
let periodicRequest = null;
const schedulerFields = [
  ['patrol', '定时巡检', 'last_run_at'],
  ['backup', '自动热备', 'last_backup_at'],
  ['federation_sync', '联邦同步', 'last_sync_at'],
  ['alert_escalation', '告警升级', 'last_scan_at'],
  ['report_archive', '报告归档', 'last_run_at']
];

function esc(s) {{
  return String(s ?? '').replace(/[&<>"']/g, m => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[m]));
}}

function closeDrawers() {{
  document.getElementById('patrol-report-drawer').classList.remove('open');
  document.getElementById('audit-logs-drawer').classList.remove('open');
  document.getElementById('escalation-logs-drawer').classList.remove('open');
  document.getElementById('firmware-plan-drawer').classList.remove('open');
  document.getElementById('report-archives-drawer').classList.remove('open');
  document.getElementById('cabinet-sla-drawer').classList.remove('open');
  document.getElementById('periodic-report-drawer').classList.remove('open');
  if (periodicRequest) periodicRequest.abort();
  periodicRequest = null;
  document.getElementById('periodic-report-content').textContent = '';
}}

function openPeriodicDrawer() {{
  closeDrawers();
  document.getElementById('periodic-report-drawer').classList.add('open');
  return loadPeriodicReport();
}}

async function loadPeriodicReport() {{
  const drawer = document.getElementById('periodic-report-drawer');
  if (!drawer.classList.contains('open')) return;
  if (periodicRequest) periodicRequest.abort();
  const request = new AbortController();
  periodicRequest = request;
  const timer = setTimeout(() => request.abort(), 10000);
  const pre = document.getElementById('periodic-report-content');
  const period = document.getElementById('periodic-report-period').value;
  const current = () => periodicRequest === request && drawer.classList.contains('open');
  pre.textContent = '正在生成报告…';
  try {{
    if (!['weekly', 'monthly'].includes(period)) throw new Error('invalid period');
    const response = await fetch('/api/v1/reports/periodic?period=' + period + '&format=markdown',
      {{cache: 'no-store', signal: request.signal}});
    if (!response.ok || !(response.headers.get('content-type') || '').includes('text/markdown')) {{
      throw new Error('report unavailable');
    }}
    const report = await response.text();
    if (current()) pre.textContent = report.trim().length ? report : '当前周期暂无报告内容。';
  }} catch (_) {{
    if (current()) pre.textContent = '无法读取周期报告，请检查连接后重试。';
  }} finally {{
    clearTimeout(timer);
    if (periodicRequest === request) periodicRequest = null;
  }}
}}

async function refreshSchedulerStatus() {{
  if (schedulerRequest) schedulerRequest.abort();
  const request = new AbortController();
  schedulerRequest = request;
  const timer = setTimeout(() => request.abort(), 10000);
  const count = document.getElementById('scheduler-count');
  const grid = document.getElementById('scheduler-grid');
  count.textContent = '刷新中…';
  grid.replaceChildren();
  try {{
    const response = await fetch('/api/v1/system/schedulers', {{cache: 'no-store', signal: request.signal}});
    if (!response.ok) throw new Error('scheduler unavailable');
    const data = await response.json();
    if (schedulerRequest !== request) return;
    if (data.ok !== true || data.total_schedulers !== schedulerFields.length ||
      !data.schedulers || schedulerFields.some(([key]) => typeof data.schedulers[key]?.running !== 'boolean')) {{
      throw new Error('invalid scheduler status');
    }}
    const running = schedulerFields.filter(([key]) => data.schedulers[key].running).length;
    if (data.running_count !== running) throw new Error('inconsistent scheduler status');
    count.textContent = `${{running}}/${{schedulerFields.length}} 运行中`;
    for (const [key, label, timestamp] of schedulerFields) {{
      const state = data.schedulers[key];
      const card = document.createElement('div');
      card.className = 'scheduler-item';
      const title = document.createElement('strong');
      title.className = state.running ? 'alert-ok' : '';
      title.textContent = label + ' · ' + (state.running ? '运行中' : '已停止');
      const last = document.createElement('small');
      const at = state[timestamp];
      last.textContent = '最近执行记录：' + (typeof at === 'string' && at ? at : '无');
      card.append(title, last);
      grid.append(card);
    }}
  }} catch (_) {{
    if (schedulerRequest === request) {{
      count.textContent = '状态不可用，请重试';
      grid.replaceChildren();
    }}
  }} finally {{
    clearTimeout(timer);
    if (schedulerRequest === request) schedulerRequest = null;
  }}
}}

async function openPatrolDrawer() {{
  closeDrawers();
  const drawer = document.getElementById('patrol-report-drawer');
  const pre = document.getElementById('patrol-report-content');
  drawer.classList.add('open');
  pre.textContent = '正在加载最新巡检日报...';
  try {{
    const r = await fetch('/api/v1/patrol/latest/report?format=markdown');
    pre.textContent = r.ok ? await r.text() : '尚未生成巡检日报，请先在桌面端或通过 API 触发巡检。';
  }} catch (e) {{
    pre.textContent = '拉取巡检日报异常: ' + e;
  }}
}}

async function refreshCameraTagOptions() {{
  try {{
    const res = await fetch('/api/v1/cameras/tags').then(r => r.json());
    const sel = document.getElementById('cam-tag-filter');
    if (!sel) return;
    const cur = sel.value;
    const opts = ['<option value="">全部标签</option>'].concat(
      (res.tags || []).map(t => `<option value="${{esc(t.tag)}}">${{esc(t.tag)}} (${{t.camera_count}})</option>`)
    );
    sel.innerHTML = opts.join('');
    sel.value = cur;
  }} catch {{}}
}}

async function onCamTagFilterChange() {{
  const sel = document.getElementById('cam-tag-filter');
  const tag = sel ? sel.value : '';
  if (!tag) {{
    activeTagCameraIds = null;
    renderCameraTable();
    return;
  }}
  try {{
    const res = await fetch('/api/v1/cameras/tags?tag=' + encodeURIComponent(tag)).then(r => r.json());
    activeTagCameraIds = new Set((res.matched_cameras || []).map(c => c.id));
  }} catch {{
    activeTagCameraIds = null;
  }}
  renderCameraTable();
}}

async function openCabinetSlaDrawer() {{
  closeDrawers();
  document.getElementById('cabinet-sla-drawer').classList.add('open');
  const meta = document.getElementById('cab-sla-meta');
  const tbody = document.getElementById('tbl-cab-sla-drawer');
  tbody.innerHTML = '<tr><td colspan="5">正在加载屏柜 SLA 与 MTTR 数据...</td></tr>';
  try {{
    const data = await fetch('/api/v1/reports/cabinet-sla?format=json').then(r => r.json());
    meta.textContent = `综合可用率: ${{data.overall_availability_pct ?? 100}}% | 平均 MTTR: ${{data.overall_mttr_minutes ?? 0}} 分钟`;
    const items = data.items || [];
    tbody.innerHTML = items.length ? items.map(i =>
      `<tr><td>${{esc(i.cabinet)}}</td><td>${{i.online_cameras}}/${{i.total_cameras}}</td><td>${{i.availability_pct}}%</td><td>${{i.mttr_minutes}}</td><td><strong>${{esc(i.sla_grade)}}</strong></td></tr>`
    ).join('') : '<tr><td colspan="5" style="color:#94a3b8;">暂无屏柜 SLA 数据</td></tr>';
  }} catch {{
    meta.textContent = '加载失败';
    tbody.innerHTML = '<tr><td colspan="5">加载失败</td></tr>';
  }}
}}

async function openReportArchivesDrawer() {{
  closeDrawers();
  document.getElementById('report-archives-drawer').classList.add('open');
  await loadReportArchives();
}}

async function loadReportArchives() {{
  const tbody = document.getElementById('tbl-arc-drawer');
  const q = (document.getElementById('arc-search-input').value || '').trim();
  const rt = document.getElementById('arc-type-filter').value || '';
  const params = [];
  if (rt) params.push('report_type=' + encodeURIComponent(rt));
  if (q) params.push('q=' + encodeURIComponent(q));
  tbody.innerHTML = '<tr><td colspan="5">正在检索归档...</td></tr>';
  try {{
    const data = await fetch('/api/v1/reports/archives' + (params.length ? '?' + params.join('&') : '')).then(r => r.json());
    const items = data.items || [];
    tbody.innerHTML = items.length ? items.map(a =>
      `<tr style="cursor:pointer;" onclick="previewReportArchive(${{a.id}})"><td>#${{a.id}}</td><td>${{esc(a.report_type)}}</td><td>${{esc(a.title)}}</td><td>${{esc(a.period_label)}}</td><td>${{esc(a.archived_at)}}</td></tr>`
    ).join('') : '<tr><td colspan="5" style="color:#94a3b8;">暂无匹配归档</td></tr>';
  }} catch {{
    tbody.innerHTML = '<tr><td colspan="5">检索失败</td></tr>';
  }}
}}

async function previewReportArchive(aid) {{
  const pre = document.getElementById('arc-detail-preview');
  pre.textContent = '正在加载归档正文...';
  try {{
    const data = await fetch('/api/v1/reports/archives/' + aid).then(r => r.json());
    pre.textContent = (data.archive && data.archive.content_md) ? data.archive.content_md : '无内容';
  }} catch {{
    pre.textContent = '正文加载失败';
  }}
}}

async function openFirmwarePlanDrawer() {{
  closeDrawers();
  const drawer = document.getElementById('firmware-plan-drawer');
  const meta = document.getElementById('fw-plan-meta');
  const tbody = document.getElementById('tbl-fw-plan-drawer');
  drawer.classList.add('open');
  tbody.innerHTML = '<tr><td colspan="5">正在加载固件整改计划...</td></tr>';
  try {{
    const data = await fetch('/api/v1/cameras/firmware-audit/upgrade-plan?format=json').then(r => r.json());
    meta.textContent = `当前合规率: ${{data.compliance_rate_pct ?? 100}}% | 待整改: ${{data.non_compliant_count ?? 0}} 台 | 分 ${{data.batches_count ?? 0}} 批`;
    const batches = data.batches || [];
    tbody.innerHTML = batches.length ? batches.map(b =>
      `<tr><td>${{esc(b.priority)}}</td><td>${{esc(b.cabinet)}}</td><td>${{esc(b.target_version)}}</td><td>${{esc(b.camera_count)}}</td><td>${{esc(b.recommended_window_minutes)}}</td></tr>`
    ).join('') : '<tr><td colspan="5" style="color:#94a3b8;">所有已巡检点位均符合固件基线</td></tr>';
  }} catch (e) {{
    meta.textContent = '加载失败';
    tbody.innerHTML = '<tr><td colspan="5">加载失败</td></tr>';
  }}
}}

async function openEscalationDrawer() {{
  closeDrawers();
  const drawer = document.getElementById('escalation-logs-drawer');
  const tbody = document.getElementById('tbl-escalation-drawer');
  drawer.classList.add('open');
  tbody.innerHTML = '<tr><td colspan="5">正在加载 SLA 升级记录...</td></tr>';
  try {{
    const data = await fetch('/api/v1/alerts/escalation/logs?limit=30').then(r => r.json());
    const items = data.items || [];
    tbody.innerHTML = items.length ? items.map(e =>
      `<tr><td>#${{esc(e.ticket_id)}}</td><td>${{esc(e.severity)}}</td><td>${{esc(e.alertname)}}</td><td>${{esc(e.age_minutes)}}/${{esc(e.timeout_minutes)}}</td><td>${{esc(e.target_channel)}}</td></tr>`
    ).join('') : '<tr><td colspan="5" style="color:#94a3b8;">暂无 SLA 升级记录</td></tr>';
  }} catch (e) {{
    tbody.innerHTML = '<tr><td colspan="5">加载失败</td></tr>';
  }}
}}

async function downloadGrafanaV4() {{
  try {{
    const data = await fetch('/api/v1/observability/grafana/dashboard-v4').then(r => r.json());
    const blob = new Blob([JSON.stringify(data.dashboard || data, null, 2)], {{ type: 'application/json' }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'momontum_office_grafana_v4.json';
    a.click();
    URL.revokeObjectURL(url);
  }} catch (e) {{
    alert('导出 Grafana v4 JSON 失败: ' + e);
  }}
}}

async function openAuditDrawer() {{
  closeDrawers();
  const drawer = document.getElementById('audit-logs-drawer');
  const tbody = document.getElementById('tbl-audit-drawer');
  drawer.classList.add('open');
  tbody.innerHTML = '<tr><td colspan="5">正在加载审计记录...</td></tr>';
  try {{
    const data = await fetch('/api/v1/governance/audit-logs?limit=30').then(r => r.json());
    const items = data.items || [];
    tbody.innerHTML = items.length ? items.map(a =>
      `<tr><td>${{esc(a.actor)}}</td><td>${{esc(a.action)}}</td><td>${{esc(a.target)}}</td><td>${{esc(a.outcome)}}</td><td>${{esc(a.detail)}}</td></tr>`
    ).join('') : '<tr><td colspan="5" style="color:#94a3b8;">暂无审计日志</td></tr>';
  }} catch (e) {{
    tbody.innerHTML = '<tr><td colspan="5">加载失败</td></tr>';
  }}
}}

function renderCameraTable() {{
  const q = (document.getElementById('cam-search-input').value || '').trim().toLowerCase();
  const st = document.getElementById('cam-status-filter').value || '';
  const filtered = cachedCameras.filter(c => {{
    if (activeTagCameraIds && !activeTagCameraIds.has(c.id)) return false;
    if (st && c.status !== st) return false;
    if (!q) return true;
    const hay = `${{c.cabinet}} ${{c.channel_no}} ${{c.camera_name}} ${{c.ip_address}} ${{c.remark || ''}}`.toLowerCase();
    return hay.includes(q);
  }});
  document.getElementById('tbl-cameras').innerHTML = filtered.length ? filtered.slice(0, 20).map(c =>
    `<tr><td>${{esc(c.cabinet)}}</td><td>${{esc(c.channel_no)}}</td><td>${{esc(c.camera_name)}}</td><td>${{esc(c.ip_address)}}</td>` +
    `<td class="${{c.status === 'online' ? 'alert-ok' : 'alert-crit'}}">${{esc(c.status)}}</td></tr>`
  ).join('') : '<tr><td colspan="5" style="color:#94a3b8;">无匹配台账记录</td></tr>';
}}

async function refreshAll() {{
  void refreshSchedulerStatus();
  try {{
    const [ready, routes, cams, hotspots, tickets, ret, health, tls, mcpCap, chs, bakSched, compSum, foPlan, oncallRes, fwRes] = await Promise.all([
      fetch('/api/v1/readyz').then(r => r.json()),
      fetch('/api/v1/governance/routes').then(r => r.json()),
      fetch('/api/v1/cameras').then(r => r.json()),
      fetch('/api/v1/ir/hotspots?limit=5').then(r => r.json()),
      fetch('/api/v1/alerts/tickets?limit=15').then(r => r.json()),
      fetch('/api/v1/storage/retention/status').then(r => r.json()),
      fetch('/api/v1/diagnostics/health-check').then(r => r.json()),
      fetch('/api/v1/security/tls-status').then(r => r.json()),
      fetch('/api/v1/mcp/capabilities').then(r => r.json()),
      fetch('/api/v1/notifications/channels').then(r => r.json()),
      fetch('/api/v1/backup/scheduler').then(r => r.json()),
      fetch('/api/v1/system/compliance-summary').then(r => r.json()),
      fetch('/api/v1/federation/failover-plan').then(r => r.json()),
      fetch('/api/v1/oncall/shifts').then(r => r.json()),
      fetch('/api/v1/cameras/firmware-audit').then(r => r.json()),
    ]);

    document.getElementById('ready-badge').textContent = ready.ok ? 'READY · 只读安全模式' : 'DEGRADED';
    document.getElementById('tls-badge').textContent = tls.enabled ? ('HTTPS · ' + (tls.min_tls || 'TLSv1.2+')) : 'LAN HTTP';
    document.getElementById('health-badge').textContent = `全站体检: ${{health.score ?? '-'}} (${{health.grade ?? '-'}})`;
    document.getElementById('kpi-health').textContent = `${{health.score ?? '-'}} / ${{health.grade ?? '-'}}`;
    document.getElementById('kpi-routes').textContent = routes.count ?? '-';

    cachedCameras = cams.items || [];
    const onlineCnt = cachedCameras.filter(c => c.status === 'online').length;
    document.getElementById('kpi-cams').textContent = onlineCnt + ' / ' + cachedCameras.length;
    renderCameraTable();

    const hsItems = hotspots.items || [];
    document.getElementById('kpi-ir').textContent = hsItems.filter(h => h.is_alert === 1).length;
    const tkItems = tickets.items || [];
    document.getElementById('kpi-tickets').textContent = tkItems.filter(t => t.status === 'firing' || t.status === 'acked').length;
    document.getElementById('kpi-storage').textContent = (ret.snapshot_total_mb ?? 0) + ' / ' + (ret.snapshot_quota_mb ?? 512) + ' MB';
    const bStat = bakSched.scheduler || {{}};
    document.getElementById('kpi-ops-auto').textContent = `${{(chs.items || []).length}} 通道 / ${{bStat.retained_count ?? 0}} 份`;
    document.getElementById('kpi-compliance').textContent = `${{compSum.quality_score ?? '-'}}分 / ${{compSum.field_rule_violations ?? 0}} 违规`;
    document.getElementById('kpi-failover').textContent = (foPlan.primary_node && foPlan.primary_node.node_name) ? foPlan.primary_node.node_name : '单机模式';
    const actShift = oncallRes.active_shift || {{}};
    document.getElementById('kpi-oncall-fw').textContent = `${{actShift.oncall_actor || '未排班'}} / ${{fwRes.compliance_rate_pct ?? 0}}%`;

    document.getElementById('mcp-tools-cnt').textContent = (mcpCap.tools || []).length;
    document.getElementById('mcp-res-cnt').textContent = (mcpCap.resources || []).length;
    document.getElementById('mcp-prompts-cnt').textContent = (mcpCap.prompts || []).length;
    document.getElementById('mcp-proto-ver').textContent = mcpCap.protocol_version || '2025-03-26';

    document.getElementById('tbl-hotspots').innerHTML = hsItems.map(h =>
      `<tr><td>${{esc(h.cabinet)}}</td><td>${{esc(h.camera_name)}}</td><td>${{Number(h.max_temp_c).toFixed(1)}}°C</td><td>${{Number(h.threshold_c).toFixed(1)}}°C</td>` +
      `<td class="${{h.is_alert ? 'alert-crit' : 'alert-ok'}}">${{h.is_alert ? '越限告警' : '正常'}}</td></tr>`
    ).join('');

    document.getElementById('tbl-tickets').innerHTML = tkItems.length ? tkItems.slice(0, 10).map(t =>
      `<tr><td>#${{t.id}}</td><td>${{esc(t.status)}}</td><td>${{esc(t.alertname)}}</td><td>${{esc(t.cabinet)}}</td><td>${{esc(t.summary)}}</td></tr>`
    ).join('') : '<tr><td colspan="5" style="color:#94a3b8;">当前无告警工单</td></tr>';
  }} catch (err) {{
    document.getElementById('ready-badge').textContent = '连接异常';
  }}
}}

function startSse() {{
  const feed = document.getElementById('sse-feed');
  const es = new EventSource('/api/v1/events/stream');
  const pushRow = (label, msg) => {{
    const div = document.createElement('div');
    div.className = 'feed-row';
    div.textContent = '[' + new Date().toLocaleTimeString() + '] ' + label + ' · ' + msg;
    feed.prepend(div);
    while (feed.children.length > 30) feed.removeChild(feed.lastChild);
  }};
  ['ir_overtemp_alert','camera_offline','capture_failed','federation_degraded','system_info'].forEach(evName => {{
    es.addEventListener(evName, e => {{
      try {{ const d = JSON.parse(e.data); pushRow(d.event_type, d.source + ': ' + d.message); }} catch {{}}
    }});
  }});
  es.onopen = () => pushRow('SSE', '局域网实时告警通道已连接');
}}

refreshAll();
startSse();
setInterval(refreshAll, 15000);
</script>
</body>
</html>
"""
