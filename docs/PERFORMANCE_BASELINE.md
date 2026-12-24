# 性能基线与 SLA 验收报告 (v5.7.0)

- 采样时间（UTC）：`2026-12-24T04:24:19Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.36 | 7.17 | 11.23 | PASS |
| `GET /api/v1/cameras` | 0.84 | 1.31 | 1.51 | PASS |
| `GET /metrics` | 1.49 | 3.98 | 6.2 | PASS |
| `GET /api/v1/ir/hotspots` | 0.81 | 1.57 | 1.66 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 0.94 | 2.06 | 2.49 | PASS |
| `POST /mcp (tools/call JSON)` | 1.0 | 1.38 | 2.92 | PASS |
| `POST /mcp (tools/call SSE)` | 1.0 | 1.33 | 1.38 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`503.9 req/s`
- P50 / P95 / Max：`19.26ms` / `46.25ms` / `59.21ms`
