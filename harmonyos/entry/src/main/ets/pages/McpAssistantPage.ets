// P283: HarmonyOS Next (ArkUI) MCP 运维排障助手页（直连 MCP Resources & Prompts + 只读资源速览）
import { common } from '@kit.AbilityKit';
import { OpsGovernanceClient } from '../network/OpsGovernanceClient';
import { LanHostProfile, OpsHostStore } from '../storage/OpsHostStore';

interface McpPromptMeta {
  name: string;
  description: string;
}

interface McpResourceMeta {
  uri: string;
  name: string;
  mimeType: string;
}

@Entry
@Component
struct McpAssistantPage {
  @State activeHost: LanHostProfile = {
    id: 'host-primary',
    label: '主运维工作台 (LAN)',
    baseUrl: 'http://192.168.10.100:8765',
    lastConnectedAt: '',
  };
  @State cabinetFilter: string = '';
  @State capabilitySummary: string = '正在探测 MCP Server 能力...';
  @State prompts: McpPromptMeta[] = [
    { name: 'ir_hotspot_triage', description: '红外超温排障指导' },
    { name: 'daily_patrol_briefing', description: '值班交接简报' },
    { name: 'camera_offline_recovery', description: '离线摄像头恢复清单' },
  ];
  @State resources: McpResourceMeta[] = [
    { uri: 'ops://ir/hotspots/top5', name: '红外 Top-5 热点', mimeType: 'application/json' },
    { uri: 'ops://diagnostics/health-check', name: '全站健康体检', mimeType: 'application/json' },
    { uri: 'ops://patrol/latest-report', name: '最新巡检日报', mimeType: 'text/markdown' },
    { uri: 'ops://ledger/cameras', name: '摄像头台账快照', mimeType: 'application/json' },
    { uri: 'ops://metrics/prometheus', name: 'Prometheus 指标', mimeType: 'text/plain' },
  ];
  @State selectedTitle: string = '点击下方 Prompt 模板或只读资源 URI 实时拉取上下文';
  @State outputText: string = '';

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
      this.activeHost = await this.hostStore.getActiveHost();
    } catch {
      // 预览器回退默认局域网主机
    }
    try {
      this.client = new OpsGovernanceClient(this.activeHost.baseUrl);
      const cap = await this.client.getMcpCapabilities();
      const toolsLen = Array.isArray(cap['tools']) ? (cap['tools'] as Object[]).length : 0;
      const resLen = Array.isArray(cap['resources']) ? (cap['resources'] as Object[]).length : 0;
      const pmLen = Array.isArray(cap['prompts']) ? (cap['prompts'] as Object[]).length : 0;
      this.capabilitySummary = `MCP 就绪 · Tools:${toolsLen} / Resources:${resLen} / Prompts:${pmLen}`;
    } catch (err) {
      this.capabilitySummary = `连接失败: ${String(err)}`;
    }
  }

  private async runPrompt(promptName: string): Promise<void> {
    if (!this.client) {
      return;
    }
    try {
      const args: Record<string, Object> = {};
      if (this.cabinetFilter.trim().length > 0) {
        args['cabinet'] = this.cabinetFilter.trim();
      }
      const resp = await this.client.mcpGetPrompt(promptName, args);
      this.selectedTitle = `Prompt 模板渲染: ${promptName}`;
      if (resp.result) {
        const msgs = resp.result['messages'] as Array<Record<string, Object>> | undefined;
        if (msgs && msgs.length > 0) {
          const content = msgs[0]['content'] as Record<string, Object> | undefined;
          this.outputText = String(content ? content['text'] : JSON.stringify(resp.result));
          return;
        }
        this.outputText = JSON.stringify(resp.result);
      } else {
        this.outputText = `MCP 错误: ${resp.error?.message || '未知错误'}`;
      }
    } catch (err) {
      this.outputText = `获取 Prompt 异常: ${String(err)}`;
    }
  }

  private async readResource(uri: string): Promise<void> {
    if (!this.client) {
      return;
    }
    try {
      const resp = await this.client.mcpReadResource(uri);
      this.selectedTitle = `只读资源: ${uri}`;
      if (resp.result) {
        const contents = resp.result['contents'] as Array<Record<string, Object>> | undefined;
        if (contents && contents.length > 0) {
          this.outputText = String(contents[0]['text'] || '');
          return;
        }
        this.outputText = JSON.stringify(resp.result);
      } else {
        this.outputText = `读取失败: ${resp.error?.message || '未知错误'}`;
      }
    } catch (err) {
      this.outputText = `读取资源异常: ${String(err)}`;
    }
  }

  build() {
    Column({ space: 10 }) {
      Row() {
        Column({ space: 2 }) {
          Text('MCP 运维排障助手').fontSize(19).fontWeight(FontWeight.Bold)
          Text(`${this.activeHost.label} · ${this.capabilitySummary}`).fontSize(11).fontColor('#546E7A')
        }
        Blank()
        Button('重连')
          .fontSize(12)
          .height(28)
          .onClick(() => {
            this.bootstrap();
          })
      }.width('100%')

      TextInput({ placeholder: '可选：限定汇集屏柜关键字（如 A1）', text: this.cabinetFilter })
        .width('100%')
        .onChange((val: string) => {
          this.cabinetFilter = val;
        })

      Text('标准化运维 Prompts (prompts/get)').fontSize(13).fontWeight(FontWeight.Medium).width('100%')
      Row({ space: 6 }) {
        ForEach(this.prompts, (pm: McpPromptMeta) => {
          Button(pm.description)
            .fontSize(11)
            .height(30)
            .onClick(() => {
              this.runPrompt(pm.name);
            })
        }, (pm: McpPromptMeta) => pm.name)
      }.width('100%')

      Text('只读运维 Resources (resources/read)').fontSize(13).fontWeight(FontWeight.Medium).width('100%')
      Flex({ wrap: FlexWrap.Wrap, space: { main: { value: 6, unit: 1 }, cross: { value: 6, unit: 1 } } }) {
        ForEach(this.resources, (res: McpResourceMeta) => {
          Button(res.name)
            .fontSize(11)
            .height(28)
            .backgroundColor('#37474F')
            .onClick(() => {
              this.readResource(res.uri);
            })
        }, (res: McpResourceMeta) => res.uri)
      }.width('100%')

      Text(this.selectedTitle).fontSize(13).fontWeight(FontWeight.Bold).fontColor('#1565C0').width('100%')
      Scroll() {
        Text(this.outputText || '等待拉取 MCP 实时数据...')
          .fontSize(12)
          .fontColor('#263238')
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
