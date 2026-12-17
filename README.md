# 人生工作台 · Life Workbench

一款运行在 macOS 上的**原生桌面端专注护栏与真实航旅伴侣工作台**，由 **Swift (`WKWebView`) 原生宿主 + Python HTTP/SQLite 后端 + Chromium MV3 扩展 + 桌面极简 Web 工作台** 组成。

通过把每一段专注时间映射为真实的**民航航线 / 中国高铁车次 / OSRM 高速公路驾驶行程**，在强制应用与网页护栏的约束下，用可视化的地球轨迹、护照里程、中国/全球枢纽图鉴、24 小时时间轴泳道图与正念缓冲（One Sec 模式）完成正向行为闭环。

---

## 一、 目录结构总览

```text
life-workbench/
├── LifeWorkbench.app / LifeWorkbench   # 编译生成的 macOS 原生应用与二进制
├── build_app.sh                        # 编译 macos/*.swift 并打包为 LifeWorkbench.app
├── start.sh                            # 一键检查编译并启动桌面端（自动拉起 Python 后端）
├── backend/                            # Python 标准库 HTTP API、三态状态机、SQLite、航旅与冷热压缩
├── macos/                              # Swift 原生宿主：透明标题栏、应用拦截、HID Idle、Safari 兜底
├── web/                                # 前端工作台、实时地图引擎、Web Audio 白噪音与拦截页
├── extension/                          # Chrome / Edge / Arc MV3 实时拦截扩展
├── scripts/                            # 离线高精度高铁轨迹与预烘焙公路网生成脚本
└── data/                               # 运行时配置 config.json、共享密钥 .workbench-secret、workbench.db 与导出的周报（勿手动覆写）
```

详细模块说明见：
- 状态机与跨端不变量规范：[docs/STATE_MACHINE.md](docs/STATE_MACHINE.md)（Agent 修改前必读：[AGENTS.md](AGENTS.md)）
- 后端架构与接口文档：[backend/README.md](backend/README.md)
- 前端模块与样式层级：[web/README.md](web/README.md)
- macOS 原生宿主说明：[macos/README.md](macos/README.md)

---

## 二、 核心机制

1. **三态模型与子状态 (`rest` / `focus` / `play`)**
   - **`rest`（默认模式，仅通讯软件可用）**：细分为 `free`（自由休息，不置顶）、`forced`（主动强制休息置顶）、`cooldown`（连续娱乐满上限后冷却置顶）、`idle`（离座挂机，保留并同步推进冷却进度，单次离座满冷却可解锁）。
   - **`focus`（专注工作）**：按所选预设的桌面应用/网页规则（独立白名单/黑名单）放行；支持 **最小有效专注门槛**（如 `10m` 后才计入赚取娱乐额度）、**连续工作护眼提醒与工作暂歇（Idle）**、以及**一句话成果打卡**。
   - **`play`（娱乐放松）**：每日保底额度 + 专注赚取额度，受**连续娱乐累计上限**（默认 `20m`）约束；娱乐期间不触发键鼠 Idle。

2. **防破戒与两套网页拦截逻辑**
   - **严格锁模式（`strict_mode`）**：专注与冷却置顶期间禁止降低黑名单强度、关闭严格锁或直接退出程序；唯一临时放行通道为 **严格锁紧急通行**（需填写原因，限时开放且**不扣除娱乐额度**）。
   - **标准拦截 vs One Sec 正念缓冲（`interception_mode`）**：拦截页面展示今日专注进度、娱乐余额与放行代价决策面板，支持直接阻断回工作台，或在 `one_sec` 模式下跟着呼吸圆环完成倒计时后直接于拦截页切换进入娱乐模式并跳转原网页。
   - **本机共享密钥鉴权（`X-Workbench-Secret`）**：后端与原生宿主共享 `data/.workbench-secret`（`0600` 权限），所有 `/api/*` 请求强制校验该密钥；工作台页面由服务端自动注入密钥，浏览器扩展需在选项页配对后才启用拦截。

3. **轻量化存储与 SQLite WAL 写放大治理**
   - 运行态/历史航旅仅持久化 `route_id` 与进度标量，不复制几何坐标；重启或读取时从路网目录/离线路网按需重建轨迹（`resolve_trip_geometry`）。
   - 高频心跳（秒级应用/网页遥测、会话进度、在途行程）在内存缓冲并按 `15s` 间隔批量落库，配合 `PRAGMA wal_autocheckpoint=200`、跨天与手动 **30 天温数据压缩 / 180 天冷归档** 及 `wal_checkpoint(TRUNCATE)`，保持数据库与 `-wal` 体积极小。

---

## 三、 快速开始与常用命令

### 1. 启动应用（macOS）

```bash
./start.sh
```
或直接双击 `LifeWorkbench.app`。宿主启动时会自动拉起 `backend/server.py`（默认端口 `18421`，可通过环境变量 `WORKBENCH_PORT` 覆盖），退出时同步关闭并截断 WAL。

### 2. 重新编译 macOS 原生宿主

```bash
bash ./build_app.sh
```

### 3. 单独启动后端（仅网页调试）

```bash
python3 backend/server.py
# 默认监听 http://127.0.0.1:18421
```

### 4. 安装并配对浏览器扩展（Chrome / Edge / Arc）

1. 打开 `chrome://extensions`（或 `edge://extensions`）并开启右上角「开发者模式」。
2. 点击「加载解压缩的扩展」，选择本仓库的 `extension/` 目录。
3. **必须完成配对**：在扩展详情中打开「扩展程序选项」（`options.html`），从工作台 **预设与规则 → 扩展配对** 复制端口与共享密钥填入并点击「保存」（可点击「测试连接」验证）。**未配对时扩展不会执行任何拦截**。
4. Safari 用户无需安装扩展，原生宿主会自动通过 AppleScript 检查并拦截标签页；若系统拒绝「自动化」权限，宿主会弹窗提示前往系统设置授权。

### 5. 可选：macOS 系统勿扰快捷指令联动

在系统「快捷指令」App 中新建名为 **`专注免打扰`**（需与规则设置中的名称一致）的快捷指令并添加「设定专注模式」动作，发起专注时即可弹窗一键联动系统勿扰。

---

## 四、 验证与测试

```bash
# 后端 Python 语法检查与核心状态机 / HTTP / 压缩 / 航旅单元测试
python3 -m py_compile backend/*.py
python3 -m unittest backend/tests/test_workbench.py -v

# 前端、扩展与策略一致性脚本语法检查
node --check web/*.js web/js/*.js extension/*.js backend/tests/policy_parity.js

# 编译原生 macOS Swift 宿主
bash ./build_app.sh
```

> **开发注意**：跑端到端或自动化验证时，请使用临时目录与独立端口（如 `18439`）启动 `WorkbenchServer(db_path=..., config_path=...)`，避免覆盖 `data/config.json` 与 `data/workbench.db`。
