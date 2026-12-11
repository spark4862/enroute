// policy.js —— 扩展侧网页访问判定，与后端 backend/policy.py 的 evaluate_url_access 逐条保持一致。
// 由 Service Worker 通过 importScripts 加载，同时供 Node 侧一致性测试 require。

(function (root) {
  const DEFAULT_PORT = 18421;
  const INTERNAL_PREFIXES = ["chrome-extension://", "extension://", "chrome://", "edge://", "about:"];

  function extractDomain(rawUrl) {
    const raw = (rawUrl || "").trim();
    if (!raw) return "";
    let host;
    if (raw.includes("://")) {
      let parsed;
      try {
        parsed = new URL(raw);
      } catch {
        return "";
      }
      const scheme = parsed.protocol.replace(":", "").toLowerCase();
      if (scheme !== "http" && scheme !== "https") return "";
      host = (parsed.hostname || "").toLowerCase();
    } else {
      host = raw.split("/")[0].split(":")[0].trim().toLowerCase();
    }
    if (host.startsWith("www.") && host.length > 4) host = host.slice(4);
    return host;
  }

  function domainMatches(domain, patterns) {
    if (!domain || !Array.isArray(patterns)) return false;
    for (const p of patterns) {
      const norm = extractDomain(p);
      if (norm && (domain === norm || domain.endsWith("." + norm))) return true;
    }
    return false;
  }

  function evaluateLocally(rawUrl, policy) {
    if (!policy) return { allowed: true, domain: "", reason: "no_policy" };
    const raw = (rawUrl || "").trim();
    if (!raw) return { allowed: true, domain: "", reason: "empty" };
    if (INTERNAL_PREFIXES.some((prefix) => raw.startsWith(prefix))) {
      return { allowed: true, domain: "", reason: "browser_internal" };
    }

    const domain = extractDomain(raw);
    const port = Number(policy.port) || DEFAULT_PORT;
    if ((domain === "127.0.0.1" || domain === "localhost") && raw.includes(`:${port}`)) {
      return { allowed: true, domain, reason: "self_ui" };
    }
    if (policy.emergency_pass_active) {
      return { allowed: true, domain, reason: "emergency_pass" };
    }

    const mode = policy.mode;
    const preset = policy.preset;

    if (mode === "rest" || mode === "standby" || mode === "idle") {
      return { allowed: false, domain, reason: "当前处于休息锁定状态，需先在工作台开启专注或娱乐后方可访问" };
    }

    if (mode === "focus") {
      if (domain && domainMatches(domain, policy.global_blacklist_domains)) {
        return { allowed: false, domain, reason: "命中全局娱乐黑名单域名" };
      }
      if (!preset || (preset.allow_browsers !== undefined ? !preset.allow_browsers : false)) {
        return { allowed: false, domain, reason: "当前专注预设不允许浏览网页" };
      }
      if (domain && domainMatches(domain, preset.blocked_domains)) {
        return { allowed: false, domain, reason: `被预设「${preset.name}」网页黑名单拦截` };
      }
      const webRule = preset.web_rule_type || preset.rule_type || "whitelist";
      if (webRule === "whitelist") {
        if (domain && domainMatches(domain, preset.allowed_domains)) {
          return { allowed: true, domain, reason: "preset_whitelist" };
        }
        return { allowed: false, domain, reason: `域名「${domain || raw}」不在预设「${preset.name}」网页白名单中` };
      }
      return { allowed: true, domain, reason: "preset_blacklist_pass" };
    }

    if (mode === "play") {
      if (preset && domain && domainMatches(domain, preset.blocked_domains)) {
        return { allowed: false, domain, reason: "被当前娱乐预设拦截" };
      }
      return { allowed: true, domain, reason: "play_mode" };
    }

    return { allowed: false, domain, reason: "locked" };
  }

  const api = { DEFAULT_PORT, extractDomain, domainMatches, evaluateLocally };
  root.LWPolicy = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : self);
