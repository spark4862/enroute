# AGENTS.md — Life Workbench 协作与修改规范

本文件汇总本仓库的硬性不变量与高频避坑规则。修改状态机、前端轮询或跨端策略前，**必须先阅读 [docs/STATE_MACHINE.md](docs/STATE_MACHINE.md)**。

## 1. 核心状态机硬性约束（`backend/state_machine.py`）

- **三态模型**：仅允许 `rest` / `focus` / `play` 三种顶层 `mode`，不得新增顶层模式；休息子状态统一通过 `rest_kind`（`free` / `forced` / `cooldown` / `idle`）表达。
- **严格锁入口一致性**：开启 `strict_mode` 且处于未完成的 `focus`、`rest(forced)` 或 `rest(cooldown)` 时，`stop_to_standby()`、`start_play()`、`start_rest(kind="free")` 与 `focus` 期间的 `start_rest(kind="forced")` **必须**统一调用 `_strict_leave_error()` 拦截，`allow_app_in_current_preset()` 与 `allow_domain_in_current_preset()` **必须**受 `is_strict_locked()` 保护；唯一合法提前暂离路径为 `pause_work_to_idle()`（仅限 `focus`）或 `request_emergency_pass()`（填理由、不扣娱乐额度）。
- **默认专注题目统一**：工作台表单与 `start_quick_focus()` 未显式输入题目时，**必须**优先取待办清单第 1 项未完成任务（`todo_tasks[0]`），无待办时再回退到 `last_focus_meta["title"]`。
- **会话标记清理与恢复**：
  - `_open_session()` 切入非 `focus` 模式时，**必须**归零 `is_warmup` 与 `warmup_upgraded`，防止热身标记跨状态泄漏。
  - `_snapshot_current_state()`、Idle 恢复（`resume_from_idle`）与跨午夜 rollover（`tick`）**必须**同步保存/恢复 `is_warmup` 与 `warmup_upgraded`。
- **定程旅途时长截断**：固定行程（`trip_mode == "fixed"`）若剩余时长小于用户请求的专注分钟数，后端 `_resolve_trip_for_focus()` 会向下截断并在返回 `message` 中明确提示，前端须透传该提示，不得静默改写时长。

## 2. 前端 1 秒轮询与表单所有权（`web/`）

- **不得仅凭 `:focus` 覆盖用户草稿**：`app.js` 每秒执行 `poll() -> renderAll(dash)`。规则编辑器（`rules_editor.js`）和行程项目目标（`trip_planner.js`）属于用户草稿态，**必须**维护 `dirty` 标记（监听 `input`/`change` 置脏，仅在提交成功、切换预设或行程 ID 变更时清脏），禁止在用户失焦后被 1 秒轮询静默清空。
- **成对控件必须走单一 Setter**：输入框与快捷芯片/分段按钮成对出现时，禁止在事件里直接写 `input.value = ...` 而不更新 `.active`：
  - 专注时长：统一调用 `LW.setFocusMinutes()` / `LW.syncFocusDurationChips()`（`state.userPickedFocusMinutes` 保护用户已选时长不被待办估算覆盖）。
  - 娱乐时长：统一调用 `LW.setPlayMinutes()` / `LW.syncPlayDurationChips()`。
  - 接力模式：每次 `updateTripPreviewUI()` 同步 `#relayModeSelector .seg-btn` 与 `#vehicleSelector .seg-btn` 的 `.active`。
- **静态资源缓存版本号**：修改 `web/*.js`、`web/js/*.js` 或 `web/styles/*.css` 后，**必须**同步递增 `web/index.html` 对应的 `?v=` 查询参数。

## 3. 跨端单一事实来源与验证

- **规则源头**：应用与网页放行策略以 `backend/policy.py` 为唯一事实来源。修改匹配逻辑时，**必须**同步检查：
  1. `extension/policy.js`（并用 `backend/tests/policy_parity.js` 做 720 组对齐回归）。
  2. `macos/AppEnforcement.swift` 中的 `isAppAllowed()`（修改 Swift 后须跑 `bash ./build_app.sh`）。
- **提交前最小验证命令**：
  ```bash
  python3 -m py_compile backend/*.py
  # 若本机有 node：
  node --check web/*.js web/js/*.js extension/*.js backend/tests/policy_parity.js
  # macOS 无 node 时可用 JavaScriptCore：
  /System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc -e 'for (const f of ["web/app.js", "web/js/core.js", "web/js/dashboard.js", "web/js/rules_editor.js", "web/js/trip_planner.js"]) { checkSyntax(f); }'
  ```
- **禁止污染运行时数据**：自动化测试必须使用临时目录的 `db_path` 和 `config_path`，不得直接覆写 `data/workbench.db` 或 `data/config.json`。
