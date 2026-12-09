"""交互式生成 .env（避免密码出现在命令行历史和对话里）。

用法：
    python scripts/setup_env.py
"""
from __future__ import annotations

import getpass
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT_DIR / ".env"
EXAMPLE = ROOT_DIR / ".env.example"


def ask(prompt: str, default: str) -> str:
    value = input(f"{prompt} [{default}]: ").strip()
    return value or default


def main() -> None:
    if ENV_FILE.exists():
        ans = input(f"{ENV_FILE} 已存在，覆盖吗？(y/N): ").strip().lower()
        if ans != "y":
            print("已取消")
            return

    print("请按提示填写（直接回车使用默认值）\n")
    host = ask("MySQL 主机", "127.0.0.1")
    port = ask("MySQL 端口", "3305")
    user = ask("MySQL 用户名", "root")
    password = getpass.getpass("MySQL 密码（输入时不显示）: ")

    content = f"""# 由 scripts/setup_env.py 生成，不要提交到 Git
DB_HOST={host}
DB_PORT={port}
DB_USER={user}
DB_PASSWORD={password}
SRC_DB=ecom_src
DW_DB=ecom_dw
"""
    ENV_FILE.write_text(content, encoding="utf-8")
    print(f"\n[ok] 已写入 {ENV_FILE}")
    print("[ok] 建议把 .env 权限设为仅本人可读（Git 已忽略）")


if __name__ == "__main__":
    sys.exit(main())
