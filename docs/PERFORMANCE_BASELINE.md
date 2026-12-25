# 性能基线与 SLA 验收报告 (v5.7.0)

- 采样时间（UTC）：`2026-12-25T01:40:31Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.34 | 4.05 | 5.1 | PASS |
| `GET /api/v1/cameras` | 1.02 | 3.93 | 6.0 | PASS |
| `GET /metrics` | 1.6 | 3.04 | 3.2 | PASS |
| `GET /api/v1/ir/hotspots` | 1.07 | 2.31 | 3.07 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.02 | 1.46 | 1.64 | PASS |
| `POST /mcp (tools/call JSON)` | 0.9 | 1.23 | 1.46 | PASS |
| `POST /mcp (tools/call SSE)` | 0.91 | 1.34 | 1.51 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`479.8 req/s`
- P50 / P95 / Max：`19.61ms` / `56.58ms` / `111.56ms`
