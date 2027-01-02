# 组成、构建和测试

## 额度转交实现与检查

单聊暂停状态保存在数据目录的 `limit-recovery.json`。Windows 的 `LimitRecovery.cs` 和 Linux 的 `limit_recovery.py` 复用空对话替换流程。额度用尽时立即刷新本工具读数，限时约 5 秒保存检查点，并要求接手的 AI 先看检查点和 `git diff`。Linux 单独保留最近 25 个自动创建的 `limit-` 检查点。

候选工具就绪后，收到思考、工具调用、普通正文或审批请求即可接手。会话编号和状态事件只更新计时。连续 90 秒无事件或接手前失败时，保留原对话并隐藏失败候选。替身测试将等待时间设为 600 毫秒，覆盖首步审批、分片额度提示、停止、关闭、额度刷新和重置后继续。

Windows 运行 `python tests/limit_check.py`，另跑 `python tests/limit_check.py git`。Linux 在 `agent-linux` 下运行 `python -m unittest test_limit_recovery`。从无 `.git` 的快照测试时，用 `LIMIT_TEST_REPO` 指定可在本地克隆的 Git 样本。中转检查见 `relay/test_relay.py`。构建总控台后运行 `python tests/limit_ui_check.py <Chrome路径> <截图目录>`，检查 390 和 1280 像素下的状态、操作与旧端兼容。

`test_limit_recovery.FolderCleanupChecks` 覆盖替身进程在清理期间写入临时目录的情况。测试按路径删除目录，避免 Python 3.9 的 `TemporaryDirectory.cleanup()` 首次失败后跳过实际删除。仅当目录非空时每隔 20 毫秒重试，最多尝试 25 次，持续失败或遇到其他错误时直接报错。

## 总控台与长对话

总控台的 `runtime/threads.ts` 按快照整理会话，首次搜索时建立索引。`SearchResults.tsx` 只渲染可见结果和相邻行，`PagedGrid.tsx` 负责卡片分页。`useModal.ts` 管理对话框焦点，`useAutomations.ts` 分别处理任务列表的加载、重试和断线恢复。

`useConversation.ts` 通过 `rpcTransport.ts` 接收实时消息，向前翻页时按序号衔接历史和实时记录。`VirtualTimeline.tsx` 在插入旧记录时保留阅读位置。手机经典对话页的 `web/chat/find.js` 查找已加载的消息和工具输出，Android 工作台由 `AggregateSessions.BoardIndex` 处理跨字段搜索和排序。

修改总控台后，运行 `npm --prefix web-app run typecheck` 和 `npm --prefix web-app run build`，同步提交 `web/console/` 的入口和构建文件（构建自动清理旧的哈希资源）。用 `python tests/console_scale_check.py <chrome.exe> <输出目录>` 检查大列表、键盘导航、窄屏工具栏与工作台布局，用 `python tests/console_history_check.py <chrome.exe>` 检查实时连接下的历史翻页、滚动位置、并发消息和待确认操作，用 `python tests/console_ux_check.py <chrome.exe>` 检查侧栏搜索筛选提示、下拉无障碍与筛选、并行看板确认态与待发队列、额度重置提示、长输出目录定位、运行诊断及移动端零溢出。`tests/console_ui_check.py` 配合 Windows 测试程序验证工作台快捷入口、待处理筛选和输入框命令与文件引用。`tests/chat_ui_check.py` 检查手机经典对话页的提问定位、模型名称和输入区宽度。

新建对话时，返回总览保留当前窗口的草稿和选项，取消或创建成功后清空。权限初值取电脑允许的上限，后续上限收紧时同步收紧，放宽时保留原选择。换模型后不支持的思考深度回到默认。额度采集后若已过预计重置时间，该窗口等待下一次采集。已用不足 100% 时保留实际余量，小于 1% 的余量单独标明。

- `python tests/console_new_check.py <chrome.exe> <输出目录>` 使用模拟设备和回执检查表单恢复、权限、设备信息晚到、旁白的项目和追问，以及 Git 刷新后的文件选择。
- `python tests/console_delivery_check.py <chrome.exe> <输出目录>` 检查安全重试的回执和回显顺序、修改过的草稿和附件、两组待发消息的编辑焦点，以及切换面板和设置中的额度。
- `python tests/tool_tabs_check.py <chrome.exe> <输出目录>` 在总控台和手机对话页逐一点击工具名称中央，同时检查文本边界、命中目标和选中状态。4、6、11 个工具各测 360、390、1280 和 1097 × 617（设备像素比 1.75）。
- `node tests/console_quota_check.mjs` 检查余量、重置时间、不同周期并存和候选工具顺序。额度未知的工具排在已知有余量的工具之后，不参与额度用尽后的自动转交。

### 工具可用性与自动派工

Windows 的 `ToolPolicy.cs` 和 Linux 的 `tool_policy.py` 分别由每个电脑端实例持有。发现工具只检查启动文件和 npm 垫片指向的脚本。使用方式保存在数据目录的 `tool-policy.json`。忽略损坏的文件、未知工具和非法值。Linux 的工具列表和协作成员限 Claude Code、Codex、OpenCode、Qoder、Cline、Pi，结构化对话和只读请教限 Claude Code、Codex。

自动候选必须可用且允许自动使用。按有效主额度窗口中的最高已用比例判断，达到 99.5% 就从自动候选中排除。未取得有效读数的工具排在已知有余量的工具之后。用户指定的协作名单可包含仅手动工具，恢复旧任务时保留原指派。更新后接回已打开的对话和删除历史记录直接查找原启动文件。

- `python tests/tool_policy_check.py` 用假启动器统计三段 MCP 对话、目录刷新、自动派工、替补和手动读取的启动次数，并检查重启恢复和损坏的设置。
- 在 `agent-linux` 和 `relay` 目录分别运行 `python -m unittest test_tool_policy test_delegations test_peers test_teams` 和 `python -m unittest test_relay`。
- 构建总控台后运行 `python tests/policy_ui_check.py <chrome.exe> <输出目录>`。两端使用 `web/ui/tool-policy.js` 统一显示状态，检查选中工具、刷新、保存失败和跨设备更新。

## 内嵌页面与终端

锦鲤池塘主题位于 `web/themes/`，仅在选择该主题时加载；上游来源、生命周期和性能限制见该目录的 README。运行 `python tests/pond_ui_check.py <chrome.exe> <输出目录>` 检查终端、对话和设置的主题行为与布局。

复制统一经过 `web/ui/copy.js` 的 `RemoteCopy(text)`，返回是否成功；新页面引入这个文件，不直接调用 `navigator.clipboard`。终端的选中、按键和按住选字在 `web/terminal/terminal-copy.js`。总控台只在失去焦点的控件消失或停用时把焦点还给输入框：点按消息就抢回焦点会清掉选中的文字。

终端交互采用与探针项目实时面板相同的原则：交互时推迟装饰计算，同一帧合并重复状态检查，已建立的增量传输继续复用。`follow()` 合并滚动和输出完成触发的重复检查；终端完成绘制时取消待执行检查，立即更新状态，再复制滚动图层，保证提示行与画面一致。终端输出与输入不做丢弃、缓存替代或按最新值覆盖。性能测量与浏览器触控回归入口为 `python tests/pond_performance_check.py <chrome.exe> <输出目录>`。

Android 构建同时把 `web/` 打进 APK，`EmbeddedPages` 按 `PageAssets` 解析结果提供页面，数据仍走原中转。运行 `python tests/android_pages_check.py --jdk <JDK目录> --apk dist/RemoteCli-Android.apk --output <输出目录>` 核对打包内容与地址边界；给 `pond_ui_check.py` 追加 APK 路径可检查 APK 内页面在公共中转路径下的主题菜单和 App 外观同步。

会话窗口沿用现有主题，手机端保持全宽，宽屏正文居中限宽。输入与发送按钮共用一个容器，送达状态附在对应消息下，正式记录出现后按同文消息的出现次数移除临时气泡；即使发送回执晚于正文、后续轮询返回 `same`，也不保留重复消息。`tests/desktop_ui_check.py` 覆盖即时回显、相同提示词多次发送、回执查询和滚动；`tests/tabs_ui_check.py` 覆盖大量手机空闲会话下的电脑对话排序。

界面参考：[Open WebUI 的排队消息组件](https://github.com/open-webui/open-webui/blob/main/src/lib/components/chat/MessageInput/QueuedMessageItem.svelte)用于比较正文与发送状态的层级；[LibreChat](https://github.com/LibreChat-AI/LibreChat)用于比较聊天产品的信息组织；T3 Code 的手机对话界面用于比较步骤列表、消息下方的复制与时间、文件链接，以及输入框右下角的工具图标（切换模型和转交给其它 AI）。仅借鉴交互原则，不引入其代码、素材或依赖；保留本项目的原生页面、主题和电脑连接操作。

“停止回答”仅在电脑端提供可用的停止通道时显示；Codex 桌面通道还需具有明确的执行轮次。Positron 等编辑器里的 Codex CLI 不显示无效的停止按钮，窗口内说明限制；可安全结束进程时另外显示“结束”，须确认后才关闭整个会话。“停止回答”的进度、结果与失败原因显示在对话窗口内。点击时能力或轮次已过期则先刷新一次，仍不可用时不发送无效请求。Claude Code 钩子的停止请求表示在下一次工具操作前停止，不等同于立即终止正在输出的文字。浏览器回归覆盖实际点击、轮次延迟、停止不可用，以及 Positron CLI 在有无进程结束权限下的操作。

`python tests/terminal_render_check.py <chrome.exe> <输出目录>` 检查纸白/夜航/池塘的 DOM 与 WebGL 渲染。触屏使用稳定的终端容器承接手势，避免 DOM 行被替换后丢失后续触摸。滚动快照以解析修订、选择、视口和行范围判定复用；尺寸、主题、显卡状态变化清空缓存，不按文本相等跳过 ANSI 颜色变化。浅色终端关闭透明绘制，并提高最低对比度以覆盖弱化文字。池塘图片在构建准备阶段生成，同一页面只解码一次，无运行时模拟循环。

[← 回到首页](../README.md)

给想读代码、自己构建或参与修改的人。

Linux 终端和对话模式都在报告锁外执行延迟清理；进程身份使用 `/proc/<pid>/stat` 的第 22 项 `starttime`，不使用会变化的内存大小。`agent-linux/test_agent.py` 覆盖对话对象初始化、清理请求只取一次、PID 复用和进程内存变化。

Android 复用 WebView，但每次打开或重试页面都建立新的 `ConnectionHealth`；离开页面后旧对象失效，延迟返回的网络检查和错误回调不能中断新页面。`tests/android_aggregate_check.py` 运行连接生命周期等 Java 检查，`tests/workbench_ui_check.py` 检查 Activity 中的调用连接。CI 的 Python 3.9、3.11、3.13 测试固定使用 Ubuntu 22.04，避免运行器升级后旧版 Python 无法安装。

## 组成

`web/conversation.js` 为两种对话界面提供阅读位置保持、未变化节点复用、文字选择保护和按对话保存的页面会话草稿。传输和工具控制仍由各自模块负责。`web/terminal/bridge.js` 向对话页报告排队、重试、提交、拒绝或超时未知状态；提交回执只清除匹配的旧草稿，不覆盖后续输入。中转排队回执不表示电脑或工具已收到，正式消息按 `op` 回显后合并。页面恢复后保留未确认消息，但不自动重新提交。

主题颜色以 `web/terminal/skins.js` 为来源，修改后运行 `node tools/sync_palettes.js` 生成 Android 的 `Palettes.java`。`node tools/sync_palettes.js --check` 核对两端一致，CI 同样运行此检查。Android 原生控件和内嵌页面继续使用各自的渲染方式。

对话交互检查使用 `tests/chat_ui_check.py`，覆盖成功步骤展开、发送回执、草稿刷新、文字选择及 320、390、430、1440 像素布局；`tests/bridge_check.js` 验证重连沿用原操作编号，且重试不会被显示为明确拒绝。

```
手机 App  ──HTTP(S)──▶  中转 relay（电脑上自带，或你自己的服务器）  ◀──HTTP(S)──  电脑端程序（运行终端）
```

| 目录 | 内容 |
| --- | --- |
| `agent-windows/` | 电脑端：`RemoteCliApp.cs`（窗口、托盘、连接方式）、`RemoteCliAgent.cs`（终端与对话扫描）、`ProcessText.cs`（代理对与 UTF-8 字节安全截断、头尾折叠、ANSI/进度条归一化、混排编码逐行解码、只读 Git 加固与进程树清理）、`WorkspaceSnapshot.cs`（带耗时熔断的 `<=1.5 KB` 只读工作区快照，供协作与只读请教首轮注入）、`Tools.cs`（各 AI 工具的统一适配：启动参数、记录文件、占用与接管、删除、结构化对话驱动、闲置唤醒；每个工具一个类，加工具时在这里加一个类；OMP 通过 `omp acp` 接入）、`SessionLocks.cs`（Windows 锁文件探测、Restart Manager 进程归属核验与双检接管，供 Codex 和 Antigravity 共用）、`Transcripts.cs`（Claude Code、Codex、Antigravity 已保存记录的解析、标题提取与完成轮次识别）、`Chats.cs` / `AcpChat.cs`（`Chat`、`JsonRpcChat` 及各工具结构化对话驱动）、`Relays.cs`（公共中转清单和保存的中转）、`Remote.cs`（手机可以向电脑端程序本身提出的要求：读取和更改几项设置、切换连接线路）、`Controls.cs`（外观和控件）、`QrCode.cs`、`Setup.cs`（安装程序）。C#，用 Windows 自带的编译器构建 |
| `agent-linux/` | Linux 电脑端：`agent.py`（终端、对话扫描、查看文件），一个文件，只用 Python 标准库；`install.sh` 一条命令装好中转和电脑端；`remote-cli-agent.service` 是 systemd 用户服务 |
| `relay/` | 中转：`server.py`（登录、HTTP，以及公共中转里每台电脑各自的空间）、`relay.py`（终端状态与输出的转发：一台电脑一个 `Relay` 对象）。只用 Python 标准库；`install.sh` 把它装成服务器上的系统服务 |
| `android/` | 安卓 App：`MainActivity`（各界面之间的跳转、扫码回调、语音识别）、`Tabs`（底部四个栏目，与电脑页面的底栏同样的图标和尺寸）、`Workbench`（“任务”和“项目”两页）、`AppPages`（“协作”和“我的”两页）、`Kit`（配色和界面部件）、`AggregateSessions`（任务分组与排序，不依赖 Android，可单独检查） |
| `web/` | App 里一台电脑的列表页和终端页（xterm.js），同时随 App 和电脑端打包。App 使用 APK 内的页面，浏览器使用中转提供的页面。列表页由 `app.js` 提供公共部分，各部分是登记到它上面的模块：`begin.js`（新建对话）、`together.js`（协作）、`me.js`（我的） |
| `tools/` | `package_windows.py`（安装程序）、`window_pictures.py`（文档里的电脑端截图）、`readme_pictures.py`（README 里的手机页面截图和带说明的图：用真实页面和编造的示例对话截图，再把 `docs/images/src/` 里的各页画成图）、`relay_list.py`（生成公共中转清单里不以明文出现的条目） |
| `docs/PROTOCOL.md` | 三方之间的接口，想写别的客户端或别的系统的电脑端看这里 |

电脑和手机都只向中转发起请求，电脑不需要公网地址或端口映射。

## 自己构建

应用图标由 `tools/build_icons.py` 的 32 像素原图和 16 像素简化图生成。装有 Pillow 的开发环境可运行 `python tools/build_icons.py --preview .build/icon-preview` 更新 Android、iOS、Windows 和内嵌页面资源，并查看手机启动器裁切和 Windows 小尺寸预览。运行 `python tests/icon_assets_check.py` 检查各端图标和 Android 裁切安全区。协作、图标和连接方式的[回归检查入口](../.agents/skills/remote-ai-checks/SKILL.md)按改动范围列出。

「像素山谷」在首次启动时启用一次。各端分别记录迁移状态，嵌入 App 的页面优先读取原生偏好。运行 `python tests/windows_theme_check.py agent-windows/bin` 检查 Windows 升级和重启后的实际配色，`tests/console_scale_check.py` 检查总控台的旧主题迁移和后续选择。

```powershell
# 电脑端（两个 exe），只需要 Windows 自带的 .NET Framework 4.x
powershell -ExecutionPolicy Bypass -File agent-windows\build.ps1

# 安装程序：会从 python.org 下载官方的嵌入式 Python 并核对哈希
python tools\package_windows.py

# 安卓：需要 JDK 11+ 和 Android SDK（build-tools 36.0.0、platforms/android-36），不需要 Gradle
powershell -ExecutionPolicy Bypass -File android\build.ps1 -Jdk <JDK 目录> -Sdk <SDK 目录>
```

安卓构建默认要求已有签名密钥；用 `-SecretDir <密钥目录>` 指定包含 `signing.p12` 和 `signing-password.txt` 的目录。只有首次创建独立应用签名时才传 `-CreateSigningKey`，默认目录为仓库之外的 `~/.remote-cli-signing`。正式发版必须与上一版 APK 比对证书，不能用新密钥替代已有发布密钥。

### 正式版与预发布

新版本默认直接发布为 GitHub 正式版。核对远端标签指向已验收的提交后，用 `gh release create` 上传 Windows 安装包、Android APK 与 iOS IPA（`.github/workflows/ios-build.yml` 在 `macos-15` 上构建），并指定 `--verify-tag --latest`。发布后核对附件及其摘要。仅在明确需要预发布验证时使用 `--prerelease --latest=false`，验收通过后可用 `gh release edit vX.Y.Z --prerelease=false --latest` 晋升为正式版。

CI 的 `Windows session behavior` 作业在 Windows 上编译并运行会话归属、活动状态、操作能力和历史去重测试；Android 的界面源文件检查不依赖 Windows 实现中的具体调用文本。

Windows 扫描外部对话时，对缓存未命中的进程只发起一次 WMI 查询，超过 200 个时读取全部进程，再按请求的进程 ID 筛选。核对启动时间后，按进程 ID 和启动时间缓存返回的命令行（包括空值），查询失败或未返回对应记录的进程在下次扫描时重试。

```powershell
# 测试
python -m unittest discover -s relay -p "test_*.py"
python3 -m unittest discover -s agent-linux -p "test_*.py"   # Linux 电脑端，在 Linux 上运行：真实中转、真实终端，Claude Code 用替身程序
python tests\e2e_windows.py
node tests\bridge_check.js                                # 传输选择、连接状态、延迟测量、连续输入和断线重试
node tests\terminal_scroll_check.js                       # 拖动、惯性、起滑不跳动、画面跟随手指（两侧都有内容、网络停顿时的跟随、滑到列表尽头不漂移）、固定行的识别、只在终端重画时复制画面、滑动图层中途丢失时退回按行滚动、Codex 普通/全屏模式、Claude Code 的滚轮配速、鼠标编码、回到最新和程序自己的回到末尾提示的识别、提示所在行由上面的内容补上
# 终端从按下位置累计纵向位移。短按应立即停住惯性滚动，已在途的画面校正结束后再比较像素位置。静止长按 480 毫秒会释放滚动层并打开可选文字。移动达到 6 像素会取消选字计时。
python tests\fullscreen_check.py <chrome.exe>             # 占满屏幕的程序：触摸拖动逐行滚动；滑动时屏幕截图与静止时的终端画面逐像素比对（每一行都在应在的位置，没有遮挡），移动图层时不重画；手机给不出滑动图层、图层中途丢失或复制画面过慢时退回按行滚动；手指点“回到最新”回到末尾，程序自己在画面上给出回到末尾的提示时（Claude Code 的 Jump to bottom）上面的内容下移一行盖住它，不留空行，没有滑动图层时才只盖住这一行，按钮按程序的方式回去；长时间运行后重新打开只读最近的输出且画面完整。真实的中转和电脑端，Codex 用替身程序；屏幕密度按手机取 2.625（`RCLI_TEST_DENSITY` 可改）；读截图需要 Pillow
python tests\phone_line_check.py [chrome.exe [输出文件夹]]  # 手机切换隧道、局域网和中转；验证到达确认、超时回退及旧进程退出。局域网使用系统分配的回环端口，隧道由测试程序模拟。带浏览器时还验证页面点按。先运行 tools\package_windows.py
python tests\copy_ui_check.py <chrome.exe> <输出文件夹>    # 复制：总控台的消息、代码、命令和输出，经 App、浏览器接口和普通 http 三种途径；引用；终端的选中、Ctrl+C、使用鼠标的程序、按住选字和 OSC 52
node tests\session_state_check.js                         # 运行中的会话与保留的写入锁分开显示
python tests\android_aggregate_check.py --jdk <JDK 目录>  # 工作台的分组、排序、状态和刷新判定；按“等你确认、正在运行、已打开、置顶记录、最近”分段、搜索、按工具和运行位置筛选、未加入项目的对话
python tests\ui_reference_check.py <chrome.exe> <输出文件夹>    # 像素主题与参考页的测量值比对：底色层次、描边、圆角、投影、字体、底纹、图标；只剩配色的页面必须不通过
python tests\workbench_ui_check.py                         # 工作台默认折叠、最近两条和标题可读性
python tests\android_update_check.py                      # App 更新器关闭安装流的顺序
python tests\native_owner_check.py                        # 临时进程验证归属，不操作真实 Codex 会话
python tests\claude_owners_check.py                       # 同一 Claude 对话多进程：编辑器忙碌状态、手机终端并存、进程退出和单进程回归；使用隔离记录和临时进程
python tests\relay_check.py                               # 电脑端对自有中转的判断：密码对、密码错、地址不是中转、端口不通
python tests\in_use_check.py                              # 把手机消息送进闲置对话：交给 Claude Code 转达会话的内容，是否送达按它的工具的回答判断（只说不做的会话要重来），只唤醒对话的消息不带用户的话，交给 Codex 程序的参数原样不变；文件夹由什么在用（终端、桌面版、编辑器；按对话文件里的记载或占着它的程序判断，桌面版没开时可以不列只有它用过的）；电脑上哪些对话算“正在使用”（在执行或等确认、命令行窗口、最近十分钟用过；桌面应用占着但闲置的不算），以及找到新版本后怎么处理（手机发起的直接装，窗口里点按钮当场询问；程序自己只在“自动检查更新”打开时才检查，查到只提示、不安装）；删除对话时文件整个移走而不销毁；窗口里添加的项目由窗口改名和移除
python tests\marks_check.py                               # 对话的置顶和隐藏标记：按工具和对话记在电脑端数据目录里，重启后仍在，文件损坏时不影响使用，数量超限时最早的让位
python tests\inbox_check.py <chrome.exe> [输出文件夹]      # 手机首页：按“等你确认、置顶记录、正在运行、已打开、最近”分段，未加入项目的对话带文件夹名列出；按工具和运行位置筛选；搜索全部对话、终端和项目；长按（手指按住和鼠标右键）出菜单且不会误开对话；置顶、隐藏、在项目里找回；未加入项目的对话直接在手机上接过来（终端开在它原来的文件夹里，不建项目），以及把文件夹加为项目；电脑上开着的对话点开是对话窗口（没有选项和说明文字，发的话显示在窗口里，闲置的 Claude Code 对话先唤醒再由它的钩子交给它）；添加项目时列出有对话的文件夹、标注由什么在用并可搜索；长按项目改名和移除，长按历史对话删除（Claude Code 的移走，Codex 的归档）。带输出文件夹时顺带生成说明里的 look.png。真实的中转和电脑端，工具的对话用 tests\made_up.py 编造，不读取也不启动本机真实的工具
python tests\offered_check.py [输出文件夹]                # 电脑端窗口“项目”页的“终端项目”“应用项目”：列出有对话但还不是项目的文件夹（按终端、桌面版、编辑器归类，较早版本 Codex 写的对话文件也能认出），以及全部添加；对话是编造的，窗口在屏幕外。先运行 tools\package_windows.py
python tests\side_status_check.py                         # 电脑端窗口左下角：手机访问状态下面列出已连接的工具（Claude Code、Codex），只列状态良好的；工具的配置用临时文件夹代替，并核对本机真实配置没有变化；先运行 tools\package_windows.py
python tests\own_mode_check.py                            # “我的中转”页签：点开不断线，检查不通过不切换也不保存并说明原因，通过才保存并切换，之后记得它；先运行 tools\package_windows.py
python tests\public_mode_check.py                         # “公共中转”页签：不用配置就列出，选中后自动申请自己的空间，不显示地址和密码；空间被清理后重新申请；电脑端在空间里开终端，别的空间看不到
python tests\work_check.py                                # 工作统计、定时提问和接力：用编造的 Claude Code 与 Codex 记录逐项核对提问数、工作时长、首次响应和 token，按工具、项目、时段的汇总；定时提问的三种重复方式、到期只问一次、重启后仍在；接力按次数触发
python tests\robots_check.py                              # 自动任务（Robots.cs、Timing.cs）：到点、补做、跳过、同时执行的上限、没有新情况、停止、接着同一段对话、重启后的记录
python tests\robots_e2e_check.py [RemoteCliAgent.exe 所在文件夹]    # 自动任务走真实中转和刚构建的 Windows 电脑端，工具由替身扮演：手动和到点执行，经派工通道指挥另一个 AI 并收回结果，等确认时停止，重启电脑端
python tests\robots_ui_check.py <chrome.exe> <输出文件夹>   # 手机“协作”页的自动任务：从示例新建、选 AI 与项目、执行记录、立即执行和停止、启停、删除，三种宽度
python tests\tabs_ui_check.py <chrome.exe> <输出文件夹>     # 手机页面底部的四个栏目：各显示自己的内容，320、390、430 三种宽度下没有内容被底栏挡住；在“协作”里添加、修改、删除接力和定时提问，交接对话，同时提问；“我的”里的统计切换时间范围和指标；较早版本的电脑端给出说明。真实页面和真实中转，电脑由 tools\readme_pictures.py 里的替身扮演
python tests\console_ui_check.py <chrome.exe> <输出文件夹> [RemoteCliAgent.exe 所在文件夹]    # 电脑总控台：真实中转和刚构建的 Windows 电脑端，编造的工具记录和替身工具；核对看板和历史回复的 Markdown 格式、中文引号旁的加粗、嵌套列表和代码块。对话按项目只列一次，右键菜单写明不可用的原因，历史对话发消息后以对话继续，对话与终端界面往返后仍是同一会话，交接、新建对话的项目选择和分支菜单不被遮挡，文件改动在中间显示，窄窗口布局
node tests\team_defaults_check.mjs   # 页面推荐的模型：Claude Code 取电脑标记的 Opus 或列出的最新 Opus，保存过的选择不变，其他工具不受影响
python tests\begin_ui_check.py <chrome.exe> <输出文件夹>    # 新建对话：项目页和“任务”的表单是一个列表，能以对话方式运行的 AI 一点即开对话，命令行一点即开终端，上次选的保留；不支持对话的电脑列出桌面版（交出第一句话，电脑上发出后自动进入那段对话）和各工具的终端，没有桌面应用时只有终端；添加项目后直接进入；App 里底栏的四个栏目都交给 App，App 打开的表单和对话窗口离开后回到 App 的列表，较早版本的 App 只接管“协作”和“我的”。真实页面和真实中转，电脑由 tools\readme_pictures.py 里的替身扮演
python tests\notice_check.py                              # 钩子把工具留给手机时电脑屏幕右下角的说明：Codex 的确认请求、等手机消息的停止；没有留住时不显示
python tests\reach_check.py                               # 电脑上开着的对话：工具的钩子报告的事件由谁回答、何时交给手机，手机的消息怎样送达，以及写入工具配置的条目（用虚构的事件和临时文件夹；先构建电脑端）
python tests\reach_e2e_check.py [chrome.exe [输出文件夹]]  # 同一件事经真实的中转、电脑端和钩子程序走一遍：列表、确认、发消息，以及列表页上的卡片（虚构的 Codex 目录和事件）；对话的置顶和隐藏由电脑端记住；未加入项目的对话被列出、查看、发消息，文件夹加为项目后归入该项目
python tests\fresh_ui_check.py <chrome.exe> <output-dir>     # 做完的工作不算等我拍板：刚完成、标为已读、角标，手机页和总控台
python tests\task_rows_ui_check.py <chrome.exe> <output-dir> # 控制台和手机的子任务归并、检索、跳转和刷新
python -m unittest discover -s agent-linux -p test_task_links.py  # Linux 的任务索引和增量回填
python tests\session_copies_check.py                      # 同一段对话只列一次，用虚构的对话文件
python tests\said_check.py                                # 手机上看到的对话内容：问了什么、答了什么、做了什么，用虚构的对话文件
python tests\empty_switch_check.py                         # 假工具验证未编号、启动失败重试、思考深度、扫描前交接权限、并发替换、重启与回执重投
python tests\chat_check.py <电脑端程序所在文件夹> slow       # 新工具握手延迟 10 秒，检查另一终端的消息与停止回执，以及原对话收到消息后拒绝替换
python tests\chat_check.py <电脑端程序所在文件夹> resume-image  # Claude 恢复历史时暂缓读取首张图片，检查并行对话、写入确认、消息顺序和重复投递
python tests\chat_check.py <电脑端程序所在文件夹> resume-image close  # 图片写入期间关闭对话
python tests\chat_check.py <电脑端程序所在文件夹> resume-image exit   # 图片写入期间 Claude 退出
node --test tests\chat_switch_check.js                     # 旧中转握手、确认面板、超时恢复、截断事件、手机附件去重和发送互斥
python tests\console_ui_check.py <chrome.exe> <输出目录> <电脑端程序所在文件夹> restore   # 过滤非法或重复附件路径，最多恢复四项
python tests\console_ui_check.py <chrome.exe> <输出目录> <电脑端程序所在文件夹> phone     # 手机上从 Agy 切换到 Codex Astra，再调整思考深度并发送带附件的草稿
python tests\console_ui_check.py <chrome.exe> <输出目录> <电脑端程序所在文件夹> console   # 总控台同一流程。两种页面均可在末尾追加旧版中转 server.py 路径，检查先开后关的兼容流程
python tests\chat_check.py [电脑端程序所在文件夹]            # 手机上的对话（Chats.cs）：经真实的中转和电脑端，两个工具各一遍：带第一句话新建、手机编号随原话返回、回答分段到达、执行前的确认和回答、执行中停止、拒绝、结束；带历史继续保存过的对话。工具是按两者协议说话的替身（tests\chat_standin.py），对话目录是编造的
python tests\consultations_check.py [full]                   # 请教其他 AI 超过一次调用的等待上限：对方不被打断，回答可续取、可分页；放弃、取消、停止、关闭和失败时的清理。full 用正式的 168 秒上限，约 200 秒
python tests\agy_consult_live.py [real]                    # 真实 Antigravity CLI 发起超过 180 秒的请教并取回回答；real 时由真实 Claude Code 作答，会消耗账号额度，不在 CI 中运行
python tests\followup_check.py                            # 隔离的 Codex 和 Claude 驱动，控制停止、启动和完成回执的顺序，检查运行中补充、重复停止、合并消息编号及迟到的完成事件
python tests\console_followup_check.py <chrome.exe> <截图目录>  # 总控台运行中补充、停止并发送、停止拒绝、编辑与自动合并、浏览器冷启动和终端更换后的恢复
python tests\chat_ui_check.py <chrome.exe> <输出文件夹>   # 对话页：边写边显示、步骤和实时输出、确认按钮、发消息、停止、继续、结束后再打开；终端页把对话交给对话页；“应用”一点即开始、长按改在桌面应用打开；历史对话按所选方式继续。真实中转，电脑由测试扮演；截图 chat-ask.png、chat-busy.png（即 docs\images\chat.png）、chat-done.png、chat-dark.png、chat-switch.png（切换模型与转交）
python tests\look_check.py                                # 先看对话再接手、票据登录、手机和电脑共用一个终端；真实的中转和电脑端
python tests\tunnel_check.py --local                      # 直连回显延迟
python tests\tunnel_download_check.py --bash <bash路径>    # 四种 Linux 架构及 Windows 下载校验：正确文件通过、损坏文件拒绝、临时文件清理；Windows 上需 Git Bash
python tests\tunnel_check.py <cloudflared.exe> --protocol http2  # 公网回显延迟
python tests\tunnel_keep_check.py <cloudflared.exe>       # 程序结束后再启动，公网地址不变
python tests\smooth_check.py                           # 历史很长时按键回显和连续输出的间隔
python tests\files_check.py [chrome.exe <输出文件夹>]    # 查看文件：列目录、读文件、不出项目文件夹；带浏览器时给每种查看器截图，并检查右上角面板（排列、隐藏文件开关、返回键关闭；截图 folder-menu.png、file-menu.png）和保存后的面板
python tests\restart_check.py                          # 电脑端和中转重启后，终端在原编号下接回
python tests\move_check.py                             # 电脑端换到另一个中转再换回：终端、名字、画面和已结束的终端都跟着，不留下假的运行中终端
python tests\history_check.py                          # 电脑端保留已交给中转的输出，中转缺少时从缺的地方再给一遍
chrome --headless=new --window-size=1480,520 --screenshot=skins.png tests\skin_code_check.html   # 各外观下代码、diff 和 16 色的显示
python tests\setup_check.py dist\RemoteCli-Setup-x.y.z.exe      # 安装程序，沙盒方式，不碰已有安装
python tests\tools_ui_check.py <chrome.exe> <输出文件夹>   # 六种工具的启动按钮、新工具终端与 Ctrl+P 输入，手机和桌面布局
python tests\menus_ui_check.py <chrome.exe> <输出文件夹>   # 对话页和终端页右上角的底部面板（web/ui/sheet.js、work.js）：分步页面和返回键；把 Codex 对话交给新的 Claude Code（电脑整理的交接内容作为第一句）；按工作日的定时提问的设置和停用；外观、字号；终端菜单。真实中转，电脑由测试扮演；截图 menu-chat.png、menu-handoff.png、menu-schedule-editor.png 即 docs\images 的 menu*.png
python tests\pages_check.py <chrome.exe> <输出文件夹>     # 用本机的中转和电脑端截取列表页和终端页；对话是编造的（tests\made_up.py），不会把本机真实的对话画进图里
java -cp .cache\zxing-core-3.5.3.jar tests\QrDecodeCheck.java <二维码.png> <内容>   # 手机端的二维码识别
```

本轮相关模块：Android `Tabs.java` 画底部四个栏目，`Workbench.java` 提供“任务”和“项目”，`AppPages.java` 提供全局协作和统计，`RouteSelector.java` / `RouteStore.java` / `RouteCoordinator.java` 负责多路由并发选路与本地凭据加密存储；内嵌页面的 `begin.js` 负责新建对话；`web-app/` 为基于 Vite + Preact + TypeScript 的电脑总控台源码（`npm --prefix web-app run build` 输出至 `web/console/`，随 Windows 安装包和 Android APK 一并离线打包）：`runtime/threads.ts` 把电脑报告的终端和对话记录合成“一段对话一项”（对话方式、终端界面、电脑其它窗口、未运行），`runtime/actions.ts` 集中发送、停止、确认、结束、切换显示方式和交接等操作，组件只负责界面；Windows `DesktopConsole.cs` 封装系统 Edge WebView2 原生桌面总控台（`agent-windows/build.ps1` 自动下载并校验固定版本 `Microsoft.Web.WebView2` NuGet 的三个轻量库文件），`GitReview.cs` 与 `Worktrees.cs` 提供两阶段按需 Diff、隐藏 ref 检查点与安全 Worktree 隔离，`RelayLink.cs` / `RouteDiscovery.cs` / `TunnelSupervisor.cs` 提供多路由并发上报与隧道自愈，`LanNetwork.cs` 选择局域网地址并诊断监听状态，`ToolInstaller.cs` 处理用户接受后的可选安装。

新增检查：`python -m unittest relay/test_git_and_rev.py` 验证 `rev` 增量长轮询与 `/api/git` 协议；`python -m unittest relay/test_rpc_v2.py` 验证多路复用 WS RPC v2（`/api/rpc/ws`）、48 KiB 代理对安全分片、50ms 合并与背压、`CommandOutputHub` 按需流、10 域分页 `SidebarFeed` 与 E2EE v2 0-RTT 请求头校验；`node --test packages/contracts/tests/contracts.test.ts packages/client-runtime/tests/runtime.test.ts` 验证共享协议契约、WebCrypto X25519+HKDF+AES-256-GCM 双向加密与防降级锁存、`ConnectionSupervisor` 前台 150ms 双通道竞速、`SidebarFeedClient` 原子引用保持、`ThreeTierStreamStore` 三层流隔离与 `CrossTabDraftStore` 三路草稿合并；`python tests/transfer_budget_check.py` 校验 `packages/contracts` 传输预算与单点能力表；`python tests/v2_backend_check.py` 验证 `LimitRecovery`（配额恢复与跨工具切轨）、`CheckpointSafety`（共享写者与不支持回滚会话防护）、`BotMemory`（静默遗忘账本自愈）与 `GitReview` 的 `turn` 作用域对比；`python tests/v2_core_check.py` 验证 `agent-linux/pty_host.py`（`pty-bridge-v1` 4 MiB UTF-8 安全回放缓冲、`CMD_FENCED_WRITE` 单调栅栏与零停机 `CMD_HANDOVER`）、`tools/rcli.py`（脚本化 WS RPC v2 CLI）及公共空间 `/c/<id>/` 锁存后的 E2EE 防降级（426）；`python tests/client_adapters_check.py` 与 `python -m unittest relay/test_client_adapters.py` 验证 `AcpDialects`/`AcpChat`（7 个 ACP 工具方言、表单问答、环境变量清理、隔离列举）、`PiChat`（Pi JSONL-RPC）、`ProgramStatus`（OSC 7501 扫描与应答）、`WorkspaceTrust`、`TuiAdaptation`、`ForeignSqlite`、`SharedServerPool` 及多工具配额解析；`python tests/git_review_check.py` 验证 Worktree 隔离、安全清理、隐藏 ref 检查点与两阶段 Diff；`python tests/backend_optimizations_check.py` 验证 `ProcessText` 截断/头尾折叠/ANSI 归一化/混排编码解码、`WorkspaceSnapshot` 只读快照、`GitReview` porcelain v2、`Peers` 对 `agy` 的 168 秒预算与 8.6 KB 防溢盘和 `Content-Length` 帧，以及 `Reach` 未关 stdin EOF 的即时响应；`python tests/multi_route_check.py` 验证多路由并发与隧道自愈；`python tests/console_smoke_check.py` 验证 `web/console/` 打包产物、同源 `SAMEORIGIN` 嵌入头与实时中转响应；`python tests/android_aggregate_check.py --jdk <JDK目录>` 包含 `RouteSelectorCheck` 与 `ShellGrantsCheck`（声明式能力描述、热切安全评估与 4 步脱敏连接诊断）；`python tests/lan_tools_check.py` 验证校园网地址、代理虚拟地址、端口诊断和跳过安装，运行时不安装工具；`python tests/idle_backend_check.py` 验证 Windows 后端闲置路径的网卡枚举缓存、`opencode.db`/WAL 增量查询、原生进程筛选与命令行缓存、配额文件缓存、`FileSystemWatcher` 会话目录索引、Antigravity 摘要缓存、LRU 文件头缓存与闲置退避调度，并核对首次快照后 Codex/Antigravity 会话锁按内存判定、`RelayLink.AnyWatching` 对旧中转按有人观看处理，以及无人观看时扫描、工具探测、心跳与主循环的退避间隔；`relay/test_relay.py` 的 `WatchingTests`/`WatchingServerTests` 核对中转的 45 秒观看租约、长连接计数、电脑端自身请求不计入观看，以及观看者到来时只唤醒一次挂起的 `pull`。`tests/in_use_check.py` 同时核对闲置未归项目的对话仍出现在电脑活动列表，且不误算为执行中。

v2 架构模块分布在：`packages/contracts/`（多端共享能力表、11 态注意力优先级、WS RPC v2 帧协议、E2EE v2 逻辑头与防降级、壳能力 `grants`、持久化审查批注格式）、`packages/client-runtime/`（`RpcClientV2`、`E2eeV2Session`、`ConnectionSupervisor`、`SidebarFeedClient`、`MultiHostRegistry`、`WorkingExitGraceTracker`、`CrossTabDraftStore`、`OfflineThreadOutbox`、`ThreeTierStreamStore`）、`relay/rpc_v2.py`、`agent-windows/LimitRecovery.cs` / `CheckpointSafety.cs` / `BotMemory.cs`、`agent-linux/pty_host.py`、`tools/rcli.py`、`remoted/`（零外部依赖纯标准库 Rust v2 工作区：`e2ee-v2`、`pty-host`、`remote-hook`、`remoted-core`），以及移动端 `android/.../ShellGrants.java` 与 `ios/Sources/ConsoleWebView.swift` / `RouteSelector.swift` / `RemoteCliApp.swift`。
