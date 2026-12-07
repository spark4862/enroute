#!/usr/bin/env python3
"""storage_analytics.py —— Database 统计聚合查询：日报、连续达标、24h 泳道、护照累计与周账本。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any


class DatabaseAnalyticsMixin:
    """混入 Database 提供只读聚合查询（复用宿主锁与连接）。"""

    @staticmethod
    def _accumulate_mode_rows(rows: list[Any]) -> dict[str, float]:
        totals = {"focus": 0.0, "play": 0.0, "rest": 0.0, "idle": 0.0}
        for r in rows:
            m = r["mode"]
            sub = r["substate"]
            sec = float(r["total"] or 0.0)
            if m in ("focus", "play"):
                totals[m] += sec
            elif m in ("rest", "standby", "idle"):
                totals["rest"] += sec
                if m == "idle" or sub == "idle":
                    totals["idle"] += sec
        return totals

    def day_mode_totals(self, day: str) -> dict[str, float]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT mode, COALESCE(substate, '') AS substate, SUM(active_seconds) AS total FROM sessions WHERE day = ? GROUP BY mode, substate",
                (day,),
            ).fetchall()
            return self._accumulate_mode_rows(rows)

    def day_effective_focus_seconds(
        self, day: str, min_seconds: float, exclude_session_id: int | None = None
    ) -> float:
        """只累计单轮专注达到 min_seconds 门槛的有效专注秒数，避免碎步刷娱乐额度。"""
        with self._lock:
            if exclude_session_id is not None:
                row = self._conn.execute(
                    "SELECT COALESCE(SUM(active_seconds), 0) AS total FROM sessions WHERE day = ? AND mode = 'focus' AND id != ? AND active_seconds >= ?",
                    (day, exclude_session_id, float(min_seconds)),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COALESCE(SUM(active_seconds), 0) AS total FROM sessions WHERE day = ? AND mode = 'focus' AND active_seconds >= ?",
                    (day, float(min_seconds)),
                ).fetchone()
            return float(row["total"] or 0.0) if row else 0.0

    def focus_streak_days(
        self, daily_goal_seconds: float, ref_day: date | None = None, live_today_focus: float = 0.0
    ) -> int:
        if daily_goal_seconds <= 0:
            return 0
        today = ref_day or date.today()
        today_str = today.isoformat()
        with self._lock:
            rows = self._conn.execute(
                "SELECT day, COALESCE(SUM(active_seconds), 0) AS total FROM sessions WHERE mode = 'focus' GROUP BY day"
            ).fetchall()
        day_map: dict[str, float] = {str(r["day"]): float(r["total"] or 0.0) for r in rows}
        day_map[today_str] = day_map.get(today_str, 0.0) + max(0.0, float(live_today_focus))
        streak = 0
        cursor = today if day_map.get(today_str, 0.0) >= daily_goal_seconds else (today - timedelta(days=1))
        while day_map.get(cursor.isoformat(), 0.0) >= daily_goal_seconds:
            streak += 1
            cursor = cursor - timedelta(days=1)
        return streak

    def day_swimlane(self, day: str, live_override: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """返回指定日期 00:00 ~ 24:00 的会话时间块供泳道图渲染。"""
        try:
            d_obj = date.fromisoformat(day)
        except ValueError:
            d_obj = date.today()
        day_start = datetime.combine(d_obj, datetime.min.time()).timestamp()
        day_end = day_start + 86400.0
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, mode, COALESCE(substate,'') AS substate, title, active_seconds, started_at, ended_at, status, COALESCE(reflection,'') AS reflection FROM sessions WHERE day = ? ORDER BY id ASC",
                (day,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            if live_override and item["id"] == live_override.get("id"):
                item["active_seconds"] = float(live_override.get("active_seconds") or item["active_seconds"])
            dur = float(item["active_seconds"] or 0.0)
            st = float(item["started_at"] or day_start)
            en = float(item["ended_at"] or (st + dur))
            if en < st:
                en = st + dur
            start_off = max(0.0, min(86400.0, st - day_start))
            end_off = max(start_off, min(86400.0, min(day_end, en) - day_start))
            if end_off - start_off < 1.0 and item["status"] != "active":
                continue
            out.append({
                "id": item["id"],
                "mode": item["mode"],
                "substate": item["substate"],
                "title": item["title"],
                "active_seconds": round(dur, 1),
                "reflection": item["reflection"],
                "start_sec": round(start_off, 1),
                "end_sec": round(end_off, 1),
            })
        return out

    def day_play_session_count(self, day: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM sessions WHERE day = ? AND mode = 'play' AND active_seconds >= 30",
                (day,),
            ).fetchone()
            return int(row["cnt"] or 0) if row else 0

    def day_domain_breakdown(self, day: str, category: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if category:
                rows = self._conn.execute(
                    """
                    SELECT domain, category, SUM(seconds) AS seconds, SUM(blocked_hits) AS blocked_hits
                    FROM domain_stats
                    WHERE day = ? AND category = ?
                    GROUP BY domain, category
                    ORDER BY seconds DESC, blocked_hits DESC
                    """,
                    (day, category),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT domain, category, SUM(seconds) AS seconds, SUM(blocked_hits) AS blocked_hits
                    FROM domain_stats
                    WHERE day = ?
                    GROUP BY domain, category
                    ORDER BY seconds DESC, blocked_hits DESC
                    """,
                    (day,),
                ).fetchall()
            return [dict(r) for r in rows]

    def day_app_breakdown(self, day: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT app_name, category, SUM(seconds) AS seconds, SUM(blocked_hits) AS blocked_hits
                FROM app_stats
                WHERE day = ?
                GROUP BY app_name, category
                ORDER BY seconds DESC, blocked_hits DESC
                LIMIT 12
                """,
                (day,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_transport_stats(self) -> dict[str, Any]:
        empty_bucket = {"trips": 0, "total_km": 0.0, "total_seconds": 0}
        by_vehicle: dict[str, dict[str, Any]] = {
            "flight": dict(empty_bucket),
            "hsr": dict(empty_bucket),
            "highway": dict(empty_bucket),
        }
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT vehicle_type, COUNT(*) AS trips,
                       COALESCE(SUM(total_km), 0) AS total_km,
                       COALESCE(SUM(total_seconds), 0) AS total_seconds
                FROM trip_history
                GROUP BY vehicle_type
                """
            ).fetchall()
            for r in rows:
                vt = r["vehicle_type"]
                if vt in by_vehicle:
                    by_vehicle[vt]["trips"] += int(r["trips"])
                    by_vehicle[vt]["total_km"] = round(by_vehicle[vt]["total_km"] + float(r["total_km"]), 1)
                    by_vehicle[vt]["total_seconds"] += int(r["total_seconds"])

            arch_rows = self._conn.execute(
                """
                SELECT COALESCE(SUM(flight_trips),0) AS ft, COALESCE(SUM(flight_km),0) AS fk, COALESCE(SUM(flight_seconds),0) AS fs,
                       COALESCE(SUM(hsr_trips),0) AS ht, COALESCE(SUM(hsr_km),0) AS hk, COALESCE(SUM(hsr_seconds),0) AS hs,
                       COALESCE(SUM(highway_trips),0) AS wt, COALESCE(SUM(highway_km),0) AS wk, COALESCE(SUM(highway_seconds),0) AS ws
                FROM archive_monthly_summary
                """
            ).fetchone()
            if arch_rows:
                for vt, prefix in (("flight", "f"), ("hsr", "h"), ("highway", "w")):
                    by_vehicle[vt]["trips"] += int(arch_rows[f"{prefix}t"] or 0)
                    by_vehicle[vt]["total_km"] = round(by_vehicle[vt]["total_km"] + float(arch_rows[f"{prefix}k"] or 0.0), 1)
                    by_vehicle[vt]["total_seconds"] += int(arch_rows[f"{prefix}s"] or 0)

            recent_rows = self._conn.execute(
                """
                SELECT id, day, vehicle_type, trip_mode, route_id, route_code, title,
                       from_name, to_name, total_km, total_seconds, completed_at
                FROM trip_history
                ORDER BY id DESC
                LIMIT 12
                """
            ).fetchall()
            recent = [dict(r) for r in recent_rows]

        return {
            "by_vehicle": by_vehicle,
            "total_trips": sum(b["trips"] for b in by_vehicle.values()),
            "total_km": round(sum(b["total_km"] for b in by_vehicle.values()), 1),
            "total_seconds": sum(b["total_seconds"] for b in by_vehicle.values()),
            "recent_completed": recent,
        }

    def get_weekly_ledger(self, ref_day: date | None = None) -> dict[str, Any]:
        """汇总本周（周一至今）专注时长、班次里程、抵达城市、常用预设与娱乐网站排行。"""
        today = ref_day or date.today()
        week_start = today - timedelta(days=today.weekday())
        start_str = week_start.isoformat()
        end_str = today.isoformat()
        start_ts = datetime.combine(week_start, datetime.min.time()).timestamp()
        end_ts = datetime.combine(today + timedelta(days=1), datetime.min.time()).timestamp()

        by_vehicle: dict[str, dict[str, Any]] = {
            "flight": {"trips": 0, "total_km": 0.0, "total_seconds": 0},
            "hsr": {"trips": 0, "total_km": 0.0, "total_seconds": 0},
            "highway": {"trips": 0, "total_km": 0.0, "total_seconds": 0},
        }
        cities: list[str] = []
        seen_cities: set[str] = set()

        with self._lock:
            sess_rows = self._conn.execute(
                "SELECT mode, COALESCE(substate, '') AS substate, SUM(active_seconds) AS total FROM sessions WHERE day BETWEEN ? AND ? GROUP BY mode, substate",
                (start_str, end_str),
            ).fetchall()
            mode_totals = self._accumulate_mode_rows(sess_rows)

            trip_rows = self._conn.execute(
                """
                SELECT vehicle_type, trip_mode, route_id, route_code, title, from_name, to_name, total_km, total_seconds, completed_at
                FROM trip_history
                WHERE completed_at >= ? AND completed_at < ?
                ORDER BY completed_at ASC
                """,
                (start_ts, end_ts),
            ).fetchall()
            completed_trips = [dict(r) for r in trip_rows]
            for tr in completed_trips:
                vt = tr["vehicle_type"]
                if vt in by_vehicle:
                    by_vehicle[vt]["trips"] += 1
                    by_vehicle[vt]["total_km"] = round(by_vehicle[vt]["total_km"] + float(tr["total_km"]), 1)
                    by_vehicle[vt]["total_seconds"] += int(tr["total_seconds"])
                for cname in (tr["from_name"], tr["to_name"]):
                    c = (cname or "").replace("方向", "").strip()
                    if c and c not in seen_cities and "巡航" not in c:
                        seen_cities.add(c)
                        cities.append(c)

            top_presets = [
                dict(r)
                for r in self._conn.execute(
                    """
                    SELECT COALESCE(preset_id, 'unknown') AS preset_id, SUM(active_seconds) AS seconds
                    FROM sessions
                    WHERE day BETWEEN ? AND ? AND mode = 'focus' AND active_seconds > 0
                    GROUP BY preset_id
                    ORDER BY seconds DESC
                    """,
                    (start_str, end_str),
                ).fetchall()
            ]
            ent_domains = [
                dict(r)
                for r in self._conn.execute(
                    """
                    SELECT domain, SUM(seconds) AS seconds, SUM(blocked_hits) AS blocked_hits
                    FROM domain_stats
                    WHERE day BETWEEN ? AND ? AND category = 'entertainment'
                    GROUP BY domain
                    ORDER BY seconds DESC, blocked_hits DESC
                    LIMIT 10
                    """,
                    (start_str, end_str),
                ).fetchall()
            ]
            completed_tasks = [
                dict(r)
                for r in self._conn.execute(
                    """
                    SELECT title, estimated_minutes, completed_minutes, completed_at
                    FROM tasks
                    WHERE status = 'done' AND completed_at IS NOT NULL AND substr(completed_at, 1, 10) BETWEEN ? AND ?
                    ORDER BY completed_at DESC
                    """,
                    (start_str, end_str),
                ).fetchall()
            ]
            reflections = [
                dict(r)
                for r in self._conn.execute(
                    """
                    SELECT day, title, reflection, active_seconds
                    FROM sessions
                    WHERE day BETWEEN ? AND ? AND mode = 'focus' AND COALESCE(reflection, '') != ''
                    ORDER BY id DESC
                    LIMIT 30
                    """,
                    (start_str, end_str),
                ).fetchall()
            ]

        return {
            "week_start": start_str,
            "week_end": end_str,
            "mode_totals": {k: round(v, 1) for k, v in mode_totals.items()},
            "by_vehicle": by_vehicle,
            "total_trips": sum(v["trips"] for v in by_vehicle.values()),
            "total_km": round(sum(v["total_km"] for v in by_vehicle.values()), 1),
            "cities": cities,
            "completed_trips": completed_trips,
            "top_presets": top_presets,
            "entertainment_domains": ent_domains,
            "completed_tasks": completed_tasks,
            "reflections": reflections,
        }
