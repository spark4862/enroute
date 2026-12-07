const API_BASE = "http://127.0.0.1:18421";

let cachedPolicy = null;
let lastPolicyAt = 0;

function extractDomain(rawUrl) {
  if (!rawUrl || (!rawUrl.startsWith("http://") && !rawUrl.startsWith("https://"))) {
    return "";
  }
  try {
    const u = new URL(rawUrl);
    let host = (u.hostname || "").toLowerCase();
    if (host.startsWith("www.") && host.length > 4) {
      host = host.slice(4);
    }
    return host;
  } catch {
    return "";
  }
}

function domainMatches(domain, patterns) {
  if (!domain || !Array.isArray(patterns)) return false;
  for (const p of patterns) {
    const clean = extractDomain(p.includes("://") ? p : `https://${p}`);
    if (!clean) continue;
    if (domain === clean || domain.endsWith("." + clean)) {
      return true;
    }
  }
  return false;
}

function evaluateLocally(rawUrl, policy) {
  if (!rawUrl || !policy) return { allowed: true, reason: "no_policy" };
  if (
    rawUrl.startsWith("chrome-extension://") ||
    rawUrl.startsWith("extension://") ||
    rawUrl.startsWith("chrome://") ||
    rawUrl.startsWith("edge://") ||
    rawUrl.startsWith("about:")
  ) {
    return { allowed: true, reason: "internal" };
  }
  const domain = extractDomain(rawUrl);
  if ((domain === "127.0.0.1" || domain === "localhost") && rawUrl.includes(":18421")) {
    return { allowed: true, reason: "workbench_ui" };
  }
  if (policy.emergency_pass_active) {
    return { allowed: true, domain, reason: "emergency_pass" };
  }

  const mode = policy.mode;
  if (mode === "standby" || mode === "rest" || mode === "idle") {
    return {
      allowed: false,
      domain,
      reason: "当前处于休息锁定状态，请先在工作台开启专注或娱乐",
    };
  }

  if (mode === "focus") {
    if (domain && domainMatches(domain, policy.global_blacklist_domains)) {
      return { allowed: false, domain, reason: "命中全局娱乐黑名单域名" };
    }
    const preset = policy.preset;
    if (!preset || preset.allow_browsers === false) {
      return { allowed: false, domain, reason: "当前专注预设禁止浏览网页" };
    }
    if (domain && domainMatches(domain, preset.blocked_domains)) {
      return { allowed: false, domain, reason: `被预设「${preset.name}」黑名单拦截` };
    }
    const webRule = preset.web_rule_type || preset.rule_type || "whitelist";
    if (webRule === "whitelist") {
      if (domain && domainMatches(domain, preset.allowed_domains)) {
        return { allowed: true, domain, reason: "whitelist_pass" };
      }
      return {
        allowed: false,
        domain,
        reason: `域名「${domain || rawUrl}」不在预设「${preset.name}」白名单中`,
      };
    }
    return { allowed: true, domain, reason: "blacklist_pass" };
  }

  if (mode === "play") {
    const preset = policy.preset;
    if (preset && domain && domainMatches(domain, preset.blocked_domains)) {
      return { allowed: false, domain, reason: "被娱乐预设禁止访问" };
    }
    return { allowed: true, domain, reason: "play_mode" };
  }

  return { allowed: false, domain, reason: "locked" };
}

async function fetchPolicy(force = false) {
  const now = Date.now();
  if (!force && cachedPolicy && now - lastPolicyAt < 1800) {
    return cachedPolicy;
  }
  try {
    const res = await fetch(`${API_BASE}/api/policy`, { cache: "no-store" });
    if (res.ok) {
      cachedPolicy = await res.json();
      lastPolicyAt = Date.now();
    }
  } catch {
    // 后端未启动时不强制阻断浏览（工作台本身可关闭）
    cachedPolicy = null;
  }
  return cachedPolicy;
}

async function checkAndEnforceTab(tabId, url) {
  if (!url || tabId === undefined || tabId === null) return;
  const policy = await fetchPolicy(true);
  if (!policy) return;

  const verdict = evaluateLocally(url, policy);
  if (!verdict.allowed) {
    // 记录拦截事件
    fetch(`${API_BASE}/api/telemetry`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, seconds: 0, blocked: true, source: "extension" }),
    }).catch(() => {});

    const blockedPage =
      chrome.runtime.getURL("blocked.html") +
      `?domain=${encodeURIComponent(verdict.domain || "")}` +
      `&url=${encodeURIComponent(url)}` +
      `&reason=${encodeURIComponent(verdict.reason || "")}` +
      `&mode=${encodeURIComponent(policy.mode || "")}`;
    chrome.tabs.update(tabId, { url: blockedPage }).catch(() => {});
  }
}

async function tickActiveTab() {
  const policy = await fetchPolicy(true);
  if (!policy) return;

  try {
    const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    if (!tab || !tab.url) {
      fetch(`${API_BASE}/api/telemetry`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: "extension", seconds: 0 }),
      }).catch(() => {});
      return;
    }

    const verdict = evaluateLocally(tab.url, policy);
    if (!verdict.allowed) {
      await checkAndEnforceTab(tab.id, tab.url);
    } else {
      fetch(`${API_BASE}/api/telemetry`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: tab.url, seconds: 2, blocked: false, source: "extension" }),
      }).catch(() => {});
    }
  } catch {
    // ignore
  }
}

chrome.webNavigation.onBeforeNavigate.addListener((details) => {
  if (details.frameId === 0) {
    checkAndEnforceTab(details.tabId, details.url);
  }
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo.url) {
    checkAndEnforceTab(tabId, changeInfo.url);
  }
});

chrome.tabs.onActivated.addListener(async ({ tabId }) => {
  try {
    const tab = await chrome.tabs.get(tabId);
    if (tab && tab.url) {
      checkAndEnforceTab(tabId, tab.url);
    }
  } catch {
    // ignore
  }
});

chrome.alarms.create("workbench_sync", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "workbench_sync") {
    tickActiveTab();
  }
});

setInterval(tickActiveTab, 2000);
tickActiveTab();
