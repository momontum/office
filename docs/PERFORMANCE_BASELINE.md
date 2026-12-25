# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T10:30:43Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.17 | 1.67 | 1.68 | PASS |
| `GET /api/v1/cameras` | 0.83 | 0.98 | 2.86 | PASS |
| `GET /metrics` | 1.42 | 5.14 | 12.76 | PASS |
| `GET /api/v1/ir/hotspots` | 0.8 | 1.89 | 2.64 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 0.85 | 1.54 | 2.12 | PASS |
| `POST /mcp (tools/call JSON)` | 0.98 | 2.96 | 4.72 | PASS |
| `POST /mcp (tools/call SSE)` | 0.94 | 1.52 | 1.65 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`527.1 req/s`
- P50 / P95 / Max：`18.02ms` / `45.85ms` / `63.12ms`
