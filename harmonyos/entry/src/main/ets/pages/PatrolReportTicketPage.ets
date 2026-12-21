// P264: HarmonyOS Next (ArkUI) 巡检日报预览与 Alertmanager 告警工单处置页
import { common } from '@kit.AbilityKit';
import {
  AlertTicketItem,
  OpsGovernanceClient
} from '../network/OpsGovernanceClient';
import { LanHostProfile, OpsHostStore } from '../storage/OpsHostStore';

@Entry
@Component
struct PatrolReportTicketPage {
  @State activeHost: LanHostProfile = {
    id: 'host-primary',
    label: '主运维工作台 (LAN)',
    baseUrl: 'http://192.168.10.100:8765',
    lastConnectedAt: '',
  };
  @State adminPassword: string = '';
  @State authLabel: string = '只读模式（输入密码解锁工单处置）';
  @State storageSummary: string = '存储状态加载中...';
  @State patrolTitle: string = '尚无巡检日报';
  @State patrolMarkdown: string = '';
  @State tickets: AlertTicketItem[] = [];
  @State statusMsg: string = '';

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
      // 预览器回退默认局域网主机
    }
    this.client = new OpsGovernanceClient(this.activeHost.baseUrl);
    await this.refreshAll();
  }

  private async refreshAll(): Promise<void> {
    if (!this.client) {
      return;
    }
    try {
      const ret = await this.client.getRetentionStatus();
      this.storageSummary = `快照 ${ret.snapshot_file_count} 张 (${ret.snapshot_total_mb}/${ret.snapshot_quota_mb} MB) | 巡检留存 ${ret.patrol_runs_count} 次${ret.needs_cleanup ? ' [建议清理]' : ''}`;

      this.tickets = await this.client.listAlertTickets();

      const rep = await this.client.getLatestPatrolReportJson();
      if (rep.ok && rep.run) {
        this.patrolTitle = `最新巡检日报 #${rep.run.id} (${rep.run.status}) · ${rep.run.finished_at}`;
        this.patrolMarkdown = rep.run.report_md || '';
      } else {
        this.patrolTitle = '尚未生成巡检日报';
        this.patrolMarkdown = '';
      }
      this.statusMsg = '';
    } catch (err) {
      this.statusMsg = `拉取失败: ${String(err)}`;
    }
  }

  private async doAdminLogin(): Promise<void> {
    if (!this.client) {
      return;
    }
    const ok = await this.client.adminLogin('admin', this.adminPassword);
    this.authLabel = ok ? '管理员已认证（可确认/解决工单）' : '认证失败，请核对管理员密码';
    this.adminPassword = '';
  }

  private async handleTicket(ticketId: number, action: 'ack' | 'resolve'): Promise<void> {
    if (!this.client) {
      return;
    }
    try {
      const ok = await this.client.ackAlertTicket(ticketId, action, `鸿蒙端${action}`);
      this.statusMsg = ok ? `工单 #${ticketId} 已执行 ${action}` : `工单 #${ticketId} 操作失败`;
      await this.refreshAll();
    } catch (err) {
      this.statusMsg = String(err);
    }
  }

  build() {
    Column({ space: 10 }) {
      Row() {
        Column({ space: 2 }) {
          Text('巡检日报与告警工单台').fontSize(19).fontWeight(FontWeight.Bold)
          Text(`${this.activeHost.label} · ${this.storageSummary}`).fontSize(11).fontColor('#546E7A')
        }
        Blank()
        Button('刷新')
          .fontSize(12)
          .height(28)
          .onClick(() => {
            this.refreshAll();
          })
      }.width('100%')

      // 局域网管理员内存态登录条
      Row({ space: 8 }) {
        TextInput({ placeholder: '管理员密码 (仅内存态保存)', text: this.adminPassword })
          .type(InputType.Password)
          .layoutWeight(1)
          .onChange((val: string) => {
            this.adminPassword = val;
          })
        Button('解锁处置')
          .fontSize(12)
          .height(32)
          .onClick(() => {
            this.doAdminLogin();
          })
      }.width('100%')

      Text(this.authLabel).fontSize(12).fontColor('#2E7D32').width('100%')

      if (this.statusMsg.length > 0) {
        Text(this.statusMsg).fontSize(12).fontColor('#D32F2F').width('100%')
      }

      // 告警工单列表
      Text(`告警工单 (${this.tickets.length} 条)`).fontSize(14).fontWeight(FontWeight.Medium).width('100%')
      List({ space: 6 }) {
        ForEach(this.tickets, (tk: AlertTicketItem) => {
          ListItem() {
            Column({ space: 4 }) {
              Row() {
                Text(`#${tk.id} [${tk.status.toUpperCase()}] ${tk.alertname}`)
                  .fontSize(13)
                  .fontWeight(FontWeight.Bold)
                  .fontColor(tk.status === 'firing' ? '#C62828' : '#1565C0')
                Blank()
                Text(tk.cabinet).fontSize(12).fontColor('#666666')
              }.width('100%')
              Text(tk.summary).fontSize(12).fontColor('#333333').width('100%')
              Row({ space: 8 }) {
                Button('确认(ACK)')
                  .fontSize(11)
                  .height(26)
                  .onClick(() => {
                    this.handleTicket(tk.id, 'ack');
                  })
                Button('解决(RESOLVE)')
                  .fontSize(11)
                  .height(26)
                  .onClick(() => {
                    this.handleTicket(tk.id, 'resolve');
                  })
              }.width('100%')
            }
            .padding(10)
            .width('100%')
            .backgroundColor('#FFFFFF')
            .borderRadius(8)
          }
        }, (tk: AlertTicketItem) => `${tk.id}_${tk.status}`)
      }
      .height(220)
      .width('100%')

      // 最新巡检日报 Markdown 预览
      Text(this.patrolTitle).fontSize(14).fontWeight(FontWeight.Medium).width('100%')
      Scroll() {
        Text(this.patrolMarkdown || '点击桌面端或 API 触发巡检后此处展示日报正文。')
          .fontSize(12)
          .fontColor('#37474F')
          .width('100%')
      }
      .layoutWeight(1)
      .width('100%')
      .padding(10)
      .backgroundColor('#F6F8FA')
      .borderRadius(8)
    }
    .padding(16)
    .width('100%')
    .height('100%')
  }
}
