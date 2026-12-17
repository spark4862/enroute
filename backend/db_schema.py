#!/usr/bin/env python3
"""db_schema.py —— 配置加载/原子保存、SQLite 表结构定义与旧表自动迁移。"""

from __future__ import annotations

import copy
import json
import os
import secrets
import sqlite3
import time
from datetime import date
from pathlib import Path
from typing import Any

from defaults import DEFAULT_CONFIG

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CONFIG_PATH = DATA_DIR / "config.json"
DB_PATH = DATA_DIR / "workbench.db"
SECRET_FILENAME = ".workbench-secret"
FOCUS_WATCH_CONFIG = ROOT_DIR.parent / "focus-watch" / "config.json"


def resolve_secret_path(config_path: Path = CONFIG_PATH) -> Path:
    return Path(config_path).parent / SECRET_FILENAME


def load_or_create_secret(config_path: Path = CONFIG_PATH) -> str:
    """读取或首次生成本机共享密钥（0600），供浏览器扩展与原生宿主在调用 API 时校验身份。"""
    path = resolve_secret_path(config_path)
    if path.exists():
        secret = path.read_text(encoding="utf-8").strip()
        if secret:
            return secret
    path.parent.mkdir(parents=True, exist_ok=True)
    secret = secrets.token_urlsafe(32)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(secret)
    return secret

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA wal_autocheckpoint=200;

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    preset_id TEXT NOT NULL DEFAULT 'coding',
    estimated_minutes INTEGER NOT NULL DEFAULT 25,
    completed_minutes REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'todo',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    mode TEXT NOT NULL,
    substate TEXT NOT NULL DEFAULT '',
    preset_id TEXT,
    task_id INTEGER,
    title TEXT NOT NULL DEFAULT '',
    visual_theme TEXT NOT NULL DEFAULT 'flight',
    planned_seconds INTEGER NOT NULL DEFAULT 0,
    active_seconds REAL NOT NULL DEFAULT 0,
    started_at REAL NOT NULL,
    ended_at REAL,
    status TEXT NOT NULL DEFAULT 'active',
    reflection TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_sessions_day ON sessions(day);

CREATE TABLE IF NOT EXISTS domain_stats (
    day TEXT NOT NULL,
    domain TEXT NOT NULL,
    category TEXT NOT NULL,
    seconds REAL NOT NULL DEFAULT 0,
    blocked_hits INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, domain, category)
);

CREATE TABLE IF NOT EXISTS app_stats (
    day TEXT NOT NULL,
    app_name TEXT NOT NULL,
    category TEXT NOT NULL,
    seconds REAL NOT NULL DEFAULT 0,
    blocked_hits INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, app_name, category)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    day TEXT NOT NULL,
    event_type TEXT NOT NULL,
    detail_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_day ON events(day);

CREATE TABLE IF NOT EXISTS active_trip_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    vehicle_type TEXT NOT NULL,
    trip_mode TEXT NOT NULL,
    route_id TEXT NOT NULL DEFAULT '',
    route_code TEXT NOT NULL,
    title TEXT NOT NULL,
    from_name TEXT NOT NULL,
    to_name TEXT NOT NULL,
    from_code TEXT NOT NULL DEFAULT '',
    to_code TEXT NOT NULL DEFAULT '',
    total_km REAL NOT NULL,
    total_seconds INTEGER NOT NULL,
    elapsed_seconds REAL NOT NULL DEFAULT 0,
    cruise_speed_kmh REAL NOT NULL DEFAULT 100,
    source TEXT NOT NULL DEFAULT '',
    started_at REAL NOT NULL,
    goal_title TEXT NOT NULL DEFAULT '',
    stop_logs_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS trip_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    vehicle_type TEXT NOT NULL,
    trip_mode TEXT NOT NULL,
    route_id TEXT NOT NULL DEFAULT '',
    route_code TEXT NOT NULL,
    title TEXT NOT NULL,
    from_name TEXT NOT NULL,
    to_name TEXT NOT NULL,
    total_km REAL NOT NULL,
    total_seconds INTEGER NOT NULL,
    completed_at REAL NOT NULL,
    goal_title TEXT NOT NULL DEFAULT '',
    stop_logs_json TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_trip_history_day ON trip_history(day);

CREATE TABLE IF NOT EXISTS highway_cache (
    from_city TEXT NOT NULL,
    to_city TEXT NOT NULL,
    distance_km REAL NOT NULL,
    geometry_json TEXT NOT NULL,
    source TEXT NOT NULL,
    updated_at REAL NOT NULL,
    last_used_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (from_city, to_city)
);

CREATE TABLE IF NOT EXISTS archive_monthly_summary (
    month TEXT PRIMARY KEY,
    focus_seconds REAL NOT NULL DEFAULT 0,
    play_seconds REAL NOT NULL DEFAULT 0,
    rest_seconds REAL NOT NULL DEFAULT 0,
    idle_seconds REAL NOT NULL DEFAULT 0,
    flight_trips INTEGER NOT NULL DEFAULT 0,
    flight_km REAL NOT NULL DEFAULT 0,
    flight_seconds INTEGER NOT NULL DEFAULT 0,
    hsr_trips INTEGER NOT NULL DEFAULT 0,
    hsr_km REAL NOT NULL DEFAULT 0,
    hsr_seconds INTEGER NOT NULL DEFAULT 0,
    highway_trips INTEGER NOT NULL DEFAULT 0,
    highway_km REAL NOT NULL DEFAULT 0,
    highway_seconds INTEGER NOT NULL DEFAULT 0,
    cities_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS archive_monthly_usage (
    month TEXT NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    seconds REAL NOT NULL DEFAULT 0,
    blocked_hits INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (month, kind, name, category)
);

CREATE TABLE IF NOT EXISTS db_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _dedupe_ci(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        s = str(item).strip()
        if not s:
            continue
        low = s.lower()
        if low not in seen:
            seen.add(low)
            out.append(s)
    return out


def merge_focus_watch_seed(cfg: dict[str, Any]) -> dict[str, Any]:
    """如果同目录下存在 focus-watch/config.json，则平滑导入其应用与域名规则。"""
    if not FOCUS_WATCH_CONFIG.exists():
        return cfg
    try:
        fw = json.loads(FOCUS_WATCH_CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return cfg

    fw_focus_apps = fw.get("focus_apps", [])
    fw_focus_domains = fw.get("focus_domains", [])
    fw_distract_apps = fw.get("distract_apps", [])
    fw_browsers = fw.get("browsers", [])

    if fw_browsers:
        cfg["browsers"] = _dedupe_ci(cfg["browsers"] + fw_browsers)
    if fw_distract_apps:
        cfg["global_blacklist_apps"] = _dedupe_ci(cfg["global_blacklist_apps"] + fw_distract_apps)

    for preset in cfg.get("presets", []):
        if preset["id"] == "coding":
            preset["allowed_apps"] = _dedupe_ci(preset["allowed_apps"] + fw_focus_apps)
            preset["allowed_domains"] = _dedupe_ci(preset["allowed_domains"] + fw_focus_domains)
        elif preset["id"] == "research":
            preset["blocked_apps"] = _dedupe_ci(preset["blocked_apps"] + fw_distract_apps)
    return cfg


def load_config(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    """读取用户配置文件并在缺失时初始化默认规则。"""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    if not config_path.exists():
        cfg = merge_focus_watch_seed(copy.deepcopy(DEFAULT_CONFIG))
        save_config(cfg, config_path)
        return cfg

    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception:
        raw = {}

    cfg = copy.deepcopy(DEFAULT_CONFIG)
    for key in (
        "port",
        "strict_mode",
        "interception_mode",
        "one_sec_delay_seconds",
        "ask_dnd_on_focus",
        "dnd_policy",
        "dnd_shortcut_name",
        "browsers",
        "comms_apps",
        "global_blacklist_apps",
        "global_blacklist_domains",
        "entertainment_domains",
        "force_quit_apps",
    ):
        if key in raw:
            cfg[key] = raw[key]

    if "dnd_policy" not in raw:
        cfg["dnd_policy"] = "ask" if cfg.get("ask_dnd_on_focus", True) else "off"
    elif cfg["dnd_policy"] not in ("auto", "ask", "off"):
        cfg["dnd_policy"] = "ask"
    cfg["ask_dnd_on_focus"] = cfg["dnd_policy"] == "ask"

    if isinstance(raw.get("quotas"), dict):
        cfg["quotas"].update(raw["quotas"])
    if isinstance(raw.get("retention"), dict):
        cfg["retention"].update(raw["retention"])
    if isinstance(raw.get("presets"), list) and raw["presets"]:
        normalized = []
        for p in raw["presets"]:
            item = dict(p)
            legacy = item.get("rule_type", "whitelist")
            item.setdefault("app_rule_type", legacy)
            item.setdefault("web_rule_type", legacy)
            normalized.append(item)
        cfg["presets"] = normalized
    return cfg


def save_config(cfg: dict[str, Any], config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    """通过临时文件原子替换落盘 JSON 配置。"""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = config_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, config_path)
    return cfg


def _migrate_legacy_trips(conn: sqlite3.Connection) -> None:
    """将旧版含几何大字段的 transport_trips 迁移为轻量 active_trip_state + trip_history。"""
    has_legacy = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'transport_trips'"
    ).fetchone()
    if not has_legacy:
        return
    from transport import infer_route_id

    rows = conn.execute("SELECT * FROM transport_trips ORDER BY id ASC").fetchall()
    latest_active: dict[str, Any] | None = None
    for r in rows:
        d = dict(r)
        rid = infer_route_id(d)
        if d.get("status") == "completed":
            comp_ts = float(d.get("completed_at") or d.get("started_at") or time.time())
            comp_day = date.fromtimestamp(comp_ts).isoformat()
            conn.execute(
                """
                INSERT INTO trip_history (
                    day, vehicle_type, trip_mode, route_id, route_code, title,
                    from_name, to_name, total_km, total_seconds, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    comp_day,
                    d["vehicle_type"],
                    d["trip_mode"],
                    rid,
                    d["route_code"],
                    d["title"],
                    d["from_name"],
                    d["to_name"],
                    float(d["total_km"]),
                    int(d["total_seconds"]),
                    comp_ts,
                ),
            )
        elif d.get("status") == "active":
            latest_active = d
            latest_active["route_id"] = rid

    if latest_active is not None:
        conn.execute(
            """
            INSERT OR REPLACE INTO active_trip_state (
                id, vehicle_type, trip_mode, route_id, route_code, title,
                from_name, to_name, from_code, to_code, total_km, total_seconds,
                elapsed_seconds, cruise_speed_kmh, source, started_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                latest_active["vehicle_type"],
                latest_active["trip_mode"],
                latest_active["route_id"],
                latest_active["route_code"],
                latest_active["title"],
                latest_active["from_name"],
                latest_active["to_name"],
                latest_active.get("from_code", ""),
                latest_active.get("to_code", ""),
                float(latest_active["total_km"]),
                int(latest_active["total_seconds"]),
                float(latest_active.get("elapsed_seconds") or 0.0),
                float(latest_active.get("cruise_speed_kmh") or 100.0),
                latest_active.get("source", ""),
                float(latest_active.get("started_at") or time.time()),
            ),
        )
    conn.execute("DROP TABLE IF EXISTS transport_trips")


def init_database_schema(conn: sqlite3.Connection) -> None:
    """初始化表结构、补齐升级列并迁移旧行程表。"""
    conn.executescript(SCHEMA_SQL)
    for stmt in (
        "ALTER TABLE sessions ADD COLUMN substate TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE sessions ADD COLUMN reflection TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE tasks ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE highway_cache ADD COLUMN last_used_at REAL NOT NULL DEFAULT 0",
        "ALTER TABLE active_trip_state ADD COLUMN goal_title TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE active_trip_state ADD COLUMN stop_logs_json TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE trip_history ADD COLUMN goal_title TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE trip_history ADD COLUMN stop_logs_json TEXT NOT NULL DEFAULT '[]'",
    ):
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError:
            pass
    conn.execute("UPDATE highway_cache SET last_used_at = updated_at WHERE last_used_at = 0")
    _migrate_legacy_trips(conn)
    conn.commit()
