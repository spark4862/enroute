#!/usr/bin/env python3
"""compaction.py —— SQLite WAL 检查点、冷热分级压缩与存储体检。"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from storage import Database

MILESTONE_EVENTS = ("focus_completed", "trip_completed", "play_expired")

TRACKED_TABLES = (
    "sessions",
    "events",
    "domain_stats",
    "app_stats",
    "trip_history",
    "active_trip_state",
    "highway_cache",
    "tasks",
    "archive_monthly_summary",
    "archive_monthly_usage",
)


def checkpoint_wal(db: Database, mode: str = "TRUNCATE") -> dict[str, int]:
    """执行 WAL checkpoint 并回收 WAL 文件体积。"""
    safe_mode = mode if mode in ("PASSIVE", "FULL", "RESTART", "TRUNCATE") else "TRUNCATE"
    with db._lock:
        row = db._conn.execute(f"PRAGMA wal_checkpoint({safe_mode})").fetchone()
    if not row:
        return {"busy": 0, "log_frames": 0, "checkpointed": 0}
    return {"busy": int(row[0]), "log_frames": int(row[1]), "checkpointed": int(row[2])}


def _read_file_sizes(db: Database) -> dict[str, int]:
    p = db.db_path
    db_bytes = os.path.getsize(p) if p.exists() else 0
    wal_p = p.with_name(p.name + "-wal")
    shm_p = p.with_name(p.name + "-shm")
    wal_bytes = os.path.getsize(wal_p) if wal_p.exists() else 0
    shm_bytes = os.path.getsize(shm_p) if shm_p.exists() else 0
    return {
        "db_bytes": db_bytes,
        "wal_bytes": wal_bytes,
        "shm_bytes": shm_bytes,
        "total_bytes": db_bytes + wal_bytes + shm_bytes,
    }


def _read_table_bytes(db: Database) -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        rows = db._conn.execute("SELECT name, SUM(pgsize) AS bytes FROM dbstat GROUP BY name").fetchall()
        for r in rows:
            out[str(r["name"])] = int(r["bytes"] or 0)
    except sqlite3.OperationalError:
        pass
    return out


def get_storage_stats(db: Database, cfg: dict[str, Any] | None = None, ref_day: date | None = None) -> dict[str, Any]:
    """采集数据库与 WAL 体积、各表行数及热/温/冷三层分布。"""
    retention = dict((cfg or {}).get("retention") or {})
    warm_days = max(7, int(retention.get("warm_after_days", 30)))
    cold_days = max(warm_days + 30, int(retention.get("cold_after_days", 180)))
    cache_max = max(20, int(retention.get("highway_cache_max_entries", 100)))

    today = ref_day or date.today()
    warm_cutoff = (today - timedelta(days=warm_days)).isoformat()
    cold_cutoff = (today - timedelta(days=cold_days)).isoformat()

    with db._lock:
        files = _read_file_sizes(db)
        byte_map = _read_table_bytes(db)
        tables: list[dict[str, Any]] = []
        for t in TRACKED_TABLES:
            cnt = int(db._conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
            tables.append({"name": t, "rows": cnt, "bytes": byte_map.get(t, 0)})
        tables.sort(key=lambda item: (item["bytes"], item["rows"]), reverse=True)

        bounds = db._conn.execute("SELECT MIN(day), MAX(day) FROM sessions").fetchone()
        hot_sessions = int(db._conn.execute("SELECT COUNT(*) FROM sessions WHERE day >= ?", (warm_cutoff,)).fetchone()[0])
        warm_sessions = int(
            db._conn.execute("SELECT COUNT(*) FROM sessions WHERE day < ? AND day >= ?", (warm_cutoff, cold_cutoff)).fetchone()[0]
        )
        cold_pending = int(db._conn.execute("SELECT COUNT(*) FROM sessions WHERE day < ?", (cold_cutoff,)).fetchone()[0])
        arch_row = db._conn.execute(
            "SELECT COUNT(*) AS months, COALESCE(SUM(focus_seconds + play_seconds + rest_seconds), 0) AS total_sec FROM archive_monthly_summary"
        ).fetchone()
        last_at = db.get_meta("last_compacted_at", "")
        raw_summary = db.get_meta("last_compacted_summary", "")

    try:
        last_summary = json.loads(raw_summary) if raw_summary else None
    except Exception:
        last_summary = None

    return {
        "files": files,
        "tables": tables,
        "tiers": {
            "warm_cutoff": warm_cutoff,
            "cold_cutoff": cold_cutoff,
            "min_day": str(bounds[0] or "") if bounds else "",
            "max_day": str(bounds[1] or "") if bounds else "",
            "hot_sessions": hot_sessions,
            "warm_sessions": warm_sessions,
            "cold_pending_sessions": cold_pending,
            "archived_months": int(arch_row["months"] or 0) if arch_row else 0,
            "archived_total_seconds": round(float(arch_row["total_sec"] or 0.0), 1) if arch_row else 0.0,
        },
        "retention": {
            "warm_after_days": warm_days,
            "cold_after_days": cold_days,
            "highway_cache_max_entries": cache_max,
        },
        "last_compacted_at": last_at,
        "last_compacted_summary": last_summary,
    }


def _archive_cold_months(conn: sqlite3.Connection, cold_cutoff: str) -> dict[str, int]:
    """将早于 cold_cutoff 的明细按月聚合进冷归档表，随后删除对应明细行。"""
    months_rows = conn.execute(
        """
        SELECT DISTINCT substr(day, 1, 7) AS m FROM sessions WHERE day < ? AND status != 'active'
        UNION
        SELECT DISTINCT substr(day, 1, 7) AS m FROM domain_stats WHERE day < ?
        UNION
        SELECT DISTINCT substr(day, 1, 7) AS m FROM app_stats WHERE day < ?
        UNION
        SELECT DISTINCT substr(day, 1, 7) AS m FROM trip_history WHERE day < ?
        """,
        (cold_cutoff, cold_cutoff, cold_cutoff, cold_cutoff),
    ).fetchall()
    months = [str(r["m"]) for r in months_rows if r["m"]]
    if not months:
        return {"archived_months": 0, "cold_rows_deleted": 0}

    deleted_total = 0
    for month in months:
        m_totals = {"focus": 0.0, "play": 0.0, "rest": 0.0, "idle": 0.0}
        preset_map: dict[str, float] = {}
        sess_rows = conn.execute(
            """
            SELECT mode, COALESCE(substate, '') AS substate, COALESCE(preset_id, 'unknown') AS preset_id, active_seconds
            FROM sessions
            WHERE day < ? AND substr(day, 1, 7) = ? AND status != 'active'
            """,
            (cold_cutoff, month),
        ).fetchall()
        for r in sess_rows:
            m = r["mode"]
            sub = r["substate"]
            sec = float(r["active_seconds"] or 0.0)
            if m in ("focus", "play"):
                m_totals[m] += sec
                if m == "focus" and sec > 0:
                    pid = str(r["preset_id"] or "unknown")
                    preset_map[pid] = preset_map.get(pid, 0.0) + sec
            elif m in ("rest", "standby", "idle"):
                m_totals["rest"] += sec
                if m == "idle" or sub == "idle":
                    m_totals["idle"] += sec

        v_stats = {
            "flight": {"trips": 0, "km": 0.0, "sec": 0},
            "hsr": {"trips": 0, "km": 0.0, "sec": 0},
            "highway": {"trips": 0, "km": 0.0, "sec": 0},
        }
        new_cities: list[str] = []
        for tr in conn.execute(
            "SELECT vehicle_type, from_name, to_name, total_km, total_seconds FROM trip_history WHERE day < ? AND substr(day, 1, 7) = ?",
            (cold_cutoff, month),
        ).fetchall():
            vt = tr["vehicle_type"]
            if vt in v_stats:
                v_stats[vt]["trips"] += 1
                v_stats[vt]["km"] += float(tr["total_km"] or 0.0)
                v_stats[vt]["sec"] += int(tr["total_seconds"] or 0)
            for cname in (tr["from_name"], tr["to_name"]):
                c = str(cname or "").replace("方向", "").strip()
                if c and "巡航" not in c and c not in new_cities:
                    new_cities.append(c)

        existing = conn.execute("SELECT cities_json FROM archive_monthly_summary WHERE month = ?", (month,)).fetchone()
        merged_cities: list[str] = []
        if existing:
            try:
                merged_cities = [c for c in json.loads(existing["cities_json"]) if c]
            except Exception:
                merged_cities = []
        for c in new_cities:
            if c not in merged_cities:
                merged_cities.append(c)

        conn.execute(
            """
            INSERT INTO archive_monthly_summary (
                month, focus_seconds, play_seconds, rest_seconds, idle_seconds,
                flight_trips, flight_km, flight_seconds,
                hsr_trips, hsr_km, hsr_seconds,
                highway_trips, highway_km, highway_seconds, cities_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(month) DO UPDATE SET
                focus_seconds = focus_seconds + excluded.focus_seconds,
                play_seconds = play_seconds + excluded.play_seconds,
                rest_seconds = rest_seconds + excluded.rest_seconds,
                idle_seconds = idle_seconds + excluded.idle_seconds,
                flight_trips = flight_trips + excluded.flight_trips,
                flight_km = ROUND(flight_km + excluded.flight_km, 1),
                flight_seconds = flight_seconds + excluded.flight_seconds,
                hsr_trips = hsr_trips + excluded.hsr_trips,
                hsr_km = ROUND(hsr_km + excluded.hsr_km, 1),
                hsr_seconds = hsr_seconds + excluded.hsr_seconds,
                highway_trips = highway_trips + excluded.highway_trips,
                highway_km = ROUND(highway_km + excluded.highway_km, 1),
                highway_seconds = highway_seconds + excluded.highway_seconds,
                cities_json = excluded.cities_json
            """,
            (
                month,
                round(m_totals["focus"], 1),
                round(m_totals["play"], 1),
                round(m_totals["rest"], 1),
                round(m_totals["idle"], 1),
                v_stats["flight"]["trips"],
                round(v_stats["flight"]["km"], 1),
                v_stats["flight"]["sec"],
                v_stats["hsr"]["trips"],
                round(v_stats["hsr"]["km"], 1),
                v_stats["hsr"]["sec"],
                v_stats["highway"]["trips"],
                round(v_stats["highway"]["km"], 1),
                v_stats["highway"]["sec"],
                json.dumps(merged_cities, ensure_ascii=False),
            ),
        )

        usage_upsert_sql = """
            INSERT INTO archive_monthly_usage (month, kind, name, category, seconds, blocked_hits)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(month, kind, name, category) DO UPDATE SET
                seconds = seconds + excluded.seconds,
                blocked_hits = blocked_hits + excluded.blocked_hits
        """
        for pid, sec in preset_map.items():
            conn.execute(usage_upsert_sql, (month, "preset", pid, "focus", round(sec, 1), 0))

        for dr in conn.execute(
            "SELECT domain, category, SUM(seconds) AS sec, SUM(blocked_hits) AS hits FROM domain_stats WHERE day < ? AND substr(day, 1, 7) = ? GROUP BY domain, category",
            (cold_cutoff, month),
        ).fetchall():
            conn.execute(usage_upsert_sql, (month, "domain", dr["domain"], dr["category"], round(float(dr["sec"]), 1), int(dr["hits"])))

        for ar in conn.execute(
            "SELECT app_name, category, SUM(seconds) AS sec, SUM(blocked_hits) AS hits FROM app_stats WHERE day < ? AND substr(day, 1, 7) = ? GROUP BY app_name, category",
            (cold_cutoff, month),
        ).fetchall():
            conn.execute(usage_upsert_sql, (month, "app", ar["app_name"], ar["category"], round(float(ar["sec"]), 1), int(ar["hits"])))

    deleted_total += conn.execute("DELETE FROM sessions WHERE day < ? AND status != 'active'", (cold_cutoff,)).rowcount
    deleted_total += conn.execute("DELETE FROM events WHERE day < ?", (cold_cutoff,)).rowcount
    deleted_total += conn.execute("DELETE FROM domain_stats WHERE day < ?", (cold_cutoff,)).rowcount
    deleted_total += conn.execute("DELETE FROM app_stats WHERE day < ?", (cold_cutoff,)).rowcount
    deleted_total += conn.execute("DELETE FROM trip_history WHERE day < ?", (cold_cutoff,)).rowcount
    return {"archived_months": len(months), "cold_rows_deleted": deleted_total}


def _compact_warm_tier(conn: sqlite3.Connection, warm_cutoff: str) -> dict[str, int]:
    """清理 30 天前碎片事件，并按天合并碎片休息/离座会话（保留焦点/娱乐明细）。"""
    placeholders = ",".join("?" for _ in MILESTONE_EVENTS)
    ev_deleted = conn.execute(
        f"DELETE FROM events WHERE day < ? AND event_type NOT IN ({placeholders})",
        (warm_cutoff, *MILESTONE_EVENTS),
    ).rowcount

    rows = conn.execute(
        """
        SELECT id, day, mode, COALESCE(substate, '') AS substate, planned_seconds, active_seconds, started_at, ended_at
        FROM sessions
        WHERE day < ? AND status != 'active' AND mode IN ('rest', 'standby', 'idle')
        ORDER BY day ASC, id ASC
        """,
        (warm_cutoff,),
    ).fetchall()

    grouped: dict[tuple[str, str], list[sqlite3.Row]] = {}
    for r in rows:
        norm_sub = "idle" if (r["mode"] == "idle" or r["substate"] == "idle") else "free"
        grouped.setdefault((str(r["day"]), norm_sub), []).append(r)

    sessions_merged = 0
    for (day, norm_sub), grp in grouped.items():
        if len(grp) < 2:
            continue
        ids = [int(item["id"]) for item in grp]
        total_sec = round(sum(float(item["active_seconds"] or 0.0) for item in grp), 2)
        min_start = min(float(item["started_at"] or 0.0) for item in grp)
        max_end = max(float(item["ended_at"] or item["started_at"] or 0.0) for item in grp)
        label = "离座休息汇总" if norm_sub == "idle" else "自由/冷却休息汇总"
        id_ph = ",".join("?" for _ in ids)
        conn.execute(f"DELETE FROM sessions WHERE id IN ({id_ph})", ids)
        conn.execute(
            """
            INSERT INTO sessions (
                day, mode, substate, preset_id, task_id, title, visual_theme,
                planned_seconds, active_seconds, started_at, ended_at, status
            ) VALUES (?, 'rest', ?, NULL, NULL, ?, 'flight', 0, ?, ?, ?, 'compacted')
            """,
            (day, norm_sub, f"{label}（合并 {len(grp)} 段）", total_sec, min_start, max_end),
        )
        sessions_merged += len(grp) - 1

    return {"warm_events_deleted": ev_deleted, "warm_sessions_merged": sessions_merged}


def _trim_highway_cache(conn: sqlite3.Connection, max_entries: int) -> int:
    total = int(conn.execute("SELECT COUNT(*) FROM highway_cache").fetchone()[0])
    if total <= max_entries:
        return 0
    to_drop = total - max_entries
    cur = conn.execute(
        """
        DELETE FROM highway_cache
        WHERE rowid IN (
            SELECT rowid FROM highway_cache
            ORDER BY last_used_at ASC, updated_at ASC
            LIMIT ?
        )
        """,
        (to_drop,),
    )
    return cur.rowcount


def run_compaction(
    db: Database,
    warm_after_days: int = 30,
    cold_after_days: int = 180,
    highway_cache_max_entries: int = 100,
    ref_day: date | None = None,
    force_vacuum: bool = False,
) -> dict[str, Any]:
    """执行一次幂等冷热分级压缩，并收缩 WAL 体积。"""
    warm_days = max(7, min(3650, int(warm_after_days)))
    cold_days = max(warm_days + 30, min(3650, int(cold_after_days)))
    cache_max = max(20, min(2000, int(highway_cache_max_entries)))
    today = ref_day or date.today()
    warm_cutoff = (today - timedelta(days=warm_days)).isoformat()
    cold_cutoff = (today - timedelta(days=cold_days)).isoformat()

    before = _read_file_sizes(db)
    with db._lock:
        cold_res = _archive_cold_months(db._conn, cold_cutoff)
        warm_res = _compact_warm_tier(db._conn, warm_cutoff)
        cache_trimmed = _trim_highway_cache(db._conn, cache_max)

        changed_rows = (
            cold_res["cold_rows_deleted"]
            + warm_res["warm_events_deleted"]
            + warm_res["warm_sessions_merged"]
            + cache_trimmed
        )
        summary = {
            **cold_res,
            **warm_res,
            "highway_cache_trimmed": cache_trimmed,
            "warm_cutoff": warm_cutoff,
            "cold_cutoff": cold_cutoff,
            "vacuum_ran": bool(changed_rows > 0 or force_vacuum),
        }
        now_iso = datetime.now().isoformat(timespec="seconds")
        db._conn.execute(
            "INSERT INTO db_meta (key, value) VALUES ('last_compacted_at', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (now_iso,),
        )
        db._conn.execute(
            "INSERT INTO db_meta (key, value) VALUES ('last_compacted_summary', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(summary, ensure_ascii=False),),
        )
        db._conn.commit()

    cp = checkpoint_wal(db, "TRUNCATE")
    if changed_rows > 0 or force_vacuum:
        with db._lock:
            db._conn.execute("VACUUM")
        cp = checkpoint_wal(db, "TRUNCATE")

    after = _read_file_sizes(db)
    return {
        "ok": True,
        "compacted_at": now_iso,
        "before_bytes": before,
        "after_bytes": after,
        "saved_bytes": max(0, before["total_bytes"] - after["total_bytes"]),
        "checkpoint": cp,
        **summary,
    }
