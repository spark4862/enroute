importScripts("policy.js");

const { evaluateLocally, DEFAULT_PORT } = self.LWPolicy;

const POLICY_CACHE_MS = 800;

let cachedPolicy = null;
let lastPolicyAt = 0;
let config = null;

// 端口与共享密钥由选项页配对后写入 storage，未配对时扩展不做任何拦截
async function getConfig() {
  if (config) return config;
  const stored = await chrome.storage.local.get(["lwPort", "lwSecret"]);
  const secret = (stored.lwSecret || "").trim();
  if (!secret) {
    config = null;
    return null;
  }
  config = { port: Number(stored.lwPort) || DEFAULT_PORT, secret };
  return config;
}

chrome.storage.onChanged.addListener(() => {
  config = null;
  cachedPolicy = null;
  lastPolicyAt = 0;
});

function apiUrl(cfg, path) {
  return `http://127.0.0.1:${cfg.port}${path}`;
}

function authHeaders(cfg) {
  return { "Content-Type": "application/json", "X-Workbench-Secret": cfg.secret };
}

async function postTelemetry(payload) {
  const cfg = await getConfig();
  if (!cfg) return;
  return fetch(apiUrl(cfg, "/api/telemetry"), {
    method: "POST",
    headers: authHeaders(cfg),
    body: JSON.stringify({ source: "extension", ...payload }),
  }).catch(() => {});
}

// 短窗口缓存用于合并同一次导航连续触发的 onBeforeNavigate / onUpdated 请求；
// 若基于缓存判定为拦截，调用方会先强制拉一次最新策略复核，避免刚加白名单或紧急通行后误弹回拦截页。
async function fetchPolicy(force = false) {
  const cfg = await getConfig();
  if (!cfg) return { policy: null, fromCache: false };
  const now = Date.now();
  if (!force && cachedPolicy && now - lastPolicyAt < POLICY_CACHE_MS) {
    return { policy: cachedPolicy, fromCache: true };
  }
  try {
    const res = await fetch(apiUrl(cfg, "/api/policy"), { cache: "no-store", headers: authHeaders(cfg) });
    if (res.ok) {
      cachedPolicy = await res.json();
      lastPolicyAt = Date.now();
    } else {
      // 401 等情况说明对端不是可信的工作台，直接离线而不是沿用旧策略
      cachedPolicy = null;
      lastPolicyAt = 0;
    }
  } catch {
    // 后端未启动时不强制阻断浏览（工作台本身可关闭）
    cachedPolicy = null;
    lastPolicyAt = 0;
  }
  return { policy: cachedPolicy, fromCache: false };
}

// seconds > 0 时顺带上报该网页的可见停留时长（由 content script 触发）
async function checkAndEnforceTab(tabId, url, seconds = 0, options = {}) {
  if (!url || tabId === undefined || tabId === null) return;
  const { forceRefresh = false, preloadedPolicy = null } = options;

  let policy = preloadedPolicy;
  let fromCache = false;
  if (!policy) {
    const fetched = await fetchPolicy(forceRefresh);
    policy = fetched.policy;
    fromCache = fetched.fromCache;
  }
  if (!policy) return;

  let verdict = evaluateLocally(url, policy);
  if (!verdict.allowed && fromCache) {
    const fresh = await fetchPolicy(true);
    policy = fresh.policy;
    if (!policy) return;
    verdict = evaluateLocally(url, policy);
  }

  if (!verdict.allowed) {
    postTelemetry({ url, seconds: 0, blocked: true });

    const blockedPage =
      chrome.runtime.getURL("blocked.html") +
      `?domain=${encodeURIComponent(verdict.domain || "")}` +
      `&url=${encodeURIComponent(url)}` +
      `&reason=${encodeURIComponent(verdict.reason || "")}` +
      `&mode=${encodeURIComponent(policy.mode || "")}`;
    chrome.tabs.update(tabId, { url: blockedPage }).catch(() => {});
    return;
  }

  if (seconds > 0) postTelemetry({ url, seconds, blocked: false });
}

// 兜底巡检：覆盖 content script 无法运行的页面（chrome://、PDF 等），只做拦截不上报时长
async function tickActiveTab() {
  const { policy } = await fetchPolicy(true);
  if (!policy) return;

  try {
    const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    if (!tab || !tab.url) {
      postTelemetry({ seconds: 0 });
      return;
    }
    await checkAndEnforceTab(tab.id, tab.url, 0, { preloadedPolicy: policy });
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

// content script 在页面可见且聚焦时每 10 秒上报一次，Service Worker 休眠期间也能保持心跳与拦截
chrome.runtime.onMessage.addListener((msg, sender) => {
  if (!msg || msg.type !== "lw_heartbeat") return;
  const tabId = sender.tab?.id;
  if (tabId === undefined) return;
  checkAndEnforceTab(tabId, msg.url, Number(msg.seconds) || 0, { forceRefresh: true });
});

chrome.alarms.create("workbench_sync", { periodInMinutes: 1 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "workbench_sync") {
    postTelemetry({ seconds: 0 });
    tickActiveTab();
  }
});

tickActiveTab();
