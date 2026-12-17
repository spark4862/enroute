#!/usr/bin/env python3
"""state_machine.py —— 在途 (Enroute) 核心三态状态机、在途航旅推进与 Idle / 紧急通行控制。"""

from __future__ import annotations

import copy
import json
import math
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

from compaction import checkpoint_wal, run_compaction
from engine_snapshots import build_dashboard_payload, build_policy_payload
from policy import (
    SELF_APP_NAMES,
    app_matches,
    classify_app_category,
    domain_matches,
    evaluate_app_access,
    evaluate_url_access,
    extract_domain,
    is_workbench_self_url,
)
from quota import compute_play_quota, validate_strict_config_update
from reports import trigger_macos_dnd
from storage import CONFIG_PATH, Database, load_config, save_config
from telemetry import MAX_TELEMETRY_CHUNK_SEC, TelemetryTracker
from transport import build_flight_trip, build_highway_trip, build_hsr_trip, recommend_trips

FLUSH_INTERVAL_SEC = 15.0


class WorkbenchEngine:
    """线程安全的工作台状态机（rest / focus / play 三态模型）。

    - rest 包含 4 个子状态 rest_kind: free（自由休息）、forced（主动强制休息置顶）、
      cooldown（娱后冷却休息置顶）、idle（离座挂机，支持保留冷却进度并解锁）。
    - focus 按预设规则放行软件和网页，并与真实交通旅途进度联动。
    - play 受每日额度与连续娱乐累计上限约束，娱乐期间不触发键鼠 Idle。
    """

    def __init__(self, db: Database, config_path: Path = CONFIG_PATH, now_fn=time.time) -> None:
        self.db = db
        self.config_path = config_path
        self._now = now_fn
        self._lock = threading.RLock()
        self.cfg: dict[str, Any] = load_config(self.config_path)

        now = self._now()
        self.db.close_orphan_sessions(now)

        self.mode: str = "rest"
        self.rest_kind: str = "free"
        self.current_day: str = date.fromtimestamp(now).isoformat()
        self.session_id: int | None = None
        self.preset_id: str | None = None
        self.task_id: int | None = None
        self.title: str = ""
        self.active_trip: dict[str, Any] | None = self.db.get_active_trip()
        self.visual_theme: str = self.active_trip["vehicle_type"] if self.active_trip else "flight"
        self.planned_seconds: int = 0
        self.active_seconds: float = 0.0
        self.session_started_at: float = now
        self.last_tick_at: float = now
        self._last_session_flush_at: float = now
        self._last_trip_flush_at: float = now
        self._persisted_session_seconds: float = 0.0
        self._last_completed_trip: dict[str, Any] | None = None
        self._last_completed_trip_history_id: int | None = None
        self.is_warmup: bool = False
        self.warmup_upgraded: bool = False
        self._last_blocked_event_ts: dict[str, float] = {}

        self.telemetry = TelemetryTracker(now, FLUSH_INTERVAL_SEC)

        self.continuous_play_seconds: float = 0.0
        self.cooldown_elapsed_seconds: float = 0.0
        self._cooldown_unlocked_during_idle: bool = False
        self.continuous_work_seconds: float = 0.0
        self._work_break_bucket: int = 0
        self.play_locked: bool = False
        self.play_lock_reason: str = ""
        self.paused_before_idle: dict[str, Any] | None = None
        self._manual_idle: bool = False
        self.emergency_pass_until: float = 0.0
        self.emergency_pass_reason: str = ""
        self.emergency_pass_target: str = ""
        self._last_ended_focus: dict[str, Any] | None = None
        self._pending_popup: dict[str, Any] | None = None

        self._auto_compact_if_needed(now)
        self._open_session("rest", None, None, "自由休息中", self.visual_theme, 0, now, rest_kind="free")

    # --- Internal Helpers ---

    def _retention(self) -> dict[str, int]:
        r = self.cfg.get("retention") or {}
        return {
            "warm_after_days": max(7, int(r.get("warm_after_days", 30))),
            "cold_after_days": max(37, int(r.get("cold_after_days", 180))),
            "highway_cache_max_entries": max(20, int(r.get("highway_cache_max_entries", 100))),
        }

    def _auto_compact_if_needed(self, ts: float) -> None:
        today = date.fromtimestamp(ts)
        if self.db.get_meta("last_compacted_at", "").startswith(today.isoformat()):
            return
        ret = self._retention()
        run_compaction(
            self.db,
            warm_after_days=ret["warm_after_days"],
            cold_after_days=ret["cold_after_days"],
            highway_cache_max_entries=ret["highway_cache_max_entries"],
            ref_day=today,
            force_vacuum=False,
        )

    def _persist_session_now(self, ts: float, ended_at: float | None = None, status: str | None = None) -> None:
        if self.session_id is not None:
            self.db.update_session(self.session_id, self.active_seconds, ended_at=ended_at, status=status)
            self._persisted_session_seconds = self.active_seconds
            self._last_session_flush_at = ts

    def flush_for_maintenance(self, now: float | None = None) -> None:
        """在执行压缩维护前刷盘缓冲遥测与当前会话进度。"""
        with self._lock:
            ts = self._now() if now is None else now
            self.telemetry.flush(self.db, ts)
            self._persist_session_now(ts)

    def current_day_str(self) -> str:
        return date.fromtimestamp(self._now()).isoformat()

    def shutdown(self, now: float | None = None) -> None:
        ts = self._now() if now is None else now
        with self._lock:
            self._close_current_session("shutdown", ts)
            checkpoint_wal(self.db, "TRUNCATE")

    def _get_preset(self, preset_id: str | None) -> dict[str, Any] | None:
        if not preset_id:
            return None
        return next((p for p in self.cfg.get("presets", []) if p.get("id") == preset_id), None)

    def _quotas(self) -> dict[str, Any]:
        return self.cfg.get("quotas", {})

    def _clear_play_cooldown(self) -> None:
        self.play_locked = False
        self.play_lock_reason = ""
        self.continuous_play_seconds = 0.0
        self.cooldown_elapsed_seconds = 0.0
        self._cooldown_unlocked_during_idle = False

    def _next_rest_target(self, forced_title: str = "") -> tuple[str, int, str]:
        """计算返回 rest 态时的子状态、冷却剩余秒数与默认标题。"""
        if self.play_locked:
            full_cd = float(self._quotas().get("rest_cooldown_minutes", 5)) * 60.0
            rem = max(1, int(math.ceil(full_cd - self.cooldown_elapsed_seconds)))
            return "cooldown", rem, "娱后冷却休息"
        return "free", 0, (forced_title or "自由休息中")

    def _snapshot_current_state(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "rest_kind": self.rest_kind,
            "preset_id": self.preset_id,
            "task_id": self.task_id,
            "title": self.title,
            "visual_theme": self.visual_theme,
            "planned_seconds": self.planned_seconds,
            "active_seconds": self.active_seconds,
            "is_warmup": self.is_warmup,
            "warmup_upgraded": self.warmup_upgraded,
        }

    def is_strict_locked(self) -> bool:
        return bool(self.cfg.get("strict_mode")) and (
            self.mode == "focus" or (self.mode == "rest" and self.rest_kind in ("cooldown", "forced"))
        )

    def _is_emergency_active(self, ts: float | None = None) -> bool:
        now_ts = self._now() if ts is None else ts
        return now_ts < self.emergency_pass_until

    def _emit_popup(
        self,
        kind: str,
        title: str,
        message: str,
        extra: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> None:
        now_ts = self._now() if now is None else now
        self._pending_popup = {
            "id": int(now_ts * 1000),
            "kind": kind,
            "title": title,
            "message": message,
            "extra": extra or {},
            "ts": now_ts,
        }

    def _trigger_auto_dnd_if_configured(self) -> None:
        """若用户配置了静默自动勿扰，则在后台线程触发快捷指令，不阻塞状态切换。"""
        if self.cfg.get("dnd_policy") != "auto" or self._now is not time.time:
            return
        shortcut_name = str(self.cfg.get("dnd_shortcut_name") or "专注免打扰")
        threading.Thread(
            target=trigger_macos_dnd,
            args=(shortcut_name, True),
            daemon=True,
        ).start()

    def get_last_focus_meta(self) -> dict[str, Any]:
        """读取最近一次专注参数，供菜单栏与驾驶舱 1 秒快速发车复用。"""
        raw = self.db.get_meta("last_focus_meta", "")
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
        return {"preset_id": "coding", "title": "", "minutes": 25, "visual_theme": "flight"}

    def _save_last_focus_meta(self, preset_id: str, title: str, minutes: int, visual_theme: str) -> None:
        self.db.set_meta(
            "last_focus_meta",
            json.dumps(
                {
                    "preset_id": preset_id,
                    "title": title,
                    "minutes": int(minutes),
                    "visual_theme": visual_theme,
                },
                ensure_ascii=False,
            ),
        )

    def _open_session(
        self,
        mode: str,
        preset_id: str | None,
        task_id: int | None,
        title: str,
        visual_theme: str,
        planned_seconds: int,
        now: float,
        rest_kind: str = "",
    ) -> None:
        self.mode = mode
        self.rest_kind = rest_kind if mode == "rest" else ""
        if not (mode == "rest" and self.rest_kind == "idle"):
            self._manual_idle = False
        if mode != "focus":
            self.is_warmup = False
            self.warmup_upgraded = False
        self.preset_id = preset_id
        self.task_id = task_id
        self.title = title
        self.visual_theme = visual_theme
        self.planned_seconds = planned_seconds
        self.active_seconds = 0.0
        self.session_started_at = now
        self.last_tick_at = now
        self._last_session_flush_at = now
        self._persisted_session_seconds = 0.0
        self.telemetry.clear_block_notice()
        day = date.fromtimestamp(now).isoformat()
        self.current_day = day
        self.session_id = self.db.create_session(
            day=day,
            mode=mode,
            preset_id=preset_id,
            task_id=task_id,
            title=title,
            visual_theme=visual_theme,
            planned_seconds=planned_seconds,
            started_at=now,
            substate=self.rest_kind,
        )

    def _close_current_session(self, status: str, now: float) -> None:
        self.telemetry.flush(self.db, now)
        self._persist_session_now(now, ended_at=now, status=status)
        if self.session_id is not None and self.mode == "focus" and self.task_id is not None and self.active_seconds > 0:
            self.db.add_task_minutes(self.task_id, self.active_seconds / 60.0)
        if self.mode == "focus" and self.active_trip is not None:
            self.db.update_trip_progress(self.active_trip["id"], self.active_trip["elapsed_seconds"])
            if (
                status != "paused_idle"
                and self.active_trip.get("trip_mode") == "cruise"
                and self.active_trip["elapsed_seconds"] < float(self.active_trip["total_seconds"]) - 1.0
            ):
                self.db.abandon_active_trips(now)
                self.active_trip = None
        self.session_id = None

    def get_play_quota(self, now: float | None = None) -> dict[str, Any]:
        ts = self._now() if now is None else now
        day = date.fromtimestamp(ts).isoformat()
        totals = self.db.day_mode_totals(day)
        unsaved = max(0.0, self.active_seconds - self._persisted_session_seconds) if day == self.current_day else 0.0
        if unsaved > 0 and self.mode in ("focus", "play"):
            totals[self.mode] += unsaved
        q = self._quotas()
        min_eff_sec = float(max(0, int(q.get("min_effective_focus_minutes", 10)))) * 60.0
        excl_sid = self.session_id if (self.mode == "focus" and day == self.current_day) else None
        eff_focus_sec = self.db.day_effective_focus_seconds(day, min_eff_sec, exclude_session_id=excl_sid)
        if self.mode == "focus" and day == self.current_day and self.active_seconds >= min_eff_sec:
            eff_focus_sec += self.active_seconds
        return compute_play_quota(
            q,
            used_play_seconds=totals["play"],
            eff_focus_seconds=eff_focus_sec,
            play_session_count=self.db.day_play_session_count(day),
            continuous_play_seconds=self.continuous_play_seconds,
            play_locked=self.play_locked,
            play_lock_reason=self.play_lock_reason,
            cooldown_elapsed_seconds=self.cooldown_elapsed_seconds,
        )

    # --- Time Progression ---

    def tick(self, now: float | None = None) -> None:
        with self._lock:
            ts = self._now() if now is None else now
            dt = ts - self.last_tick_at
            self.last_tick_at = ts

            day = date.fromtimestamp(ts).isoformat()
            if day != self.current_day:
                snap = self._snapshot_current_state()
                rem_plan = max(0, int(snap["planned_seconds"] - snap["active_seconds"])) if snap["mode"] in ("focus", "play") else 0
                self._close_current_session("rollover", ts)
                self._clear_play_cooldown()
                self._auto_compact_if_needed(ts)
                self._open_session(snap["mode"], snap["preset_id"], snap["task_id"], snap["title"], snap["visual_theme"], rem_plan, ts, rest_kind=snap["rest_kind"])
                if snap["mode"] == "focus":
                    self.is_warmup = bool(snap.get("is_warmup", False))
                    self.warmup_upgraded = bool(snap.get("warmup_upgraded", False))
                return

            if dt <= 0 or dt > 30:
                return

            self.active_seconds += dt
            if self.session_id is not None and ts - self._last_session_flush_at >= FLUSH_INTERVAL_SEC:
                self._persist_session_now(ts)
            self.telemetry.flush_if_due(self.db, ts)

            if self.emergency_pass_until > 0 and ts >= self.emergency_pass_until:
                self.emergency_pass_until = 0.0
                self.emergency_pass_reason = ""
                self.emergency_pass_target = ""

            if self.mode == "focus":
                self._tick_focus(dt, ts)
            elif self.mode == "play":
                self._tick_play(dt, ts)
            elif self.mode == "rest":
                self._tick_rest(dt, ts)

    def _tick_focus(self, dt: float, ts: float) -> None:
        q = self._quotas()
        self.continuous_work_seconds += dt
        work_break_min = int(q.get("continuous_work_break_minutes", 45))
        if work_break_min > 0:
            bucket = int(self.continuous_work_seconds // (float(work_break_min) * 60.0))
            if bucket > self._work_break_bucket:
                self._work_break_bucket = bucket
                cont_w_min = int(round(self.continuous_work_seconds / 60.0))
                self._emit_popup(
                    "work_fatigue_reminder",
                    f"已连续专注工作 {cont_w_min} 分钟",
                    "建议起身喝水或远眺歇息 2 分钟。可先进入「工作暂歇 (Idle)」暂停计时且完整保留当前航程进度。",
                    {"continuous_minutes": cont_w_min, "can_pause_idle": True},
                    now=ts,
                )

        if self.active_trip is not None:
            trip = self.active_trip
            trip["elapsed_seconds"] = min(float(trip["total_seconds"]), float(trip["elapsed_seconds"]) + dt)
            if trip["elapsed_seconds"] >= float(trip["total_seconds"]) - 0.01:
                trip["elapsed_seconds"] = float(trip["total_seconds"])
                trip["status"] = "completed"
                hist_id = self.db.update_trip_progress(trip["id"], trip["elapsed_seconds"], status="completed", completed_at=ts)
                self._last_completed_trip_history_id = hist_id
                self.db.log_event(
                    "trip_completed",
                    {
                        "vehicle_type": trip["vehicle_type"],
                        "route_id": trip.get("route_id", ""),
                        "title": trip["title"],
                        "goal_title": trip.get("goal_title", ""),
                        "km": trip["total_km"],
                        "seconds": trip["total_seconds"],
                    },
                    ts,
                )
                self._last_completed_trip = dict(trip)
                self.active_trip = None
            elif ts - self._last_trip_flush_at >= FLUSH_INTERVAL_SEC:
                self.db.update_trip_progress(trip["id"], trip["elapsed_seconds"])
                self._last_trip_flush_at = ts

        unlock_sec = float(q.get("min_focus_unlock_minutes", 5)) * 60.0
        if self.active_seconds >= min(unlock_sec, max(60.0, float(self.planned_seconds))):
            self._clear_play_cooldown()

        if self.is_warmup and self.planned_seconds > 0 and self.active_seconds >= self.planned_seconds:
            # 5 分钟热身起步到点：不弹窗打断，原地无缝升级为 25 分钟心流专注
            self.is_warmup = False
            self.warmup_upgraded = True
            self.planned_seconds = max(1500, self.planned_seconds + 1200)
            if self.session_id is not None:
                self.db.update_session_planned_seconds(self.session_id, self.planned_seconds)
            self.db.log_event(
                "warmup_upgraded",
                {"title": self.title, "new_minutes": self.planned_seconds // 60},
                ts,
            )
            return

        if self.planned_seconds > 0 and self.active_seconds >= self.planned_seconds:
            finished_sid = self.session_id
            finished_title = self.title
            finished_sec = self.active_seconds
            finished_min = int(round(finished_sec / 60.0))
            min_eff_min = max(0, int(q.get("min_effective_focus_minutes", 10)))
            earned_eligible = finished_sec >= float(min_eff_min) * 60.0
            completed_trip = self._last_completed_trip
            self._last_completed_trip = None
            self.is_warmup = False
            self.warmup_upgraded = False
            self._close_current_session("completed", ts)
            self._last_ended_focus = {
                "session_id": finished_sid,
                "title": finished_title,
                "seconds": round(finished_sec, 1),
                "earned_eligible": earned_eligible,
                "completed_trip_history_id": self._last_completed_trip_history_id if completed_trip else None,
            }
            self.db.log_event("focus_completed", {"title": finished_title, "minutes": finished_min}, ts)
            self._open_session("rest", None, None, "自由休息中", self.visual_theme, 0, ts, rest_kind="free")
            if completed_trip:
                goal_line = f"项目目标：{completed_trip['goal_title']}\n" if completed_trip.get("goal_title") else ""
                msg = (
                    f"已完成「{finished_title}」（{finished_min} 分钟）！\n"
                    f"{goal_line}旅途【{completed_trip['title']}】已正点抵达，里程 +{completed_trip['total_km']} km 已计入护照。"
                )
            elif self.active_trip:
                rem_m = max(1, int(math.ceil((self.active_trip["total_seconds"] - self.active_trip["elapsed_seconds"]) / 60.0)))
                msg = (
                    f"已完成「{finished_title}」（{finished_min} 分钟）！\n"
                    f"当前行程【{self.active_trip['title']}】仍余 {rem_m} 分钟到达，下轮专注可继续接力。"
                )
            else:
                msg = f"已完成「{finished_title}」（{finished_min} 分钟），已回到自由休息状态（仅通讯软件可用）。"
            if not earned_eligible and min_eff_min > 0:
                msg += f"\n提示：本轮专注不足有效门槛 {min_eff_min} 分钟，暂不计入娱乐奖励。"
            self._emit_popup(
                "focus_completed",
                "专注时间到！",
                msg,
                {
                    "session_id": finished_sid,
                    "title": finished_title,
                    "earned_eligible": earned_eligible,
                    "min_effective_minutes": min_eff_min,
                    "can_reflect": bool(finished_sid),
                    "trip": (
                        {
                            "title": completed_trip["title"],
                            "goal_title": completed_trip.get("goal_title", ""),
                            "stop_logs": completed_trip.get("stop_logs", []),
                            "vehicle_type": completed_trip["vehicle_type"],
                            "total_km": completed_trip["total_km"],
                        }
                        if completed_trip
                        else None
                    ),
                },
                now=ts,
            )

    def _tick_play(self, dt: float, ts: float) -> None:
        q = self._quotas()
        self.continuous_work_seconds = 0.0
        self._work_break_bucket = 0
        self.continuous_play_seconds += dt
        max_cont_min = int(q.get("max_continuous_play_minutes", 20))
        max_cont_sec = float(max_cont_min) * 60.0
        cooldown_min = int(q.get("rest_cooldown_minutes", 5))

        if self.continuous_play_seconds >= max_cont_sec - 0.5:
            used_min = int(round(self.active_seconds / 60.0))
            cont_min = int(round(self.continuous_play_seconds / 60.0))
            self._close_current_session("completed", ts)
            self.play_locked = True
            self.cooldown_elapsed_seconds = 0.0
            self._cooldown_unlocked_during_idle = False
            self.play_lock_reason = f"已连续娱乐 {cont_min} 分钟，请先休息 {cooldown_min} 分钟或专注一轮"
            self.db.log_event("play_expired", {"minutes": used_min, "continuous_minutes": cont_min, "forced_cooldown": True}, ts)
            self._open_session("rest", None, None, "娱后冷却休息", self.visual_theme, cooldown_min * 60, ts, rest_kind="cooldown")
            self._emit_popup(
                "play_expired",
                f"连续娱乐已达 {max_cont_min} 分钟",
                f"连续娱乐累计 {cont_min} 分钟，已切换为置顶冷却休息（仅可用通讯软件）。休息 {cooldown_min} 分钟或专注一轮后解锁。",
                now=ts,
            )
        elif self.planned_seconds > 0 and self.active_seconds >= self.planned_seconds:
            used_min = int(round(self.active_seconds / 60.0))
            cont_min = int(round(self.continuous_play_seconds / 60.0))
            rem_cont_min = max(0, max_cont_min - cont_min)
            self._close_current_session("completed", ts)
            self.db.log_event("play_session_ended", {"minutes": used_min, "continuous_minutes": cont_min}, ts)
            self._open_session("rest", None, None, "自由休息中", self.visual_theme, 0, ts, rest_kind="free")
            self._emit_popup(
                "play_session_ended",
                f"本轮 {used_min} 分钟娱乐已结束",
                f"本轮小憩结束（连续已用 {cont_min}/{max_cont_min} 分钟），现在可以回到工作或继续申请剩余约 {rem_cont_min} 分钟连续娱乐。",
                now=ts,
            )

    def _tick_rest(self, dt: float, ts: float) -> None:
        cooldown_sec = float(self._quotas().get("rest_cooldown_minutes", 5)) * 60.0
        if self.rest_kind == "cooldown":
            self.cooldown_elapsed_seconds += dt
            if self.cooldown_elapsed_seconds >= cooldown_sec:
                self._clear_play_cooldown()
                self._close_current_session("completed", ts)
                self.db.log_event("rest_cooldown_done", {}, ts)
                self._open_session("rest", None, None, "自由休息中", self.visual_theme, 0, ts, rest_kind="free")
        elif self.rest_kind == "idle":
            if self.play_locked:
                self.cooldown_elapsed_seconds += dt
                if self.cooldown_elapsed_seconds >= cooldown_sec or self.active_seconds >= cooldown_sec:
                    self._clear_play_cooldown()
                    self._cooldown_unlocked_during_idle = True
                    self.db.log_event("rest_cooldown_done", {"via": "idle"}, ts)
            elif self.continuous_play_seconds > 0 and self.active_seconds >= cooldown_sec:
                self.continuous_play_seconds = 0.0
        elif self.continuous_play_seconds > 0 and self.active_seconds >= cooldown_sec:
            self.continuous_play_seconds = 0.0
        if self.continuous_work_seconds > 0 and self.active_seconds >= min(120.0, cooldown_sec):
            self.continuous_work_seconds = 0.0
            self._work_break_bucket = 0

    # --- Mode Transitions ---

    def _lock_play_if_left_early(self, reason_prefix: str) -> None:
        max_cont_sec = float(self._quotas().get("max_continuous_play_minutes", 20)) * 60.0
        if self.mode == "play" and self.continuous_play_seconds >= max_cont_sec - 0.5:
            cooldown_min = int(self._quotas().get("rest_cooldown_minutes", 5))
            if not self.play_locked:
                self.cooldown_elapsed_seconds = 0.0
                self._cooldown_unlocked_during_idle = False
            self.play_locked = True
            self.play_lock_reason = f"{reason_prefix}，请先休息 {cooldown_min} 分钟或专注一轮后再申请娱乐"

    def _resolve_trip_for_focus(self, mins: int, visual_theme: str, trip_spec: dict[str, Any] | None, ts: float) -> tuple[bool, str, int]:
        """创建或续接真实交通旅途。更换未完成旅途时自动作废旧旅途（不计里程）。"""
        spec = trip_spec or {}
        goal_title = str(spec.get("goal_title") or "").strip()[:120]
        if (bool(spec.get("continue_trip", False)) or trip_spec is None) and self.active_trip is not None:
            trip = self.active_trip
            if goal_title and goal_title != trip.get("goal_title", ""):
                updated = self.db.update_active_trip_goal(goal_title)
                if updated is not None:
                    self.active_trip = updated
                    trip = updated
            rem_sec = max(60.0, float(trip["total_seconds"]) - float(trip["elapsed_seconds"]))
            if trip.get("trip_mode") == "fixed":
                mins = min(mins, max(1, int(math.ceil(rem_sec / 60.0))))
            return True, "", mins

        if self.active_trip is not None:
            self.db.abandon_active_trips(ts)
            self.db.log_event("trip_abandoned", {"title": self.active_trip["title"]}, ts)
            self.active_trip = None

        vt = str(spec.get("vehicle_type") or (visual_theme if visual_theme in ("flight", "hsr", "highway") else "flight"))
        try:
            if vt == "hsr":
                trip_data = build_hsr_trip(str(spec.get("schedule_id") or "G7301"))
            elif vt == "highway":
                tmode = str(spec.get("trip_mode") or "fixed")
                trip_data = build_highway_trip(
                    trip_mode=tmode,
                    from_city=str(spec.get("from_city") or "上海"),
                    to_city=str(spec.get("to_city") or ("北京" if tmode == "cruise" else "苏州")),
                    speed_kmh=float(spec.get("speed_kmh") or 100.0),
                    duration_minutes=mins,
                    corridor_code=str(spec.get("corridor_code") or ""),
                    db=self.db,
                )
            else:
                sched_id = spec.get("schedule_id")
                from_code = spec.get("from_code")
                to_code = spec.get("to_code")
                if not sched_id and not (from_code and to_code):
                    sched_id = "HO1251"
                trip_data = build_flight_trip(schedule_id=sched_id, from_code=from_code, to_code=to_code)
        except ValueError as err:
            return False, str(err), mins

        if trip_data["trip_mode"] == "fixed":
            mins = min(mins, max(1, int(math.ceil(float(trip_data["total_seconds"]) / 60.0))))
        self.active_trip = self.db.create_trip(trip_data, ts, goal_title=goal_title)
        return True, "", mins

    def start_focus(
        self,
        preset_id: str,
        title: str,
        duration_minutes: int,
        task_id: int | None = None,
        visual_theme: str = "flight",
        trip_spec: dict[str, Any] | None = None,
        is_warmup: bool = False,
        now: float | None = None,
    ) -> tuple[bool, str]:
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)

            preset = self._get_preset(preset_id)
            if not preset or preset.get("mode_scope") != "focus":
                return False, "未找到对应的专注预设方案"

            clean_title = (title or "").strip()
            if not clean_title and task_id is not None:
                clean_title = next((t["title"] for t in self.db.list_tasks() if t["id"] == task_id), "")
            if not clean_title:
                return False, "请填写本次专注的任务题目"

            mins = int(duration_minutes)
            if mins < 1 or mins > 240:
                return False, "专注时长需在 1 到 240 分钟之间"

            ok_trip, trip_err, adjusted_mins = self._resolve_trip_for_focus(mins, visual_theme, trip_spec, ts)
            if not ok_trip:
                return False, trip_err

            theme = self.active_trip["vehicle_type"] if self.active_trip else "flight"
            self._close_current_session("switched", ts)
            self._last_completed_trip = None
            self._last_completed_trip_history_id = None
            self.paused_before_idle = None
            self._pending_popup = None
            self.is_warmup = bool(is_warmup)
            self.warmup_upgraded = False
            self._open_session("focus", preset_id, task_id, clean_title, theme, adjusted_mins * 60, ts)
            self._save_last_focus_meta(preset_id, clean_title, 25 if is_warmup else adjusted_mins, theme)
            self.db.log_event(
                "start_focus",
                {
                    "preset_id": preset_id,
                    "title": clean_title,
                    "minutes": adjusted_mins,
                    "warmup": bool(is_warmup),
                    "trip_title": self.active_trip["title"] if self.active_trip else "",
                    "goal_title": self.active_trip.get("goal_title", "") if self.active_trip else "",
                },
                ts,
            )
            self._trigger_auto_dnd_if_configured()
            if is_warmup:
                return True, f"已开启 5 分钟热身起步：{clean_title}（到点无缝续跑）"
            if adjusted_mins < mins:
                return True, f"已进入专注模式：{clean_title}（当前行程仅剩 {adjusted_mins} 分钟，已由 {mins} 分钟自动调整为 {adjusted_mins} 分钟）"
            return True, f"已进入专注模式：{clean_title}（{adjusted_mins} 分钟）"

    def start_quick_focus(
        self,
        minutes: int = 25,
        *,
        warmup: bool = False,
        preset_id: str | None = None,
        title: str | None = None,
        goal_title: str | None = None,
        now: float | None = None,
    ) -> tuple[bool, str]:
        """1 秒快速发车：沿用上次预设与在途行程（或自动匹配推荐班次），支持 5 分钟热身无缝续跑。"""
        with self._lock:
            last = self.get_last_focus_meta()
            focus_presets = [p for p in self.cfg.get("presets", []) if p.get("mode_scope") == "focus"]
            valid_ids = {p["id"] for p in focus_presets}
            chosen_preset = preset_id if preset_id in valid_ids else (
                last.get("preset_id") if last.get("preset_id") in valid_ids else (focus_presets[0]["id"] if focus_presets else "coding")
            )

            todo_tasks = self.db.list_tasks(include_done=False)
            chosen_task_id: int | None = None
            chosen_title = (title or "").strip()
            if not chosen_title:
                if todo_tasks:
                    chosen_title = str(todo_tasks[0]["title"]).strip()
                    chosen_task_id = int(todo_tasks[0]["id"])
                elif last.get("title"):
                    chosen_title = str(last["title"]).strip()
                else:
                    chosen_title = "5 分钟热身专注" if warmup else "快速专注"

            target_mins = 5 if warmup else max(1, min(240, int(minutes or last.get("minutes") or 25)))
            clean_goal = (goal_title or "").strip()[:120]

            if self.active_trip is not None:
                trip_spec: dict[str, Any] = {"continue_trip": True}
                if clean_goal:
                    trip_spec["goal_title"] = clean_goal
                vt = self.active_trip["vehicle_type"]
            else:
                recs = recommend_trips(25 if warmup else target_mins, db=self.db)
                if recs:
                    pick = recs[0]
                    vt = pick["vehicle_type"]
                    trip_spec = dict(pick.get("trip_spec") or {"vehicle_type": vt})
                else:
                    vt = str(last.get("visual_theme") or "flight")
                    trip_spec = {"vehicle_type": vt}
                if clean_goal:
                    trip_spec["goal_title"] = clean_goal

            return self.start_focus(
                preset_id=chosen_preset,
                title=chosen_title,
                duration_minutes=target_mins,
                task_id=chosen_task_id,
                visual_theme=vt,
                trip_spec=trip_spec,
                is_warmup=warmup,
                now=now,
            )

    def update_active_trip_goal(self, goal_title: str) -> tuple[bool, str]:
        """为当前在途行程绑定或修改现实项目目标。"""
        with self._lock:
            if self.active_trip is None:
                return False, "当前没有在途行程可绑定项目目标"
            updated = self.db.update_active_trip_goal(goal_title)
            if updated is None:
                return False, "更新在途行程目标失败"
            self.active_trip = updated
            clean = updated.get("goal_title", "")
            return True, f"已绑定项目目标：{clean}" if clean else "已清除在途行程的项目目标"

    def save_session_reflection(self, session_id: int, reflection: str) -> dict[str, Any] | None:
        """保存专注成果打卡，并自动同步记录到在途或刚抵达航旅的经停站日志。"""
        with self._lock:
            updated_sess = self.db.update_session_reflection(session_id, reflection)
            if not updated_sess:
                return None
            clean_refl = str(updated_sess.get("reflection") or "").strip()
            if not clean_refl:
                return updated_sess

            ts = self._now()
            entry = {
                "session_id": int(session_id),
                "day": str(updated_sess.get("day") or date.fromtimestamp(ts).isoformat()),
                "ts": ts,
                "title": str(updated_sess.get("title") or ""),
                "reflection": clean_refl,
                "minutes": max(1, int(round(float(updated_sess.get("active_seconds") or 0.0) / 60.0))),
            }
            hist_id = None
            if (
                self._last_ended_focus
                and self._last_ended_focus.get("session_id") == int(session_id)
                and self._last_ended_focus.get("completed_trip_history_id")
            ):
                hist_id = int(self._last_ended_focus["completed_trip_history_id"])
            if hist_id is not None:
                self.db.upsert_trip_stop_log(entry, trip_history_id=hist_id)
            elif self.active_trip is not None:
                logs = self.db.upsert_trip_stop_log(entry)
                self.active_trip["stop_logs"] = logs
            return updated_sess

    def _strict_leave_error(self, target_desc: str) -> str | None:
        """严格锁生效时校验是否允许提前离开当前 focus / forced / cooldown 状态。"""
        if not self.cfg.get("strict_mode"):
            return None
        if self.mode == "rest" and self.rest_kind in ("cooldown", "forced"):
            return f"严格锁生效中：休息锁定期间不可{target_desc}，需等待冷却结束或使用「紧急通行」"
        if self.mode == "focus" and self.planned_seconds > 0 and self.active_seconds < self.planned_seconds - 1:
            return f"严格锁生效中：专注尚未结束，不可{target_desc}；如需护眼休息请点「工作暂歇 (Idle)」，紧急事务请申请「紧急通行」"
        return None

    def start_play(
        self,
        duration_minutes: int,
        title: str = "娱乐放松",
        preset_id: str = "play_default",
        now: float | None = None,
    ) -> tuple[bool, str]:
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)

            strict_err = self._strict_leave_error("切换至娱乐模式")
            if strict_err:
                return False, strict_err

            if self.play_locked:
                return False, self.play_lock_reason or "请先休息冷却或专注一轮后再申请娱乐"

            quota = self.get_play_quota(ts)
            max_req_min = int(quota["max_requestable_seconds"] // 60)
            mins = int(duration_minutes)
            if mins < 1:
                return False, "娱乐时长至少为 1 分钟"
            if max_req_min < 1:
                if quota["continuous_remaining_seconds"] < 60 and quota["remaining_seconds"] >= 60:
                    cooldown_min = int(self._quotas().get("rest_cooldown_minutes", 5))
                    return False, f"本轮连续娱乐已满上限，请先休息 {cooldown_min} 分钟或专注一轮后再申请"
                return False, "今日可用娱乐额度已用完，请通过专注赚取更多额度"
            if mins > max_req_min:
                return False, f"当前单次最多可申请 {max_req_min} 分钟（受连续上限与今日剩余额度限制）"

            preset = self._get_preset(preset_id)
            pid = preset["id"] if preset else "play_default"
            clean_title = (title or "").strip() or "娱乐放松"

            self._close_current_session("switched", ts)
            self.paused_before_idle = None
            self._pending_popup = None
            self._open_session("play", pid, None, clean_title, self.visual_theme, mins * 60, ts)
            self.db.log_event("start_play", {"title": clean_title, "minutes": mins}, ts)
            return True, f"已开始娱乐（{mins} 分钟）"

    def start_rest(self, reason: str = "主动强制休息", kind: str = "forced", now: float | None = None) -> tuple[bool, str]:
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)
            if kind == "free":
                strict_err = self._strict_leave_error("提前退出至自由休息")
                if strict_err:
                    return False, strict_err
            elif self.mode == "focus":
                strict_err = self._strict_leave_error("提前退出至强制休息")
                if strict_err:
                    return False, strict_err
            self._lock_play_if_left_early("已达到连续娱乐上限")
            if self.play_locked:
                target_kind, cooldown_sec, clean_reason = self._next_rest_target()
            elif kind == "free":
                target_kind, cooldown_sec, clean_reason = "free", 0, (reason or "").strip() or "自由休息中"
            else:
                target_kind, cooldown_sec, clean_reason = "forced", 0, (reason or "").strip() or "主动强制休息"

            self._close_current_session("switched", ts)
            self.paused_before_idle = None
            self._pending_popup = None
            self._open_session("rest", None, None, clean_reason, self.visual_theme, cooldown_sec, ts, rest_kind=target_kind)
            self.db.log_event("start_rest", {"reason": clean_reason, "rest_kind": target_kind}, ts)
            if target_kind == "free":
                return True, "已回到自由休息状态，仅通讯软件可用"
            return True, "已进入置顶休息模式：工作台保持置顶，仅可用通讯软件"

    def stop_to_standby(self, now: float | None = None) -> tuple[bool, str]:
        """结束当前专注或娱乐并回到不置顶的自由休息（rest_kind='free'）。"""
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)

            strict_err = self._strict_leave_error("提前退出")
            if strict_err:
                return False, strict_err

            if self.mode == "focus" and self.session_id is not None:
                min_eff_min = max(0, int(self._quotas().get("min_effective_focus_minutes", 10)))
                self._last_ended_focus = {
                    "session_id": self.session_id,
                    "title": self.title,
                    "seconds": round(self.active_seconds, 1),
                    "earned_eligible": self.active_seconds >= float(min_eff_min) * 60.0,
                }
            self._lock_play_if_left_early("已达到连续娱乐上限")
            self.is_warmup = False
            self.warmup_upgraded = False
            self._close_current_session("ended_early", ts)
            self.paused_before_idle = None
            self._pending_popup = None
            target_kind, cooldown_sec, title = self._next_rest_target()
            self._open_session("rest", None, None, title, self.visual_theme, cooldown_sec, ts, rest_kind=target_kind)
            self.db.log_event("to_rest_free", {"rest_kind": target_kind}, ts)
            if target_kind == "cooldown":
                return True, "已达到连续娱乐上限，需先冷却休息或专注一轮"
            return True, "已回到自由休息状态（仅通讯软件可用）"

    def pause_work_to_idle(self, now: float | None = None) -> tuple[bool, str]:
        """连续工作途中主动进入暂歇 (Idle)，暂停计时与在途航程，回来后可无缝继续。"""
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)
            if self.mode != "focus":
                return False, "仅可在专注工作期间进入工作暂歇"
            snapshot = self._snapshot_current_state()
            self._close_current_session("paused_idle", ts)
            self.paused_before_idle = snapshot
            self._pending_popup = None
            self._open_session("rest", None, None, "暂停专注中", self.visual_theme, 0, ts, rest_kind="idle")
            self._manual_idle = True
            self.db.log_event("enter_idle", {"from_mode": "focus", "reason": "manual_work_break"}, ts)
            return True, "已暂停当前专注，航程进度已安全保留"

    def request_emergency_pass(self, reason: str, target: str = "", now: float | None = None) -> tuple[bool, str]:
        """仅严格模式下可用的临时紧急通行：不扣除娱乐额度，强制记录理由。"""
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)
            if not self.cfg.get("strict_mode"):
                return False, "仅在开启「严格锁模式」时提供紧急通行；普通模式可直接调整规则或切模式"
            clean_reason = str(reason or "").strip()
            if len(clean_reason) < 2:
                return False, "请填写至少 2 个字的紧急通行理由（不会扣除娱乐额度）"
            mins = max(1, min(15, int(self._quotas().get("emergency_pass_minutes", 3))))
            self.emergency_pass_until = ts + float(mins) * 60.0
            self.emergency_pass_reason = clean_reason[:160]
            self.emergency_pass_target = str(target or "").strip()[:120]
            self.db.log_event(
                "emergency_pass",
                {"reason": self.emergency_pass_reason, "target": self.emergency_pass_target, "minutes": mins},
                ts,
            )
            return True, f"已开启紧急通行 {mins} 分钟（不扣娱乐额度），理由：{self.emergency_pass_reason}"

    def set_visual_theme(self, theme: str) -> bool:
        if theme not in ("flight", "hsr", "highway"):
            return False
        with self._lock:
            self.visual_theme = theme
            return True

    def abandon_active_trip(self, now: float | None = None) -> tuple[bool, str]:
        with self._lock:
            ts = self._now() if now is None else now
            if self.mode == "focus":
                return False, "专注进行中无法直接作废当前行程，请先结束专注"
            cnt = self.db.abandon_active_trips(ts)
            self.active_trip = None
            return True, "已放弃未完成旅途，里程不计入护照" if cnt else "当前没有在途行程"

    def resume_from_idle(self, resume_previous: bool = True, now: float | None = None) -> tuple[bool, str]:
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)
            saved = self.paused_before_idle
            self.paused_before_idle = None
            self._pending_popup = None
            self._close_current_session("idle_finished", ts)

            if resume_previous and saved and saved["mode"] in ("focus", "play", "rest"):
                remaining_plan = max(60, int(saved["planned_seconds"] - saved["active_seconds"])) if saved["planned_seconds"] > 0 else 0
                if saved["mode"] == "focus":
                    self._open_session("focus", saved["preset_id"], saved["task_id"], saved["title"], saved["visual_theme"], remaining_plan, ts)
                    self.is_warmup = bool(saved.get("is_warmup", False))
                    self.warmup_upgraded = bool(saved.get("warmup_upgraded", False))
                    return True, f"已恢复专注：{saved['title']}"
                if saved["mode"] == "play" and not self.play_locked:
                    self._open_session("play", saved["preset_id"], None, saved["title"], saved["visual_theme"], remaining_plan, ts)
                    return True, f"已恢复娱乐：{saved['title']}"
                if saved["mode"] == "rest":
                    rk = saved.get("rest_kind") or "forced"
                    if rk == "cooldown" and not self.play_locked:
                        rk = "free"
                    full_cd = float(self._quotas().get("rest_cooldown_minutes", 5)) * 60.0
                    rem_cd = max(1, int(math.ceil(full_cd - self.cooldown_elapsed_seconds))) if rk == "cooldown" else remaining_plan
                    self._open_session("rest", None, None, "自由休息中" if rk == "free" else saved["title"], saved["visual_theme"], rem_cd, ts, rest_kind=rk)
                    return True, "已恢复休息状态"

            rk, cooldown_sec, title = self._next_rest_target()
            self._open_session("rest", None, None, title, self.visual_theme, cooldown_sec, ts, rest_kind=rk)
            return True, "已保持在休息状态"

    # --- Idle & Telemetry ---

    def report_hid_idle(self, idle_seconds: float, screen_locked: bool = False, now: float | None = None) -> None:
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)
            if self.mode == "play":
                return

            threshold = float(self._quotas().get("idle_threshold_seconds", 180))
            in_idle = self.mode == "rest" and self.rest_kind == "idle"

            if not in_idle and (screen_locked or idle_seconds >= threshold):
                deduct = 0.0 if screen_locked else min(self.active_seconds, threshold)
                self.active_seconds = max(0.0, self.active_seconds - deduct)
                if self.mode == "focus" and self.active_trip is not None and deduct > 0:
                    self.active_trip["elapsed_seconds"] = max(0.0, float(self.active_trip["elapsed_seconds"]) - deduct)
                    self.db.update_trip_progress(self.active_trip["id"], self.active_trip["elapsed_seconds"])
                snapshot = self._snapshot_current_state()
                self._close_current_session("paused_idle", ts)
                self.paused_before_idle = snapshot
                self._open_session("rest", None, None, "离座休息 (Idle)", self.visual_theme, 0, ts, rest_kind="idle")
                self._manual_idle = False
                if deduct > 0:
                    self.active_seconds = deduct
                    self._persist_session_now(ts)
                self.db.log_event("enter_idle", {"from_mode": snapshot["mode"], "from_kind": snapshot["rest_kind"], "deducted": round(deduct, 1)}, ts)

            elif in_idle and not screen_locked and idle_seconds < 5:
                if self._manual_idle:
                    return
                away_sec = int(round(self.active_seconds))
                cooldown_sec = float(self._quotas().get("rest_cooldown_minutes", 5)) * 60.0
                unlocked_here = self._cooldown_unlocked_during_idle
                if away_sec >= cooldown_sec or (self.play_locked and self.cooldown_elapsed_seconds >= cooldown_sec):
                    if self.play_locked or self.continuous_play_seconds > 0:
                        unlocked_here = unlocked_here or self.play_locked
                        self._clear_play_cooldown()
                self._cooldown_unlocked_during_idle = False
                if away_sec >= 120:
                    self.continuous_work_seconds = 0.0
                    self._work_break_bucket = 0

                prev = self.paused_before_idle
                self._close_current_session("completed", ts)
                self.db.log_event("exit_idle", {"away_seconds": away_sec, "unlocked_cooldown": unlocked_here}, ts)
                next_kind, next_plan, next_title = self._next_rest_target()
                self._open_session("rest", None, None, next_title, self.visual_theme, next_plan, ts, rest_kind=next_kind)
                if prev and prev["mode"] == "focus":
                    self.paused_before_idle = prev
                    self._emit_popup(
                        "idle_returned",
                        "欢迎回来",
                        f"检测到你刚才离座休息了约 {max(1, away_sec // 60)} 分钟（已归入休息·Idle）。要继续专注「{prev['title']}」吗？",
                        {"can_resume": True, "prev_title": prev["title"], "prev_mode": prev["mode"]},
                        now=ts,
                    )
                else:
                    self.paused_before_idle = None
                    extra_note = "，冷却已刷新解锁（可重新申请娱乐）。" if unlocked_here else "，当前处于休息状态（仅通讯软件可用）。"
                    self._emit_popup(
                        "idle_returned",
                        "欢迎回来",
                        f"刚才离座休息了约 {max(1, away_sec // 60)} 分钟（已归入休息·Idle）{extra_note}",
                        {"can_resume": False, "unlocked_cooldown": unlocked_here},
                        now=ts,
                    )

    # --- Policy Evaluation & Enforcement ---

    def evaluate_app(self, app_name: str) -> dict[str, Any]:
        with self._lock:
            ts = self._now()
            if self._is_emergency_active(ts):
                rem = max(1, int(round(self.emergency_pass_until - ts)))
                return {"allowed": True, "reason": f"严格锁紧急通行中（余 {rem}s）"}
            return evaluate_app_access(self.cfg, self.mode, self._get_preset(self.preset_id), app_name)

    def evaluate_url(self, url_or_domain: str) -> dict[str, Any]:
        with self._lock:
            ts = self._now()
            res = evaluate_url_access(self.cfg, self.mode, self._get_preset(self.preset_id), url_or_domain)
            if self._is_emergency_active(ts) and not res["allowed"]:
                rem = max(1, int(round(self.emergency_pass_until - ts)))
                res["allowed"] = True
                res["reason"] = f"严格锁紧急通行中（余 {rem}s）"
            return res

    def record_telemetry(
        self,
        app_name: str = "",
        url: str = "",
        seconds: float = 1.0,
        blocked: bool = False,
        source: str = "host",
        action: str = "",
        bundle_id: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)
            day = date.fromtimestamp(ts).isoformat()
            preset = self._get_preset(self.preset_id)
            preset_name = preset["name"] if preset else ""

            if source == "extension":
                self.telemetry.mark_extension_heartbeat(ts)

            try:
                sec = float(seconds)
            except (TypeError, ValueError):
                sec = 0.0
            if not math.isfinite(sec):
                sec = 0.0
            clamped_seconds = max(0.0, min(MAX_TELEMETRY_CHUNK_SEC, sec))

            domain = extract_domain(url) if url else ""
            if url:
                verdict = self.evaluate_url(url)
                actually_blocked = bool(blocked and not verdict["allowed"])
                port = int(self.cfg.get("port", 18421))
                if domain and not is_workbench_self_url(url, domain, port):
                    self.telemetry.record_stat(
                        self.db,
                        is_domain=True,
                        day=day,
                        key_name=domain,
                        category=verdict["category"],
                        seconds=clamped_seconds,
                        blocked=actually_blocked,
                        ts=ts,
                    )
                if actually_blocked:
                    target_key = f"web:{domain or url}"
                    if ts - self._last_blocked_event_ts.get(target_key, 0.0) >= 2.0:
                        self._last_blocked_event_ts[target_key] = ts
                        self.db.log_event(
                            "blocked_hit",
                            {
                                "kind": "website",
                                "target": domain or url,
                                "reason": verdict["reason"],
                                "mode": self.mode,
                                "rest_kind": self.rest_kind,
                                "preset_name": preset_name,
                                "source": source,
                                "action": action or "redirect",
                            },
                            ts,
                        )
                    self.telemetry.set_block_notice(domain or url, "website", verdict["reason"], ts)
                return verdict

            if app_name:
                verdict = self.evaluate_app(app_name)
                if app_name.lower() not in SELF_APP_NAMES:
                    self.telemetry.record_stat(
                        self.db,
                        is_domain=False,
                        day=day,
                        key_name=app_name,
                        category=classify_app_category(self.cfg, self.mode, app_name),
                        seconds=clamped_seconds,
                        blocked=blocked,
                        ts=ts,
                    )
                if blocked:
                    target_key = f"app:{app_name.lower()}"
                    if ts - self._last_blocked_event_ts.get(target_key, 0.0) >= 2.0:
                        self._last_blocked_event_ts[target_key] = ts
                        self.db.log_event(
                            "blocked_hit",
                            {
                                "kind": "app",
                                "target": app_name,
                                "bundle_id": str(bundle_id or "").strip()[:120],
                                "reason": verdict["reason"],
                                "mode": self.mode,
                                "rest_kind": self.rest_kind,
                                "preset_name": preset_name,
                                "source": source,
                                "action": action or ("force_quit" if verdict.get("force_quit") else "hide"),
                            },
                            ts,
                        )
                    self.telemetry.set_block_notice(app_name, "app", verdict["reason"], ts)
                return verdict

            return {"allowed": True, "reason": "noop"}

    # --- Quick Whitelist & Config Updates ---

    def allow_domain_in_current_preset(self, domain_or_url: str) -> tuple[bool, str]:
        with self._lock:
            domain = extract_domain(domain_or_url)
            if not domain:
                return False, "无效域名"
            if self.is_strict_locked():
                return False, "严格锁生效中，不可直接放宽网页规则（如需临时使用请走紧急通行）"
            preset = self._get_preset(self.preset_id)
            if not preset or preset.get("mode_scope") != "focus":
                return False, "当前未处于专注预设中，无法直接加入预设白名单"
            if domain_matches(domain, self.cfg.get("global_blacklist_domains", [])):
                return False, f"「{domain}」在全局娱乐黑名单中，请前往规则设置调整"

            domains = preset.setdefault("allowed_domains", [])
            if not domain_matches(domain, domains):
                domains.append(domain)
            preset["blocked_domains"] = [d for d in preset.get("blocked_domains", []) if extract_domain(d) != domain]
            save_config(self.cfg, self.config_path)
            web_rule = preset.get("web_rule_type") or preset.get("rule_type", "whitelist")
            msg = (
                f"已将「{domain}」加入预设「{preset['name']}」网页白名单"
                if web_rule == "whitelist"
                else f"已将「{domain}」从预设「{preset['name']}」网页黑名单移除"
            )
            return True, msg

    def allow_app_in_current_preset(self, app_name: str) -> tuple[bool, str]:
        """将误拦的桌面应用/弹窗一键加入当前专注预设白名单（受严格锁与全局黑名单保护）。"""
        with self._lock:
            clean = str(app_name or "").strip()
            if not clean:
                return False, "无效应用名称"
            if self.is_strict_locked():
                return False, "严格锁生效中，不可直接放宽应用规则（如需临时使用请走紧急通行）"
            preset = self._get_preset(self.preset_id)
            if not preset or preset.get("mode_scope") != "focus":
                return False, "请先在专注模式下使用，或前往「预设与规则」调整"
            if app_matches(clean, self.cfg.get("global_blacklist_apps", [])):
                return False, f"「{clean}」在全局娱乐黑名单中，请前往规则设置调整"

            apps = preset.setdefault("allowed_apps", [])
            if not app_matches(clean, apps):
                apps.append(clean)
            preset["blocked_apps"] = [a for a in preset.get("blocked_apps", []) if a.strip().lower() != clean.lower()]
            save_config(self.cfg, self.config_path)
            app_rule = preset.get("app_rule_type") or preset.get("rule_type", "whitelist")
            msg = (
                f"已将「{clean}」加入预设「{preset['name']}」应用白名单"
                if app_rule == "whitelist"
                else f"已将「{clean}」从预设「{preset['name']}」应用黑名单移除"
            )
            return True, msg

    def update_config(self, new_cfg: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self.is_strict_locked():
                validate_strict_config_update(self.cfg, new_cfg)

            merged = copy.deepcopy(self.cfg)
            for key in (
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
                "presets",
            ):
                if key in new_cfg:
                    merged[key] = new_cfg[key]
            if merged.get("interception_mode") not in ("standard", "one_sec"):
                merged["interception_mode"] = "standard"
            if "dnd_policy" in new_cfg:
                pol = str(new_cfg["dnd_policy"])
                merged["dnd_policy"] = pol if pol in ("auto", "ask", "off") else "ask"
                merged["ask_dnd_on_focus"] = merged["dnd_policy"] == "ask"
            elif "ask_dnd_on_focus" in new_cfg:
                merged["dnd_policy"] = "ask" if bool(new_cfg["ask_dnd_on_focus"]) else "off"
            elif merged.get("dnd_policy") not in ("auto", "ask", "off"):
                merged["dnd_policy"] = "ask" if merged.get("ask_dnd_on_focus", True) else "off"
            merged["one_sec_delay_seconds"] = max(3, min(30, int(merged.get("one_sec_delay_seconds", 8))))
            for p in merged.get("presets", []):
                legacy = p.get("rule_type", "whitelist")
                p.setdefault("app_rule_type", legacy)
                p.setdefault("web_rule_type", legacy)
            if isinstance(new_cfg.get("quotas"), dict):
                merged["quotas"].update(new_cfg["quotas"])
            if isinstance(new_cfg.get("retention"), dict):
                merged.setdefault("retention", {}).update(new_cfg["retention"])
            self.cfg = save_config(merged, self.config_path)
            return copy.deepcopy(self.cfg)

    # --- State Snapshots ---

    def get_policy(self, now: float | None = None) -> dict[str, Any]:
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)
            return build_policy_payload(self, ts)

    def get_dashboard(self, now: float | None = None) -> dict[str, Any]:
        with self._lock:
            ts = self._now() if now is None else now
            self.tick(ts)
            return build_dashboard_payload(self, ts)
