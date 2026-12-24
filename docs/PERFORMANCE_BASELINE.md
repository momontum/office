# 性能基线与 SLA 验收报告 (v5.7.0)

- 采样时间（UTC）：`2026-12-24T07:13:09Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.23 | 2.74 | 2.78 | PASS |
| `GET /api/v1/cameras` | 1.41 | 5.06 | 35.67 | PASS |
| `GET /metrics` | 1.48 | 5.95 | 6.99 | PASS |
| `GET /api/v1/ir/hotspots` | 1.18 | 2.36 | 6.44 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.24 | 2.52 | 4.33 | PASS |
| `POST /mcp (tools/call JSON)` | 1.36 | 3.82 | 6.55 | PASS |
| `POST /mcp (tools/call SSE)` | 1.33 | 2.45 | 2.75 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`92.7 req/s`
- P50 / P95 / Max：`18.63ms` / `53.77ms` / `1024.19ms`
