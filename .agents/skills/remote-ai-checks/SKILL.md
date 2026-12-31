---
name: remote-ai-checks
description: 为 Remote AI 的协作会话、应用图标和局域网或公网隧道改动选择并运行对应的项目回归检查。
---

从仓库根目录执行。先看实际改动和已有测试结果，按受影响的行为选入口。构建与参数见 [开发说明](../../../docs/DEVELOPMENT.md)。同一次构建可以供多项检查复用。

| 改动 | 检查入口与判定 |
| --- | --- |
| 协作成员与终端归属 | `python tests/teams_check.py` 覆盖成员更换和持久化。涉及关闭真实终端时，将新编译的 Windows 程序目录传给 `python tests/teams_e2e_check.py <目录>`，同时检查任务成员关闭、独立会话可用、历史可读。 |
| 派工、分工协作和领队读到的提示 | 先跑 `python tests/delegations_check.py`（选人、排队、续派、送回结果）和 `python tests/lead_check.py`（领队从开始到结束、换领队、重启），Linux 端对应 `agent-linux/test_delegations.py` 与 `test_teams.py`。工具说明或提示文字改动后，用真实工具跑 `python tests/delegations_live.py <领队> <成员> lead`；写审和比稿的提示改动用 `tests/agent_build.py` 的 `compile_check("TeamsLive", …)` 编译 `tests/TeamsLive.cs` 后运行 `TeamsLive.exe review <仓库外的空文件夹> <写手> <审查>`。真实运行消耗各工具额度。 |
| 协作详情页 | `python tests/together_ui_check.py <Chrome路径> <截图目录>`。区分读取失败后的重试和另一设备删除后的退出。 |
| 电脑总控台与对话 / 终端切换 | `npm --prefix web-app run typecheck` 与 `run build` 后，把新编译的 Windows 程序目录传给 `python tests/console_ui_check.py <Chrome路径> <截图目录> <目录>`：对话只列一次、菜单与弹层不被遮挡、对话与终端界面往返后仍是同一会话。`reopen` 的中转与 Linux 部分由 `relay/test_relay.py` 和 `agent-linux/test_agent.py` 覆盖。 |
| 页面外观与像素主题 | `python tests/ui_reference_check.py <Chrome路径> <截图目录>`：总控台首页（390、1440）和手机列表（390）的底色层次、描边、圆角、投影、字体、底纹和图标与参考的测量值比对，并确认只剩配色的页面不能通过。新建或改版页面先按 [remote-ai-ui](../remote-ai-ui/SKILL.md) 锁定参考。 |
| 应用图标 | `python tests/icon_assets_check.py` 核对平台资源及引用。图稿变动时看生成器输出的 Android 蒙版与 Windows 16、32 像素预览。打包入口变动时检查构建后的资源。 |
| 局域网与切换 | `python tests/lan_tools_check.py` 检查地址选择。涉及手机切换线路时运行 `tests/phone_line_check.py`，该测试使用隔离数据和模拟隧道。 |
| 公网隧道 | `tests/tunnel_keep_check.py` 检查重启后地址可用。输入或传输改动用 `tests/tunnel_check.py` 对真实公网地址发送测试命令，核对 HTTP 和 WebSocket 各自收到的回显。`--local` 用于定位本机链路。 |

协作验收时由领队核对成员报告对应的文件、构建和结果，复跑关键入口。后续局部修订只重跑受影响的检查。挂起的测试应等到输出结果，再判定是否达标。
