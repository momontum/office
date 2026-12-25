# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T13:44:19Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.91 | 3.47 | 4.07 | PASS |
| `GET /api/v1/cameras` | 1.4 | 2.62 | 4.26 | PASS |
| `GET /metrics` | 1.71 | 2.34 | 3.21 | PASS |
| `GET /api/v1/ir/hotspots` | 1.32 | 3.24 | 7.36 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.49 | 3.4 | 3.85 | PASS |
| `POST /mcp (tools/call JSON)` | 1.24 | 1.93 | 2.03 | PASS |
| `POST /mcp (tools/call SSE)` | 1.37 | 3.15 | 4.61 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`92.1 req/s`
- P50 / P95 / Max：`29.05ms` / `90.81ms` / `1024.18ms`
