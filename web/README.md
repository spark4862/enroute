# Frontend (`web/`) & macOS (`macos/`) 开发指南

## 一、 Web 界面模块 (`web/`)

界面采用原生 Vanilla JS + CSS 设计系统（**Linear / Things 3 极简桌面风格**），无构建工具依赖，由后端 `server.py` 静态托管并携带 `Cache-Control: no-store`。

### 样式层级（按加载顺序）

| 样式文件 | 职责 |
| :--- | :--- |
| `web/styles/base.css` | 浅色/深色主题变量（`:root`、`html[data-theme="dark"]`）、基础排版、线性图标 `.lw-icon`、卡片、表单控件与按钮 |
| `web/styles/shell.css` | `.app-layout` 桌面双栏容器、左侧导航 `.sidebar`、顶部安全拖拽条 `.workspace-drag-bar`、Bento 指标横条与弹窗 |
| `web/styles/views.css` | 电子登机牌预览、待办池、航旅护照与枢纽图鉴、全画布陪伴地图悬浮玻璃岛、规则页、24h 泳道图及响应式断点 |

### 脚本依赖顺序（`window.LW` 命名空间）

1. `world_map.js` — 离线全球国家与一级行政区矢量边界数据。
2. `js/core.js` — 全局状态 `LW.state`、线性 SVG 图标库 `LW.icon`、API 请求封装、Modal、Toast、Tabs 与主题切换。
3. `js/geo_proj.js` — Web Mercator 投影、WGS-84 ↔ GCJ-02 坐标转换与中国国界范围判断。
4. `js/tile_layer.js` — 在线瓦片加载与 LRU 缓存（国内段 `amap_vec`/`amap_sat` 自动对齐 GCJ-02；境外段无缝切换国际底图）。
5. `js/map_overlay.js` — 画布上的铁路网、路网轨迹、参考城市、枢纽气泡及载具（民航/高铁/公路）矢量绘制。
6. `js/ambient.js` — 纯 Web Audio API 旅途白噪音合成器（客舱巡航 / 高铁铁轨 / 雨夜高速 / 林间细雨）。
7. `flight_map.js` — 地图相机（`fit` / `follow` / `manual`）与全画布主渲染管线 `renderTransportMap`。
8. `js/trip_planner.js` — 交通目录加载、推荐班次、电子登机牌实时预览同步、接力状态控制。
9. `js/dashboard.js` — 今日工作台 KPI、目标进度环、任务清单、航旅护照、枢纽图鉴与周账本导出弹窗。
10. `js/companion.js` — 陪伴地图悬浮岛 HUD、动态 `--hud-clearance` 防碰撞高度测量、地图交互绑定。
11. `js/rules_editor.js` — 专注预设编辑与全局严格锁/One Sec/额度配置。
12. `js/history.js` — 数据库空间条图、冷热压缩操作、24h 泳道图及随鼠标悬浮 Tooltip、分页日志检索。
13. `app.js` — 主入口：1 秒状态/策略轮询、模式自动切页、弹窗分发与表单提交。

> **关于拦截页**：`web/blocked.html` + `js/blocked_page.js` 供 Safari 拦截跳转使用；Chrome MV3 扩展下使用 `extension/blocked.html` + `blocked.js`（受 MV3 `script-src 'self'` 限制独立存放，与前端共享后端接口语义）。
