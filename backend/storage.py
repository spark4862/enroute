#!/usr/bin/env python3
"""storage.py —— 在途 (Enroute) 本地 SQLite 存储核心 CRUD（连接管理、任务、会话、批处理遥测与轻量行程状态）。"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from db_schema import (
    CONFIG_PATH,
    DATA_DIR,
    DB_PATH,
    FOCUS_WATCH_CONFIG,
    ROOT_DIR,
    init_database_schema,
    load_config,
    merge_focus_watch_seed,
    save_config,
)
from storage_analytics import DatabaseAnalyticsMixin

__all__ = [
    "CONFIG_PATH",
    "DATA_DIR",
    "DB_PATH",
    "Database",
    "FOCUS_WATCH_CONFIG",
    "ROOT_DIR",
    "load_config",
    "merge_focus_watch_seed",
    "save_config",
]


class Database(DatabaseAnalyticsMixin):
    """线程安全的本地 SQLite 存储，记录会话、任务、网页/应用耗时与事件。"""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            init_database_schema(self._conn)

    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM db_meta WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO db_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- Tasks ---

    def list_tasks(self, include_done: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            sql = "SELECT * FROM tasks"
            if not include_done:
                sql += " WHERE status = 'todo'"
            sql += " ORDER BY CASE WHEN status='todo' THEN 0 ELSE 1 END, sort_order ASC, id DESC"
            return [dict(r) for r in self._conn.execute(sql).fetchall()]

    def create_task(self, title: str, preset_id: str = "coding", estimated_minutes: int = 25) -> dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row_min = self._conn.execute("SELECT COALESCE(MIN(sort_order), 0) AS m FROM tasks WHERE status = 'todo'").fetchone()
            next_order = int(row_min["m"]) - 1 if row_min else 0
            cur = self._conn.execute(
                "INSERT INTO tasks (title, preset_id, estimated_minutes, sort_order, created_at) VALUES (?, ?, ?, ?, ?)",
                (title.strip(), preset_id, max(5, int(estimated_minutes)), next_order, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def reorder_tasks(self, task_ids: list[int]) -> list[dict[str, Any]]:
        """按前端拖拽后的 ID 顺序持久化任务排序。"""
        clean_ids: list[int] = []
        seen: set[int] = set()
        for tid in task_ids:
            try:
                val = int(tid)
            except (TypeError, ValueError):
                continue
            if val not in seen:
                seen.add(val)
                clean_ids.append(val)
        with self._lock:
            for idx, tid in enumerate(clean_ids):
                self._conn.execute("UPDATE tasks SET sort_order = ? WHERE id = ?", (idx, tid))
            self._conn.commit()
        return self.list_tasks(include_done=True)

    def update_task(self, task_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"title", "preset_id", "estimated_minutes", "status"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return None
        if updates.get("status") == "done":
            updates["completed_at"] = datetime.now().isoformat(timespec="seconds")
        elif updates.get("status") == "todo":
            updates["completed_at"] = None

        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [task_id]
        with self._lock:
            self._conn.execute(f"UPDATE tasks SET {cols} WHERE id = ?", vals)
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            return dict(row) if row else None

    def add_task_minutes(self, task_id: int, minutes: float) -> None:
        if minutes <= 0:
            return
        with self._lock:
            self._conn.execute(
                "UPDATE tasks SET completed_minutes = completed_minutes + ? WHERE id = ?",
                (round(minutes, 2), task_id),
            )
            self._conn.commit()

    def delete_task(self, task_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Sessions ---

    def create_session(
        self,
        day: str,
        mode: str,
        preset_id: str | None,
        task_id: int | None,
        title: str,
        visual_theme: str,
        planned_seconds: int,
        started_at: float,
        substate: str = "",
    ) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO sessions
                (day, mode, substate, preset_id, task_id, title, visual_theme, planned_seconds, active_seconds, started_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 'active')
                """,
                (day, mode, substate, preset_id, task_id, title, visual_theme, int(planned_seconds), started_at),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_session(
        self,
        session_id: int,
        active_seconds: float,
        ended_at: float | None = None,
        status: str | None = None,
    ) -> None:
        with self._lock:
            if status is not None and ended_at is not None:
                self._conn.execute(
                    "UPDATE sessions SET active_seconds = ?, ended_at = ?, status = ? WHERE id = ?",
                    (round(active_seconds, 2), ended_at, status, session_id),
                )
            else:
                self._conn.execute(
                    "UPDATE sessions SET active_seconds = ? WHERE id = ?",
                    (round(active_seconds, 2), session_id),
                )
            self._conn.commit()

    def update_session_planned_seconds(self, session_id: int, planned_seconds: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET planned_seconds = ? WHERE id = ?",
                (int(planned_seconds), int(session_id)),
            )
            self._conn.commit()

    def close_orphan_sessions(self, ended_at: float) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET ended_at = ?, status = 'interrupted' WHERE status = 'active'",
                (ended_at,),
            )
            self._conn.commit()

    def update_session_reflection(self, session_id: int, reflection: str) -> dict[str, Any] | None:
        clean = str(reflection or "").strip()[:300]
        with self._lock:
            self._conn.execute("UPDATE sessions SET reflection = ? WHERE id = ?", (clean, int(session_id)))
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM sessions WHERE id = ?", (int(session_id),)).fetchone()
            return dict(row) if row else None

    def day_sessions(self, day: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM sessions WHERE day = ? ORDER BY id DESC LIMIT ?",
                (day, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Telemetry & Events ---

    def batch_add_usage_stats(
        self,
        domain_items: list[tuple[str, str, str, float, int]],
        app_items: list[tuple[str, str, str, float, int]],
    ) -> None:
        """合并批量落库网页与软件使用统计，消除逐秒提交导致的 WAL 写放大。"""
        if not domain_items and not app_items:
            return
        with self._lock:
            if domain_items:
                self._conn.executemany(
                    """
                    INSERT INTO domain_stats (day, domain, category, seconds, blocked_hits)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(day, domain, category) DO UPDATE SET
                        seconds = seconds + excluded.seconds,
                        blocked_hits = blocked_hits + excluded.blocked_hits
                    """,
                    [(d, dom.lower(), cat, round(sec, 2), int(hits)) for d, dom, cat, sec, hits in domain_items if dom],
                )
            if app_items:
                self._conn.executemany(
                    """
                    INSERT INTO app_stats (day, app_name, category, seconds, blocked_hits)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(day, app_name, category) DO UPDATE SET
                        seconds = seconds + excluded.seconds,
                        blocked_hits = blocked_hits + excluded.blocked_hits
                    """,
                    [(d, app, cat, round(sec, 2), int(hits)) for d, app, cat, sec, hits in app_items if app],
                )
            self._conn.commit()

    def add_domain_stat(self, day: str, domain: str, category: str, seconds: float = 0.0, blocked_hit: int = 0) -> None:
        if domain:
            self.batch_add_usage_stats([(day, domain, category, seconds, blocked_hit)], [])

    def add_app_stat(self, day: str, app_name: str, category: str, seconds: float = 0.0, blocked_hit: int = 0) -> None:
        if app_name:
            self.batch_add_usage_stats([], [(day, app_name, category, seconds, blocked_hit)])

    def log_event(self, event_type: str, detail: dict[str, Any], ts: float | None = None) -> None:
        now = ts if ts is not None else time.time()
        day = date.fromtimestamp(now).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO events (ts, day, event_type, detail_json) VALUES (?, ?, ?, ?)",
                (now, day, event_type, json.dumps(detail, ensure_ascii=False)),
            )
            self._conn.commit()

    def recent_block_events(self, limit: int = 20) -> list[dict[str, Any]]:
        """返回最近拦截日志（应用、弹窗与网页），解析为结构化列表。"""
        lim = max(1, min(200, int(limit or 20)))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, ts, day, detail_json
                FROM events
                WHERE event_type = 'blocked_hit'
                ORDER BY id DESC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                d = json.loads(r["detail_json"] or "{}")
            except Exception:
                d = {}
            out.append(
                {
                    "id": int(r["id"]),
                    "ts": float(r["ts"] or 0.0),
                    "day": str(r["day"] or ""),
                    "kind": str(d.get("kind") or "app"),
                    "target": str(d.get("target") or "未知目标"),
                    "bundle_id": str(d.get("bundle_id") or ""),
                    "reason": str(d.get("reason") or "规则拦截"),
                    "mode": str(d.get("mode") or ""),
                    "rest_kind": str(d.get("rest_kind") or ""),
                    "preset_name": str(d.get("preset_name") or ""),
                    "source": str(d.get("source") or ""),
                    "action": str(d.get("action") or ""),
                }
            )
        return out

    # --- Active Trip State, Lightweight History & Highway Cache ---

    def get_highway_cache(self, from_city: str, to_city: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM highway_cache WHERE from_city = ? AND to_city = ? AND source = 'osrm_full'",
                (from_city, to_city),
            ).fetchone()
            if not row:
                return None
            now = time.time()
            if now - float(row["last_used_at"] or 0.0) > 3600:
                self._conn.execute(
                    "UPDATE highway_cache SET last_used_at = ? WHERE from_city = ? AND to_city = ?",
                    (now, from_city, to_city),
                )
                self._conn.commit()
            return {
                "from": row["from_city"],
                "to": row["to_city"],
                "distance_km": float(row["distance_km"]),
                "geometry": json.loads(row["geometry_json"]),
                "source": f"{row['source']}_cached",
            }

    def save_highway_cache(
        self, from_city: str, to_city: str, distance_km: float, geometry: list[list[float]], source: str
    ) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO highway_cache (from_city, to_city, distance_km, geometry_json, source, updated_at, last_used_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(from_city, to_city) DO UPDATE SET
                    distance_km = excluded.distance_km,
                    geometry_json = excluded.geometry_json,
                    source = excluded.source,
                    updated_at = excluded.updated_at,
                    last_used_at = excluded.last_used_at
                """,
                (from_city, to_city, float(distance_km), json.dumps(geometry), source, now, now),
            )
            self._conn.commit()

    @staticmethod
    def _parse_stop_logs(raw: Any) -> list[dict[str, Any]]:
        if isinstance(raw, list):
            return raw
        try:
            parsed = json.loads(raw or "[]")
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []

    def create_trip(self, trip: dict[str, Any], started_at: float, goal_title: str = "") -> dict[str, Any]:
        from transport import infer_route_id

        rid = infer_route_id(trip)
        clean_goal = str(goal_title or trip.get("goal_title") or "").strip()[:120]
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO active_trip_state (
                    id, vehicle_type, trip_mode, route_id, route_code, title, from_name, to_name,
                    from_code, to_code, total_km, total_seconds, elapsed_seconds,
                    cruise_speed_kmh, source, started_at, goal_title, stop_logs_json
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, '[]')
                """,
                (
                    trip["vehicle_type"],
                    trip["trip_mode"],
                    rid,
                    trip["route_code"],
                    trip["title"],
                    trip["from_name"],
                    trip["to_name"],
                    trip.get("from_code", ""),
                    trip.get("to_code", ""),
                    float(trip["total_km"]),
                    int(trip["total_seconds"]),
                    float(trip.get("cruise_speed_kmh", 100.0)),
                    trip.get("source", ""),
                    started_at,
                    clean_goal,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM active_trip_state WHERE id = 1").fetchone()
        out = dict(row) if row else dict(trip)
        out["status"] = "active"
        out["goal_title"] = clean_goal
        out["stop_logs"] = []
        out.pop("stop_logs_json", None)
        out["waypoints"] = list(trip.get("waypoints", []))
        out["geometry"] = list(trip.get("geometry", []))
        return out

    def get_active_trip(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM active_trip_state WHERE id = 1").fetchone()
            if not row:
                return None
            meta = dict(row)
        meta["status"] = "active"
        meta["goal_title"] = str(meta.get("goal_title") or "")
        meta["stop_logs"] = self._parse_stop_logs(meta.pop("stop_logs_json", "[]"))
        from transport import resolve_trip_geometry

        return resolve_trip_geometry(meta, db=self)

    def update_active_trip_goal(self, goal_title: str) -> dict[str, Any] | None:
        clean_goal = str(goal_title or "").strip()[:120]
        with self._lock:
            cur = self._conn.execute(
                "UPDATE active_trip_state SET goal_title = ? WHERE id = 1",
                (clean_goal,),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
        return self.get_active_trip()

    def upsert_trip_stop_log(
        self,
        entry: dict[str, Any],
        *,
        trip_history_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """将一轮专注的成果打卡写入在途行程或刚抵达历史行程的经停站日志（按 session_id 去重更新）。"""
        sid = entry.get("session_id")
        with self._lock:
            if trip_history_id is not None:
                row = self._conn.execute(
                    "SELECT stop_logs_json FROM trip_history WHERE id = ?",
                    (int(trip_history_id),),
                ).fetchone()
                if not row:
                    return []
                logs = self._parse_stop_logs(row["stop_logs_json"])
            else:
                row = self._conn.execute("SELECT stop_logs_json FROM active_trip_state WHERE id = 1").fetchone()
                if not row:
                    return []
                logs = self._parse_stop_logs(row["stop_logs_json"])

            replaced = False
            if sid is not None:
                for i, item in enumerate(logs):
                    if item.get("session_id") == sid:
                        logs[i] = dict(entry)
                        replaced = True
                        break
            if not replaced:
                logs.append(dict(entry))
            logs = logs[-40:]
            raw_json = json.dumps(logs, ensure_ascii=False)
            if trip_history_id is not None:
                self._conn.execute(
                    "UPDATE trip_history SET stop_logs_json = ? WHERE id = ?",
                    (raw_json, int(trip_history_id)),
                )
            else:
                self._conn.execute(
                    "UPDATE active_trip_state SET stop_logs_json = ? WHERE id = 1",
                    (raw_json,),
                )
            self._conn.commit()
            return logs

    def update_trip_progress(
        self,
        trip_id: int,
        elapsed_seconds: float,
        status: str | None = None,
        completed_at: float | None = None,
    ) -> int | None:
        completed_history_id: int | None = None
        with self._lock:
            if status == "completed":
                row = self._conn.execute("SELECT * FROM active_trip_state WHERE id = 1").fetchone()
                if row:
                    comp_ts = float(completed_at if completed_at is not None else time.time())
                    comp_day = date.fromtimestamp(comp_ts).isoformat()
                    cur = self._conn.execute(
                        """
                        INSERT INTO trip_history (
                            day, vehicle_type, trip_mode, route_id, route_code, title,
                            from_name, to_name, total_km, total_seconds, completed_at,
                            goal_title, stop_logs_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            comp_day,
                            row["vehicle_type"],
                            row["trip_mode"],
                            row["route_id"],
                            row["route_code"],
                            row["title"],
                            row["from_name"],
                            row["to_name"],
                            float(row["total_km"]),
                            int(row["total_seconds"]),
                            comp_ts,
                            str(row["goal_title"] or ""),
                            str(row["stop_logs_json"] or "[]"),
                        ),
                    )
                    completed_history_id = int(cur.lastrowid)
                self._conn.execute("DELETE FROM active_trip_state")
            else:
                self._conn.execute(
                    "UPDATE active_trip_state SET elapsed_seconds = ? WHERE id = 1",
                    (round(elapsed_seconds, 2),),
                )
            self._conn.commit()
        return completed_history_id

    def abandon_active_trips(self, now: float | None = None) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM active_trip_state")
            self._conn.commit()
            return cur.rowcount
