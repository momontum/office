# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T13:15:38Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.58 | 3.18 | 3.54 | PASS |
| `GET /api/v1/cameras` | 1.39 | 3.44 | 3.63 | PASS |
| `GET /metrics` | 2.23 | 6.66 | 15.03 | PASS |
| `GET /api/v1/ir/hotspots` | 1.38 | 2.58 | 2.81 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.35 | 2.08 | 2.74 | PASS |
| `POST /mcp (tools/call JSON)` | 1.61 | 3.94 | 4.25 | PASS |
| `POST /mcp (tools/call SSE)` | 1.76 | 3.5 | 10.35 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`268.9 req/s`
- P50 / P95 / Max：`34.06ms` / `87.74ms` / `113.51ms`
