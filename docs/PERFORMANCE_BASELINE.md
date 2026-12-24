# 性能基线与 SLA 验收报告 (v5.7.0)

- 采样时间（UTC）：`2026-12-24T02:57:02Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.71 | 5.05 | 6.41 | PASS |
| `GET /api/v1/cameras` | 1.09 | 2.65 | 2.94 | PASS |
| `GET /metrics` | 1.38 | 2.8 | 3.26 | PASS |
| `GET /api/v1/ir/hotspots` | 0.97 | 1.23 | 1.29 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.15 | 3.69 | 3.76 | PASS |
| `POST /mcp (tools/call JSON)` | 0.89 | 1.51 | 2.14 | PASS |
| `POST /mcp (tools/call SSE)` | 0.89 | 1.46 | 1.52 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`92.2 req/s`
- P50 / P95 / Max：`23.47ms` / `56.41ms` / `1026.7ms`
