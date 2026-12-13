#!/usr/bin/env python3
"""telemetry.py —— 15 秒批处理网页/应用遥测缓冲、拦截通知与实时视图合并。"""

from __future__ import annotations

from typing import Any

from storage import Database

# MV3 Service Worker 会休眠，扩展心跳改由 content script（10s）与 alarms（1min）共同维持
EXTENSION_HEARTBEAT_TIMEOUT_SEC = 180.0
# 单次遥测上报时长上限，防止休眠唤醒或异常输入将大段离座时间误计入网站/应用耗时
MAX_TELEMETRY_CHUNK_SEC = 60.0


class TelemetryTracker:
    """聚合并缓冲高频毫秒级心跳，定期批量落库以消除 SQLite WAL 写放大。"""

    def __init__(self, now: float, flush_interval_sec: float = 15.0) -> None:
        self.flush_interval_sec = flush_interval_sec
        self.last_flush_at: float = now
        self.last_extension_heartbeat: float = 0.0
        self.last_block_notice: dict[str, Any] | None = None
        self._pending_domains: dict[tuple[str, str, str], list[float | int]] = {}
        self._pending_apps: dict[tuple[str, str, str], list[float | int]] = {}

    def clear_block_notice(self) -> None:
        self.last_block_notice = None

    def mark_extension_heartbeat(self, ts: float) -> None:
        self.last_extension_heartbeat = ts

    def is_extension_connected(self, ts: float) -> bool:
        return (ts - self.last_extension_heartbeat) <= EXTENSION_HEARTBEAT_TIMEOUT_SEC

    def active_block_notice(self, ts: float) -> dict[str, Any] | None:
        if self.last_block_notice and ts - self.last_block_notice["ts"] <= 12:
            return self.last_block_notice
        return None

    def record_stat(
        self,
        db: Database,
        *,
        is_domain: bool,
        day: str,
        key_name: str,
        category: str,
        seconds: float,
        blocked: bool,
        ts: float,
    ) -> None:
        buf = self._pending_domains if is_domain else self._pending_apps
        norm_name = key_name.lower() if is_domain else key_name
        entry = buf.setdefault((day, norm_name, category), [0.0, 0])
        if not blocked:
            entry[0] += float(seconds)
        else:
            entry[1] += 1
        if blocked or seconds >= self.flush_interval_sec or ts - self.last_flush_at >= self.flush_interval_sec:
            self.flush(db, ts)

    def set_block_notice(self, target: str, kind: str, reason: str, ts: float) -> None:
        self.last_block_notice = {
            "target": target,
            "kind": kind,
            "reason": reason,
            "ts": ts,
        }

    def flush(self, db: Database, ts: float) -> None:
        if not self._pending_domains and not self._pending_apps:
            return
        domain_items = [
            (day, dom, cat, float(vals[0]), int(vals[1]))
            for (day, dom, cat), vals in self._pending_domains.items()
        ]
        app_items = [
            (day, app, cat, float(vals[0]), int(vals[1]))
            for (day, app, cat), vals in self._pending_apps.items()
        ]
        self._pending_domains.clear()
        self._pending_apps.clear()
        db.batch_add_usage_stats(domain_items, app_items)
        self.last_flush_at = ts

    def flush_if_due(self, db: Database, ts: float) -> None:
        if ts - self.last_flush_at >= self.flush_interval_sec:
            self.flush(db, ts)

    @staticmethod
    def _merge_rows(
        day: str,
        rows: list[dict[str, Any]],
        pending: dict[tuple[str, str, str], list[float | int]],
        name_field: str,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        if not pending:
            return rows[:limit] if limit else rows
        merged: dict[tuple[str, str], dict[str, Any]] = {
            (r[name_field], r["category"]): dict(r) for r in rows
        }
        for (p_day, name, cat), vals in pending.items():
            if p_day != day:
                continue
            item = merged.setdefault((name, cat), {name_field: name, "category": cat, "seconds": 0.0, "blocked_hits": 0})
            item["seconds"] = round(float(item["seconds"]) + float(vals[0]), 2)
            item["blocked_hits"] = int(item["blocked_hits"]) + int(vals[1])
        ordered = sorted(merged.values(), key=lambda x: (x["seconds"], x["blocked_hits"]), reverse=True)
        return ordered[:limit] if limit else ordered

    def merge_domain_rows(self, day: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return self._merge_rows(day, rows, self._pending_domains, "domain")

    def merge_app_rows(self, day: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return self._merge_rows(day, rows, self._pending_apps, "app_name", limit=12)
