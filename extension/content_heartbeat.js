// content_heartbeat.js —— 仅在页面可见且聚焦期间累计停留时长，每 10 秒向后台汇报一次；
// 用于在 MV3 Service Worker 休眠期间保持扩展在线，并避免切回/唤醒时把隐藏或休眠时长误算为浏览耗时。

(function () {
  const REPORT_INTERVAL_MS = 10000;
  const MAX_CHUNK_SECONDS = 30;

  function isActive() {
    return document.visibilityState === "visible" && document.hasFocus();
  }

  let activeSince = isActive() ? Date.now() : null;

  function sendHeartbeat(seconds) {
    try {
      chrome.runtime.sendMessage({ type: "lw_heartbeat", url: location.href, seconds });
    } catch {
      // 扩展被重新加载或更新后上下文失效，忽略即可
    }
  }

  // 结算当前活跃段；keepActive=true 时保留新起点，false 时停止计时；
  // 仅在从非活跃恢复活跃时发送 0 秒心跳（立刻校验拦截，避免 visibilitychange + focus 双发）
  function flushActive(keepActive, sendOnResume) {
    const now = Date.now();
    if (activeSince === null) {
      if (keepActive) {
        activeSince = now;
        if (sendOnResume) sendHeartbeat(0);
      }
      return;
    }
    const rawSec = Math.round((now - activeSince) / 1000);
    const seconds = Math.max(0, Math.min(MAX_CHUNK_SECONDS, rawSec));
    activeSince = keepActive ? now : null;
    if (seconds > 0) {
      sendHeartbeat(seconds);
    }
  }

  setInterval(() => {
    if (isActive()) {
      flushActive(true, false);
    } else if (activeSince !== null) {
      flushActive(false, false);
    }
  }, REPORT_INTERVAL_MS);

  document.addEventListener("visibilitychange", () => {
    if (isActive()) {
      // 从隐藏恢复可见：重置计时起点并触发 0 秒心跳（立刻校验拦截但不计隐藏时长）
      flushActive(true, true);
    } else {
      flushActive(false, false);
    }
  });

  window.addEventListener("focus", () => {
    if (isActive()) flushActive(true, true);
  });

  window.addEventListener("blur", () => {
    flushActive(false, false);
  });

  window.addEventListener("pagehide", () => {
    flushActive(false, false);
  });
})();
