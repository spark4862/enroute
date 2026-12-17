#!/usr/bin/env python3
"""policy.py —— 纯无状态策略判定模块（应用/域名匹配、黑白名单裁决与分类归因）。"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

SELF_APP_NAMES = {"enroute", "在途", "lifeworkbench", "life workbench"}
INTERNAL_BROWSER_PREFIXES = ("chrome-extension://", "extension://", "edge://", "about:", "chrome://")


def extract_domain(url_or_domain: str) -> str:
    """从 URL 或裸域名中提取规范化根主机名（去 www.、端口与大小写）。"""
    raw = (url_or_domain or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        try:
            parsed = urlparse(raw)
        except Exception:
            return ""
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return ""
        host = parsed.netloc.split("@")[-1].split(":")[0].strip().lower()
    else:
        host = raw.split("/")[0].split(":")[0].strip().lower()
    if host.startswith("www.") and len(host) > 4:
        host = host[4:]
    return host


def domain_matches(domain: str, patterns: list[str]) -> bool:
    """精确域名或子域名匹配。"""
    if not domain:
        return False
    for p in patterns:
        norm = extract_domain(p)
        if norm and (domain == norm or domain.endswith("." + norm)):
            return True
    return False


def app_matches(app_name: str, rules: list[str]) -> bool:
    """大小写不敏感精确匹配，或尾部 `*` 前缀通配，避免 QQ 误放行 QQ音乐。"""
    low = (app_name or "").strip().lower()
    if not low:
        return False
    for entry in rules:
        r = str(entry).strip().lower()
        if not r:
            continue
        if r.endswith("*"):
            if low.startswith(r[:-1]):
                return True
        elif low == r:
            return True
    return False


def preset_rule_type(preset: dict[str, Any] | None, kind: str) -> str:
    """读取预设的拆分规则（app_rule_type 或 web_rule_type），兼容旧版 rule_type。"""
    if not preset:
        return "whitelist"
    key = "app_rule_type" if kind == "app" else "web_rule_type"
    return str(preset.get(key) or preset.get("rule_type") or "whitelist")


def is_workbench_self_url(url_or_domain: str, domain: str, port: int) -> bool:
    return domain in ("127.0.0.1", "localhost") and f":{port}" in url_or_domain


def evaluate_app_access(
    cfg: dict[str, Any],
    mode: str,
    preset: dict[str, Any] | None,
    app_name: str,
) -> dict[str, Any]:
    """根据当前模式与预设裁决桌面应用是否允许使用及是否需要强制结束进程。"""
    name = (app_name or "").strip()
    if not name or name.lower() in SELF_APP_NAMES:
        return {"allowed": True, "reason": "self", "force_quit": False}

    comms = cfg.get("comms_apps", [])
    browsers = cfg.get("browsers", [])
    force_quit = app_matches(name, cfg.get("force_quit_apps", []))
    is_comms = app_matches(name, comms)

    if mode in ("rest", "standby", "idle"):
        if is_comms:
            return {"allowed": True, "reason": "comms", "force_quit": False}
        return {"allowed": False, "reason": "休息期间仅允许使用通讯软件，请先开启专注或娱乐", "force_quit": force_quit}

    if mode == "focus":
        if app_matches(name, cfg.get("global_blacklist_apps", [])):
            return {"allowed": False, "reason": "命中全局黑名单应用", "force_quit": force_quit}
        if not preset:
            return {"allowed": is_comms, "reason": "无有效预设", "force_quit": force_quit}
        if preset.get("include_comms", True) and is_comms:
            return {"allowed": True, "reason": "comms", "force_quit": False}

        is_browser = app_matches(name, browsers)
        allow_browsers = preset.get("allow_browsers", True)
        if is_browser and not allow_browsers:
            return {"allowed": False, "reason": f"预设「{preset['name']}」禁止使用浏览器", "force_quit": force_quit}

        if preset_rule_type(preset, "app") == "whitelist":
            if is_browser:
                return {"allowed": True, "reason": "browser_checked_by_url", "force_quit": False}
            if app_matches(name, preset.get("allowed_apps", [])):
                return {"allowed": True, "reason": "preset_whitelist", "force_quit": False}
            return {"allowed": False, "reason": f"不在预设「{preset['name']}」应用白名单内", "force_quit": force_quit}

        if app_matches(name, preset.get("blocked_apps", [])):
            return {"allowed": False, "reason": f"被预设「{preset['name']}」应用黑名单拦截", "force_quit": force_quit}
        return {"allowed": True, "reason": "preset_blacklist_pass", "force_quit": False}

    if mode == "play":
        if preset and app_matches(name, preset.get("blocked_apps", [])):
            return {"allowed": False, "reason": "娱乐预设禁用了该应用", "force_quit": force_quit}
        return {"allowed": True, "reason": "play_mode", "force_quit": False}

    return {"allowed": False, "reason": "未知状态", "force_quit": force_quit}


def evaluate_url_access(
    cfg: dict[str, Any],
    mode: str,
    preset: dict[str, Any] | None,
    url_or_domain: str,
) -> dict[str, Any]:
    """根据当前模式与预设裁决网页域名是否允许访问并标注分类（work/entertainment/other）。"""
    raw = (url_or_domain or "").strip()
    if not raw:
        return {"allowed": True, "domain": "", "reason": "empty", "category": "other"}
    if raw.startswith(INTERNAL_BROWSER_PREFIXES):
        return {"allowed": True, "domain": "", "reason": "browser_internal", "category": "other"}

    domain = extract_domain(raw)
    port = int(cfg.get("port", 18421))
    if is_workbench_self_url(raw, domain, port):
        return {"allowed": True, "domain": domain, "reason": "self_ui", "category": "work"}

    is_ent = domain_matches(domain, cfg.get("entertainment_domains", []))
    category = "entertainment" if is_ent else ("work" if mode == "focus" else "other")

    if mode in ("rest", "standby", "idle"):
        return {
            "allowed": False,
            "domain": domain,
            "reason": "当前处于休息锁定状态，需先在工作台开启专注或娱乐后方可访问",
            "category": category,
        }

    if mode == "focus":
        if domain and domain_matches(domain, cfg.get("global_blacklist_domains", [])):
            return {"allowed": False, "domain": domain, "reason": "命中全局娱乐黑名单域名", "category": "entertainment"}
        if not preset or not preset.get("allow_browsers", True):
            return {"allowed": False, "domain": domain, "reason": "当前专注预设不允许浏览网页", "category": category}
        if domain and domain_matches(domain, preset.get("blocked_domains", [])):
            return {"allowed": False, "domain": domain, "reason": f"被预设「{preset['name']}」网页黑名单拦截", "category": category}

        if preset_rule_type(preset, "web") == "whitelist":
            if domain and domain_matches(domain, preset.get("allowed_domains", [])):
                return {"allowed": True, "domain": domain, "reason": "preset_whitelist", "category": "work"}
            return {
                "allowed": False,
                "domain": domain,
                "reason": f"域名「{domain or raw}」不在预设「{preset['name']}」网页白名单中",
                "category": category,
            }
        return {"allowed": True, "domain": domain, "reason": "preset_blacklist_pass", "category": category}

    if mode == "play":
        if preset and domain and domain_matches(domain, preset.get("blocked_domains", [])):
            return {"allowed": False, "domain": domain, "reason": "被当前娱乐预设拦截", "category": category}
        return {"allowed": True, "domain": domain, "reason": "play_mode", "category": category}

    return {"allowed": False, "domain": domain, "reason": "locked", "category": category}


def classify_app_category(cfg: dict[str, Any], mode: str, app_name: str) -> str:
    if app_matches(app_name, cfg.get("comms_apps", [])):
        return "comms"
    if app_matches(app_name, cfg.get("global_blacklist_apps", [])) or mode == "play":
        return "entertainment"
    if mode == "focus":
        return "work"
    return "other"
