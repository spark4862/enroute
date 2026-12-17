#!/usr/bin/env python3
"""engine_snapshots.py —— 构建前端驾驶舱与原生宿主策略快照片段。"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from history_service import build_hub_atlas

if TYPE_CHECKING:
    from state_machine import WorkbenchEngine


def build_policy_payload(eng: WorkbenchEngine, ts: float) -> dict[str, Any]:
    """生成给原生 macOS 宿主、Chrome 扩展与 Safari 拦截轮询用的紧凑策略字典。"""
    preset = eng._get_preset(eng.preset_id)
    remaining = max(0, int(round(eng.planned_seconds - eng.active_seconds))) if eng.planned_seconds > 0 else 0
    popup = eng._pending_popup
    if popup is not None and (ts - float(popup.get("ts", ts))) > 20.0:
        eng._pending_popup = None
        popup = None

    passport_km = float(eng.db.get_transport_stats().get("total_km", 0.0))
    trip_done_km = 0.0
    if eng.active_trip and eng.active_trip.get("total_seconds", 0) > 0:
        ratio = min(1.0, float(eng.active_trip["elapsed_seconds"]) / float(eng.active_trip["total_seconds"]))
        trip_done_km = round(float(eng.active_trip["total_km"]) * ratio, 1)

    em_active = eng._is_emergency_active(ts)
    em_rem = max(0, int(round(eng.emergency_pass_until - ts))) if em_active else 0

    day = date.fromtimestamp(ts).isoformat()
    totals = eng.db.day_mode_totals(day)
    unsaved = max(0.0, eng.active_seconds - eng._persisted_session_seconds) if day == eng.current_day else 0.0
    today_focus_sec = totals["focus"] + (unsaved if eng.mode == "focus" else 0.0)
    q_cfg = eng._quotas()
    daily_goal_sec = float(q_cfg.get("daily_focus_goal_minutes", 240)) * 60.0
    quota = eng.get_play_quota(ts)
    dnd_policy = str(eng.cfg.get("dnd_policy") or ("ask" if eng.cfg.get("ask_dnd_on_focus", True) else "off"))

    return {
        "mode": eng.mode,
        "rest_kind": eng.rest_kind,
        "preset_id": eng.preset_id,
        "preset_name": preset["name"] if preset else "",
        "title": eng.title,
        "visual_theme": eng.visual_theme,
        "planned_seconds": eng.planned_seconds,
        "active_seconds": int(round(eng.active_seconds)),
        "remaining_seconds": remaining,
        "is_warmup": bool(eng.is_warmup),
        "warmup_upgraded": bool(eng.warmup_upgraded),
        "trip_done_km": trip_done_km,
        "passport_km": round(passport_km, 1),
        "accumulated_km": round(passport_km + trip_done_km, 1),
        "active_trip_title": eng.active_trip["title"] if eng.active_trip else "",
        "active_trip_goal": eng.active_trip.get("goal_title", "") if eng.active_trip else "",
        "today_focus_seconds": int(round(today_focus_sec)),
        "daily_goal_seconds": int(round(daily_goal_sec)),
        "play_remaining_seconds": int(round(quota.get("remaining_seconds", 0.0))),
        "can_resume_idle": bool(eng.mode == "rest" and (eng.paused_before_idle or {}).get("mode") == "focus"),
        "play_locked": eng.play_locked,
        "strict_mode": bool(eng.cfg.get("strict_mode")),
        "strict_locked_now": eng.is_strict_locked(),
        "interception_mode": str(eng.cfg.get("interception_mode", "standard")),
        "one_sec_delay_seconds": int(eng.cfg.get("one_sec_delay_seconds", 8)),
        "ask_dnd_on_focus": dnd_policy == "ask",
        "dnd_policy": dnd_policy,
        "dnd_shortcut_name": str(eng.cfg.get("dnd_shortcut_name", "专注免打扰")),
        "emergency_pass_active": em_active,
        "emergency_pass_remaining_seconds": em_rem,
        "emergency_pass_reason": eng.emergency_pass_reason if em_active else "",
        "port": int(eng.cfg.get("port", 18421)),
        "browsers": eng.cfg.get("browsers", []),
        "comms_apps": eng.cfg.get("comms_apps", []),
        "global_blacklist_apps": eng.cfg.get("global_blacklist_apps", []),
        "global_blacklist_domains": eng.cfg.get("global_blacklist_domains", []),
        "force_quit_apps": eng.cfg.get("force_quit_apps", []),
        "preset": preset,
        "popup": popup,
        "keep_workbench_front": eng.mode == "rest" and eng.rest_kind in ("cooldown", "forced") and not em_active,
        "allow_only_comms": eng.mode == "rest" and not em_active,
    }


def build_dashboard_payload(eng: WorkbenchEngine, ts: float) -> dict[str, Any]:
    """聚合工作台 UI 全量驾驶舱快照（KPI、任务池、航旅、图鉴与今日统计）。"""
    day = date.fromtimestamp(ts).isoformat()
    totals = eng.db.day_mode_totals(day)
    unsaved = max(0.0, eng.active_seconds - eng._persisted_session_seconds) if day == eng.current_day else 0.0
    if unsaved > 0:
        if eng.mode in ("focus", "play"):
            totals[eng.mode] += unsaved
        elif eng.mode == "rest":
            totals["rest"] += unsaved
            if eng.rest_kind == "idle":
                totals["idle"] += unsaved

    tasks = eng.db.list_tasks(include_done=True)
    todo_tasks = [t for t in tasks if t["status"] == "todo"]
    rem_task_minutes = sum(max(0, t["estimated_minutes"] - t["completed_minutes"]) for t in todo_tasks)
    domain_rows = eng.telemetry.merge_domain_rows(day, eng.db.day_domain_breakdown(day))
    ent_domains = [d for d in domain_rows if d["category"] == "entertainment"]
    app_rows = eng.telemetry.merge_app_rows(day, eng.db.day_app_breakdown(day))
    sessions = eng.db.day_sessions(day, limit=25)
    for s in sessions:
        if s["id"] == eng.session_id:
            s["active_seconds"] = round(eng.active_seconds, 1)
            break

    preset = eng._get_preset(eng.preset_id)
    quota = eng.get_play_quota(ts)
    remaining = max(0, int(round(eng.planned_seconds - eng.active_seconds))) if eng.planned_seconds > 0 else 0
    q_cfg = eng._quotas()
    goal_sec = float(q_cfg.get("daily_focus_goal_minutes", 240)) * 60.0
    live_focus_delta = unsaved if (eng.mode == "focus" and day == eng.current_day) else 0.0
    streak = eng.db.focus_streak_days(goal_sec, ref_day=date.fromtimestamp(ts), live_today_focus=live_focus_delta)
    em_active = eng._is_emergency_active(ts)
    em_rem = max(0, int(round(eng.emergency_pass_until - ts))) if em_active else 0

    return {
        "day": day,
        "mode": eng.mode,
        "rest_kind": eng.rest_kind,
        "preset_id": eng.preset_id,
        "preset_name": preset["name"] if preset else "",
        "title": eng.title,
        "visual_theme": eng.visual_theme,
        "planned_seconds": eng.planned_seconds,
        "active_seconds": round(eng.active_seconds, 1),
        "remaining_seconds": remaining,
        "is_warmup": bool(eng.is_warmup),
        "warmup_upgraded": bool(eng.warmup_upgraded),
        "last_focus_meta": eng.get_last_focus_meta(),
        "paused_before_idle": eng.paused_before_idle,
        "play_quota": quota,
        "strict_mode": bool(eng.cfg.get("strict_mode")),
        "strict_locked_now": eng.is_strict_locked(),
        "interception_mode": str(eng.cfg.get("interception_mode", "standard")),
        "one_sec_delay_seconds": int(eng.cfg.get("one_sec_delay_seconds", 8)),
        "ask_dnd_on_focus": str(eng.cfg.get("dnd_policy") or ("ask" if eng.cfg.get("ask_dnd_on_focus", True) else "off")) == "ask",
        "dnd_policy": str(eng.cfg.get("dnd_policy") or ("ask" if eng.cfg.get("ask_dnd_on_focus", True) else "off")),
        "dnd_shortcut_name": str(eng.cfg.get("dnd_shortcut_name", "专注免打扰")),
        "continuous_work_seconds": round(eng.continuous_work_seconds, 1),
        "continuous_work_break_minutes": int(q_cfg.get("continuous_work_break_minutes", 45)),
        "last_ended_focus": eng._last_ended_focus,
        "emergency_pass": {
            "active": em_active,
            "remaining_seconds": em_rem,
            "reason": eng.emergency_pass_reason if em_active else "",
            "target": eng.emergency_pass_target if em_active else "",
            "minutes": int(q_cfg.get("emergency_pass_minutes", 3)),
        },
        "daily_goal": {
            "focus_seconds": round(totals["focus"], 1),
            "goal_seconds": round(goal_sec, 1),
            "pct": min(100, int(round((totals["focus"] / max(1.0, goal_sec)) * 100))),
            "streak_days": streak,
            "effective_focus_seconds": quota["effective_focus_seconds"],
            "min_effective_focus_minutes": quota["min_effective_focus_minutes"],
        },
        "active_trip": eng.active_trip,
        "transport_stats": eng.db.get_transport_stats(),
        "hub_atlas": build_hub_atlas(eng.db),
        "swimlane_today": eng.db.day_swimlane(day, live_override={"id": eng.session_id, "active_seconds": eng.active_seconds}),
        "summary": {
            "focus_seconds": round(totals["focus"], 1),
            "play_seconds": round(totals["play"], 1),
            "rest_seconds": round(totals["rest"], 1),
            "idle_seconds": round(totals["idle"], 1),
            "remaining_tasks_count": len(todo_tasks),
            "remaining_tasks_minutes": int(round(rem_task_minutes)),
        },
        "tasks": tasks,
        "entertainment_domains": ent_domains,
        "all_domains": domain_rows[:12],
        "app_stats": app_rows,
        "sessions": sessions,
        "presets": eng.cfg.get("presets", []),
        "config": eng.cfg,
        "block_notice": eng.telemetry.active_block_notice(ts),
        "recent_blocks": eng.db.recent_block_events(limit=15),
        "extension_connected": eng.telemetry.is_extension_connected(ts),
    }
