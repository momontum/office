# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-28T02:11:20Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.51 | 4.05 | 5.1 | PASS |
| `GET /api/v1/cameras` | 0.94 | 1.73 | 2.08 | PASS |
| `GET /metrics` | 1.68 | 4.92 | 5.14 | PASS |
| `GET /api/v1/ir/hotspots` | 1.19 | 3.78 | 4.71 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.63 | 3.78 | 6.31 | PASS |
| `POST /mcp (tools/call JSON)` | 1.35 | 8.01 | 8.12 | PASS |
| `POST /mcp (tools/call SSE)` | 1.46 | 2.14 | 6.87 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`92.5 req/s`
- P50 / P95 / Max：`25.55ms` / `80.41ms` / `1020.75ms`
