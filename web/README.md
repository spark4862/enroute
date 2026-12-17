# Frontend (`web/`) & macOS (`macos/`) 开发指南

## 一、 Web 界面模块 (`web/`)

界面采用原生 Vanilla JS + CSS 设计系统（**Linear / Things 3 极简桌面风格**），无构建工具依赖，由后端 `server.py` 静态托管并携带 `Cache-Control: no-store`。1 秒轮询与表单所有权规范详见 [../docs/STATE_MACHINE.md](../docs/STATE_MACHINE.md)。

### 样式层级（按加载顺序）

| 样式文件 | 职责 |
| :--- | :--- |
| `web/styles/base.css` | 浅色/深色主题变量（`:root`、`html[data-theme="dark"]`）、基础排版、线性图标 `.lw-icon`、卡片、表单控件与按钮 |
| `web/styles/shell.css` | `.app-layout` 桌面双栏容器、左侧导航 `.sidebar`、顶部安全拖拽条 `.workspace-drag-bar`、Bento 指标横条与弹窗 |
| `web/styles/views.css` | 电子登机牌预览、待办池、航旅护照与枢纽图鉴、全画布陪伴地图悬浮玻璃岛、规则页、24h 泳道图及响应式断点 |

### 脚本依赖顺序（`window.LW` 命名空间）

1. `js/core.js` — 全局状态 `LW.state`、线性 SVG 图标库 `LW.icon`、带 `X-Workbench-Secret` 的 API 请求封装、Modal、Toast、Tabs 与主题切换。
2. `js/geo_proj.js` — Web Mercator 投影、WGS-84 ↔ GCJ-02 坐标转换、中国国界判断，以及按需懒加载离线矢量底图 `world_map.js`（约 1.86 MB，仅在关闭在线瓦片或在线瓦片加载失败时才拉取）。
3. `js/tile_layer.js` — 在线瓦片加载、LRU 缓存与失败回退通知（国内段 `amap_vec`/`amap_sat` 自动对齐 GCJ-02；境外段无缝切换 Esri `World_Street_Map` 全球路网与 `World_Imagery` + `World_Boundaries_and_Places` 卫星标注底图）。
4. `js/map_overlay.js` — 画布上的铁路网、路网轨迹、参考城市、枢纽气泡及载具（民航/高铁/公路）矢量绘制。
5. `js/ambient.js` — 纯 Web Audio API 旅途白噪音合成器（客舱巡航 / 高铁铁轨随机轨缝声 / 雨夜高速 / 林间细雨；支持随载具自动切轨、专注自动续播与抵达提示音）。
6. `flight_map.js` — 地图相机（`fit` / `follow` / `manual`、320ms 切换缓动、`follow` 模式 1px 死区缓存）、静态底图离屏缓存、全量坐标哈希与全画布主渲染管线 `renderTransportMap`。
7. `js/trip_planner.js` — 交通目录加载、推荐班次、电子登机牌实时预览同步、接力状态控制。
8. `js/dashboard.js` — 今日工作台 KPI、目标进度环、任务清单、航旅护照、枢纽图鉴与周账本导出弹窗。
9. `js/companion.js` — 陪伴地图悬浮岛 HUD（拆分为 focus/play/rest 三态渲染并做 DOM 脏检查）、动态 `--hud-clearance` 防碰撞高度测量与地图交互绑定。
10. `js/rules_editor.js` — 专注预设编辑、全局严格锁/One Sec/额度配置与扩展配对密钥展示/复制。
11. `js/history.js` — 数据库空间条图、冷热压缩操作、24h 泳道图及随鼠标悬浮 Tooltip、分页日志检索。
12. `app.js` — 主入口：1 秒状态/策略轮询、模式自动切页、抵达盖章仪式与成果打卡弹窗、表单提交。

> **关于拦截页与扩展共享**：决策面板、One Sec 呼吸倒计时、紧急通行与 `http/https` 安全跳回校验统一收敛在 `extension/blocked_core.js`；Web 端（Safari 跳转 `/blocked.html`）通过符号链接 `web/js/blocked_core.js -> ../../extension/blocked_core.js` 共享同一份核心实现，`web/js/blocked_page.js` 与 `extension/blocked.js` 仅作为读取参数与密钥来源的薄外壳（若跨环境打包分发，需注意保留符号链接或复制该文件）。扩展自身由 `extension/background.js`、`policy.js`、`content_heartbeat.js`（仅在可见且获焦期间累计停留秒数）与配对页 `options.html`/`options.js` 组成。
