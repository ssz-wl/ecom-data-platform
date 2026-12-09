"""创建 ecom_src 库并建表（幂等，可重复执行）。

用法：
    python scripts/00_init_src.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import ENV_FILE, ROOT_DIR, get_engine, split_sql, src_db  # noqa: E402

SQL_FILE = ROOT_DIR / "sql" / "01_src_schema.sql"


def main() -> None:
    if not ENV_FILE.exists():
        raise SystemExit(f"未找到配置文件 {ENV_FILE}，请先复制 .env.example 为 .env 并填写密码")

    db_name = src_db()

    # 1) 建库（不指定库连接）
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
            )
        )
    print(f"[ok] 数据库 {db_name} 已就绪")

    # 2) 建表
    statements = split_sql(SQL_FILE.read_text(encoding="utf-8"))
    with get_engine(db_name).begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
    print(f"[ok] 执行 {len(statements)} 条建表语句")

    # 3) 回显表清单
    with get_engine(db_name).connect() as conn:
        rows = conn.execute(text("SHOW TABLES")).fetchall()
    print(f"[ok] 当前表：{', '.join(r[0] for r in rows)}")


if __name__ == "__main__":
    main()
