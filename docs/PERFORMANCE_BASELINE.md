# 性能基线与 SLA 验收报告 (v5.8.0)

- 采样时间（UTC）：`2026-12-28T01:52:57Z`
- SLA 结论：**通过 (PASS)**

## 单端点延迟基线（每端点 30 次真实 HTTP 采样，文件型 SQLite WAL）

| 端点 | P50 (ms) | P95 (ms) | Max (ms) | SLA (<100ms) |
| :--- | ---: | ---: | ---: | :---: |
| `GET /api/v1/readyz` | 1.64 | 4.18 | 4.87 | PASS |
| `GET /api/v1/cameras` | 1.12 | 3.17 | 3.64 | PASS |
| `GET /metrics` | 1.87 | 4.07 | 5.53 | PASS |
| `GET /api/v1/ir/hotspots` | 1.47 | 10.04 | 18.98 | PASS |
| `GET /api/v1/ir/capture-diagnostics` | 1.42 | 4.35 | 5.11 | PASS |
| `POST /mcp (tools/call JSON)` | 1.23 | 4.64 | 5.18 | PASS |
| `POST /mcp (tools/call SSE)` | 1.61 | 4.51 | 4.54 | PASS |

## 文件型 SQLite WAL 混合高并发压测（12 并发 × 96 混合读写/MCP 请求）

- 错误数：`0`
- 吞吐量：`92.2 req/s`
- P50 / P95 / Max：`32.22ms` / `116.85ms` / `1015.06ms`
