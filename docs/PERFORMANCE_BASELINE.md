# 性能基线与 SLA 验收报告 (v5.7.0)

- 采样时间（UTC）：`2026-12-21T03:22:35Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 2.7 | 3.52 | 3.58 | PASS |
| `GET /api/v1/cameras` | 1.67 | 2.41 | 2.41 | PASS |
| `GET /metrics` | 3.64 | 4.48 | 4.58 | PASS |
| `GET /api/v1/ir/hotspots` | 2.44 | 2.97 | 3.05 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 2.23 | 3.16 | 3.19 | PASS |
| `POST /mcp (tools/call JSON)` | 2.16 | 3.26 | 3.26 | PASS |
| `POST /mcp (tools/call SSE)` | 2.75 | 3.2 | 3.25 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`93.6 req/s`
- P50 / P95 / Max：`35.1ms` / `79.94ms` / `1004.7ms`
