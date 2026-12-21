// P253: HarmonyOS Next (@kit.NetworkKit requestInStream) SSE 实时告警推送客户端（支持 Last-Event-ID 断线重连）
import { http } from '@kit.NetworkKit';
import { util } from '@kit.ArkTS';

export interface RealtimeAlertMessage {
  event_id: number;
  event_type: string;
  severity: 'info' | 'warning' | 'critical';
  source: string;
  message: string;
  ts: string;
}

export class OpsAlertStreamClient {
  private readonly baseUrl: string;
  private lastEventId: number = 0;
  private running: boolean = false;
  private activeRequest: http.HttpRequest | null = null;
  private buffer: string = '';

  constructor(lanBaseUrl: string) {
    const normalized = lanBaseUrl.replace(/\/+$/, '');
    if (!/^https?:\/\/(127\.0\.0\.1|localhost|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?$/i.test(normalized)) {
      throw new Error(`Security policy violation: non-LAN SSE endpoint rejected (${normalized})`);
    }
    this.baseUrl = normalized;
  }

  start(onAlert: (ev: RealtimeAlertMessage) => void, onError?: (err: string) => void): void {
    if (this.running) {
      return;
    }
    this.running = true;
    this.connectLoop(onAlert, onError, 1000);
  }

  stop(): void {
    this.running = false;
    if (this.activeRequest) {
      try {
        this.activeRequest.destroy();
      } catch {
        // ignore
      }
      this.activeRequest = null;
    }
  }

  private connectLoop(
    onAlert: (ev: RealtimeAlertMessage) => void,
    onError: ((err: string) => void) | undefined,
    backoffMs: number
  ): void {
    if (!this.running) {
      return;
    }
    const client = http.createHttp();
    this.activeRequest = client;
    const decoder = util.TextDecoder.create('utf-8');

    client.on('dataReceive', (chunk: ArrayBuffer) => {
      const text = decoder.decodeToString(new Uint8Array(chunk));
      this.buffer += text;
      const frames = this.buffer.split('\n\n');
      this.buffer = frames.pop() || '';
      for (let i = 0; i < frames.length; i++) {
        this.parseSseFrame(frames[i], onAlert);
      }
    });

    const headers: Record<string, string> = {
      'Accept': 'text/event-stream',
      'Cache-Control': 'no-cache',
    };
    if (this.lastEventId > 0) {
      headers['Last-Event-ID'] = String(this.lastEventId);
    }

    client.requestInStream(`${this.baseUrl}/api/v1/events/stream`, {
      method: http.RequestMethod.GET,
      header: headers,
      connectTimeout: 5000,
      readTimeout: 60000,
    }).then(() => {
      client.destroy();
      if (this.running) {
        setTimeout(() => this.connectLoop(onAlert, onError, 1500), 1500);
      }
    }).catch((err: Object) => {
      client.destroy();
      if (onError) {
        onError(String(err));
      }
      if (this.running) {
        const nextDelay = Math.min(15000, backoffMs * 2);
        setTimeout(() => this.connectLoop(onAlert, onError, nextDelay), backoffMs);
      }
    });
  }

  private parseSseFrame(frame: string, onAlert: (ev: RealtimeAlertMessage) => void): void {
    const lines = frame.split('\n');
    let dataLine = '';
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (line.startsWith('id:')) {
        const parsedId = Number(line.substring(3).trim());
        if (!Number.isNaN(parsedId) && parsedId > this.lastEventId) {
          this.lastEventId = parsedId;
        }
      } else if (line.startsWith('data:')) {
        dataLine = line.substring(5).trim();
      }
    }
    if (!dataLine) {
      return;
    }
    try {
      const obj = JSON.parse(dataLine) as RealtimeAlertMessage;
      if (obj && obj.event_type && obj.message) {
        onAlert(obj);
      }
    } catch {
      // 忽略心跳帧
    }
  }
}
