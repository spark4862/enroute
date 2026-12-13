# macOS 原生宿主指南 (`macos/`)

原生层使用 AppKit + WebKit + CoreGraphics 编写，不依赖 Xcode 工程文件，通过仓库根目录的 `build_app.sh` 调用 `swiftc` 直接编译所有 `macos/*.swift`。

## 文件说明

| 文件 | 职责 |
| :--- | :--- |
| `main.swift` | 唯一入口与 `AppDelegate`：单实例保证、信号处理、生成/传递 `WORKBENCH_SECRET` 并托管拉起 `backend/server.py`、主窗口、状态栏菜单与 `WKScriptMessageHandler` 桥接 |
| `Models.swift` | 端口与 `ensureWorkbenchSecret`（读写 `data/.workbench-secret` 并封装 `X-Workbench-Secret` 请求头）、系统保护进程白名单（`SYSTEM_PROTECTED_APPS`）、与后端 `/api/policy` 对齐的 `Codable` 模型、通配符匹配与项目定位函数 |
| `Views.swift` | `TitlebarDragView`（覆盖透明标题栏右侧 `40px` 拖拽热区，支持单击移动与双击缩放）与 `CapsuleView`（屏幕右上角迷你悬浮状态胶囊） |
| `AppEnforcement.swift` | `extension AppDelegate`：HID 键鼠空闲时间采样、锁屏/唤醒监听、桌面应用强退/隐藏护栏、休息置顶遇通讯软件自动降回普通层级（`applyKeepFrontLevel`）、1 秒策略同步与 Safari AppleScript 网页兜底拦截（无自动化权限时弹窗提示一次） |

## 窗口融合设计提示

- 主窗口启用 `.fullSizeContentView` + `titlebarAppearsTransparent = true` + `titleVisibility = .hidden`，与 Web 侧边栏融为一体。
- 因为 `WKWebView` 会捕获点击，无法靠 CSS 拖动窗口；`main.swift` 在 `WKWebView` 上方叠加了一层 `x >= 74`、高度 `40px` 的 `TitlebarDragView`，既避开左上角红黄绿系统按钮，又保证界面下方地图平移、滑块和按钮点击完全不受干扰。
