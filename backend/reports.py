#!/usr/bin/env python3
"""reports.py —— 本周旅途账本 Markdown 导出与 macOS 快捷指令勿扰联动。"""

from __future__ import annotations

import subprocess
from typing import Any


def fmt_min_str(seconds: float) -> str:
    mins = int(round((seconds or 0) / 60.0))
    h, m = divmod(mins, 60)
    return f"{h} 小时 {m} 分钟" if h else f"{m} 分钟"


def format_weekly_markdown(ledger: dict[str, Any], cfg: dict[str, Any]) -> str:
    """将数据库周账本聚合数据渲染为结构化 Markdown 报告。"""
    mt = ledger["mode_totals"]
    bv = ledger["by_vehicle"]
    preset_names = {p["id"]: p["name"] for p in cfg.get("presets", [])}

    lines = [
        f"# 人生航旅周账本（{ledger['week_start']} ~ {ledger['week_end']}）",
        "",
        "## 一、本周时间分配",
        f"- 专注工作：**{fmt_min_str(mt.get('focus', 0))}**",
        f"- 娱乐放松：**{fmt_min_str(mt.get('play', 0))}**",
        f"- 休息时间（含自由休息 / 冷却 / 离座）：**{fmt_min_str(mt.get('rest', 0))}**",
        f"- 其中离座 Idle：**{fmt_min_str(mt.get('idle', 0))}**",
        f"- 完成待办任务：**{len(ledger.get('completed_tasks', []))} 项**",
        "",
        "## 二、航旅里程统计",
        f"- 本周共抵达：**{ledger['total_trips']} 班次** · 累计里程 **{ledger['total_km']} km**",
        f"- ✈️ 民航航班：{bv['flight']['trips']} 班次 · {bv['flight']['total_km']} km · {fmt_min_str(bv['flight']['total_seconds'])}",
        f"- 🚄 高铁动车：{bv['hsr']['trips']} 车次 · {bv['hsr']['total_km']} km · {fmt_min_str(bv['hsr']['total_seconds'])}",
        f"- 🚗 高速公路：{bv['highway']['trips']} 趟 · {bv['highway']['total_km']} km · {fmt_min_str(bv['highway']['total_seconds'])}",
        f"- 经过/抵达城市：{'、'.join(ledger['cities']) if ledger['cities'] else '暂无'}",
        "",
        "## 三、工作预设分布",
    ]
    if ledger["top_presets"]:
        for p in ledger["top_presets"]:
            pname = preset_names.get(p["preset_id"], p["preset_id"])
            lines.append(f"- {pname}：{fmt_min_str(p['seconds'])}")
    else:
        lines.append("- 本周暂无专注预设记录")

    lines.extend(["", "## 四、娱乐网站时长排行"])
    if ledger["entertainment_domains"]:
        for d in ledger["entertainment_domains"]:
            lines.append(f"- {d['domain']}：{fmt_min_str(d['seconds'])}（拦截 {d['blocked_hits']} 次）")
    else:
        lines.append("- 本周暂无娱乐网站访问记录")

    lines.extend(["", "## 五、本周抵达班次明细"])
    if ledger["completed_trips"]:
        icons = {"flight": "✈️", "hsr": "🚄", "highway": "🚗"}
        for tr in ledger["completed_trips"]:
            goal_tag = f" · 🎯 {tr['goal_title']}" if tr.get("goal_title") else ""
            lines.append(
                f"- {icons.get(tr['vehicle_type'], '')} {tr['title']}{goal_tag}（{tr['total_km']} km · {fmt_min_str(tr['total_seconds'])}）"
            )
            for stop in tr.get("stop_logs") or []:
                lines.append(f"  - 经停打卡 {stop.get('day', '')} · {stop.get('title', '')}：{stop.get('reflection', '')}")
    else:
        lines.append("- 暂无完成班次")

    if ledger.get("completed_tasks"):
        lines.extend(["", "## 六、本周完成任务"])
        for t in ledger["completed_tasks"]:
            lines.append(f"- [x] {t['title']}（累计专注 {round(t['completed_minutes'])} 分钟）")

    if ledger.get("reflections"):
        lines.extend(["", "## 七、本周专注成果打卡"])
        for rf in ledger["reflections"]:
            lines.append(f"- {rf['day']} · {rf['title']}（{fmt_min_str(rf['active_seconds'])}）：{rf['reflection']}")

    insights = ledger.get("insights") or {}
    if insights:
        lines.extend(["", "## 八、本周行为洞察"])
        lines.append(
            f"- 有效专注占比：**{insights.get('effective_focus_rate_pct', 0)}%**"
            f"（达标 {insights.get('effective_focus_sessions', 0)} / {insights.get('total_focus_sessions', 0)} 轮）"
        )
        peaks = insights.get("peak_distraction_hours") or []
        if peaks:
            peak_text = "、".join(f"{p['label']}（{p['count']} 次，{p['share_pct']}%）" for p in peaks)
            lines.append(f"- 高危分心/娱乐时段：{peak_text}")
        else:
            lines.append("- 高危分心/娱乐时段：本周暂无破戒或娱乐申请记录")

        em_list = insights.get("emergency_passes") or []
        if em_list:
            lines.append(f"- 严格锁紧急通行回放（共 {len(em_list)} 次）：")
            for em in em_list:
                target_tag = f" [{em['target']}]" if em.get("target") else ""
                lines.append(f"  - {em['day']}{target_tag}：{em['reason']}")

    lines.append("")
    return "\n".join(lines)


def trigger_macos_dnd(shortcut_name: str, enabled: bool) -> dict[str, Any]:
    """尝试通过官方 Shortcuts CLI 触发用户配置的专注勿扰快捷指令。"""
    name = (shortcut_name or "专注免打扰").strip()
    try:
        listed = subprocess.run(["shortcuts", "list"], capture_output=True, text=True, timeout=2.0)
        names = {line.strip() for line in (listed.stdout or "").splitlines() if line.strip()}
    except Exception as err:
        return {"ok": False, "needs_shortcut": True, "shortcut_name": name, "message": f"无法访问快捷指令 ({err})"}

    target = f"{name}关" if (not enabled and f"{name}关" in names) else name
    if target not in names:
        return {
            "ok": False,
            "needs_shortcut": True,
            "shortcut_name": name,
            "message": f"未检测到系统快捷指令「{name}」：请在「快捷指令」App 新建名为「{name}」并包含「设定专注模式」的指令后即可一键联动",
        }
    try:
        subprocess.run(
            ["shortcuts", "run", target],
            input=("on" if enabled else "off"),
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        return {"ok": True, "triggered": True, "shortcut_name": target, "enabled": enabled}
    except Exception as err:
        return {"ok": False, "needs_shortcut": True, "shortcut_name": target, "message": f"执行快捷指令失败：{err}"}
