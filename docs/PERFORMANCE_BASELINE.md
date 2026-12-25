# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T13:57:58Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.76 | 3.79 | 4.03 | PASS |
| `GET /api/v1/cameras` | 1.68 | 3.87 | 5.91 | PASS |
| `GET /metrics` | 2.03 | 3.07 | 3.23 | PASS |
| `GET /api/v1/ir/hotspots` | 1.8 | 3.99 | 4.77 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.91 | 4.5 | 4.53 | PASS |
| `POST /mcp (tools/call JSON)` | 2.71 | 6.86 | 8.93 | PASS |
| `POST /mcp (tools/call SSE)` | 1.69 | 4.74 | 5.7 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`308.5 req/s`
- P50 / P95 / Max：`27.05ms` / `90.14ms` / `125.53ms`
