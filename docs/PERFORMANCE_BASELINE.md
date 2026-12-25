# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T13:28:46Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 2.1 | 6.46 | 13.89 | PASS |
| `GET /api/v1/cameras` | 1.27 | 1.51 | 2.16 | PASS |
| `GET /metrics` | 1.92 | 3.57 | 3.95 | PASS |
| `GET /api/v1/ir/hotspots` | 1.42 | 2.67 | 3.02 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.45 | 3.26 | 3.39 | PASS |
| `POST /mcp (tools/call JSON)` | 1.33 | 2.57 | 2.66 | PASS |
| `POST /mcp (tools/call SSE)` | 1.33 | 1.98 | 2.12 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`91.5 req/s`
- P50 / P95 / Max：`33.2ms` / `88.19ms` / `1041.46ms`
