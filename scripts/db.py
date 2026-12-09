"""数据库连接与配置读取，所有脚本共用。

配置来源：项目根目录的 .env（由 .env.example 复制而来）。
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

ROOT_DIR = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT_DIR / ".env"

load_dotenv(ENV_FILE)


class ConfigError(RuntimeError):
    """配置缺失或非法。"""


def _get(key: str, default: str | None = None) -> str:
    value = os.getenv(key, default)
    if value is None:
        raise ConfigError(f"缺少配置项 {key}，请复制 .env.example 为 .env 并填写")
    return value


def src_db() -> str:
    """模拟业务库（上游数据源）。"""
    return _get("SRC_DB", "ecom_src")


def dw_db() -> str:
    """数仓库。"""
    return _get("DW_DB", "ecom_dw")


def get_engine(db: str | None = None, echo: bool = False) -> Engine:
    """创建 SQLAlchemy Engine。

    Args:
        db: 目标库名；传 None 表示不指定库（用于 CREATE DATABASE 等语句）。
        echo: 是否打印 SQL。
    """
    host = _get("DB_HOST", "127.0.0.1")
    port = _get("DB_PORT", "3305")
    user = _get("DB_USER", "root")
    password = os.getenv("DB_PASSWORD", "")
    db_part = f"/{db}" if db else ""

    url = (
        f"mysql+pymysql://{quote_plus(user)}:{quote_plus(password)}"
        f"@{host}:{port}{db_part}?charset=utf8mb4"
    )
    return create_engine(url, pool_pre_ping=True, pool_recycle=3600, echo=echo)


def split_sql(sql_text: str) -> list[str]:
    """把 .sql 文件切成单条语句（去掉整行 -- 注释，按 ; 切分）。"""
    kept = [
        line
        for line in sql_text.splitlines()
        if line.strip() and not line.strip().startswith("--")
    ]
    body = "\n".join(kept)
    return [stmt.strip() for stmt in body.split(";") if stmt.strip()]
