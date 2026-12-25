# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T07:30:13Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.04 | 1.68 | 2.09 | PASS |
| `GET /api/v1/cameras` | 1.0 | 3.03 | 3.46 | PASS |
| `GET /metrics` | 1.41 | 8.89 | 13.45 | PASS |
| `GET /api/v1/ir/hotspots` | 0.8 | 1.11 | 1.17 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.0 | 1.93 | 2.17 | PASS |
| `POST /mcp (tools/call JSON)` | 0.86 | 1.44 | 1.48 | PASS |
| `POST /mcp (tools/call SSE)` | 0.94 | 2.11 | 64.31 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`516.5 req/s`
- P50 / P95 / Max：`19.73ms` / `47.91ms` / `79.06ms`
