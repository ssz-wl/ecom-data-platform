"""流水线编排：按依赖顺序跑完抽取 → DWD → ADS → 质量检查。

调度器要解决的三件事，这里都有：
    1. 顺序依赖：上一步失败，后面就不该跑（数据不全，跑了也是错的）
    2. 可观测：每一步的耗时、状态、输出都落库（etl_pipeline_log）
    3. 可重跑：任意一步单独重跑不影响其他步骤

用法：
    python scripts/10_run_pipeline.py                # 全流程
    python scripts/10_run_pipeline.py --only 07,08   # 只跑指定步骤
    python scripts/10_run_pipeline.py --skip-dq      # 跳过质量检查
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import ROOT_DIR, dw_db, get_engine  # noqa: E402

LOG_DIR = ROOT_DIR / "logs"
SCRIPTS = ROOT_DIR / "scripts"


@dataclass(frozen=True)
class Step:
    no: int
    key: str
    name: str
    script: str
    args: tuple[str, ...] = ()
    critical: bool = True   # 失败是否中断后续步骤


STEPS: list[Step] = [
    Step(1, "04", "ODS 增量抽取", "04_extract_ods.py", ("--no-summary",)),
    Step(2, "07", "DWD 清洗构建", "07_build_dwd.py"),
    Step(3, "08", "ADS 指标汇总", "08_build_ads.py"),
    Step(4, "09", "数据质量检查", "09_dq_check.py", (), critical=False),
    Step(5, "12", "日报生成", "12_daily_report.py", (), critical=False),
]


def ensure_table(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS etl_pipeline_log (
                  run_id       VARCHAR(32)  NOT NULL,
                  step_no      TINYINT      NOT NULL,
                  step_name    VARCHAR(64)  NOT NULL,
                  status       VARCHAR(10)  NOT NULL,
                  start_time   DATETIME     NOT NULL,
                  end_time     DATETIME     NULL,
                  duration_sec DECIMAL(8,2) NULL,
                  message      VARCHAR(500) NULL,
                  PRIMARY KEY (run_id, step_no)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """
            )
        )


def log_step(engine, run_id: str, step: Step, status: str, started: datetime,
             duration: float, message: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO etl_pipeline_log "
                "(run_id, step_no, step_name, status, start_time, end_time, duration_sec, message) "
                "VALUES (:r,:n,:s,:st,:b,:e,:d,:m)"
            ),
            {"r": run_id, "n": step.no, "s": step.name, "st": status, "b": started,
             "e": datetime.now(), "d": round(duration, 2), "m": message[:500]},
        )


def run_step(run_id: str, step: Step) -> tuple[bool, float, str]:
    cmd = [sys.executable, str(SCRIPTS / step.script), *step.args]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    started = time.time()

    proc = subprocess.run(
        cmd, cwd=ROOT_DIR, capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=env,
    )
    duration = time.time() - started
    output = (proc.stdout or "") + (proc.stderr or "")

    LOG_DIR.mkdir(exist_ok=True)
    log_file = LOG_DIR / f"pipeline_{run_id}.log"
    with log_file.open("a", encoding="utf-8") as f:
        f.write(f"\n{'=' * 70}\n[{datetime.now():%Y-%m-%d %H:%M:%S}] step {step.no} {step.name}\n")
        f.write(f"cmd: {' '.join(cmd)}\nexit: {proc.returncode}\n{'-' * 70}\n{output}")

    ok = proc.returncode == 0
    tail = "\n".join([l for l in output.strip().splitlines() if l.strip()][-3:])
    return ok, duration, tail


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="", help="只跑指定步骤，如 07,08")
    parser.add_argument("--skip-dq", action="store_true")
    args = parser.parse_args()

    steps = STEPS
    if args.only:
        wanted = {s.strip() for s in args.only.split(",") if s.strip()}
        steps = [s for s in STEPS if s.key in wanted]
    if args.skip_dq:
        steps = [s for s in steps if s.key != "09"]

    engine = get_engine(dw_db())
    ensure_table(engine)

    run_id = datetime.now().strftime("%Y%m%d%H%M%S")
    print(f"流水线运行 {run_id}，共 {len(steps)} 步\n")

    failed: list[tuple[str, bool]] = []
    aborted = False
    total_start = time.time()

    for step in steps:
        if aborted:
            log_step(engine, run_id, step, "SKIPPED", datetime.now(), 0, "上游失败，跳过")
            print(f"  [SKIP] {step.name}")
            continue

        started = datetime.now()
        print(f"  [ RUN] {step.name} ...", end="", flush=True)
        ok, duration, tail = run_step(run_id, step)
        status = "SUCCESS" if ok else "FAILED"

        log_step(engine, run_id, step, status, started, duration, tail)
        print(f"\r  [{' OK ' if ok else 'FAIL'}] {step.name:<14} {duration:>6.1f}s  {tail.splitlines()[-1][:60] if tail else ''}")

        if not ok:
            failed.append((step.name, step.critical))
            if step.critical:
                aborted = True
                print(f"        ↑ 关键步骤失败，中断后续步骤")

    total = time.time() - total_start
    print(f"\n总耗时 {total:.1f}s")

    critical_failed = [name for name, crit in failed if crit]
    only_quality = [name for name, crit in failed if not crit]

    if critical_failed:
        print(f"失败步骤：{', '.join(critical_failed)}")
        print(f"日志：{LOG_DIR / f'pipeline_{run_id}.log'}")
        sys.exit(1)

    if only_quality:
        print(f"关键步骤全部成功，非关键步骤失败：{', '.join(only_quality)}")
        print("（质量阈值不达标属于业务问题，流水线本身正常，退出码 2）")
        sys.exit(2)

    print("全部成功")


if __name__ == "__main__":
    main()
