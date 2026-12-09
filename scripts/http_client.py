"""通用 HTTP 客户端：限流、超时、重试、指数退避、分页。

为什么单独抽一个：采集代码写多了会发现，真正难的不是解析，
而是"接口偶尔超时/返回 429/半夜抽风"这些破事。
把这些统一收在一处，每张表、每个网站的采集脚本都能复用。

用法：
    client = HttpClient(source="open-meteo", min_interval=0.6)
    data = client.get_json(url, params={...})
    client.flush_logs(dw, batch_id)      # 把这次所有请求的成败写进 etl_fetch_log
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterator

import requests


DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36 ecom-data-platform/1.0"
)


class FetchError(RuntimeError):
    """重试耗尽后仍然失败。"""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class FetchRecord:
    """一次请求（含重试）的结果，用于落库排查。"""

    source: str
    endpoint: str
    http_status: int | None
    attempt: int
    success: bool
    elapsed_ms: int
    message: str = ""
    created_at: datetime = field(default_factory=datetime.now)


class HttpClient:
    def __init__(
        self,
        *,
        source: str = "default",
        timeout: float = 15.0,
        min_interval: float = 0.5,
        max_attempts: int = 3,
        backoff_base: float = 1.0,
        backoff_max: float = 15.0,
        retry_status: tuple[int, ...] = (429, 500, 502, 503, 504),
        user_agent: str = DEFAULT_UA,
    ) -> None:
        self.source = source
        self.timeout = timeout
        self.min_interval = min_interval
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self.retry_status = retry_status

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept": "*/*"})
        self.records: list[FetchRecord] = []
        self._last_request_at = 0.0

    # ---------------- 内部 ----------------
    def _throttle(self) -> None:
        """保证两次请求之间至少间隔 min_interval 秒，控制 QPS。"""
        elapsed = time.monotonic() - self._last_request_at
        wait = self.min_interval - elapsed
        if wait > 0:
            time.sleep(wait)
        self._last_request_at = time.monotonic()

    def _backoff(self, attempt: int) -> float:
        """指数退避 + 抖动：1s、2s、4s……并加随机量避免同时重试。"""
        delay = min(self.backoff_base * (2 ** (attempt - 1)), self.backoff_max)
        return delay + random.uniform(0, 0.3 * delay)

    # ---------------- 对外 ----------------
    def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        source: str | None = None,
    ) -> requests.Response:
        src = source or self.source
        last_error: Exception | None = None

        for attempt in range(1, self.max_attempts + 1):
            self._throttle()
            started = time.perf_counter()
            status: int | None = None
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
                status = resp.status_code
                elapsed = int((time.perf_counter() - started) * 1000)

                if resp.status_code in self.retry_status:
                    raise FetchError(f"HTTP {resp.status_code}", resp.status_code)
                resp.raise_for_status()

                self.records.append(
                    FetchRecord(src, url, status, attempt, True, elapsed)
                )
                return resp

            except (requests.RequestException, FetchError) as exc:
                elapsed = int((time.perf_counter() - started) * 1000)
                last_error = exc
                self.records.append(
                    FetchRecord(src, url, status, attempt, False, elapsed, str(exc)[:400])
                )
                if attempt < self.max_attempts:
                    time.sleep(self._backoff(attempt))

        raise FetchError(
            f"{url} 重试 {self.max_attempts} 次仍失败：{last_error}",
            getattr(last_error, "status", None),
        )

    def get_json(self, url: str, *, params: dict[str, Any] | None = None, source: str | None = None) -> Any:
        return self.get(url, params=params, source=source).json()

    def get_html(self, url: str, *, params: dict[str, Any] | None = None, source: str | None = None) -> str:
        resp = self.get(url, params=params, source=source)
        # 目标是英文站点，但显式声明可避免个别页面乱码
        resp.encoding = resp.apparent_encoding or resp.encoding
        return resp.text

    def paginate(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        page_param: str = "page",
        size_param: str | None = None,
        page_size: int = 100,
        max_pages: int = 100,
        items_key: str | None = None,
        source: str | None = None,
    ) -> Iterator[Any]:
        """翻页取数，直到空页 / 不足一页 / 达到 max_pages。

        两种常见分页风格都覆盖：
            page/size 风格：?page=2&size=100
            page-only 风格：?page=2（返回固定条数）
        """
        base = dict(params or {})
        for page in range(1, max_pages + 1):
            q = dict(base)
            q[page_param] = page
            if size_param:
                q[size_param] = page_size

            data = self.get_json(url, params=q, source=source)
            items = data.get(items_key, []) if items_key else data

            if not items:
                return
            for item in items:
                yield item
            if len(items) < page_size:
                return
