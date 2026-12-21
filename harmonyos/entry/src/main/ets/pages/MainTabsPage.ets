// P299: HarmonyOS Next (ArkUI) 统一四标签主导航框架（整合 CamLedger Pro / NetOps Desk / 巡检工单 / MCP 助手）
import { common } from '@kit.AbilityKit';
import { OpsGovernanceClient } from '../network/OpsGovernanceClient';
import { LanHostProfile, OpsHostStore } from '../storage/OpsHostStore';

@Entry
@Component
struct MainTabsPage {
  @State currentIndex: number = 0;
  @State activeHost: LanHostProfile = {
    id: 'host-primary',
    label: '主运维工作台 (LAN)',
    baseUrl: 'http://192.168.10.100:8765',
    lastConnectedAt: '',
  };
  @State overviewText: string = '正在加载 v3.5.0 全站运行态...';
  @State trendSummary: string = '待分析红外温升趋势';
  @State preflightStatus: string = '未执行升级预检';
  @State qaAndFedSummary: string = '质量分: - | 联邦趋势: -';
  @State oncallAndFwSummary: string = '当班: - | 固件合规: -';

  private client: OpsGovernanceClient | null = null;
  private hostStore: OpsHostStore = new OpsHostStore();
  private tabsController: TabsController = new TabsController();

  aboutToAppear(): void {
    this.bootstrap();
  }

  private async bootstrap(): Promise<void> {
    try {
      const ctx = getContext(this) as common.UIAbilityContext;
      await this.hostStore.init(ctx);
      this.activeHost = await this.hostStore.getActiveHost();
    } catch {
      // 预览器回退默认局域网主机
    }
    this.client = new OpsGovernanceClient(this.activeHost.baseUrl);
    await this.refreshOverview();
  }

  private async refreshOverview(): Promise<void> {
    if (!this.client) {
      return;
    }
    try {
      const ov = await this.client.getSystemOverview();
      this.overviewText = `v${ov['version'] || '3.5.0'} · 端点 ${ov['endpoints_total'] || 100} · 在线 ${ov['cameras_online']}/${ov['cameras_total']} · 越限 ${ov['ir_alert_count']}`;
      const tr = await this.client.getIrTrends();
      this.trendSummary = `温升分析 ${tr['total_cameras_analyzed'] || 0} 台 · 异常趋势 ${tr['anomaly_count'] || 0} 台`;
      const pf = await this.client.getUpgradePreflight();
      this.preflightStatus = pf['upgrade_ready'] ? `升级预检通过 (${pf['passed_count']}/${pf['total_count']})` : '预检存在待处理项';
      const qa = await this.client.getLedgerQualityAudit();
      const ft = await this.client.getFederationSyncTrends();
      this.qaAndFedSummary = `质量分: ${qa['quality_score'] ?? '-'} | 联邦趋势: ${ft['stability'] ?? '-'}`;
      const onc = await this.client.getOncallShifts();
      const fw = await this.client.getFirmwareAuditReport();
      const act = onc['active_shift'] as Record<string, Object> | undefined;
      this.oncallAndFwSummary = `当班: ${act ? act['oncall_actor'] : '未排班'} | 固件合规: ${fw['compliance_rate_pct'] ?? 0}%`;
    } catch (err) {
      this.overviewText = `局域网连接异常: ${String(err)}`;
    }
  }

  build() {
    Column() {
      // 顶部全局状态条
      Row() {
        Column({ space: 2 }) {
          Text('CamLedger Pro & NetOps Desk').fontSize(17).fontWeight(FontWeight.Bold)
          Text(`${this.activeHost.label} · ${this.overviewText}`).fontSize(11).fontColor('#546E7A')
        }
        Blank()
        Button('刷新')
          .fontSize(12)
          .height(28)
          .onClick(() => {
            this.refreshOverview();
          })
      }
      .width('100%')
      .padding({ left: 16, right: 16, top: 10, bottom: 8 })
      .backgroundColor('#F8FAFC')

      Tabs({ barPosition: BarPosition.End, controller: this.tabsController, index: this.currentIndex }) {
        TabContent() {
          Column({ space: 10 }) {
            Text('台账与红外热点总览 (CamLedger Pro)').fontSize(16).fontWeight(FontWeight.Bold)
            Text(this.trendSummary).fontSize(13).fontColor('#D84315')
            Text('路由入口：CamLedgerDashboardPage.ets（支持多主机切换、SSE 实时告警横幅与断网快照降级）')
              .fontSize(12).fontColor('#607D8B')
          }.padding(16).width('100%').height('100%').alignItems(HorizontalAlign.Start)
        }.tabBar('台账热点')

        TabContent() {
          Column({ space: 10 }) {
            Text('治理诊断与升级预检 (NetOps Desk)').fontSize(16).fontWeight(FontWeight.Bold)
            Text(this.preflightStatus).fontSize(13).fontColor('#2E7D32')
            Text(this.qaAndFedSummary).fontSize(12).fontColor('#0D47A1')
            Text(this.oncallAndFwSummary).fontSize(12).fontColor('#4A148C')
            Text('路由入口：NetOpsDeskDiagnosticsPage.ets（策略核验、SQLite SHA-256、主动探口诊断）')
              .fontSize(12).fontColor('#607D8B')
          }.padding(16).width('100%').height('100%').alignItems(HorizontalAlign.Start)
        }.tabBar('诊断治理')

        TabContent() {
          Column({ space: 10 }) {
            Text('巡检日报与告警工单处置').fontSize(16).fontWeight(FontWeight.Bold)
            Text('路由入口：PatrolReportTicketPage.ets（内存态 RBAC 认证、ACK/RESOLVE、日报 Markdown 预览）')
              .fontSize(12).fontColor('#607D8B')
          }.padding(16).width('100%').height('100%').alignItems(HorizontalAlign.Start)
        }.tabBar('巡检工单')

        TabContent() {
          Column({ space: 10 }) {
            Text('MCP 排障助手 (16 Tools / 5 Resources / 3 Prompts)').fontSize(16).fontWeight(FontWeight.Bold)
            Text('路由入口：McpAssistantPage.ets（一键渲染排障 Prompt 与只读资源速览）')
              .fontSize(12).fontColor('#607D8B')
          }.padding(16).width('100%').height('100%').alignItems(HorizontalAlign.Start)
        }.tabBar('MCP助手')
      }
      .layoutWeight(1)
      .onChange((idx: number) => {
        this.currentIndex = idx;
      })
    }
    .width('100%')
    .height('100%')
  }
}
