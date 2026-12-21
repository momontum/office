// P303: HarmonyOS Next (ArkUI) 计划检修维护窗口与知识库全文检索页
import { common } from '@kit.AbilityKit';
import { OpsGovernanceClient } from '../network/OpsGovernanceClient';
import { LanHostProfile, OpsHostStore } from '../storage/OpsHostStore';

@Entry
@Component
struct MaintenanceCalendarPage {
  @State activeHost: LanHostProfile = {
    id: 'host-primary',
    label: '主运维工作台 (LAN)',
    baseUrl: 'http://192.168.10.100:8765',
    lastConnectedAt: '',
  };
  @State kbQuery: string = '抓图 红外';
  @State kbResults: Array<Record<string, Object>> = [];
  @State windows: Array<Record<string, Object>> = [];
  @State statusTip: string = '';

  private client: OpsGovernanceClient | null = null;
  private hostStore: OpsHostStore = new OpsHostStore();

  aboutToAppear(): void {
    this.bootstrap();
  }

  private async bootstrap(): Promise<void> {
    try {
      const ctx = getContext(this) as common.UIAbilityContext;
      await this.hostStore.init(ctx);
      this.activeHost = await this.hostStore.getActiveHost();
    } catch {
      // 预览器回退
    }
    this.client = new OpsGovernanceClient(this.activeHost.baseUrl);
    await this.refreshData();
  }

  private async refreshData(): Promise<void> {
    if (!this.client) {
      return;
    }
    try {
      this.windows = await this.client.listMaintenanceWindows();
      this.kbResults = await this.client.searchKbRanked(this.kbQuery);
      this.statusTip = `已加载 ${this.windows.length} 个检修窗口，命中 ${this.kbResults.length} 条知识`;
    } catch (err) {
      this.statusTip = `加载失败: ${String(err)}`;
    }
  }

  private async scheduleFromFirmwarePlan(): Promise<void> {
    if (!this.client) {
      return;
    }
    try {
      const res = await this.client.scheduleFirmwareMaintenance(true, false);
      this.statusTip = `固件升级转检修窗口完成：新建 ${res['created_count'] ?? 0} 个，跳过 ${res['skipped_count'] ?? 0} 个`;
      await this.refreshData();
    } catch (err) {
      this.statusTip = `转检修窗口失败: ${String(err)}`;
    }
  }

  build() {
    Column({ space: 10 }) {
      Row() {
        Text('计划检修日历与知识库速查').fontSize(19).fontWeight(FontWeight.Bold)
        Blank()
        Row({ space: 6 }) {
          Button('固件转检修')
            .fontSize(12)
            .height(28)
            .onClick(() => {
              this.scheduleFromFirmwarePlan();
            })
          Button('刷新')
            .fontSize(12)
            .height(28)
            .onClick(() => {
              this.refreshData();
            })
        }
      }.width('100%')

      Text(this.statusTip).fontSize(12).fontColor('#546E7A').width('100%')

      // 知识库多关键词加权检索
      Row({ space: 8 }) {
        TextInput({ placeholder: '输入多关键词（如 抓图 RTSP）', text: this.kbQuery })
          .layoutWeight(1)
          .onChange((val: string) => {
            this.kbQuery = val;
          })
        Button('智能检索')
          .onClick(() => {
            this.refreshData();
          })
      }.width('100%')

      List({ space: 6 }) {
        ForEach(this.kbResults, (art: Record<string, Object>) => {
          ListItem() {
            Column({ space: 4 }) {
              Text(`[相关度 ${art['score']}] ${art['symptom']}`).fontSize(13).fontWeight(FontWeight.Bold)
              Text(String(art['snippet'] || art['solution'] || '')).fontSize(12).fontColor('#37474F')
            }.padding(10).width('100%').backgroundColor('#FFFFFF').borderRadius(8)
          }
        }, (art: Record<string, Object>) => String(art['id']))
      }
      .height(180)
      .width('100%')

      Text(`计划检修窗口 (${this.windows.length})`).fontSize(14).fontWeight(FontWeight.Medium).width('100%')
      List({ space: 6 }) {
        ForEach(this.windows, (w: Record<string, Object>) => {
          ListItem() {
            Column({ space: 3 }) {
              Text(`#${w['id']} [${w['status']}] ${w['title']}`).fontSize(13).fontWeight(FontWeight.Bold)
              Text(`屏柜: ${w['cabinet']} | 时长: ${w['duration_minutes']}分钟 | 自动静默ID: ${w['silence_id'] || '无'}`)
                .fontSize(12).fontColor('#546E7A')
            }.padding(10).width('100%').backgroundColor('#F6F8FA').borderRadius(8)
          }
        }, (w: Record<string, Object>) => String(w['id']))
      }
      .layoutWeight(1)
      .width('100%')
    }
    .padding(16)
    .width('100%')
    .height('100%')
  }
}
