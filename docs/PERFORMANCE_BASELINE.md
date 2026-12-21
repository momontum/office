# 性能基线与 SLA 验收报告 (v5.7.0)

- 采样时间（UTC）：`2026-12-21T08:58:55Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.93 | 3.56 | 22.48 | PASS |
| `GET /api/v1/cameras` | 1.39 | 13.14 | 19.12 | PASS |
| `GET /metrics` | 2.49 | 19.35 | 25.15 | PASS |
| `GET /api/v1/ir/hotspots` | 1.61 | 23.67 | 24.35 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 2.59 | 26.17 | 27.65 | PASS |
| `POST /mcp (tools/call JSON)` | 2.7 | 24.98 | 26.88 | PASS |
| `POST /mcp (tools/call SSE)` | 2.91 | 20.59 | 23.38 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`173.7 req/s`
- P50 / P95 / Max：`29.84ms` / `64.66ms` / `534.63ms`
