// options.js —— 扩展配对页：保存工作台端口与共享密钥，并验证连通性

const DEFAULT_PORT = self.LWPolicy.DEFAULT_PORT;

const portEl = document.getElementById("port");
const secretEl = document.getElementById("secret");
const statusEl = document.getElementById("status");

function setStatus(text, kind = "") {
  statusEl.textContent = text;
  statusEl.className = kind;
}

function readForm() {
  const port = Number(portEl.value) || DEFAULT_PORT;
  const secret = secretEl.value.trim();
  return { port, secret };
}

async function load() {
  const stored = await chrome.storage.local.get(["lwPort", "lwSecret"]);
  portEl.value = String(Number(stored.lwPort) || DEFAULT_PORT);
  secretEl.value = stored.lwSecret || "";
  setStatus(stored.lwSecret ? "已配对" : "尚未配对，填入密钥后保存", stored.lwSecret ? "ok" : "");
}

document.getElementById("save").addEventListener("click", async () => {
  const { port, secret } = readForm();
  if (!secret) {
    setStatus("请先粘贴共享密钥", "err");
    return;
  }
  await chrome.storage.local.set({ lwPort: port, lwSecret: secret });
  setStatus("已保存，扩展会立即使用新配置", "ok");
});

document.getElementById("clear").addEventListener("click", async () => {
  await chrome.storage.local.remove(["lwPort", "lwSecret"]);
  secretEl.value = "";
  setStatus("已清除配对，扩展将停止拦截", "");
});

document.getElementById("test").addEventListener("click", async () => {
  const { port, secret } = readForm();
  if (!secret) {
    setStatus("请先填写共享密钥", "err");
    return;
  }
  setStatus("正在连接…");
  try {
    const res = await fetch(`http://127.0.0.1:${port}/api/health`, {
      cache: "no-store",
      headers: { "X-Workbench-Secret": secret },
    });
    if (res.ok) {
      const data = await res.json();
      setStatus(`连接成功（当前模式：${data.mode}）`, "ok");
    } else if (res.status === 401) {
      setStatus("密钥不正确，工作台拒绝了本次连接", "err");
    } else {
      setStatus(`工作台返回异常状态 ${res.status}`, "err");
    }
  } catch {
    setStatus("连不上工作台，请确认它正在运行且端口正确", "err");
  }
});

load();
