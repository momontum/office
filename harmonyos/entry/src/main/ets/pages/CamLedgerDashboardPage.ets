// P214 + P233: HarmonyOS Next (ArkUI) CamLedger Pro 台账与红外热点巡检页（支持多主机切换与离线快照降级）
import { common } from '@kit.AbilityKit';
import {
  CameraLedgerItem,
  IrHotspotItem,
  OpsGovernanceClient
} from '../network/OpsGovernanceClient';
import { LanHostProfile, OpsHostStore } from '../storage/OpsHostStore';
import { OpsAlertStreamClient, RealtimeAlertMessage } from '../network/OpsAlertStreamClient';

@Entry
@Component
struct CamLedgerDashboardPage {
  @State activeHost: LanHostProfile = {
    id: 'host-primary',
    label: '主运维工作台 (LAN)',
    baseUrl: 'http://192.168.10.100:8765',
    lastConnectedAt: '',
  };
  @State hosts: LanHostProfile[] = [];
  @State readyStatus: string = '未检测';
  @State offlineFallbackBanner: string = '';
  @State selectedFilter: 'all' | 'offline' = 'all';
  @State cabinetKeyword: string = '';
  @State cameras: CameraLedgerItem[] = [];
  @State hotspots: IrHotspotItem[] = [];
  @State kbAdviceText: string = '';
  @State liveAlertBanner: string = '';

  private client: OpsGovernanceClient | null = null;
  private alertStream: OpsAlertStreamClient | null = null;
  private hostStore: OpsHostStore = new OpsHostStore();

  aboutToAppear(): void {
    this.bootstrap();
  }

  aboutToDisappear(): void {
    if (this.alertStream) {
      this.alertStream.stop();
    }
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
      // 预览器无 UIAbilityContext 时回退默认主机配置
    }
    await this.connectAndSync();
  }

  private async switchNextHost(): Promise<void> {
    if (this.hosts.length <= 1) {
      return;
    }
    const idx = this.hosts.findIndex((h) => h.id === this.activeHost.id);
    const next = this.hosts[(idx + 1) % this.hosts.length];
    this.activeHost = next;
    await this.hostStore.setActiveHost(next.id);
    await this.connectAndSync();
  }

  private async connectAndSync(): Promise<void> {
    try {
      this.offlineFallbackBanner = '';
      this.client = new OpsGovernanceClient(this.activeHost.baseUrl);
      const probe = await this.client.checkReadyz();
      this.readyStatus = probe.ok ? `在线就绪 (MCP:${probe.mcp_sessions})` : '服务降级';
      await this.refreshLedgerAndHotspots();
      if (this.alertStream) { this.alertStream.stop(); }
      this.alertStream = new OpsAlertStreamClient(this.activeHost.baseUrl);
      this.alertStream.start((ev: RealtimeAlertMessage) => {
        this.liveAlertBanner = `[${ev.severity.toUpperCase()}] ${ev.source}: ${ev.message}`;
      });
    } catch (err) {
      this.readyStatus = '局域网离线';
      const cached = await this.hostStore.loadOfflineSnapshot(this.activeHost.id);
      if (cached) {
        this.cameras = cached.cameras;
        this.hotspots = cached.hotspots;
        this.offlineFallbackBanner = `已启用离线快照降级（缓存时间: ${cached.cachedAt}）`;
      } else {
        this.offlineFallbackBanner = `连接失败且无本地缓存: ${String(err)}`;
      }
    }
  }

  private async refreshLedgerAndHotspots(): Promise<void> {
    if (!this.client) {
      return;
    }
    const statusParam = this.selectedFilter === 'offline' ? 'offline' : undefined;
    const cabinetParam = this.cabinetKeyword.trim().length > 0 ? this.cabinetKeyword.trim() : undefined;
    this.cameras = await this.client.listCameras(cabinetParam, statusParam);
    this.hotspots = await this.client.getTopIrHotspots(5);

    // 仅在全量视图下刷新离线快照，避免筛选子集覆盖完整缓存
    if (!statusParam && !cabinetParam) {
      try {
        await this.hostStore.saveOfflineSnapshot(this.activeHost.id, this.cameras, this.hotspots);
      } catch {
        // 忽略预览器存储不可用
      }
    }
  }

  private async diagnoseViaMcp(symptomKeyword: string): Promise<void> {
    if (!this.client) {
      return;
    }
    try {
      const resp = await this.client.mcpCallTool('search_ops_kb', { 'keyword': symptomKeyword });
      this.kbAdviceText = resp.result ? JSON.stringify(resp.result) : `MCP 错误: ${resp.error?.message || ''}`;
    } catch (err) {
      this.kbAdviceText = `排障查询异常: ${String(err)}`;
    }
  }

  build() {
    Column({ space: 10 }) {
      Row() {
        Column({ space: 2 }) {
          Text('CamLedger Pro 运维工作台')
            .fontSize(19)
            .fontWeight(FontWeight.Bold)
          Text(`${this.activeHost.label} · ${this.activeHost.baseUrl}`)
            .fontSize(11)
            .fontColor('#607D8B')
        }
        Blank()
        Button('切主机')
          .fontSize(12)
          .height(28)
          .margin({ right: 6 })
          .onClick(() => {
            this.switchNextHost();
          })
        Text(this.readyStatus)
          .fontSize(12)
          .fontColor(this.readyStatus.startsWith('在线') ? '#2E7D32' : '#D32F2F')
      }.width('100%')

      if (this.liveAlertBanner.length > 0) {
        Text(`实时告警: ${this.liveAlertBanner}`)
          .fontSize(12)
          .fontColor('#B71C1C')
          .padding(8)
          .backgroundColor('#FFEBEE')
          .borderRadius(6)
          .width('100%')
      }

      if (this.offlineFallbackBanner.length > 0) {
        Text(this.offlineFallbackBanner)
          .fontSize(12)
          .fontColor('#E65100')
          .padding(8)
          .backgroundColor('#FFF3E0')
          .borderRadius(6)
          .width('100%')
      }

      Column({ space: 6 }) {
        Row() {
          Text('红外测温 Top-5 热点').fontSize(15).fontWeight(FontWeight.Medium)
          Blank()
          Button('抓图排查(MCP)')
            .fontSize(12)
            .height(28)
            .onClick(() => {
              this.diagnoseViaMcp('抓图');
            })
        }.width('100%')

        ForEach(this.hotspots, (item: IrHotspotItem) => {
          Row() {
            Text(`${item.cabinet} · ${item.camera_name}`).fontSize(13).maxLines(1)
            Blank()
            Text(`${item.max_temp_c.toFixed(1)}°C`)
              .fontSize(14)
              .fontWeight(FontWeight.Bold)
              .fontColor(item.is_alert === 1 ? '#D32F2F' : '#2E7D32')
          }.width('100%').padding({ top: 3, bottom: 3 })
        }, (item: IrHotspotItem) => `${item.cabinet}_${item.camera_name}`)
      }
      .width('100%')
      .padding(12)
      .backgroundColor('#F6F8FA')
      .borderRadius(10)

      Row({ space: 8 }) {
        TextInput({ placeholder: '按汇集屏柜筛选 (如 A1)', text: this.cabinetKeyword })
          .layoutWeight(1)
          .onChange((val: string) => {
            this.cabinetKeyword = val;
          })
        Button(this.selectedFilter === 'offline' ? '仅看离线' : '全部点位')
          .onClick(() => {
            this.selectedFilter = this.selectedFilter === 'offline' ? 'all' : 'offline';
            this.refreshLedgerAndHotspots();
          })
        Button('查询')
          .onClick(() => {
            this.refreshLedgerAndHotspots();
          })
      }.width('100%')

      List({ space: 8 }) {
        ForEach(this.cameras, (cam: CameraLedgerItem) => {
          ListItem() {
            Column({ space: 4 }) {
              Row() {
                Text(`${cam.cabinet} [${cam.channel_no}] ${cam.camera_name}`).fontSize(14).fontWeight(FontWeight.Medium)
                Blank()
                Text(cam.status === 'online' ? '在线' : '离线')
                  .fontSize(12)
                  .fontColor(cam.status === 'online' ? '#2E7D32' : '#D32F2F')
              }.width('100%')
              Text(`IP: ${cam.ip_address} | 备注: ${cam.remark || '无'}`).fontSize(12).fontColor('#666666').width('100%')
            }.padding(10).width('100%').backgroundColor('#FFFFFF').borderRadius(8)
          }
        }, (cam: CameraLedgerItem) => `${cam.id}_${cam.channel_no}`)
      }
      .layoutWeight(1)
      .width('100%')

      if (this.kbAdviceText.length > 0) {
        Text(`MCP 排障建议: ${this.kbAdviceText}`)
          .fontSize(12)
          .fontColor('#1565C0')
          .padding(8)
          .backgroundColor('#E3F2FD')
          .borderRadius(8)
          .width('100%')
      }
    }
    .padding(16)
    .width('100%')
    .height('100%')
  }
}
