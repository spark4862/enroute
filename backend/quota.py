#!/usr/bin/env python3
"""quota.py —— 每日娱乐额度计算、连续娱乐冷却及严格锁配置变更校验。"""

from __future__ import annotations

from typing import Any


def compute_play_quota(
    quotas_cfg: dict[str, Any],
    *,
    used_play_seconds: float,
    eff_focus_seconds: float,
    play_session_count: int,
    continuous_play_seconds: float,
    play_locked: bool,
    play_lock_reason: str,
    cooldown_elapsed_seconds: float,
) -> dict[str, Any]:
    """根据今日有效专注时长、已消耗娱乐与连续冷却状态计算当前娱乐可用额度。"""
    base_sec = float(quotas_cfg.get("base_daily_play_minutes", 30)) * 60.0
    earn_focus_min = max(1.0, float(quotas_cfg.get("earn_focus_minutes", 25)))
    earn_play_min = float(quotas_cfg.get("earn_play_minutes", 10))
    min_eff_min = max(0, int(quotas_cfg.get("min_effective_focus_minutes", 10)))

    earned_sec = eff_focus_seconds * (earn_play_min / earn_focus_min)
    total_sec = base_sec + earned_sec
    remaining_sec = max(0.0, total_sec - used_play_seconds)

    max_cont_sec = float(quotas_cfg.get("max_continuous_play_minutes", 20)) * 60.0
    cont_used_sec = min(max_cont_sec, continuous_play_seconds)
    cont_rem_sec = max(0.0, max_cont_sec - cont_used_sec)

    # 不能一次用完规则：单次受当日剩余、剩余连续娱乐额度约束；首轮若余额超 10 分钟，不超过余额 70%
    max_request_sec = min(remaining_sec, cont_rem_sec)
    if play_session_count == 0 and remaining_sec > 600:
        max_request_sec = min(max_request_sec, max(300.0, remaining_sec * 0.7))

    rest_cooldown_sec = float(quotas_cfg.get("rest_cooldown_minutes", 5)) * 60.0
    cooldown_elapsed = min(rest_cooldown_sec, cooldown_elapsed_seconds) if play_locked else 0.0
    cooldown_left = max(0.0, rest_cooldown_sec - cooldown_elapsed) if play_locked else 0.0

    return {
        "base_seconds": round(base_sec, 1),
        "earned_seconds": round(earned_sec, 1),
        "effective_focus_seconds": round(eff_focus_seconds, 1),
        "min_effective_focus_minutes": min_eff_min,
        "total_seconds": round(total_sec, 1),
        "used_seconds": round(used_play_seconds, 1),
        "remaining_seconds": round(remaining_sec, 1),
        "max_continuous_seconds": round(max_cont_sec, 1),
        "continuous_used_seconds": round(cont_used_sec, 1),
        "continuous_remaining_seconds": round(cont_rem_sec, 1),
        "max_requestable_seconds": int(max_request_sec // 60) * 60 if max_request_sec >= 60 else int(max_request_sec),
        "play_locked": play_locked,
        "play_lock_reason": play_lock_reason,
        "rest_cooldown_seconds": round(rest_cooldown_sec, 1),
        "cooldown_elapsed_seconds": round(cooldown_elapsed, 1),
        "cooldown_remaining_seconds": round(cooldown_left, 1),
    }


def validate_strict_config_update(old_cfg: dict[str, Any], new_cfg: dict[str, Any]) -> None:
    """严格锁生效期间阻止放宽锁定状态、拦截模式或娱乐保底额度。"""
    old_q = old_cfg.get("quotas") or {}
    new_q = new_cfg.get("quotas") or {}
    if "strict_mode" in new_cfg and not bool(new_cfg["strict_mode"]):
        raise ValueError("严格锁生效中（专注或休息锁定期间），不能关闭严格锁")
    if new_cfg.get("interception_mode") == "one_sec" and old_cfg.get("interception_mode") != "one_sec":
        raise ValueError("严格锁生效中，不可临时放宽拦截方式")
    if isinstance(new_q, dict) and float(
        new_q.get("base_daily_play_minutes", old_q.get("base_daily_play_minutes", 30))
    ) > float(old_q.get("base_daily_play_minutes", 30)):
        raise ValueError("严格锁生效中，不可调高每日保底娱乐时长")
    if "presets" in new_cfg or "global_blacklist_domains" in new_cfg or "global_blacklist_apps" in new_cfg:
        raise ValueError("严格锁生效中，不可修改预设或放宽黑名单规则")
