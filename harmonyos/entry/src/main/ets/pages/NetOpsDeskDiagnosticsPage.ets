// P224 + P238: HarmonyOS Next (ArkUI) NetOps Desk 治理与诊断台（支持多主机切换与离线诊断缓存降级）
import { common } from '@kit.AbilityKit';
import {
  AuditLogItem,
  CaptureFindingItem,
  OpsGovernanceClient
} from '../network/OpsGovernanceClient';
import { LanHostProfile, OpsHostStore } from '../storage/OpsHostStore';

@Entry
@Component
struct NetOpsDeskDiagnosticsPage {
  @State activeHost: LanHostProfile = {
    id: 'host-primary',
    label: '主运维工作台 (LAN)',
    baseUrl: 'http://192.168.10.100:8765',
    lastConnectedAt: '',
  };
  @State hosts: LanHostProfile[] = [];
  @State offlineDiagBanner: string = '';
  @State policySummary: string = '策略加载中...';
  @State sqliteDigest: string = 'WAL 检查中...';
  @State diagStatus: string = '待诊断';
  @State findings: CaptureFindingItem[] = [];
  @State auditLogs: AuditLogItem[] = [];
  @State activeProbe: boolean = false;
  @State mcpDiagOutput: string = '';
  @State qualityScoreText: string = '质量体检: 待检测';
  @State failoverPrimaryText: string = '主备节点: 待评估';

  private client: OpsGovernanceClient | null = null;
  private hostStore: OpsHostStore = new OpsHostStore();

  aboutToAppear(): void {
    this.bootstrap();
  }

  aboutToDisappear(): void {
    if (this.client) {
      this.client.mcpCloseSession();
    }
  }

  private async bootstrap(): Promise<void> {
    try {
      const ctx = getContext(this) as common.UIAbilityContext;
      await this.hostStore.init(ctx);
      this.hosts = await this.hostStore.listHosts();
      this.activeHost = await this.hostStore.getActiveHost();
    } catch {
      // 预览器环境回退默认配置
    }
    await this.loadOverview();
  }

  private async switchNextHost(): Promise<void> {
    if (this.hosts.length <= 1) {
      return;
    }
    const idx = this.hosts.findIndex((h) => h.id === this.activeHost.id);
    const next = this.hosts[(idx + 1) % this.hosts.length];
    this.activeHost = next;
    await this.hostStore.setActiveHost(next.id);
    await this.loadOverview();
  }

  private async loadOverview(): Promise<void> {
    try {
      this.offlineDiagBanner = '';
      this.client = new OpsGovernanceClient(this.activeHost.baseUrl);
      const pol = await this.client.getGovernancePolicy();
      this.policySummary = `${pol.read_only_mode ? '只读保护已启用' : '读写模式'} | 白名单网段 ${pol.allowed_cidrs.length} 条`;

      const meta = await this.client.getSqliteMeta();
      this.sqliteDigest = `WAL=${meta.journal_mode} | ${meta.quick_check} | SHA=${meta.logical_sha256.substring(0, 12)}`;

      this.auditLogs = await this.client.listAuditLogs(10);
      try {
        const qa = await this.client.getLedgerQualityAudit();
        this.qualityScoreText = `质量体检: ${qa['quality_score'] ?? '-'}分 (问题 ${qa['issues_count'] ?? 0})`;
        const fp = await this.client.getFederationFailoverPlan();
        const pri = fp['primary_node'] as Record<string, Object> | undefined;
        this.failoverPrimaryText = `主备节点: ${pri ? pri['node_name'] : '无可用'}`;
      } catch {
        // 忽略弱网降级
      }
      await this.runDiagnostics();

      try {
        await this.hostStore.saveDiagnosticsSnapshot(
          this.activeHost.id,
          this.policySummary,
          this.sqliteDigest,
          this.diagStatus,
          this.findings
        );
      } catch {
        // 忽略预览器无存储上下文
      }
    } catch (err) {
      const cached = await this.hostStore.loadDiagnosticsSnapshot(this.activeHost.id);
      if (cached) {
        this.policySummary = cached.policySummary;
        this.sqliteDigest = cached.sqliteDigest;
        this.diagStatus = `${cached.diagStatus} [离线快照]`;
        this.findings = cached.findings;
        this.offlineDiagBanner = `主机离线，展示本地诊断缓存（时间: ${cached.cachedAt}）`;
      } else {
        this.diagStatus = `连接失败: ${String(err)}`;
        this.offlineDiagBanner = '主机离线且无本地诊断缓存';
      }
    }
  }

  private async runDiagnostics(): Promise<void> {
    if (!this.client) {
      return;
    }
    const res = await this.client.getCaptureDiagnostics(this.activeProbe);
    this.diagStatus = `${res.status} (已检 ${res.checked_cameras} 台 / 高危 ${res.high_severity_count})`;
    this.findings = res.findings || [];
  }

  private async runMcpDiagnosticTool(): Promise<void> {
    if (!this.client) {
      return;
    }
    const resp = await this.client.mcpCallTool('diagnose_ir_capture', { 'active_probe': this.activeProbe });
    this.mcpDiagOutput = resp.result ? JSON.stringify(resp.result) : String(resp.error?.message || '无响应');
  }

  build() {
    Column({ space: 10 }) {
      Row() {
        Column({ space: 2 }) {
          Text('NetOps Desk 治理与诊断台').fontSize(19).fontWeight(FontWeight.Bold)
          Text(`${this.activeHost.label} · ${this.activeHost.baseUrl}`).fontSize(11).fontColor('#607D8B')
        }
        Blank()
        Button('切主机')
          .fontSize(12)
          .height(28)
          .margin({ right: 6 })
          .onClick(() => {
            this.switchNextHost();
          })
        Button('刷新巡检')
          .fontSize(12)
          .height(28)
          .onClick(() => {
            this.loadOverview();
          })
      }.width('100%')

      if (this.offlineDiagBanner.length > 0) {
        Text(this.offlineDiagBanner)
          .fontSize(12)
          .fontColor('#E65100')
          .padding(8)
          .backgroundColor('#FFF3E0')
          .borderRadius(6)
          .width('100%')
      }

      Column({ space: 6 }) {
        Text(`安全策略: ${this.policySummary}`).fontSize(13).fontColor('#1B5E20')
        Text(`本地库校验: ${this.sqliteDigest}`).fontSize(12).fontColor('#455A64')
        Text(`${this.qualityScoreText} | ${this.failoverPrimaryText}`).fontSize(12).fontColor('#0D47A1')
      }
      .width('100%')
      .padding(10)
      .backgroundColor('#F1F8E9')
      .borderRadius(8)

      Row({ space: 8 }) {
        Text(`抓图诊断: ${this.diagStatus}`).fontSize(13).fontWeight(FontWeight.Medium).layoutWeight(1)
        Button(this.activeProbe ? '主动探口:开' : '主动探口:关')
          .fontSize(12)
          .height(28)
          .onClick(() => {
            this.activeProbe = !this.activeProbe;
            this.runDiagnostics();
          })
        Button('MCP 诊断')
          .fontSize(12)
          .height(28)
          .onClick(() => {
            this.runMcpDiagnosticTool();
          })
      }.width('100%')

      List({ space: 6 }) {
        ForEach(this.findings, (f: CaptureFindingItem) => {
          ListItem() {
            Column({ space: 4 }) {
              Row() {
                Text(`[${f.severity.toUpperCase()}] ${f.code}`)
                  .fontSize(13)
                  .fontWeight(FontWeight.Bold)
                  .fontColor(f.severity === 'high' ? '#D32F2F' : '#E65100')
                Blank()
                Text(`${f.cabinet} · ${f.camera_name}`).fontSize(12).fontColor('#555555')
              }.width('100%')
              Text(f.detail).fontSize(12).fontColor('#333333')
              Text(`处置建议: ${f.action}`).fontSize(12).fontColor('#1565C0')
            }
            .padding(10)
            .width('100%')
            .backgroundColor('#FFFFFF')
            .borderRadius(8)
          }
        }, (f: CaptureFindingItem) => `${f.code}_${f.camera_name}`)
      }
      .layoutWeight(1)
      .width('100%')

      if (this.mcpDiagOutput.length > 0) {
        Text(`MCP 输出: ${this.mcpDiagOutput.substring(0, 220)}`)
          .fontSize(11)
          .fontColor('#0D47A1')
          .padding(8)
          .backgroundColor('#E3F2FD')
          .borderRadius(6)
          .width('100%')
      }

      Text(`近期安全审计 (${this.auditLogs.length} 条)`).fontSize(13).fontWeight(FontWeight.Medium).width('100%')
    }
    .padding(16)
    .width('100%')
    .height('100%')
  }
}
