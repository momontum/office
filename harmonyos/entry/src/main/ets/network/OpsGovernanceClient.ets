// P209 + P224: HarmonyOS Next (ArkTS) CamLedger Pro & NetOps Desk 局域网治理与 MCP 客户端
import { http } from '@kit.NetworkKit';

export interface ReadyzResponse {
  ok: boolean;
  status: string;
  mcp_sessions: number;
  request_id: string;
}

export interface CameraLedgerItem {
  id: number;
  cabinet: string;      // 汇集屏柜
  channel_no: string;   // 通道号
  camera_name: string;
  ip_address: string;
  status: 'online' | 'offline';
  remark: string;       // 备注
}

export interface IrHotspotItem {
  camera_name: string;
  cabinet: string;
  max_temp_c: number;
  threshold_c: number;
  sampled_at: string;
  is_alert: number;
}

export interface CaptureFindingItem {
  severity: string;
  code: string;
  cabinet: string;
  camera_name: string;
  detail: string;
  action: string;
}

export interface CaptureDiagnosticsResponse {
  ok: boolean;
  status: string;
  checked_cameras: number;
  findings_count: number;
  high_severity_count: number;
  findings: CaptureFindingItem[];
}

export interface GovernancePolicyResponse {
  ok: boolean;
  read_only_mode: boolean;
  max_body_bytes: number;
  allowed_cidrs: string[];
}

export interface SqliteMetaResponse {
  ok: boolean;
  journal_mode: string;
  quick_check: string;
  logical_sha256: string;
  table_counts: Record<string, number>;
}

export interface AuditLogItem {
  ts: number;
  actor: string;
  action: string;
  target: string;
  outcome: string;
  detail: string;
}

export interface AlertTicketItem {
  id: number;
  fingerprint: string;
  alertname: string;
  severity: string;
  cabinet: string;
  camera_name: string;
  summary: string;
  status: 'firing' | 'acked' | 'silenced' | 'resolved';
  ack_note: string;
  updated_at: string;
}

export interface RetentionStatusResponse {
  ok: boolean;
  snapshot_file_count: number;
  snapshot_total_mb: number;
  snapshot_quota_mb: number;
  quota_utilization_pct: number;
  patrol_runs_count: number;
  needs_cleanup: boolean;
}

interface JsonRpcResponse {
  jsonrpc: string;
  id: number;
  result?: Record<string, Object>;
  error?: { code: number; message: string };
}

export interface PeriodicActivity {
  period: string;
  start: string;
  end: string;
  patrol_runs: number;
  tickets_created: number;
  tickets_resolved: number;
}

export interface PeriodicOverview {
  ok: boolean;
  period: string;
  activity: PeriodicActivity;
}

export interface CabinetSlaItem {
  cabinet: string;
  online_cameras: number;
  total_cameras: number;
  availability_pct: number;
  mttr_minutes: number;
  sla_grade: string;
}

export interface CabinetSlaReport {
  ok: boolean;
  generated_at: string;
  cabinet_count: number;
  overall_availability_pct: number;
  overall_mttr_minutes: number;
  items: CabinetSlaItem[];
}

function validCount(value: number): boolean {
  return Number.isInteger(value) && value >= 0;
}

function validMetric(value: number): boolean {
  return Number.isFinite(value) && value >= 0;
}

function validPeriodic(data: PeriodicOverview, period: string): boolean {
  if (!data || data.ok !== true || data.period !== period || !data.activity) {
    return false;
  }
  const a = data.activity;
  return a.period === period && typeof a.start === 'string' && typeof a.end === 'string'
    && Number.isFinite(Date.parse(a.start)) && Number.isFinite(Date.parse(a.end))
    && Date.parse(a.start) <= Date.parse(a.end)
    && validCount(a.patrol_runs) && validCount(a.tickets_created) && validCount(a.tickets_resolved);
}

function validCabinetSla(data: CabinetSlaReport): boolean {
  return !!data && data.ok === true && typeof data.generated_at === 'string'
    && Number.isFinite(Date.parse(data.generated_at))
    && validCount(data.cabinet_count) && Array.isArray(data.items)
    && data.items.length === data.cabinet_count
    && validMetric(data.overall_availability_pct) && data.overall_availability_pct <= 100
    && validMetric(data.overall_mttr_minutes)
    && data.items.every((item: CabinetSlaItem) => !!item && typeof item.cabinet === 'string'
      && validCount(item.online_cameras) && validCount(item.total_cameras)
      && item.online_cameras <= item.total_cameras
      && validMetric(item.availability_pct) && item.availability_pct <= 100
      && validMetric(item.mttr_minutes) && typeof item.sla_grade === 'string');
}

export class OpsGovernanceClient {
  private readonly baseUrl: string;
  private mcpSessionId: string = '';
  private adminToken: string = '';
  private rpcSeq: number = 1;

  constructor(lanBaseUrl: string) {
    const normalized = lanBaseUrl.replace(/\/+$/, '');
    if (!this.isLanOrigin(normalized)) {
      throw new Error(`Security policy violation: non-LAN endpoint rejected (${normalized})`);
    }
    this.baseUrl = normalized;
  }

  private isLanOrigin(url: string): boolean {
    return /^https?:\/\/(127\.0\.0\.1|localhost|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?$/i.test(url);
  }

  private async requestJson<T>(
    path: string,
    method: http.RequestMethod,
    body?: Object,
    extraHeaders?: Record<string, string>
  ): Promise<{ status: number; headers: Record<string, string>; data: T }> {
    const client = http.createHttp();
    const headers: Record<string, string> = { 'Accept': 'application/json' };
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
    }
    if (extraHeaders) {
      const keys = Object.keys(extraHeaders);
      for (let i = 0; i < keys.length; i++) {
        headers[keys[i]] = extraHeaders[keys[i]];
      }
    }

    try {
      const resp = await client.request(`${this.baseUrl}${path}`, {
        method,
        header: headers,
        extraData: body !== undefined ? JSON.stringify(body) : undefined,
        connectTimeout: 5000,
        readTimeout: 8000,
        expectDataType: http.HttpDataType.STRING,
      });
      const rawText = (resp.result as string) || '{}';
      const normalizedHeaders: Record<string, string> = {};
      const respHeaderObj = (resp.header as Record<string, string>) || {};
      const hKeys = Object.keys(respHeaderObj);
      for (let i = 0; i < hKeys.length; i++) {
        normalizedHeaders[hKeys[i].toLowerCase()] = String(respHeaderObj[hKeys[i]]);
      }
      return {
        status: resp.responseCode,
        headers: normalizedHeaders,
        data: JSON.parse(rawText) as T,
      };
    } finally {
      client.destroy();
    }
  }

  async checkReadyz(): Promise<ReadyzResponse> {
    return (await this.requestJson<ReadyzResponse>('/api/v1/readyz', http.RequestMethod.GET)).data;
  }

  async listCameras(cabinet?: string, status?: 'online' | 'offline'): Promise<CameraLedgerItem[]> {
    const params: string[] = [];
    if (cabinet) {
      params.push(`cabinet=${encodeURIComponent(cabinet)}`);
    }
    if (status) {
      params.push(`status=${encodeURIComponent(status)}`);
    }
    const query = params.length > 0 ? `?${params.join('&')}` : '';
    const res = await this.requestJson<{ items: CameraLedgerItem[] }>(`/api/v1/cameras${query}`, http.RequestMethod.GET);
    return res.data.items || [];
  }

  async getTopIrHotspots(limit: number = 5): Promise<IrHotspotItem[]> {
    const res = await this.requestJson<{ items: IrHotspotItem[] }>(`/api/v1/ir/hotspots?limit=${limit}`, http.RequestMethod.GET);
    return res.data.items || [];
  }

  async getCaptureDiagnostics(activeProbe: boolean = false): Promise<CaptureDiagnosticsResponse> {
    const flag = activeProbe ? '1' : '0';
    return (await this.requestJson<CaptureDiagnosticsResponse>(
      `/api/v1/ir/capture-diagnostics?active_probe=${flag}`,
      http.RequestMethod.GET
    )).data;
  }

  async getGovernancePolicy(): Promise<GovernancePolicyResponse> {
    return (await this.requestJson<GovernancePolicyResponse>('/api/v1/governance/policy', http.RequestMethod.GET)).data;
  }

  async getSqliteMeta(): Promise<SqliteMetaResponse> {
    return (await this.requestJson<SqliteMetaResponse>('/api/v1/backup/sqlite-meta', http.RequestMethod.GET)).data;
  }

  async listAuditLogs(limit: number = 15): Promise<AuditLogItem[]> {
    const res = await this.requestJson<{ items: AuditLogItem[] }>(
      `/api/v1/governance/audit-logs?limit=${limit}`,
      http.RequestMethod.GET
    );
    return res.data.items || [];
  }

  async adminLogin(username: string, password: string): Promise<boolean> {
    const res = await this.requestJson<{ ok: boolean; access_token?: string }>(
      '/api/v1/auth/login',
      http.RequestMethod.POST,
      { 'username': username, 'password': password }
    );
    if (res.status === 200 && res.data.access_token) {
      this.adminToken = res.data.access_token;
      return true;
    }
    return false;
  }

  isAdminLoggedIn(): boolean {
    return this.adminToken.length > 0;
  }

  async listAlertTickets(status?: string): Promise<AlertTicketItem[]> {
    const q = status ? `?status=${encodeURIComponent(status)}` : '';
    const res = await this.requestJson<{ items: AlertTicketItem[] }>(`/api/v1/alerts/tickets${q}`, http.RequestMethod.GET);
    return res.data.items || [];
  }

  async ackAlertTicket(ticketId: number, action: 'ack' | 'resolve', note: string): Promise<boolean> {
    if (!this.adminToken) {
      throw new Error('Admin login required before acknowledging alert tickets.');
    }
    const res = await this.requestJson<{ ok: boolean }>(
      `/api/v1/alerts/tickets/${ticketId}/ack`,
      http.RequestMethod.POST,
      { 'action': action, 'note': note },
      { 'Authorization': `Bearer ${this.adminToken}` }
    );
    return res.status === 200 && res.data.ok;
  }

  async getLatestPatrolReportJson(): Promise<{ ok: boolean; run?: { id: number; status: string; report_md: string; finished_at: string } }> {
    const res = await this.requestJson<{ ok: boolean; run?: { id: number; status: string; report_md: string; finished_at: string } }>(
      '/api/v1/patrol/latest/report?format=json',
      http.RequestMethod.GET
    );
    return res.data;
  }

  async getRetentionStatus(): Promise<RetentionStatusResponse> {
    return (await this.requestJson<RetentionStatusResponse>('/api/v1/storage/retention/status', http.RequestMethod.GET)).data;
  }

  async listRunbookExecutions(limit: number = 15): Promise<Record<string, Object>[]> {
    const res = await this.requestJson<{ items: Record<string, Object>[] }>(`/api/v1/runbooks/executions?limit=${limit}`, http.RequestMethod.GET);
    return res.data.items || [];
  }

  async getAuthMe(): Promise<{ ok: boolean; username?: string; role?: string }> {
    const hdrs: Record<string, string> = this.adminToken ? { 'Authorization': `Bearer ${this.adminToken}` } : {};
    return (await this.requestJson<{ ok: boolean; username?: string; role?: string }>('/api/v1/auth/me', http.RequestMethod.GET, undefined, hdrs)).data;
  }

  async getSiteHealthCheck(): Promise<{ ok: boolean; score: number; grade: string; status: string }> {
    return (await this.requestJson<{ ok: boolean; score: number; grade: string; status: string }>('/api/v1/diagnostics/health-check', http.RequestMethod.GET)).data;
  }

  async getTlsStatus(): Promise<{ ok: boolean; enabled: boolean; protocol: string }> {
    return (await this.requestJson<{ ok: boolean; enabled: boolean; protocol: string }>('/api/v1/security/tls-status', http.RequestMethod.GET)).data;
  }

  async getMcpCapabilities(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/mcp/capabilities', http.RequestMethod.GET)).data;
  }

  async listNotificationChannels(): Promise<Record<string, Object>[]> {
    const res = await this.requestJson<{ items: Record<string, Object>[] }>('/api/v1/notifications/channels', http.RequestMethod.GET);
    return res.data.items || [];
  }

  async getBackupSchedulerStatus(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/backup/scheduler', http.RequestMethod.GET)).data;
  }

  async getNotificationBridgeStatus(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/notifications/bridge', http.RequestMethod.GET)).data;
  }

  async getCabinetSummaryReport(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/reports/cabinet-summary', http.RequestMethod.GET)).data;
  }

  async getIrTrends(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/ir/trends', http.RequestMethod.GET)).data;
  }

  async getUpgradePreflight(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/system/upgrade-preflight', http.RequestMethod.GET)).data;
  }

  async getSystemOverview(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/system/overview', http.RequestMethod.GET)).data;
  }

  async searchKbRanked(query: string): Promise<Array<Record<string, Object>>> {
    const res = await this.requestJson<{ items: Array<Record<string, Object>> }>(`/api/v1/kb/search/ranked?q=${encodeURIComponent(query)}`, http.RequestMethod.GET);
    return res.data.items || [];
  }

  async listMaintenanceWindows(): Promise<Array<Record<string, Object>>> {
    const res = await this.requestJson<{ items: Array<Record<string, Object>> }>('/api/v1/maintenance/windows', http.RequestMethod.GET);
    return res.data.items || [];
  }

  async listShiftHandovers(): Promise<Array<Record<string, Object>>> {
    const res = await this.requestJson<{ items: Array<Record<string, Object>> }>('/api/v1/handovers', http.RequestMethod.GET);
    return res.data.items || [];
  }

  async getThermalProfiles(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/ir/profiles', http.RequestMethod.GET)).data;
  }

  async getOpsDigestMarkdown(): Promise<string> {
    const res = await this.requestJson<{ markdown?: string }>('/api/v1/reports/ops-digest', http.RequestMethod.GET);
    return res.data.markdown || '';
  }

  async getLedgerQualityAudit(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/cameras/quality-audit', http.RequestMethod.GET)).data;
  }

  async getFederationFailoverPlan(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/federation/failover-plan', http.RequestMethod.GET)).data;
  }

  async getFederationSyncTrends(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/federation/sync/trends', http.RequestMethod.GET)).data;
  }

  async getGovernanceSnapshot(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/system/governance-snapshot', http.RequestMethod.GET)).data;
  }

  async getMcpHealth(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/mcp/health', http.RequestMethod.GET)).data;
  }

  async listAlertEscalationLogs(limit: number = 20): Promise<Array<Record<string, Object>>> {
    const res = await this.requestJson<{ items: Array<Record<string, Object>> }>(`/api/v1/alerts/escalation/logs?limit=${limit}`, http.RequestMethod.GET);
    return res.data.items || [];
  }

  async getEscalationSchedulerStatus(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/alerts/escalation/scheduler', http.RequestMethod.GET)).data;
  }

  async getCameraLifecycleTimeline(cameraId: number, limit: number = 30): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>(`/api/v1/cameras/${cameraId}/timeline?limit=${limit}`, http.RequestMethod.GET)).data;
  }

  async getOncallShifts(hour?: number): Promise<Record<string, Object>> {
    const qs = hour !== undefined ? `?hour=${hour}` : '';
    return (await this.requestJson<Record<string, Object>>(`/api/v1/oncall/shifts${qs}`, http.RequestMethod.GET)).data;
  }

  async getFirmwareAuditReport(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/cameras/firmware-audit', http.RequestMethod.GET)).data;
  }

  async getOncallRoutePreview(hour?: number): Promise<Record<string, Object>> {
    const qs = hour !== undefined ? `?hour=${hour}` : '';
    return (await this.requestJson<Record<string, Object>>(`/api/v1/oncall/route-preview${qs}`, http.RequestMethod.GET)).data;
  }

  async getFirmwareUpgradePlan(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/cameras/firmware-audit/upgrade-plan?format=json', http.RequestMethod.GET)).data;
  }

  async getOncallSummary(hour?: number): Promise<Record<string, Object>> {
    const qs = hour !== undefined ? `?hour=${hour}` : '';
    return (await this.requestJson<Record<string, Object>>(`/api/v1/oncall/summary${qs}`, http.RequestMethod.GET)).data;
  }

  async scheduleFirmwareMaintenance(autoSilence: boolean = true, dryRun: boolean = false): Promise<Record<string, Object>> {
    const payload = JSON.stringify({ auto_silence: autoSilence, dry_run: dryRun });
    return (await this.requestJson<Record<string, Object>>('/api/v1/cameras/firmware-audit/schedule-maintenance', http.RequestMethod.POST, payload)).data;
  }

  async listReportArchives(reportType?: string, query?: string): Promise<Array<Record<string, Object>>> {
    const parts: string[] = [];
    if (reportType) parts.push(`report_type=${encodeURIComponent(reportType)}`);
    if (query) parts.push(`q=${encodeURIComponent(query)}`);
    const qs = parts.length ? `?${parts.join('&')}` : '';
    const res = await this.requestJson<{ items: Array<Record<string, Object>> }>(`/api/v1/reports/archives${qs}`, http.RequestMethod.GET);
    return res.data.items || [];
  }

  async listCameraTags(tag?: string): Promise<Record<string, Object>> {
    const qs = tag ? `?tag=${encodeURIComponent(tag)}` : '';
    return (await this.requestJson<Record<string, Object>>(`/api/v1/cameras/tags${qs}`, http.RequestMethod.GET)).data;
  }

  async getP400GrandSignoff(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/system/p400-signoff', http.RequestMethod.GET)).data;
  }

  async getCabinetSlaReport(): Promise<CabinetSlaReport> {
    const res = await this.requestJson<CabinetSlaReport>('/api/v1/reports/cabinet-sla?format=json', http.RequestMethod.GET);
    if (res.status !== 200 || !validCabinetSla(res.data)) {
      throw new Error('SLA_REPORT_UNAVAILABLE');
    }
    return res.data;
  }

  async listRunbookAutoTriggers(): Promise<Array<Record<string, Object>>> {
    const res = await this.requestJson<{ items: Array<Record<string, Object>> }>('/api/v1/runbooks/auto-triggers', http.RequestMethod.GET);
    return res.data.items || [];
  }

  async getSystemSchedulers(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/system/schedulers', http.RequestMethod.GET)).data;
  }

  async getPeriodicOpsSummary(period: string = 'weekly'): Promise<PeriodicOverview> {
    if (period !== 'weekly' && period !== 'monthly') {
      throw new Error('INVALID_PERIOD');
    }
    const res = await this.requestJson<PeriodicOverview>(`/api/v1/reports/periodic/summary?period=${encodeURIComponent(period)}`, http.RequestMethod.GET);
    if (res.status !== 200 || !validPeriodic(res.data, period)) {
      throw new Error('PERIODIC_REPORT_UNAVAILABLE');
    }
    return res.data;
  }

  async get200EndpointsSignoff(): Promise<Record<string, Object>> {
    return (await this.requestJson<Record<string, Object>>('/api/v1/system/200-endpoints-signoff', http.RequestMethod.GET)).data;
  }

  async mcpReadResource(uri: string): Promise<JsonRpcResponse> {
    if (!this.mcpSessionId) {
      await this.mcpInitialize();
    }
    return (await this.requestJson<JsonRpcResponse>(
      '/mcp',
      http.RequestMethod.POST,
      { jsonrpc: '2.0', id: this.rpcSeq++, method: 'resources/read', params: { uri } },
      { 'Mcp-Session-Id': this.mcpSessionId }
    )).data;
  }

  async mcpGetPrompt(name: string, args: Record<string, Object> = {}): Promise<JsonRpcResponse> {
    if (!this.mcpSessionId) {
      await this.mcpInitialize();
    }
    return (await this.requestJson<JsonRpcResponse>(
      '/mcp',
      http.RequestMethod.POST,
      { jsonrpc: '2.0', id: this.rpcSeq++, method: 'prompts/get', params: { name, arguments: args } },
      { 'Mcp-Session-Id': this.mcpSessionId }
    )).data;
  }

  async mcpInitialize(appName: string = 'CamLedgerPro-HarmonyOS'): Promise<string> {
    const res = await this.requestJson<JsonRpcResponse>('/mcp', http.RequestMethod.POST, {
      jsonrpc: '2.0',
      id: this.rpcSeq++,
      method: 'initialize',
      params: { clientInfo: { name: appName, version: '2.4.0' } },
    });
    this.mcpSessionId = res.headers['mcp-session-id'] || '';
    return this.mcpSessionId;
  }

  async mcpCallTool(toolName: string, args: Record<string, Object>): Promise<JsonRpcResponse> {
    if (!this.mcpSessionId) {
      await this.mcpInitialize();
    }
    return (await this.requestJson<JsonRpcResponse>(
      '/mcp',
      http.RequestMethod.POST,
      { jsonrpc: '2.0', id: this.rpcSeq++, method: 'tools/call', params: { name: toolName, arguments: args } },
      { 'Mcp-Session-Id': this.mcpSessionId }
    )).data;
  }

  async mcpCloseSession(): Promise<boolean> {
    if (!this.mcpSessionId) {
      return false;
    }
    const res = await this.requestJson<{ ok: boolean }>(
      '/mcp',
      http.RequestMethod.DELETE,
      undefined,
      { 'Mcp-Session-Id': this.mcpSessionId }
    );
    this.mcpSessionId = '';
    return res.status === 200 && res.data.ok;
  }
}
