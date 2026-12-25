# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T01:49:28Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 0.92 | 1.64 | 1.72 | PASS |
| `GET /api/v1/cameras` | 0.69 | 0.8 | 0.94 | PASS |
| `GET /metrics` | 1.05 | 2.16 | 2.34 | PASS |
| `GET /api/v1/ir/hotspots` | 0.72 | 0.91 | 1.0 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 0.8 | 0.95 | 1.0 | PASS |
| `POST /mcp (tools/call JSON)` | 0.81 | 1.02 | 1.14 | PASS |
| `POST /mcp (tools/call SSE)` | 0.82 | 1.07 | 2.05 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`93.7 req/s`
- P50 / P95 / Max：`14.72ms` / `46.9ms` / `1016.84ms`
