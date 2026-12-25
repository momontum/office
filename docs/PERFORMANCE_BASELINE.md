# 性能基线与 SLA 验收报告 (v5.7.0)

- 采样时间（UTC）：`2026-12-25T01:33:21Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.05 | 1.49 | 1.79 | PASS |
| `GET /api/v1/cameras` | 0.85 | 1.14 | 1.36 | PASS |
| `GET /metrics` | 0.98 | 1.76 | 1.82 | PASS |
| `GET /api/v1/ir/hotspots` | 0.73 | 1.07 | 1.32 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 0.85 | 1.41 | 3.48 | PASS |
| `POST /mcp (tools/call JSON)` | 0.81 | 1.83 | 2.52 | PASS |
| `POST /mcp (tools/call SSE)` | 0.89 | 2.91 | 2.94 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`622.4 req/s`
- P50 / P95 / Max：`14.13ms` / `42.31ms` / `93.25ms`
