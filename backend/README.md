# Backend 模块指南

`backend/` 使用 Python 3.10+ 标准库实现（零第三方依赖），负责 HTTP 接口服务、三态状态机调度、规则匹配、SQLite 存储与冷热分层压缩。状态机转换规则与严格锁不变量详见 [../docs/STATE_MACHINE.md](../docs/STATE_MACHINE.md)。

---

## 一、 模块职责拆分

| 文件 | 行数规模 | 核心职责 |
| :--- | :--- | :--- |
| `server.py` | HTTP 路由入口 | `ThreadingHTTPServer`、`_Routes` 路由表分发、`X-Workbench-Secret` 接口鉴权与页面密钥注入 |
| `state_machine.py` | 状态机核心 | `WorkbenchEngine`：线程安全的 `rest / focus / play` 切换、`tick` 推进、HID Idle、遥测时长钳位与在途航旅控制 |
| `quota.py` | 额度与严格锁校验 | `compute_play_quota()` 额度数学计算、`validate_strict_config_update()` 防规则退让校验 |
| `telemetry.py` | 遥测批处理缓冲 | `TelemetryTracker`：15 秒批量聚合并刷盘应用/域名耗时、单次上报上限（60s）、屏蔽通知与扩展心跳检测（180s 超时） |
| `engine_snapshots.py` | 状态快照组装 | 构建 `/api/policy` 与 `/api/status` 响应快照字典 |
| `storage.py` | SQLite 核心 CRUD | `Database` 连接管理、任务/会话/轻量行程（`active_trip_state` + `trip_history`）与 OSRM 缓存 |
| `db_schema.py` | 表结构、密钥与配置 | `SCHEMA_SQL`（含 `wal_autocheckpoint=200`）、`load_or_create_secret()`（`0600`）、旧表迁移与 `config.json` 原子写入 |
| `storage_analytics.py` | 聚合与周账本查询 | `DatabaseAnalyticsMixin`：每日统计、有效专注连胜天数、24h 泳道图、护照里程与本周账本 |
| `compaction.py` | 冷热分级压缩 | `checkpoint_wal`、30 天温数据碎片合并/事件清理、180 天冷月度汇总、`VACUUM` 与库体积分析 |
| `history_service.py` | 历史控制台与图鉴 | 时间轴趋势、分页日志检索、分时段耗时榜、21 中国+10 全球枢纽图鉴与 JSON 全量导出 |
| `transport.py` | 真实交通引擎 | 航班时刻表、大圆航线、OSM 高铁切片、OSRM/离线高速路由与 `resolve_trip_geometry()` |
| `geo_utils.py` | 几何算法 | `haversine_km`、`great_circle_points`、非递归 Douglas-Peucker 抽稀、折线按公里切片与投影 |
| `transport_catalog.py` | 交通目录数据 | 内置国内/国际机场、高铁站与车次、高速节点城市、干线走廊与地标 |
| `policy.py` | 权限规则判定 | 应用/域名通配符及子域名匹配，独立评估应用白黑名单与网页白黑名单 |
| `reports.py` | 报告与系统联动 | `format_weekly_markdown` 周账本渲染、`trigger_macos_dnd` 调用 `shortcuts` CLI |
| `defaults.py` | 默认配置与预设 | 默认应用组、黑白名单与 `quotas` / `retention` 参数 |

---

## 二、 存储与写放大优化说明

- **表结构要点**：
  - `active_trip_state`（单行 `id = 1`）：只存 `route_id`、当前进度与关键元信息，**不落库几何数组**。
  - `trip_history`：仅在行程 100% 抵达后写入一行抵达凭证（无大体积轨迹点）。
  - `highway_cache`：按 LRU（`last_used_at`）保留上限条数（默认 100 条），避免 OSRM 高速几何无限膨胀。
- **批处理与压缩策略**：
  - `FLUSH_INTERVAL_SEC = 15.0`：常规遥测、会话秒数与在途进度每 15 秒合并提交一次；状态切换或违规拦截立刻刷盘；配合 `PRAGMA wal_autocheckpoint=200` 抑制长会话下的 `-wal` 体积增长。
  - **温层（默认 > 30 天）**：清理常规噪声事件，同日同类型空白碎片 `rest` 会话合并；**冷层（默认 > 180 天）**：聚合进 `archive_monthly_summary` 与 `archive_monthly_usage` 并清理原始明细，保留永久月度与护照汇总。

---

## 三、 接口鉴权与主要 HTTP API

> 所有 `/api/*` 接口均校验请求头 `X-Workbench-Secret`（与 `data/.workbench-secret` 一致，可通过环境变量 `WORKBENCH_SECRET` 覆盖）；访问 `/`、`/index.html`、`/blocked.html` 时服务端自动注入 `window.LW_SECRET`。扩展侧 `extension/policy.js` 与后端 `backend/policy.py` 通过 `backend/tests/policy_parity.js` 做 720 组自动化一致性回归。

| Method & Path | 说明 |
| :--- | :--- |
| `GET /api/health` | 健康检查与扩展目录路径 |
| `GET /api/status` | 获取全量驾驶舱状态（KPI、任务、配额、护照、枢纽图鉴、今日泳道） |
| `GET /api/policy` | 原生宿主与扩展 1s 轮询策略载荷（含置顶、黑白名单、弹窗队列） |
| `GET /api/evaluate-url?url=...` / `/api/evaluate-app?app=...` | 实时访问权限评估 |
| `POST /api/mode/focus` / `play` / `rest` / `rest-free` / `work-idle` / `resume-idle` | 状态切换 |
| `POST /api/emergency-pass` | 严格锁模式下填写理由申请临时紧急通行 |
| `POST /api/idle` / `POST /api/telemetry` | HID Idle 状态与软件/网页耗时上报 |
| `POST /api/sessions/<id>/reflection` | 写入专注完成后的成果打卡备注 |
| `GET /api/history/overview` / `logs` / `usage` / `swimlane` / `atlas` / `export` | 历史查询、泳道图、枢纽图鉴与 JSON 导出 |
| `POST /api/storage/compact` | 保存冷热策略并立即执行压缩与 WAL 截断 |
| `GET /api/reports/weekly` / `POST /api/reports/export-weekly` | 查看与导出本周 Markdown 账本 |
