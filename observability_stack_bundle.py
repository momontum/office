"""P371: 全量可观测性部署包一键导出器（Prometheus + Alertmanager + Grafana v4 + Docker Compose）"""
from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from typing import Any, Dict, Tuple

from alertmanager_rules_v4 import build_alertmanager_rules_v4
from grafana_dashboard_v4 import build_grafana_dashboard_v4


def build_observability_stack_zip(
    *,
    ops_target: str = "host.docker.internal:8765",
    datasource_uid: str = "prometheus-ops",
    webhook_url: str = "http://host.docker.internal:8765/api/v1/webhooks/alertmanager",
    quality_min_score: int = 80,
) -> Tuple[bytes, Dict[str, Any]]:
    """生成开箱即用的 Prometheus + Alertmanager + Grafana v4 可观测性部署 ZIP 包。"""
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    rules_obj = build_alertmanager_rules_v4(quality_min_score=quality_min_score)
    dash_obj = build_grafana_dashboard_v4(datasource_uid=datasource_uid)

    prometheus_yml = f"""# momontum/office v5.0.0 Prometheus 采集配置
# Generated at (UTC): {now_iso}
global:
  scrape_interval: 15s
  evaluation_interval: 15s

rule_files:
  - /etc/prometheus/alertmanager_rules_v4.yml

alerting:
  alertmanagers:
    - static_configs:
        - targets: ["alertmanager:9093"]

scrape_configs:
  - job_name: "momontum-office"
    metrics_path: "/metrics"
    static_configs:
      - targets: ["{ops_target}"]
"""

    alertmanager_yml = f"""# momontum/office v5.0.0 Alertmanager 双向工单路由配置
# Generated at (UTC): {now_iso}
global:
  resolve_timeout: 5m

route:
  group_by: ["alertname", "cabinet"]
  group_wait: 10s
  group_interval: 1m
  repeat_interval: 1h
  receiver: "momontum-ops-webhook"

receivers:
  - name: "momontum-ops-webhook"
    webhook_configs:
      - url: "{webhook_url}"
        send_resolved: true
"""

    docker_compose_yml = f"""# momontum/office v5.0.0 局域网离线可观测性编排
# Generated at (UTC): {now_iso}
services:
  prometheus:
    image: prom/prometheus:v2.54.1
    container_name: momontum-prometheus
    restart: unless-stopped
    ports:
      - "9090:9090"
    extra_hosts:
      - "host.docker.internal:host-gateway"
    volumes:
      - ./prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - ./alertmanager_rules_v4.yml:/etc/prometheus/alertmanager_rules_v4.yml:ro

  alertmanager:
    image: prom/alertmanager:v0.27.0
    container_name: momontum-alertmanager
    restart: unless-stopped
    ports:
      - "9093:9093"
    extra_hosts:
      - "host.docker.internal:host-gateway"
    volumes:
      - ./alertmanager.yml:/etc/alertmanager/alertmanager.yml:ro

  grafana:
    image: grafana/grafana:11.2.0
    container_name: momontum-grafana
    restart: unless-stopped
    ports:
      - "3000:3000"
    environment:
      - GF_SECURITY_ADMIN_USER=admin
      - GF_SECURITY_ADMIN_PASSWORD=${{GF_SECURITY_ADMIN_PASSWORD:?Set GF_SECURITY_ADMIN_PASSWORD before starting Grafana}}
    volumes:
      - ./grafana_dashboard_v4.json:/var/lib/grafana/dashboards/momontum_v4.json:ro
"""

    readme_md = f"""# momontum/office v5.0.0 可观测性一键部署包

- 生成时间（UTC）：`{now_iso}`
- 目标采集地址：`{ops_target}`
- Alertmanager 工单回调：`{webhook_url}`

## 快速启动（Docker Compose）

在本地设置环境变量 GF_SECURITY_ADMIN_PASSWORD 后再启动。

```bash
docker compose -f docker-compose.observability.yml up -d
```

启动后访问：
- Prometheus: `http://127.0.0.1:9090`
- Alertmanager: `http://127.0.0.1:9093`
- Grafana: `http://127.0.0.1:3000`（导入 `grafana_dashboard_v4.json`）
"""

    files_map: Dict[str, bytes] = {
        "prometheus.yml": prometheus_yml.encode("utf-8"),
        "alertmanager.yml": alertmanager_yml.encode("utf-8"),
        "alertmanager_rules_v4.yml": rules_obj["yaml"].encode("utf-8"),
        "grafana_dashboard_v4.json": json.dumps(dash_obj, ensure_ascii=False, indent=2).encode("utf-8"),
        "docker-compose.observability.yml": docker_compose_yml.encode("utf-8"),
        "README_DEPLOY.md": readme_md.encode("utf-8"),
    }

    sha_lines = []
    file_hashes: Dict[str, str] = {}
    for fname in sorted(files_map.keys()):
        h = hashlib.sha256(files_map[fname]).hexdigest()
        file_hashes[fname] = h
        sha_lines.append(f"{h}  {fname}")
    files_map["SHA256SUMS.txt"] = ("\n".join(sha_lines) + "\n").encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname in sorted(files_map.keys()):
            zf.writestr(fname, files_map[fname])

    zip_bytes = buf.getvalue()
    manifest = {
        "version": "5.0.0",
        "generated_at": now_iso,
        "ops_target": ops_target,
        "file_count": len(files_map),
        "bundle_sha256": hashlib.sha256(zip_bytes).hexdigest(),
        "files": file_hashes,
    }
    return zip_bytes, manifest
