# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T09:42:03Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.73 | 3.67 | 5.3 | PASS |
| `GET /api/v1/cameras` | 1.02 | 1.53 | 3.45 | PASS |
| `GET /metrics` | 1.63 | 3.37 | 3.9 | PASS |
| `GET /api/v1/ir/hotspots` | 1.0 | 1.66 | 2.83 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.12 | 1.98 | 4.02 | PASS |
| `POST /mcp (tools/call JSON)` | 1.09 | 2.3 | 4.69 | PASS |
| `POST /mcp (tools/call SSE)` | 1.22 | 1.77 | 1.85 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`408.0 req/s`
- P50 / P95 / Max：`24.96ms` / `64.08ms` / `70.9ms`
