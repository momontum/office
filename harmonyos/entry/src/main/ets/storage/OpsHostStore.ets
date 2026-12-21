// P233: HarmonyOS Next (@kit.ArkData preferences) 多运维主机配置持久化与离线快照缓存降级
import { preferences } from '@kit.ArkData';
import { common } from '@kit.AbilityKit';
import { CameraLedgerItem, CaptureFindingItem, IrHotspotItem } from '../network/OpsGovernanceClient';

export interface LanHostProfile {
  id: string;
  label: string;        // 如 "武汉变电站主机A"
  baseUrl: string;      // 仅允许局域网段
  lastConnectedAt: string;
}

export interface OfflineDiagnosticsSnapshot {
  hostId: string;
  cachedAt: string;
  policySummary: string;
  sqliteDigest: string;
  diagStatus: string;
  findings: CaptureFindingItem[];
}

export interface OfflineSnapshot {
  hostId: string;
  cachedAt: string;
  cameras: CameraLedgerItem[];
  hotspots: IrHotspotItem[];
}

const STORE_NAME = 'camledger_netops_prefs';
const KEY_HOSTS = 'lan_host_profiles_json';
const KEY_ACTIVE_HOST = 'active_host_id';
const KEY_SNAPSHOT_PREFIX = 'offline_snapshot_';
const KEY_DIAG_SNAPSHOT_PREFIX = 'offline_diag_snapshot_';

const DEFAULT_HOSTS: LanHostProfile[] = [
  {
    id: 'host-primary',
    label: '主运维工作台 (LAN)',
    baseUrl: 'http://192.168.10.100:8765',
    lastConnectedAt: '',
  },
];

export class OpsHostStore {
  private pref: preferences.Preferences | null = null;

  async init(context: common.UIAbilityContext): Promise<void> {
    this.pref = await preferences.getPreferences(context, STORE_NAME);
  }

  private ensurePref(): preferences.Preferences {
    if (!this.pref) {
      throw new Error('OpsHostStore not initialized. Call init(context) first.');
    }
    return this.pref;
  }

  static isValidLanUrl(url: string): boolean {
    const cleaned = url.replace(/\/+$/, '');
    return /^https?:\/\/(127\.0\.0\.1|localhost|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?$/i.test(cleaned);
  }

  async listHosts(): Promise<LanHostProfile[]> {
    const raw = (await this.ensurePref().get(KEY_HOSTS, '')) as string;
    if (!raw) {
      return DEFAULT_HOSTS;
    }
    try {
      const parsed = JSON.parse(raw) as LanHostProfile[];
      return parsed.length > 0 ? parsed : DEFAULT_HOSTS;
    } catch {
      return DEFAULT_HOSTS;
    }
  }

  async upsertHost(profile: LanHostProfile): Promise<LanHostProfile[]> {
    if (!OpsHostStore.isValidLanUrl(profile.baseUrl)) {
      throw new Error(`Rejected non-LAN host URL: ${profile.baseUrl}`);
    }
    const hosts = await this.listHosts();
    const idx = hosts.findIndex((h) => h.id === profile.id);
    if (idx >= 0) {
      hosts[idx] = profile;
    } else {
      hosts.push(profile);
    }
    const pref = this.ensurePref();
    await pref.put(KEY_HOSTS, JSON.stringify(hosts));
    await pref.flush();
    return hosts;
  }

  async getActiveHost(): Promise<LanHostProfile> {
    const hosts = await this.listHosts();
    const activeId = (await this.ensurePref().get(KEY_ACTIVE_HOST, hosts[0].id)) as string;
    return hosts.find((h) => h.id === activeId) || hosts[0];
  }

  async setActiveHost(hostId: string): Promise<void> {
    const pref = this.ensurePref();
    await pref.put(KEY_ACTIVE_HOST, hostId);
    await pref.flush();
  }

  async saveOfflineSnapshot(hostId: string, cameras: CameraLedgerItem[], hotspots: IrHotspotItem[]): Promise<void> {
    const snap: OfflineSnapshot = {
      hostId,
      cachedAt: new Date().toISOString(),
      cameras,
      hotspots,
    };
    const pref = this.ensurePref();
    await pref.put(`${KEY_SNAPSHOT_PREFIX}${hostId}`, JSON.stringify(snap));
    await pref.flush();
  }

  async loadOfflineSnapshot(hostId: string): Promise<OfflineSnapshot | null> {
    const raw = (await this.ensurePref().get(`${KEY_SNAPSHOT_PREFIX}${hostId}`, '')) as string;
    if (!raw) {
      return null;
    }
    try {
      return JSON.parse(raw) as OfflineSnapshot;
    } catch {
      return null;
    }
  }

  async saveDiagnosticsSnapshot(
    hostId: string,
    policySummary: string,
    sqliteDigest: string,
    diagStatus: string,
    findings: CaptureFindingItem[]
  ): Promise<void> {
    const snap: OfflineDiagnosticsSnapshot = {
      hostId,
      cachedAt: new Date().toISOString(),
      policySummary,
      sqliteDigest,
      diagStatus,
      findings,
    };
    const pref = this.ensurePref();
    await pref.put(`${KEY_DIAG_SNAPSHOT_PREFIX}${hostId}`, JSON.stringify(snap));
    await pref.flush();
  }

  async loadDiagnosticsSnapshot(hostId: string): Promise<OfflineDiagnosticsSnapshot | null> {
    const raw = (await this.ensurePref().get(`${KEY_DIAG_SNAPSHOT_PREFIX}${hostId}`, '')) as string;
    if (!raw) {
      return null;
    }
    try {
      return JSON.parse(raw) as OfflineDiagnosticsSnapshot;
    } catch {
      return null;
    }
  }
}
