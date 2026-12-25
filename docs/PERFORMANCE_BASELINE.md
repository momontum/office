# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T08:17:01Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.22 | 5.11 | 5.79 | PASS |
| `GET /api/v1/cameras` | 1.17 | 4.75 | 7.46 | PASS |
| `GET /metrics` | 1.3 | 2.68 | 2.75 | PASS |
| `GET /api/v1/ir/hotspots` | 0.91 | 1.47 | 1.56 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.16 | 1.47 | 1.7 | PASS |
| `POST /mcp (tools/call JSON)` | 1.0 | 1.27 | 1.71 | PASS |
| `POST /mcp (tools/call SSE)` | 1.04 | 1.67 | 2.06 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`93.5 req/s`
- P50 / P95 / Max：`21.55ms` / `76.9ms` / `1004.13ms`
