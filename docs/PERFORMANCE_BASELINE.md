# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T09:08:20Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 0.95 | 2.04 | 3.27 | PASS |
| `GET /api/v1/cameras` | 0.71 | 0.93 | 0.98 | PASS |
| `GET /metrics` | 1.08 | 1.56 | 2.21 | PASS |
| `GET /api/v1/ir/hotspots` | 0.73 | 0.87 | 0.95 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 0.82 | 1.01 | 1.17 | PASS |
| `POST /mcp (tools/call JSON)` | 0.84 | 1.43 | 3.61 | PASS |
| `POST /mcp (tools/call SSE)` | 0.87 | 1.24 | 1.43 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`537.1 req/s`
- P50 / P95 / Max：`17.11ms` / `43.82ms` / `71.45ms`
