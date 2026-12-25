# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-25T10:53:09Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.58 | 4.2 | 6.27 | PASS |
| `GET /api/v1/cameras` | 1.4 | 5.44 | 6.23 | PASS |
| `GET /metrics` | 2.06 | 5.17 | 7.05 | PASS |
| `GET /api/v1/ir/hotspots` | 1.3 | 3.77 | 4.01 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.67 | 5.86 | 7.64 | PASS |
| `POST /mcp (tools/call JSON)` | 1.77 | 7.87 | 10.22 | PASS |
| `POST /mcp (tools/call SSE)` | 1.46 | 3.56 | 4.93 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`90.0 req/s`
- P50 / P95 / Max：`22.18ms` / `89.37ms` / `1051.72ms`
