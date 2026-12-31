---
name: remote-ai-ui
description: 新建或改版 Remote AI 的页面（总控台、手机页、主题、文档网页），或用户给出截图、网址、现有页面要求“照这个做”时使用。先测量并锁定参考，再写代码，最后在 390 和 1440 宽度并排比对。单处文案或间距修改不触发。
---

命令从仓库根目录运行，下文 `ui_reference.py` 指 `.agents/skills/remote-ai-ui/scripts/ui_reference.py`，需要 Chrome 和 Pillow。

## 参考从哪里来

按顺序取第一个有的：用户这一轮给的截图或网址，用户点名的现有页面，像素山谷主题的参考 [references/station](references/station/reference.json)。参考定了以后，它写明的数值优先于全局 `build-web-ui` 的 `house-style.md` 和 `house-style.css`，后者只补参考没有的部分。这一点必须写进动手前的方案，否则默认样式会盖掉参考。

参考打不开、也没有截图时停下来向用户要，不凭描述重建。

## 1. 锁定参考

```powershell
python .agents/skills/remote-ai-ui/scripts/ui_reference.py lock .build/ui-reference/<名字> --page <网址> --ready "<页面显示出内容后为真的 JS>"
python .agents/skills/remote-ai-ui/scripts/ui_reference.py lock .build/ui-reference/<名字> --image 390=<手机截图> --image 1440=<桌面截图>
```

- 得到 `reference.json` 和两张截图。先看截图，确认拍到的是内容页，不是登录页、错误页或加载中。
- 只有截图时，脚本只读出 `palette`（颜色和所占比例），各项写成 `"?"`。对着原图逐项填：每个颜色是底色、卡片、描边、主按钮还是正文，圆角、描边粗细、投影是 `hard`（无模糊的实边）还是 `soft` 或 `none`、字号字重、标题是否另用一种字体、有没有底纹、可见图标和插画的个数。留着 `"?"` 时比对拒绝运行。只有一个宽度的截图就只锁那个宽度，另一个宽度告诉用户没有参考。
- 截图放在 `.build/`，不提交。参考页可能含账号信息，本仓库是公开的。
- 另写四行脚本量不出的内容：首屏从上到下的顺序，视觉重心是哪一个，哪些内容一直可见，从 1440 到 390 时哪些重排。

`reference.json` 锁定后不改测量值。有意不同的项写进 `agreed`，附 `value` 和 `why`，例如产品已有自己的主色。为了让比对通过而改参考或加 `agreed`，等于没有参考。

## 2. 先搬质感，再排页面

生成的页面不像参考，多半是只搬了颜色。开工前逐行对照：

| 看起来 | 测到的项 | 先改哪里 |
| --- | --- | --- |
| 平、像通用模板 | `card.cast`、`primary.cast` 由 `hard` 变成 `soft` 或 `none` | 卡片的实边投影，按钮的顶部亮线和深色底边，按下时位移 |
| 发灰、分不出层 | `step` 接近 0，`card.edge` 偏淡 | 页面用 `--bg`，卡片用 `--panel`，描边用参考的深度 |
| 圆润、松散 | `card.radius`、`control.radius` 偏大 | 圆角 token，不逐个组件改 |
| 空、没有个性 | `artwork` 为 0、`texture` 为假 | 用参考已有的图标、插画和底纹，不用线框图标或表情代替 |
| 标题普通 | `heading.own_face` 为假 | 标题字体，确认没有缺字 |
| 字大、装不下 | `text.size`、`heading.size` 偏大 | 字号，再看首屏能看到几行真实内容 |

本项目的现成基线：颜色在 `web/terminal/skins.js`，像素主题的投影、底纹、图标和插画在 `web/themes/pixel.css` 的 `--px-*`，面板和菜单在 `web/ui/sheet.css`，总控台组件在 `web-app/src/styles/console.css`。新页面用这些变量和类，不另写一套色值、圆角或投影。

先做一个首屏，用真实长度的内容，包括最长的标题和一个出错或空的状态。它通过第 3 步后再做其余页面。

## 3. 同一宽度比对

```powershell
python .agents/skills/remote-ai-ui/scripts/ui_reference.py check .build/ui-reference/<名字> --page <网址> --output .build/ui-check/<名字>
```

页面需要示例数据时用 `--setup <脚本.js>` 在页面脚本之前注入。退出码 1 表示有项不符，逐项列出参考值和现在的值。

数值全部相符后，打开 `beside-390.png` 和 `beside-1440.png`，逐条回答，每条写出图中的位置：

1. 缩到四分之一大小，最先看到的是不是参考里的同一类东西。
2. 首屏能看到的真实内容，行数有没有比参考少。
3. 对齐线、组内和组间的间距是不是同样的节奏。
4. 次要按钮、标签和分隔线有没有融进底色，或反过来比主要内容还重。
5. 390 宽度是重新排过的，还是桌面版缩小；有没有裁切、单字成行、被底栏挡住。
6. 图标和插画清不清楚，风格是否一致，标题有没有缺字。

脚本通过只说明数值相符。上面六条要靠看图回答，没看就写没看。

## 没通过时

- 同一项连着两次没改对：停止改组件，回到 token 或公共样式层找来源。
- 数值通过而看着不像：说明漏了一项。把差别写成能看见的事实（“参考的按钮有 3px 深色底边”），补进样式；脚本量得出的，同时补进 `RULES`。
- 用户说不像，或第二轮仍有三项以上不符：退回通过的首屏，或参考的原样结构，重新从第 2 步开始，不在现有页面上继续叠补丁。
- 参考与可读性冲突（对比度不足、字太小、触控太小）：以可读为准，写进 `agreed` 并告诉用户。

## 本项目的检查

改了像素主题、总控台首页或手机列表后运行 `python tests/ui_reference_check.py <chrome.exe> <输出目录>`，再按 [remote-ai-checks](../remote-ai-checks/SKILL.md) 选其他检查。改了 `web-app/src` 要先重新构建。交付时给出并排图的路径、不符项和 `agreed` 的内容、六条看图结论。
