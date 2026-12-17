#!/usr/bin/env python3
"""history_service.py —— 日/周/月历史时间轴聚合、日志检索、分时段应用域名统计与导出。"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from compaction import get_storage_stats
from storage import Database
from transport import AIRPORTS, HIGHWAY_CITIES

GLOBAL_AIRPORT_CODES = {"ICN", "HND", "KIX", "SIN", "BKK", "DXB", "LHR", "CDG", "FRA", "SYD"}


def _bucket_for_day(day_str: str, granularity: str) -> str:
    if granularity == "month":
        return day_str[:7]
    if granularity == "week":
        try:
            iso = date.fromisoformat(day_str).isocalendar()
            return f"{iso.year}-W{iso.week:02d}"
        except ValueError:
            return day_str[:7]
    return day_str


def _empty_bucket(label: str) -> dict[str, Any]:
    return {
        "period": label,
        "focus_seconds": 0.0,
        "play_seconds": 0.0,
        "rest_seconds": 0.0,
        "idle_seconds": 0.0,
        "trips_count": 0,
        "trips_km": 0.0,
    }


def _collect_timeline(db: Database, granularity: str = "day", limit: int = 30) -> list[dict[str, Any]]:
    gran = granularity if granularity in ("day", "week", "month") else "day"
    max_items = max(5, min(120, int(limit or 30)))
    buckets: dict[str, dict[str, Any]] = {}

    with db._lock:
        for r in db._conn.execute(
            "SELECT day, mode, COALESCE(substate, '') AS substate, SUM(active_seconds) AS total FROM sessions GROUP BY day, mode, substate"
        ).fetchall():
            period = _bucket_for_day(str(r["day"]), gran)
            b = buckets.setdefault(period, _empty_bucket(period))
            m = r["mode"]
            sub = r["substate"]
            sec = float(r["total"] or 0.0)
            if m in ("focus", "play"):
                b[f"{m}_seconds"] += sec
            elif m in ("rest", "standby", "idle"):
                b["rest_seconds"] += sec
                if m == "idle" or sub == "idle":
                    b["idle_seconds"] += sec

        for r in db._conn.execute(
            "SELECT day, COUNT(*) AS cnt, COALESCE(SUM(total_km), 0) AS km FROM trip_history GROUP BY day"
        ).fetchall():
            period = _bucket_for_day(str(r["day"]), gran)
            b = buckets.setdefault(period, _empty_bucket(period))
            b["trips_count"] += int(r["cnt"] or 0)
            b["trips_km"] += float(r["km"] or 0.0)

        if gran == "month":
            for r in db._conn.execute("SELECT * FROM archive_monthly_summary").fetchall():
                period = str(r["month"])
                b = buckets.setdefault(period, _empty_bucket(period))
                b["focus_seconds"] += float(r["focus_seconds"] or 0.0)
                b["play_seconds"] += float(r["play_seconds"] or 0.0)
                b["rest_seconds"] += float(r["rest_seconds"] or 0.0)
                b["idle_seconds"] += float(r["idle_seconds"] or 0.0)
                b["trips_count"] += int((r["flight_trips"] or 0) + (r["hsr_trips"] or 0) + (r["highway_trips"] or 0))
                b["trips_km"] += float((r["flight_km"] or 0.0) + (r["hsr_km"] or 0.0) + (r["highway_km"] or 0.0))

    items = sorted(buckets.values(), key=lambda x: x["period"], reverse=True)[:max_items]
    for it in items:
        for k in ("focus_seconds", "play_seconds", "rest_seconds", "idle_seconds", "trips_km"):
            it[k] = round(it[k], 1)
    return list(reversed(items))


def get_history_overview(
    db: Database,
    granularity: str = "day",
    limit: int = 30,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """返回存储健康状态 + 按日/周/月聚合的时间轴趋势 + 本周行为洞察。"""
    min_eff = int(((cfg or {}).get("quotas") or {}).get("min_effective_focus_minutes", 10))
    weekly = db.get_weekly_ledger(min_effective_focus_minutes=min_eff, rolling_days=7)
    return {
        "ok": True,
        "granularity": granularity,
        "storage": get_storage_stats(db, cfg=cfg),
        "timeline": _collect_timeline(db, granularity=granularity, limit=limit),
        "transport_stats": db.get_transport_stats(),
        "weekly_insights": weekly.get("insights", {}),
        "week_range": f"近 7 天（{weekly['week_start']} ~ {weekly['week_end']}）",
    }


def _date_clauses(date_from: str, date_to: str) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if date_from:
        clauses.append("day >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("day <= ?")
        params.append(date_to)
    return (" AND ".join(clauses) if clauses else "1=1"), params


def search_history_logs(
    db: Database,
    kind: str = "all",
    date_from: str = "",
    date_to: str = "",
    query: str = "",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """按时间范围、类型与关键词分页检索历史会话、已抵达班次与系统事件。"""
    want_kind = kind if kind in ("all", "sessions", "trips", "events", "blocks") else "all"
    q_low = query.strip().lower()
    where_sql, params = _date_clauses(date_from.strip(), date_to.strip())
    items: list[dict[str, Any]] = []

    with db._lock:
        if want_kind in ("all", "sessions"):
            rows = db._conn.execute(
                f"SELECT id, day, mode, COALESCE(substate,'') AS substate, preset_id, title, visual_theme, active_seconds, started_at, status, COALESCE(reflection,'') AS reflection FROM sessions WHERE {where_sql}",
                params,
            ).fetchall()
            for r in rows:
                sub = str(r["substate"] or "")
                badge = f"rest:{sub}" if r["mode"] == "rest" and sub else str(r["mode"])
                title = str(r["title"] or "")
                refl = str(r["reflection"] or "").strip()
                detail = f"preset={r['preset_id'] or '-'} · status={r['status']}" + (f" · 成果：{refl}" if refl else "")
                if q_low and q_low not in title.lower() and q_low not in badge.lower() and q_low not in detail.lower():
                    continue
                items.append({
                    "uid": f"sess-{r['id']}",
                    "kind": "sessions",
                    "badge": badge,
                    "day": r["day"],
                    "ts": float(r["started_at"] or 0.0),
                    "title": title,
                    "detail": detail,
                    "reflection": refl,
                    "duration_seconds": round(float(r["active_seconds"] or 0.0), 1),
                    "km": None,
                })

        if want_kind in ("all", "trips"):
            rows = db._conn.execute(
                f"SELECT id, day, vehicle_type, route_id, route_code, title, from_name, to_name, total_km, total_seconds, completed_at FROM trip_history WHERE {where_sql}",
                params,
            ).fetchall()
            for r in rows:
                title = str(r["title"] or "")
                rid = str(r["route_id"] or r["route_code"] or "")
                detail = f"{r['from_name']} → {r['to_name']} · 轨迹ID: {rid}"
                if q_low and q_low not in title.lower() and q_low not in rid.lower() and q_low not in detail.lower():
                    continue
                items.append({
                    "uid": f"trip-{r['id']}",
                    "kind": "trips",
                    "badge": str(r["vehicle_type"]),
                    "day": r["day"],
                    "ts": float(r["completed_at"] or 0.0),
                    "title": title,
                    "detail": detail,
                    "duration_seconds": int(r["total_seconds"] or 0),
                    "km": round(float(r["total_km"] or 0.0), 1),
                })

        if want_kind in ("all", "events", "blocks"):
            ev_where = f"{where_sql} AND event_type = 'blocked_hit'" if want_kind == "blocks" else where_sql
            rows = db._conn.execute(
                f"SELECT id, ts, day, event_type, detail_json FROM events WHERE {ev_where}",
                params,
            ).fetchall()
            action_labels = {"hide": "已隐藏窗口", "force_quit": "已强制退出", "redirect": "已拦截跳转"}
            source_labels = {"host": "macOS 宿主", "extension": "浏览器扩展", "safari": "Safari 兜底"}
            mode_labels = {"focus": "专注", "play": "娱乐", "rest": "休息"}
            for r in rows:
                ev = str(r["event_type"] or "")
                raw_detail = str(r["detail_json"] or "{}")
                try:
                    d = json.loads(raw_detail)
                except Exception:
                    d = {}
                if ev == "blocked_hit":
                    b_kind = "网页" if d.get("kind") == "website" else "应用/弹窗"
                    target = str(d.get("target") or "未知目标")
                    bundle = f" ({d['bundle_id']})" if d.get("bundle_id") else ""
                    act = action_labels.get(str(d.get("action") or ""), str(d.get("action") or "已拦截"))
                    src = source_labels.get(str(d.get("source") or ""), str(d.get("source") or ""))
                    m_lbl = mode_labels.get(str(d.get("mode") or ""), str(d.get("mode") or ""))
                    preset_tag = f"·{d['preset_name']}" if d.get("preset_name") else ""
                    title = f"拦截{b_kind} · {target}"
                    detail = f"{act} · {d.get('reason') or '规则拦截'}" + (f" · {m_lbl}{preset_tag}" if m_lbl else "") + (f" · {src}" if src else "") + bundle
                    badge = "blocked"
                    row_kind = "blocks"
                elif ev == "mindful_breathe":
                    mood_tag = f"（{d['mood']}）" if d.get("mood") else ""
                    title = f"正念呼吸{mood_tag}"
                    detail = f"{d.get('pattern') or ''} · {d.get('duration_seconds', 0)}s / {d.get('cycles', 0)} 轮 · 决策：{d.get('decision') or 'rest'}"
                    badge = ev
                    row_kind = "events"
                else:
                    title = ev
                    detail = raw_detail
                    badge = ev
                    row_kind = "events"
                if q_low and q_low not in ev.lower() and q_low not in title.lower() and q_low not in detail.lower() and q_low not in raw_detail.lower():
                    continue
                items.append({
                    "uid": f"ev-{r['id']}",
                    "kind": row_kind,
                    "badge": badge,
                    "day": r["day"],
                    "ts": float(r["ts"] or 0.0),
                    "title": title,
                    "detail": detail,
                    "duration_seconds": None,
                    "km": None,
                })

    items.sort(key=lambda x: x["ts"], reverse=True)
    lim = max(10, min(200, int(limit or 50)))
    off = max(0, int(offset or 0))
    return {
        "ok": True,
        "total": len(items),
        "limit": lim,
        "offset": off,
        "rows": items[off : off + lim],
    }


def get_period_usage(db: Database, period: str = "") -> dict[str, Any]:
    """按指定某天 (YYYY-MM-DD) 或某月 (YYYY-MM) 查询域名与应用耗时榜单。"""
    p = (period or date.today().isoformat()).strip()
    is_month = len(p) == 7
    domains: dict[tuple[str, str], dict[str, Any]] = {}
    apps: dict[tuple[str, str], dict[str, Any]] = {}

    with db._lock:
        if is_month:
            d_rows = db._conn.execute(
                "SELECT domain AS name, category, SUM(seconds) AS sec, SUM(blocked_hits) AS hits FROM domain_stats WHERE substr(day,1,7)=? GROUP BY domain, category",
                (p,),
            ).fetchall()
            a_rows = db._conn.execute(
                "SELECT app_name AS name, category, SUM(seconds) AS sec, SUM(blocked_hits) AS hits FROM app_stats WHERE substr(day,1,7)=? GROUP BY app_name, category",
                (p,),
            ).fetchall()
            arch_rows = db._conn.execute(
                "SELECT kind, name, category, seconds AS sec, blocked_hits AS hits FROM archive_monthly_usage WHERE month = ? AND kind IN ('domain','app')",
                (p,),
            ).fetchall()
        else:
            d_rows = db._conn.execute(
                "SELECT domain AS name, category, SUM(seconds) AS sec, SUM(blocked_hits) AS hits FROM domain_stats WHERE day=? GROUP BY domain, category",
                (p,),
            ).fetchall()
            a_rows = db._conn.execute(
                "SELECT app_name AS name, category, SUM(seconds) AS sec, SUM(blocked_hits) AS hits FROM app_stats WHERE day=? GROUP BY app_name, category",
                (p,),
            ).fetchall()
            arch_rows = []

        for r in d_rows:
            k = (str(r["name"]), str(r["category"]))
            domains[k] = {"domain": k[0], "category": k[1], "seconds": float(r["sec"] or 0.0), "blocked_hits": int(r["hits"] or 0)}
        for r in a_rows:
            k = (str(r["name"]), str(r["category"]))
            apps[k] = {"app_name": k[0], "category": k[1], "seconds": float(r["sec"] or 0.0), "blocked_hits": int(r["hits"] or 0)}
        for r in arch_rows:
            target = domains if r["kind"] == "domain" else apps
            field_name = "domain" if r["kind"] == "domain" else "app_name"
            k = (str(r["name"]), str(r["category"]))
            cur = target.setdefault(k, {field_name: k[0], "category": k[1], "seconds": 0.0, "blocked_hits": 0})
            cur["seconds"] += float(r["sec"] or 0.0)
            cur["blocked_hits"] += int(r["hits"] or 0)

    top_domains = sorted(domains.values(), key=lambda x: (x["seconds"], x["blocked_hits"]), reverse=True)[:25]
    top_apps = sorted(apps.values(), key=lambda x: (x["seconds"], x["blocked_hits"]), reverse=True)[:25]
    return {"ok": True, "period": p, "granularity": "month" if is_month else "day", "domains": top_domains, "apps": top_apps}


def build_hub_atlas(db: Database) -> dict[str, Any]:
    """汇总中国城市/机场枢纽与全球国际空港的到访点亮图鉴（整合热温历史与冷归档）。"""
    visit_records: list[tuple[str, str]] = []
    with db._lock:
        for r in db._conn.execute("SELECT from_name, to_name, vehicle_type FROM trip_history").fetchall():
            for nm in (r["from_name"], r["to_name"]):
                clean = str(nm or "").replace("方向", "").strip()
                if clean and "巡航" not in clean:
                    visit_records.append((clean, str(r["vehicle_type"] or "flight")))
        for r in db._conn.execute("SELECT cities_json FROM archive_monthly_summary").fetchall():
            try:
                for c in json.loads(r["cities_json"] or "[]"):
                    if c:
                        visit_records.append((str(c).strip(), "archive"))
            except Exception:
                pass

    def _match_visits(hub_name: str, extra_keys: tuple[str, ...] = ()) -> tuple[int, list[str]]:
        cnt = 0
        modes: list[str] = []
        keys = [hub_name, *extra_keys]
        for label, vt in visit_records:
            if any(k and (k in label or label in k) for k in keys):
                cnt += 1
                if vt not in modes:
                    modes.append(vt)
        return cnt, modes

    china_hubs: list[dict[str, Any]] = []
    seen_cn: set[str] = set()
    for city in HIGHWAY_CITIES:
        seen_cn.add(city)
        ap = next((a for a in AIRPORTS.values() if a["code"] not in GLOBAL_AIRPORT_CODES and city in a["name"]), None)
        extras = (ap["name"], ap["code"]) if ap else ()
        cnt, modes = _match_visits(city, extras)
        china_hubs.append({
            "id": f"cn:{city}",
            "name": city,
            "sub": f"空港/路网枢纽 ({ap['code']})" if ap else "高铁 / 高速枢纽",
            "region": "china",
            "visited": cnt > 0,
            "visits": cnt,
            "vehicles": modes,
        })
    for code, ap in AIRPORTS.items():
        if code in GLOBAL_AIRPORT_CODES or any(c in ap["name"] for c in seen_cn):
            continue
        cnt, modes = _match_visits(ap["name"], (code,))
        china_hubs.append({
            "id": f"cn:{code}",
            "name": ap["name"],
            "sub": f"国内机场 {code}",
            "region": "china",
            "visited": cnt > 0,
            "visits": cnt,
            "vehicles": modes,
        })

    global_hubs: list[dict[str, Any]] = []
    for code, ap in AIRPORTS.items():
        if code not in GLOBAL_AIRPORT_CODES:
            continue
        cnt, modes = _match_visits(ap["name"], (code,))
        global_hubs.append({
            "id": f"gl:{code}",
            "name": ap["name"],
            "sub": f"国际空港 {code}",
            "region": "global",
            "visited": cnt > 0,
            "visits": cnt,
            "vehicles": modes,
        })

    return {
        "china": china_hubs,
        "global": global_hubs,
        "china_unlocked": sum(1 for h in china_hubs if h["visited"]),
        "china_total": len(china_hubs),
        "global_unlocked": sum(1 for h in global_hubs if h["visited"]),
        "global_total": len(global_hubs),
    }


def build_history_export(db: Database, cfg: dict[str, Any]) -> dict[str, Any]:
    """生成完整历史与冷归档 JSON 快照。"""
    with db._lock:
        trips = [dict(r) for r in db._conn.execute("SELECT * FROM trip_history ORDER BY completed_at DESC").fetchall()]
    return {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "storage": get_storage_stats(db, cfg=cfg),
        "transport_stats": db.get_transport_stats(),
        "daily_timeline": _collect_timeline(db, granularity="day", limit=90),
        "monthly_timeline": _collect_timeline(db, granularity="month", limit=120),
        "completed_trips": trips,
        "tasks": db.list_tasks(include_done=True),
    }
