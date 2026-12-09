"""定时调度：每天凌晨自动跑一遍流水线。

本地用 APScheduler 演示；生产环境更常见的是 Linux 的 cron 或 systemd timer：

    # crontab -e
    30 2 * * * cd /opt/ecom-data-platform && /opt/ecom-data-platform/.venv/bin/python scripts/10_run_pipeline.py >> logs/cron.log 2>&1

用法：
    python scripts/11_scheduler.py --once     # 立刻跑一次，用于验证
    python scripts/11_scheduler.py            # 常驻，每天 02:30 触发（Ctrl+C 退出）
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import ROOT_DIR  # noqa: E402

LOG_DIR = ROOT_DIR / "logs"


def run_pipeline() -> None:
    LOG_DIR.mkdir(exist_ok=True)
    started = datetime.now()
    print(f"\n[{started:%Y-%m-%d %H:%M:%S}] 触发流水线")

    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT_DIR / "scripts" / "10_run_pipeline.py")],
        cwd=ROOT_DIR, capture_output=True, text=True, encoding="utf-8",
        errors="replace", env=env,
    )

    with (LOG_DIR / "scheduler.log").open("a", encoding="utf-8") as f:
        f.write(f"\n{'=' * 70}\n[{started:%Y-%m-%d %H:%M:%S}] run\n")
        f.write((proc.stdout or "") + (proc.stderr or ""))

    duration = (datetime.now() - started).total_seconds()
    status = "成功" if proc.returncode == 0 else f"失败(exit={proc.returncode})"
    print(f"[{datetime.now():%H:%M:%S}] 结束，{status}，耗时 {duration:.1f}s")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="立即执行一次后退出")
    parser.add_argument("--hour", type=int, default=2, help="每天几点跑，默认 2")
    parser.add_argument("--minute", type=int, default=30, help="几分跑，默认 30")
    args = parser.parse_args()

    if args.once:
        run_pipeline()
        return

    scheduler = BlockingScheduler(timezone="Asia/Shanghai")
    trigger = CronTrigger(hour=args.hour, minute=args.minute, timezone="Asia/Shanghai")
    scheduler.add_job(run_pipeline, trigger, id="daily_pipeline", max_instances=1,
                      coalesce=True, misfire_grace_time=3600)
    print(f"调度器已启动，每天 {args.hour:02d}:{args.minute:02d} 执行（Ctrl+C 退出）")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        print("\n调度器已停止")


if __name__ == "__main__":
    main()
