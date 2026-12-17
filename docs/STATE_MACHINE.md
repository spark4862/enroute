# 状态机与前后端同步架构说明

本文档说明 `life-workbench` 的核心状态机流转、不变量约束及前端 1 秒轮询边界，供开发与后续 AI Agent 修改代码时作为事实基准。

## 1. 三态状态机与子状态（`backend/state_machine.py`）

后端 `WorkbenchEngine` 维护线程安全的三态模型（`self.mode`），所有时间推进由 `tick()` 驱动，状态快照由 `engine_snapshots.py` 导出给 `/api/status` 与 `/api/policy`。

| `mode` | `rest_kind` | 窗口置顶 | 权限策略 | 关键计时 / 约束 |
| :--- | :--- | :--- | :--- | :--- |
| `rest` | `free` | 否 | 仅通讯软件 | 默认空闲态；满冷却时间自动清零 `continuous_play_seconds` |
| `rest` | `forced` | 是 | 仅通讯软件 | 用户主动进入的置顶休息；严格锁下不可提前退出 |
| `rest` | `cooldown` | 是 | 仅通讯软件 | 连续娱乐满上限触发；推进 `cooldown_elapsed_seconds`，满后回 `free` |
| `rest` | `idle` | 否 | 仅通讯软件 | HID 无操作或手动「工作暂歇」进入；保留 `paused_before_idle` 快照，且在 `play_locked` 时继续推进冷却 |
| `focus` | `""` | 否 | 按当前专注预设 | 推进在途 `active_trip`、`continuous_work_seconds`；满 `min_focus_unlock_minutes` 解锁冷却 |
| `play` | `""` | 否 | 娱乐预设 | 消耗每日娱乐额度并累加 `continuous_play_seconds`；**不触发 HID Idle** |

## 2. 合法状态转换矩阵与严格锁守卫

```text
                start_focus() / start_quick_focus()
  rest(*) ──────────────────────────────────────────────▶ focus
     ▲  ▲                                                   │  │
     │  │ stop_to_standby() / 到点完成                       │  │ pause_work_to_idle() / HID idle
     │  └───────────────────────────────────────────────────┘  ▼
     │                                                    rest(idle)
     │  start_play() (需未锁且无 strict_mode 拦截)              │
     ├──────────────────────────────▶ play                     │ resume_from_idle()
     │                                 │                       ▼
     └──── 到点 / 连续满上限(cooldown) ──┴───────────────▶ 恢复原状态或回 rest(free/cooldown)
```

### 核心不变量

1. **严格锁（`strict_mode`）单点守卫**：
   - `is_strict_locked()` 为真条件：`strict_mode == True` 且处于 `focus`、`rest(forced)` 或 `rest(cooldown)`。
   - `_strict_leave_error()` 统一拦截以下提前离开路径：
     - `stop_to_standby()`
     - `start_play()`
     - `start_rest(kind="free")`
     - `focus` 期间的 `start_rest(kind="forced")`（同时前端侧边栏 `#btnQuickRest` 在 `focus` 期间禁用）
   - `allow_app_in_current_preset()` 与 `allow_domain_in_current_preset()` 均受 `is_strict_locked()` 与 `mode_scope == "focus"` 保护，严格锁期间不得直接放宽应用或域名白名单。
   - 严格锁期间允许的动作：
     - 从 `focus` 切入 `pause_work_to_idle()`（护眼暂歇，保留航程与剩余时长）。
     - 通过 `request_emergency_pass()` 申请限时紧急通行（不扣娱乐额度，强制记录理由）。
     - 从 `rest(forced/cooldown)` 直接开启 `start_focus()`（正向专注始终放行）。
     - 通过 `update_config()` 强化规则（禁止放宽黑名单或关闭严格锁，由 `quota.py:validate_strict_config_update` 校验）。

2. **5 分钟热身（`is_warmup` / `warmup_upgraded`）生命周期**：
   - 仅在 `start_focus(..., is_warmup=True)` 时置 `is_warmup = True, warmup_upgraded = False`。
   - 在 `_tick_focus()` 中到点时不中断会话，原地置 `is_warmup = False, warmup_upgraded = True`，并将 `planned_seconds` 升级为至少 25 分钟（`max(1500, planned_seconds + 1200)`）。
   - `_open_session()` 只要切入 `mode != "focus"`，自动清零这两个标志。
   - `_snapshot_current_state()`、Idle 恢复与跨午夜 rollover 必须携带并还原这两个标志。

3. **在途航旅（`active_trip`）与专注时长关系**：
   - 定程旅途（`trip_mode == "fixed"`，如航班、高铁、点对点高速）：`_resolve_trip_for_focus()` 会将专注时长向下钳位至行程剩余分钟数（`min(mins, rem_min)`），并在返回 `message` 中提示截断原因。
   - 自由巡航（`trip_mode == "cruise"`）：专注中途非 Idle 结束（未达终点）会自动作废本次巡航记录。
   - 跨多轮接力：只有 `elapsed_seconds >= total_seconds` 才写入 `trip_history` 并计入护照里程；中途更换新旅途会作废旧行程。

4. **多端轮询弹窗、手动暂停与离座返回恢复（`popup` / `paused_before_idle` / `_manual_idle`）**：
   - `GET /api/policy` 会被 macOS 宿主、浏览器扩展与前端同时轮询，`build_policy_payload()` **不得**在首次读取时销毁 `_pending_popup`，而应保留 20 秒 TTL（各端按 `popup.id` 本地去重），并在用户显式切换模式或点击恢复/放弃时清理。
   - 动鼠标退出自动离座 `rest(idle)` 进入 `rest(free)` 时，只要 `paused_before_idle.mode == "focus"`，`can_resume_idle` 保持为真；前端不自动跳离陪伴页，且在陪伴页与驾驶舱顶部同时保留「恢复原专注」入口。
   - 用户手动点击「暂停专注」（`pause_work_to_idle`）会置 `_manual_idle = True`，**不得**被 `report_hid_idle(idle_seconds < 5)` 误判为自动返回并退出，只能由用户显式点击「恢复原专注」或切换其他模式离开。

5. **默认专注题目优先级统一（工作台与 `start_quick_focus()`）**：
   - 未显式输入专注题目时，工作台表单与 `start_quick_focus()` 均优先取待办清单第 1 项未完成任务（`todo_tasks[0]` 并绑定 `task_id`）；若无待办任务，再回退到 `last_focus_meta["title"]`，最后兜底为默认标题。

## 3. 前端 1 秒轮询与状态所有权（`web/`）

`web/app.js` 每 1000ms 拉取 `/api/status` 与 `/api/policy` 并调用 `renderAll(dash)`。为避免轮询与用户交互互相打架，所有界面字段按所有权分为两类：

| 所有权分类 | 典型 DOM / 状态 | 刷新策略 |
| :--- | :--- | :--- |
| **服务端驱动** | 顶部计时器、KPI 卡片、娱乐额度条、陪伴地图进度、拦截日志、正念呼吸决策页上下文（`breathe.js:onRender`）、按钮禁用态（`btnStartPlay` 须同步检查 `strict_locked_now`，`btnQuickRest` 在 `focus` 中禁用） | 每次 `renderAll()` 直接以服务端返回值覆盖 |
| **用户草稿态** | `#presetEditorForm`、`#globalConfigForm`、`#tripGoalInput`、`#focusTitleInput`、`#focusMinutesInput` | **严禁无条件覆盖**。表单必须维护 `dirty` 标记（`rules_editor.js` 的 `presetDirty`/`globalDirty`、`trip_planner.js` 的 `tripGoalDirty`），仅在保存成功、切换对象或行程 ID 变化时同步服务端值 |

### 成对控件单一真相原则

- **专注时长**：`#focusMinutesInput` 与 `.dur-chip[data-target="focus"]` 必须经 `LW.setFocusMinutes()` / `LW.syncFocusDurationChips()` 同步；用户手动改过时长后 `LW.state.userPickedFocusMinutes = true`，点击待办「去专注」不再覆盖。
- **娱乐时长**：`#playMinutesInput` 与 `.dur-chip[data-target="play"]` 必须经 `LW.setPlayMinutes()` / `LW.syncPlayDurationChips()` 同步。
- **接力/载体分段按钮**：`LW.trips.updateTripPreviewUI()` 统一依据 `state.relayMode` 与 `state.vehicleType` 同步 `.seg-btn.active`，避免 `app.js` 修改状态后按钮高亮滞后。

## 4. 跨端策略对齐清单

| 层级 | 文件 | 职责与对齐要求 |
| :--- | :--- | :--- |
| Python 后端 | `backend/policy.py` | 规则唯一事实来源（应用/域名白黑名单、全局黑名单、通讯软件组） |
| 浏览器扩展 | `extension/policy.js` | 必须与 `backend/policy.py` 保持语义一致；改动后运行 `backend/tests/policy_parity.js` |
| macOS 宿主 | `macos/AppEnforcement.swift` | 本地应用放行与隐藏/强退；需与三态模型（`rest` / `focus` / `play`）保持一致，改动后执行 `bash ./build_app.sh` |
