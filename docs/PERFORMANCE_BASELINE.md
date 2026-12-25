# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T09:44:58Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.24 | 1.82 | 3.53 | PASS |
| `GET /api/v1/cameras` | 0.8 | 1.95 | 2.11 | PASS |
| `GET /metrics` | 1.09 | 1.81 | 4.1 | PASS |
| `GET /api/v1/ir/hotspots` | 0.81 | 1.08 | 1.13 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 0.97 | 2.04 | 3.71 | PASS |
| `POST /mcp (tools/call JSON)` | 0.84 | 1.26 | 1.55 | PASS |
| `POST /mcp (tools/call SSE)` | 0.9 | 1.37 | 1.49 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`487.0 req/s`
- P50 / P95 / Max：`20.46ms` / `46.13ms` / `55.94ms`
