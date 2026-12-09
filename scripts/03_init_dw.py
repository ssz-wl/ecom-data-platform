"""创建 ecom_dw 库并建 ODS 层表（幂等）。

用法：
    python scripts/03_init_dw.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import ENV_FILE, ROOT_DIR, dw_db, get_engine, split_sql  # noqa: E402

SQL_FILE = ROOT_DIR / "sql" / "02_dw_schema.sql"


def main() -> None:
    if not ENV_FILE.exists():
        raise SystemExit(f"未找到配置文件 {ENV_FILE}，请先执行 scripts/setup_env.py")

    db_name = dw_db()

    with get_engine().begin() as conn:
        conn.execute(
            text(
                f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
            )
        )
    print(f"[ok] 数据库 {db_name} 已就绪")

    statements = split_sql(SQL_FILE.read_text(encoding="utf-8"))
    with get_engine(db_name).begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
    print(f"[ok] 执行 {len(statements)} 条建表语句")

    with get_engine(db_name).connect() as conn:
        rows = [r[0] for r in conn.execute(text("SHOW TABLES")).fetchall()]
    print(f"[ok] 共 {len(rows)} 张表：{', '.join(rows)}")


if __name__ == "__main__":
    main()
