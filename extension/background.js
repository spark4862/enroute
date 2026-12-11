importScripts("policy.js");

const API_BASE = "http://127.0.0.1:18421";
const { evaluateLocally } = self.LWPolicy;

let cachedPolicy = null;
let lastPolicyAt = 0;

function postTelemetry(payload) {
  return fetch(`${API_BASE}/api/telemetry`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source: "extension", ...payload }),
  }).catch(() => {});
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

// seconds > 0 时顺带上报该网页的可见停留时长（由 content script 触发）
async function checkAndEnforceTab(tabId, url, seconds = 0) {
  if (!url || tabId === undefined || tabId === null) return;
  const policy = await fetchPolicy(true);
  if (!policy) return;

  const verdict = evaluateLocally(url, policy);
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
  const policy = await fetchPolicy(true);
  if (!policy) return;

  try {
    const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    if (!tab || !tab.url) {
      postTelemetry({ seconds: 0 });
      return;
    }
    await checkAndEnforceTab(tab.id, tab.url, 0);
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
  checkAndEnforceTab(tabId, msg.url, Number(msg.seconds) || 0);
});

chrome.alarms.create("workbench_sync", { periodInMinutes: 1 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "workbench_sync") {
    postTelemetry({ seconds: 0 });
    tickActiveTab();
  }
});

tickActiveTab();
