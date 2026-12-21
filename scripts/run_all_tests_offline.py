"""P247: 离线/无 pytest 环境一键全量验收执行器（实跑 248 组回归矩阵 + 26 项最终冒烟门禁）"""
from __future__ import annotations

import json
import os
import sys
import time
import tempfile
from unittest.mock import patch

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from smoke_gatekeeper import run_self_hosted_smoke_gate
from tests.test_p241_p248_244_milestone_matrix import run_all_248_matrix_cases_native


def main() -> int:
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp, patch.dict(
        os.environ, MOMONTUM_CFG_PATH=os.path.join(tmp, "preferences.json")
    ):
        matrix_res = run_all_248_matrix_cases_native()
        gate_res = run_self_hosted_smoke_gate()
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    summary = {
        "all_passed": matrix_res["passed"] and gate_res["gate_passed"],
        "matrix_passed": matrix_res["passed_count"],
        "matrix_total": matrix_res["total_count"],
        "smoke_gate_passed": gate_res["passed_count"],
        "smoke_gate_total": gate_res["total_count"],
        "combined_executed_checks": matrix_res["total_count"] + gate_res["total_count"],
        "elapsed_ms": elapsed_ms,
        "matrix_failures": matrix_res["failed"],
        "smoke_failures": [check for check in gate_res["checks"] if not check["passed"]],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
