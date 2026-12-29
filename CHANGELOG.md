# Potential-tools 更新日志

## v13.12.12 (2026-12-29)

### 牛马笔记 Apple HIG 深度重设计

- **全新样式层**：新增 `static/css/page/notes_apple_v2.css`，移除模板内 80 行旧内联硬编码样式；改为深色 macOS 工作台风格：左侧 304px 玻璃导航侧栏 + 右侧不透明内容卡片、24px 标题输入、系统蓝主操作按钮、iOS 三段式编辑/预览/分屏控件、统一圆角与焦点环、细滚动条
- **修复编辑区布局 Bug**：消除有笔记时空态残留占上半屏的问题（编辑器从顶部完整铺满）；修复预览模式仍显示编辑区的问题；待办列表去除多余项目符号，仅保留复选框
- **细节升级**：空态重做为图标 + 引导标题 + 快捷键提示 + 新建按钮；删除确认弹窗、模板菜单、分类胶囊、列表选中态、Markdown 表格/引用/代码样式统一重绘；适配减少动效、降低透明度、增强对比度与移动端抽屉
- **移动端修复**：选择笔记后自动收起侧栏抽屉，抽屉打开时显示遮罩，页面无横向溢出

## v13.12.11 (2026-12-29)

### 全站功能页面 Apple HIG 深度重设计（除首页 / 设置 / 计划库 / 牛马笔记）

- **统一视觉层**：新增 `static/css/page/workspace-apple-v2.css`，按 Apple Design Skill（暗色 macOS 材质、内容层不透明卡片、玻璃仅用于导航/粘性工具条/输入区、系统蓝 `#0A84FF` 主操作、18px 卡片圆角、10px 控件圆角、弱化表头与统一焦点环）覆盖全部 61 个非豁免功能页模板及插件页
- **核心工作台精修**：
  - 邮件助手：左侧玻璃模板栏 + 图标底块，回复语气改为 iOS 三段式分段控件（选中态明确），表单分区与按钮层级重排
  - IT 翻译器：粘性玻璃语言工具条、双栏等高编辑器、圆形交换按钮与操作区
  - 会议纪要：四宫格输入方式卡片、会议信息双栏、录制条与双栏转录/纪要
  - PDF 快转：粘性水印玻璃条、虚线上传区、白色真实纸张预览、底部玻璃操作坞
  - 发布检查清单：版本工具条、进度卡、四段 segmented 阶段切换、检查项分组与底部操作坞
  - 定时任务：4 个独立 KPI 卡片、分段视图、抽屉表单与统一弹窗
  - 数据源：取数链路卡片、内容源/CR/文档/业务数据双列网格修复、文档列表列宽适配、主按钮统一系统蓝
  - AI Agent 对话：去除欢迎态双层边框、侧栏玻璃化、输入区底部玻璃坞；移动端侧栏改为顶部紧凑条，不再遮挡主内容
  - Agent 工作台：居中 Hero、输入卡片、示例胶囊与四列工具卡片
  - 研发健康度看板、项目状态助手、知识库对话：统一页面宽度、表面层级与输入区
- **其余页面**：上传分析、多项目监控、行动项、风险雷达、今日总控台、收件箱简报、跟进雷达、周报、一页纸、CR 审批、电子木鱼、插件页、登录/隐私/管理页等全部通过共享视觉层统一卡片、表单、按钮、表格、上传区、空态与弹窗样式；已单独改造的首页、设置、计划库、牛马笔记保持不动
- **验证**：1440×900 逐页截图巡检 59 个页面，全部无横向溢出；390×844 抽检 20 个主要页面无横向溢出；抽查定时任务抽屉、数据源弹窗等二级界面；控制台无新增前端错误
- **版本**：v13.12.11

## v13.12.10 (2026-12-29)

### 项目日报邮件版改造为「高管 1 分钟决策简报」

- **邮件与牛马笔记分开定位**：牛马笔记保留完整日报（16,000+ 字 / 120+ 行表格），邮件版改为约 2,000–2,500 字的决策简报，只保留「邮件目的 → 需要你决定 → 今天只盯这 3 件事 → 接下来的 Gate → 关键数字」，尾部注明完整明细见牛马笔记当日日报
- **邮件首屏先说目的**：有高管决策时橙底提示「今天需要你做一个决定：… · 请在 12/30 前回复 A 或 B」；无决策时绿底明确「今天不需要你做决策，以下内容仅供知会」
- **决策请求结构化**：最多 1 条，固定包含现状数据、具体对象（特性名 / CR / 日期）、选项 A（建议）/ B、回复截止、不回复默认动作、不决影响；负责人为项目经理 / 模块负责人的日常动作不再冒充「需要高管支持」
  - Arceau Lite 今日：CP1 是否带 1 项未签收过 Gate（未签收 ARL-FR-PWR-001 Power Management，节点 12-19 已过 10 天，建议 1/5 前补签，12/30 前回复）
  - Santos 今日：MR1 FC 是否保日期并砍非核心范围（健康分 44/100，7 个 Blocker，距 MR1 FC 剩 7 个工作日）
- **邮件主题体现来意**：有决策时 `【需你决定｜12/30 前】Arceau_lite｜CP1 是否带 1 项未签收过 Gate？`；无决策时保持 `【项目日报】…` 不变
- **清理陈旧风险**：邮件版过滤「承诺逾期但对应阶段已完成」的条目（如 CP0 已 9/9 签收，旧承诺仍写逐条确认 CP0 未签收），避免高管看到自相矛盾信息
- **统一 CP1 日期口径**：里程碑表中逾期阶段行改用 Feature 计划阶段节点日期（12-19，逾期 10 天），与摘要一致；阶段总览中未完成阶段的「实际收口」不再把未来签收日显示成实际收口
- **入口一致**：定时任务邮件与智能体「发送日报」共用同一邮件版简报与主题提炼（`pa_report.generate_daily_report(email_view=True)` / `scheduler.build_report_email`）
- **测试**：新增 `tests/test_daily_email_digest.py`；`test_daily_report_quality.py`、`test_scheduler_autoresend.py`、`test_unified_agent.py`、`test_email_html_style.py`、`test_report_judgement.py` 全部通过；Playwright 截图核对两封邮件版渲染
- **版本**：v13.12.10

## v13.12.9 (2026-12-29)

### 计划库（/plan-generator）Apple HIG 视觉与交互重设计

- **新增专用样式** `static/css/page/plan_generator_apple.css`（仅视觉层，不改 DOM id / onclick / 数据结构），模板 `plan_generator.html` 在 `apple-pages.css` 之后加载
- **整体布局**：左侧计划库升级为悬浮玻璃侧栏（内容自适应高度、滚动列表、分组计数、蓝色选中态与进度条、新建计划高亮按钮）；主工作区改为单列，完整宽度交给画布，彻底解决此前表格列被挤压重叠问题
- **新建计划卡片**：分段控件改为 iOS/macOS 填充式样式，计划名称输入框自适应行内布局（修复被旧媒体规则撑成 220px 高的大方块）；拖拽区、文本域、输入框、状态条、按钮全部按系统蓝 `#0A84FF` + 深色填充体系重绘；折叠态高度收紧到 54px
- **计划画布与表格**：标题/元信息胶囊、指标卡、固定列宽（序号 50 / 节点自适应 / 工期 82 / 起止日期 124 / 周数 64 / 状态 108）、行内编辑控件静默到 hover/focus 显示蓝色聚焦环、状态彩色语义、里程碑橙色标记、分组行强调；空态改为居中图标 + 说明的邀请式卡片，并隐藏空态指标卡与骨架行
- **时间轴**：轨道卡片化、常显刻度与图例、计划/完成点与偏差色语义重绘；移动端支持横向滚动，不再挤压图例文字
- **二级/三级界面重绘**：节点详情抽屉、确认弹窗、更多菜单、依赖/资源/里程碑/基线增强区、滚动条与移动端断点全部重做视觉
- **顺带修复功能问题**：
  - 确认弹窗 z-index 低于抽屉遮罩导致从抽屉点「删除节点」时弹窗被遮住且无法点击 → 弹窗层级提升至 1400，标题/正文/操作区不再被全站 `pg-modal > div` 规则套上多余卡片边框
  - 增强区 Tab 切换原使用 `.active` 而样式使用 `.on`，且 `.pg-hidden!important` 压住内联 `display:block`，导致「资源/里程碑/基线」点不开 → `plan_enhancement.js` 的 `switchSubTab` 同步切换 `pg-hidden` 与 `on/active`
- **验证**：1440×900 桌面与 390×844 移动端截图核对；空态/计划态/折叠态/抽屉/弹窗/更多菜单/四个创建模式/增强区四个页签/行内改工期与状态均通过；无横向溢出、无 JS 报错
- **版本**：v13.12.9

## v13.12.8 (2026-12-29)

### 修复统一智能体回答底部操作按钮：复制 / 朗读 / 重新生成 / 有用 / 没用 / MD / Excel / Word

- **重新生成失效**：历史回填的 AI 消息没有写入原问题 `_q`，点击直接静默返回；两处历史恢复现在都会带上 `question`，同时按钮新增加固：即使 `_q` 为空也会向上查找最近一条用户消息兜底
- **下载导出失效**：原代码在 `a.click()` 后立刻 `URL.revokeObjectURL`，部分浏览器/WebView2 下载还没启动就被取消；改为延迟 4 秒释放并补充下载提示
- **悬浮窗（WebView2）专项适配**：
  - 新增本地 API `copy_text`：复制按钮在悬浮窗内直接写入 Windows 剪贴板，绕开 `navigator.clipboard` 权限限制
  - 新增本地 API `save_export`：MD / Excel / Word 导出直接保存到用户「下载」文件夹并返回路径
  - WebView2 增加 `ClipboardRead` 权限放行与 `DownloadStarting` 事件接管，下载文件自动落盘到「下载」文件夹
- **朗读失败兜底**：`audio.play()` 被拦截或服务端 TTS 不可用时，自动切换浏览器系统语音继续朗读，不再静默结束
- **操作反馈**：复制 / 反馈 / 导出 / 重新生成 / 朗读统一增加玻璃胶囊 Toast 提示（复制成功、已标记有用、已开始下载、正在重新生成、正在朗读等），解决“点了没反应”的感知问题
- **验证**：Chrome 登录态实测复制（剪贴板 681 字符）、有用/没用、MD/Excel/Word 下载、朗读、重新生成（捕获到 `/knowledge-base/api/ask-stream` 请求）全部通过；悬浮窗 `copy_text`、`save_export` 通过；服务 `/health` 正常
- **版本**：v13.12.8

## v13.12.7 (2026-12-29)

### 全站 UI/UX 全量改造：覆盖全部一级页、二级工作区、三级内容与所有弹窗浮层

- **样式加载顺序治理**：清空 `templates/_navbar.html` 中 9KB 旧强制 `<style>`（`!important` 拉满全宽、硬编码配色）与 9 个本地 CSS 重复链接；统一 65 个模板头部顺序为「基础样式 → 页面专用样式 → 页面内联 `<style>` → `apple-design.css` → `apple-pages.css` → 首页/设置专用样式」，每个模板 body 增加 `pt-page pt-<slug>` 作用域类
- **新增 `static/css/apple-pages.css`（全站页面层）**：
  - 将 11 个效率页内联 token（`--bg-page/--accent` 等紫色强调）统一映射为 Apple 系统色与表面层级；统一 `.wrap` 效率页（今日总控台、行动项、风险雷达、等待回复、收件箱简报、一页纸、计划变更通知、里程碑就绪、中英双语邮件、CR 审批助手）的页头、面板、KPI、按钮、空态与 Toast
  - 重做牛马笔记 `/notes` 与独立入口 `/noteNB/`：左侧毛玻璃会话栏、蓝色胶囊分类、系统蓝主按钮、圆角笔记列表、不透明编辑区与 Markdown 预览、历史/删除弹窗；移动端改为上下布局，侧栏常驻可操作
  - 重做 AI 智能助手（左侧会话栏、欢迎态快捷问题、底部输入框胶囊与蓝色发送按钮、AI 配置卡片）；Agent 对话页（毛玻璃侧栏、消息气泡、角色下拉、输入区）；Agent 工作台 `/agent`（居中标题、输入卡片、原子能力卡片网格、蓝色主操作）
  - 重做邮件助手（模板侧栏、表单卡片、语气分段、预览区、移动端横向模板条）；发布检查清单（进度卡、阶段分段、GO/NO-GO 徽标、检查项与主按钮）；定时任务、团队与团队详情空态、工作流编辑器、3D 网络/散点控制面板、分享失效页、隐私政策
  - 重做管理后台性能监控（深色指标卡、图表卡与表格，消除白底卡片）；EBL 电池寿命同步按钮等主操作统一 Apple 蓝；全站 `.btn-primary` / `.btn-secondary` 统一主次层级
- **弹窗 / 抽屉 / 浮层统一**：覆盖 `modal-overlay`、`confirm-modal`、`ds-modal`、`crr-modal`、`ebl-modal`、`mmp-modal`、`pa-chat-modal`、`pg-modal`、`pg-drawer`、`nb-modal`、`ai-modal`、`st-modal`、角色下拉、AI 配置面板等：背景模糊、深色面板、细描边与内高光、圆角 18px、统一标题/正文/底部按钮布局
- **插件页统一**：`core/plugin/loader.py` 为插件独立 HTML 自动注入 `apple-design.css` + `apple-pages.css` 与 `pt-page pt-plugin` 类，三个插件页（Hello World、自定义仪表盘、数据导出）由白底旧样式升级为全站深色表面与系统蓝按钮
- **修复**：恢复被误删的 `templates/test_report.html`（`/test-report` 重新 200）并纳入统一样式顺序；修复移动端笔记侧栏无法打开、AI 助手移动端标题换行、AI 配置控件溢出
- **验证**：登录态 Playwright 全站 67 路由巡检 200/正常（预期 403/404 除外），桌面 1440px 与移动 390px 均无横向溢出；弹窗/抽屉/表单面板截图复核；`tests/test_desktop_floating.py` 10 条通过；`/health` 正常
- **版本**：v13.12.7

## v13.12.6 (2026-12-29)

### 系统设置页 UI/UX 按 Apple HIG 重做（macOS 深色「系统设置」风格）

- **问题**：全站与首页已完成 Apple HIG 改造，但 `/settings` 使用独立的 `.st-*` 样式，全局 `apple-design.css` 覆盖不到，页面仍停留在旧深色样式
- **新增 `static/css/page/settings-apple.css`**（仅设置页加载，晚于 `apple-design.css`）：不改任何 DOM id / class / onclick / JS 业务逻辑，只重绘视觉与交互层
- **布局与材质**：左侧索引改为 macOS 风格毛玻璃侧栏（功能性浮层，28px 模糊 + 内高光 + 细描边，sticky 跟随滚动），右侧每个设置分组成为独立不透明卡片（`#1c1c1e`，18px 圆角，30px 卡片间距）；页面背景加入克制的系统蓝/青环境光
- **侧栏导航**：11 个入口全部配统一线性图标，当前项系统蓝半透明胶囊高亮；修复旧脚本滚动高亮错位（改为按滚动位置同步），锚点跳转定位准确
- **分组标题与表单**：每节标题图标改为圆角彩色图标底（邮件/通讯录/飞书/推送/同步/备份/账号/外观/系统/关于分别用语义色）；标签、说明、提示层级重排；输入框、下拉框统一为 macOS 填充式控件（38px 高、9px 圆角、蓝色焦点环）；复选框改为系统蓝圆角样式；备用 SMTP 提示改为信息提示条
- **按钮与状态**：主按钮系统蓝填充（白字对比度 4.59:1）、次按钮中性填充、幽灵按钮蓝色文字；成功/警告/错误/信息状态胶囊与测试结果横幅化；危险操作区红 tint 卡片；弹窗改为 macOS 深色面板 + 背景模糊；Toast 改为玻璃胶囊
- **系统信息与通讯录**：系统信息改为 4 列蜂窝指标网格；通讯录动态列表、AI 用量表格、推送记录统一成圆角行卡片
- **关键修复**：覆盖旧的全局 `!important` 样式后，修复移动端按钮被拉满导致模型下拉框被挤压的问题；修复全局 `overflow-x:hidden` 使侧栏 sticky 失效的问题（改用 `overflow-x:clip`）
- **响应式与无障碍**：≤960px 侧栏转为顶部横向胶囊导航，≤520px 表单单列、按钮通栏且输入框 16px 防 iOS 缩放；支持 `prefers-reduced-motion` / `reduced-transparency` / `contrast: more` 与粗指针 44px 热区；对比度经 Apple skill `contrast.mjs` 校验（主文字 15.63:1、次级 6.26:1、提示 5.08:1、链接蓝 7.77:1、主按钮白字 4.59:1）
- **验证**：登录态桌面 1440px 与移动 390px 无横向溢出、无控制台错误；弹窗开合、AI 配置编辑/取消、锚点跳转与滚动高亮实测正常；`tests/test_desktop_floating.py` 10 条通过
- **版本**：v13.12.6

## v13.12.5 (2026-12-29)

### 首页工具重新分类：AI 助手只保留真正的 AI 能力

- **问题**：原「AI 助手」分组混入 20 个工具，其中大量（总控台、里程碑、风险雷达、笔记、PDF 快转、手机控制等）与 AI 无关，分类失真
- **新分类（45 个工具、6 大场景）**：
  - **AI 助手（7）**：智能体（问答 + 办事）、AI报告、CR 审批助手（中英意见）、中英双语邮件、会议纪要、HLD生成、翻译器
  - **项目总控（9）**：今日总控台、里程碑就绪度、行动项看板、风险雷达、等待回复雷达、计划库、计划变更通知邮件、一页纸高管汇报、收件箱简报
  - **文档与效率（5）**：牛马笔记、研发知识图谱、PDF快转、手机控制、邮件助手
  - **研发效能（10）**：原研发效能 7 项 + 数据看板、数据可视化、MTTF看板（原「数据分析」并入）
  - **最新能力（9）**、**团队协作（5：团队、工作区、我的活动、数据源、设置）**
- **Bento 布局同步**：AI 助手与项目总控为通栏 3 列卡片，其余两两成行；4 行卡片高度全部对齐（294 / 208 / 208 / 208），无文字截断
- **图标优化**：项目总控使用琥珀色强调、文档与效率使用靛蓝色强调；新增预警/风险类铃铛图标、手机图标，AI 报告/智能体使用星芒图标
- **Hero 事实条**同步为「45 个工具 · 6 大场景 · 1 个统一入口」
- **验证**：45 个工具链接全部保留、无横向溢出、无控制台报错；搜索过滤与空态逻辑沿用并正常
- **版本**：v13.12.5

## v13.12.4 (2026-12-29)

### 首页重设计：Apple HIG 风格 Bento 工具中心

- **新增 `static/css/home-apple.css`**（仅首页加载，晚于全站 apple-design.css）：重构首页首屏、快速开始组件、工具目录、关于卡片与页脚
- **品牌与导航**：顶部工具栏加入蓝色圆角品牌图标；首页导航与全站毛玻璃工具栏统一
- **Hero 区**：放大标题排版、蓝色胶囊 eyebrow、统一 44px 胶囊按钮（主按钮系统蓝 + 箭头，次按钮半透明灰）、新增「45 个工具 · 5 大场景 · 1 个统一入口」事实条；背景加入柔和蓝紫环境光；「查看全部工具」等原有入口与滚动逻辑保留，新增「智能体」直达入口
- **快速开始组件**：由纯文字行改为 2×2 macOS 风格快捷卡片（图标块 + 名称 + 箭头），有调度任务时仍自动切换为实时运行状态列表
- **Bento 工具目录**：45 个工具按场景重构为 2 列 Bento 网格——「最新能力 / 研发效能」「AI 助手（通栏 3 列）」「数据分析 / 团队协作」；每个分组卡片带彩色类别图标、工具数量徽标，每个工具带语义化线性图标；搜索过滤（`/` 快捷键、空态、计数）与原有链接逻辑全部保留并实测正常
- **关于区与页脚**：关于内容收进 Apple 大圆角卡片，事实行左右分栏；页脚收敛
- **响应式**：移动端标题按语义断行、主按钮通栏 + 次按钮两列网格、快速卡片单列、工具目录单列；桌面与 390px 移动端均无横向溢出、无控制台报错
- **版本**：v13.12.4

## v13.12.3 (2026-12-29)

### 全站 UI/UX 按 Apple HIG 重构（Apple Design Skill · macOS 深色外观）

- **新增统一设计层 `static/css/apple-design.css`**：在 64 个页面模板 `<head>` 末尾注入（最后加载，覆盖旧内联样式），不改动任何 DOM id、class 钩子、路由或 JS 逻辑；独立桌面悬浮窗（`html.pt-floating`）保持原有 macOS 浅色玻璃主题不受影响
- **Apple 设计语言**：系统字体栈（SF Pro / PingFang SC，替代 Inter）、系统蓝单一强调色（`#0a84ff` / 填充 `#0974df`）、Apple 深色语义色板（绿 `#30d158`、橙 `#ff9f0a`、红 `#ff453a`）、4px 间距网格、圆角体系 10/16/20/999、细分割线与克制的双层阴影，并同步重映射旧 `--pt-*` 变量让全站页面自动换色
- **Liquid Glass 只用于功能层**：顶部导航改为悬浮毛玻璃工具栏（sticky、24px 模糊 + 饱和度、内高光、滚动加深）；搜索/同步/账号弹层、智能体输入 composer 使用毛玻璃材质；内容卡片全部使用不透明抬升表面（`#141416` / `#1c1c1e`）
- **核心页面重构**：首页 Hero 排版/胶囊按钮/快速开始卡片/分组工具目录（2 列卡片 + 填充式搜索框）；智能体页（用户消息系统蓝气泡、AI 回答抬升卡片、毛玻璃输入区、系统蓝发送键）；今日总控台（分组指标卡与面板）；项目状态助手（统一蓝强调、玻璃卡片、圆角搜索框）；定时任务页、登录页等全站控件/表格/空态/滚动条统一
- **无障碍适配**：`focus-visible` 3px 系统蓝焦点环；`prefers-reduced-motion` 关闭动效；`prefers-reduced-transparency` 玻璃回退实心表面；`prefers-contrast: more` 提升文字与边框对比；粗指针设备控件热区 ≥44px；窄屏单列与响应式收敛
- **对比度校验**：使用 Apple Design Skill `scripts/contrast.mjs` 校验主文字 16.9:1、次级文字 6.4–7.0:1、蓝底白字 4.59:1、蓝色链接 8.4:1，全部 ≥ WCAG AA 4.5:1
- **验证**：`_ui_audit.py` 47 个路由全部 ok、无横向溢出；核心页面 Playwright 截图检查通过、无 console 报错；`tests/test_desktop_floating.py` 10 条通过；完整测试套件仅剩既有日期相关/系统提示长度/静默异常基线失败（与本次 UI 改动无关）

## v13.12.2 (2026-12-29)

### 发信抄送修复：支持「抄送通讯录中的所有人」/ 指定抄送人

- **问题**：用户说「将 Santos 的日报发送给丰华，抄送通讯录中的所有人」，确认卡片只显示自动抄送本人，没有把通讯录联系人加入抄送；根因是 `send_email` 工具无 cc 参数、日报发信流程只解析收件人。
- **通讯录抄送解析（`services/email_contacts.py`）**：新增 `cc_from_text()` / `resolve_cc_emails()`，支持「抄送通讯录中的所有人 / 所有人 / 全部联系人 / cc all contacts」展开全部通讯录联系人（去重、过滤无效邮箱、排除已在收件人中的地址），也支持「抄送李娜、王五」按姓名/同音字解析；找不到或歧义会明确提示，不瞎发
- **确认卡片（`services/unified_agent.py`）**：`_format_confirm_details` 展示显式抄送名单 + 自动抄送本人；通讯录全部联系人超过 12 人时折叠显示「… 共 N 人」
- **日报临时发信流程**：`_send_report_email_flow`、`_content_email_flow`、`_force_action` 邮件分支都会从用户原话解析抄送；`_normalize_action_args` 在模型漏传 `cc` 时从任务原话自动补全
- **实际发信**：`agent_tools.send_email` 新增 `cc` 参数并写入 `Cc` 头；`_send_scheduler_email(..., cc_emails=)` 写入 `Cc` 头，自动抄送本人规则保留；`POST /api/email/send` 同步支持 `cc`
- **测试**：`tests/test_email_contacts.py` 新增 5 条（全部联系人/指定抄送、工具 Cc 头、确认卡片展示、原话自动补 cc、调度邮件 Cc 头），邮件/统一智能体/抄送/Outlook 测试共 159 条全部通过

## v13.12.1 (2026-12-29)

### 日报自动并入「邮件同步的项目进展」（不再依赖人工去问 Copilot）

- **新增 `mail_intel.build_daily_brief()`**：从本机 Outlook 近 30 天邮件按项目筛选，AI 归纳成「整体结论 / 关键进展 / 当前风险 / 下一步行动 / 需确认的口径差异」，带发件人+日期+主题出处；按邮件签名缓存 6 小时，LLM 不可用自动降级为邮件原文摘录
- **长邮件关键段不再被截断**：`_report_clip()` 保留正文开头 + 全文命中专题关键词的句子（周报中后段的 iOS 上架 High Risk / LaunchCal / ETA 等能进入上下文）；`_select_report_mails()` 先按专题（iOS 上架、质量、OTA、NFC、AI Health、本地化、ODM）各取代表邮件再按时间补足
- **上架/审批原文兜底**：若 AI 归纳漏掉 `LaunchCal` / `Coming Soon` 等关键线索，自动追加「补充：上架/审批原文线索」保留原句与出处；同时清理模型偶发的嵌套标题、占位话（「邮件未提及明确风险」）
- **日报接入**：`pa_report.generate_daily_report(..., include_mail_intel=False)` 第 5 节末尾追加 `#### 5.x 邮件同步的项目进展（自动识别，近 30 天）`，标题层级降为加粗不破坏日报结构契约；`save_daily_report_to_notes` 与 `services/scheduler.py` 4 处日报生成调用默认开启
- **今日 Santos 日报已集成 Copilot 版 iOS 上架进展**：牛马笔记 `daily-report-EKSANTOS-20261229` 摘要新增「iOS 上架速览」，5.2 写入整体状态（High Risk）、8 项关键工作进展、3 条最新进展、4 项风险、特别关注与 6 项下一步行动
- **测试**：`tests/test_v1312.py` 扩到 12 条（LLM 输出清洗/上架线索兜底/规则降级/未知项目为空/开关默认关闭），全部通过

## v13.12.0 (2026-12-29)

### 邮箱项目情报：遍历 Outlook 邮件补全 CR/计划里没有的项目信息

- **新增 `services/mail_intel.py`**：读取本机 Outlook 收件箱 + 已发送近 N 天邮件（默认 30 天，最多 220 收件 / 140 发件，正文截断并去掉引用历史、签名与免责声明，过滤自动通知/营销邮件），按项目别名（Santos / Arceau Lite / Pasha / Atlas / Andes / Harmony，含 EKSANTOS 等 Key）筛选，同会话（ConversationID）邮件自动归入同一项目
- **专题化原文抽取**：iOS 上架 / TestFlight / 审核、计划与里程碑、质量 / 稳定性、OTA、NFC、AI Health、本地化、ODM / SOW 商务；每个专题摘录邮件原句并保留出处「发件人 · MM-DD ·《主题》」，支持按问句聚焦专题（如「Santos iOS 上架情况」「Santos OTA 进展」「邮箱里 Santos 有什么进展」）
- **AI 归纳 + 规则速览双层**：规则摘要毫秒级返回；同一时间后台用 LLM 生成「核心结论 / 分主题进展 / 待跟进」并按邮件签名缓存 6 小时，再次提问直接用 AI 归纳；LLM 不可用自动退回规则版，不编造
- **缓存与离线可用**：语料内存缓存 10 分钟、落盘 `data/mail_intel/corpus.json`；Outlook 未运行时可读最近一次扫描结果并标注「最近一次扫描缓存」，完全无缓存时明确提示打开 Outlook；启动 20 秒后后台预热（仅 Outlook 运行时才扫描，不常驻额外内存）
- **路由接入**：`routes/knowledge_base.py` 新增确定性路由 `mail_intel`（排在单项目 CR 快照之前，避免「Santos iOS 上架情况」被 CR 状态路由抢答；仅项目+邮件/专题词命中，不抢原有 CR/计划/稳定性问答）；`services/conversation.py` 上下文守卫补充邮箱情报关键词
- **测试**：新增 `tests/test_v1312.py`（9 条：正文清洗保留列表项、项目/专题/天数识别、扫描过滤自动邮件与归一、iOS 上架证据出处、多专题汇总、LLM 归纳缓存复用、Outlook 未运行提示、磁盘过期缓存降级、路由优先命中）；全量 `pytest tests` 除 2 条既有日期硬编码用例外通过；快评测 5/5 通过

## v13.11.1 (2026-12-29)

### Santos 日报：结论全部带数据依据 + 修复日报生成失败

- **修复日报结构契约校验失败（`services/pa_report.py`）**：第 5 节标题无条件输出（此前仅在 bring-up/EBL/阶段块存在时输出，Santos 缺段直接抛 ContractError）；`elif plan_schedule` 里程碑表补全表头与分隔行
- **排期影响 / Gate 燃尽可用（`services/pa_report.py`）**：`_ms_rows` 为空（如 Santos 只有主计划节点）时用 `plan_schedule['primary']` 回填 `_next_gate`，排期影响与待决策可给出「距 MR1 FC（2027-01-07）还有 7 个工作日，按当前存量需每工作日净关 1.0 个 Blocker」；无上期基线时 Gate 燃尽方向改为「暂无上期基线，无法判断方向」不再误写「方向改善」
- **判断规则去空话、给真实数字（`services/report_judgement.py`）**：`_rule_blocker_mass` 输出 Blocker 模块分布 / 功能性数量 / 最久挂账天数，挂账天数与快照口径一致（修正同文 68/69 天打架）；`_rule_module_fail` 修正把「未解决 BC」误写成 Blocker、缺失 `fail_count` 写成 0 的问题，改为 `未解决 BC x 条 / Blocker y / Critical z / 未解决 n 条` 并给出占全部 BC 比例与模块通过率；`_rule_stale_bc` 删除主观归因句，改为超期条数、Blocker/Critical 拆分、最长天数与超 60 天数量；headline 带上高风险/中风险条数与 Blocker/Critical/BC/模块 FAIL/健康分
- **摘要与第 3 节全面数据化（`services/pa_report.py`）**：`assessment`（健康分/未解决/Blocker 分布/Critical/BC/超期 BC/模块通过率/近 7 天净变化/距 Gate 净关闭节奏）、`schedule_impact`、`quality_impact`（补未解决 BC Top3 FAIL 模块与合计占比）、`mgmt_actions`、待决策 `why`、`第一优先关闭缺陷`（模块 BC 条数与 Blocker 数）、质量表「重开 / 超期 BC（>30 天）」gap 与 trend、风险趋势（补同期新增/解决与倍数）全部由快照字段计算
- **测试**：`tests/test_report_metrics.py` 对齐质量表标签；全量 `pytest tests` 除 2 条与日期硬编码相关的既有用例（test_v137）外通过；快评测 5/5 通过

## v13.11.0 (2026-12-28)

### 个人效率第五批：缓存提速 + 今日汇报定时推送 + 沟通画像 + 风险趋势与周度复盘

- **Outlook 索引缓存（`services/follow_up.py`）**：`_fetch_from_outlook` 增加 5 分钟内存缓存（TTL 300s，Outlook 不可用时 15s），同一时间窗内重复查询不再反复走 COM；并发请求单飞锁只扫一次；可用结果落盘 `data/mail_index_cache.json`，进程重启 5 分钟内也能直接复用；发信成功后 `mail_transport._after_mail_sent` 自动失效邮件缓存与总控台缓存，并 3 秒后后台预热总控台，刚发/刚收的邮件立即可见；`build_followups(..., refresh=True)` 与 `GET/POST /api/follow-ups?refresh=1` 支持手动强制刷新
- **今日总控台缓存 + 启动预热（`services/today_cockpit.py`、`app.py`）**：`build_today` 结果缓存 60s（Outlook 不可用时 15s），支持 `refresh=True / use_cache=False` 强制重算，返回带 `cached` 标记；`app.py` 启动 6 秒后后台预热一次总控台，首个打开 `/today` 或语音问「今日总控台」直接命中缓存；`GET/POST /api/today?refresh=1` 支持强制刷新
- **今日汇报定时推送（`services/scheduler.py`、`routes/scheduler.py`、`templates/scheduler.html`）**：定时任务新增类型 `today_cockpit`（今日工作汇报），走统一总控台聚合（强制刷新）→ 渲染邮件 HTML → 本机 Outlook 发送并自动抄送自己；邮件幂等键按「同一天同一类型」去重避免重复推送；任务创建允许无项目类型（today_cockpit / morning_brief / mail_command_poll）；已写入每日 08:45「今日工作汇报」任务（收件人本人）
- **沟通画像 / 按人看回复（`services/follow_up.py::build_contact_profiles`、`templates/follow_ups.html`、路由 `contact_profile`）**：按联系人聚合近 14 天发出数、已回复数、未回复数、回复率、平均回复时长、最长等待工作日、最近联系与最近主题，排除自己和自动通知地址；`build_followups` 返回一并附带 `contacts`；页面 `/follow-ups` 新增「按邮件 / 按人（回复画像）」切换与搜索、强制刷新按钮；智能体新增确定性路由「谁经常不回邮件 / 谁回复最快 / 丰华平均多久回我 / 沟通画像」（从问句开头提取联系人名）
- **风险雷达 14 天趋势 + 周度复盘（`services/risk_radar.py`、`templates/risk_radar.html`、`POST /api/risk-radar/weekly`、路由 `weekly_review`）**：每日归档扩展为 `day / counts / risks / improvements / projects / readiness`；新增 `load_trend(days=14)` 输出趋势点（每日红黄绿计数、各项目 BC / Blocker / Critical / 健康分、主里程碑），`build_risk_radar` 返回附带 `trend`；`/risk-radar` 页面用原生内联 SVG 绘制「每日风险条数」「各项目 BC 走势」双图（不引入 ECharts，保持低内存）与「本周风险复盘」按钮；`weekly_review(days=7)` 输出归档天数、累计红黄绿、首尾 BC 总量 / 平均健康分对比与趋势判断、每日一览表、项目首尾变化表、反复出现的风险、当前主里程碑与结论；智能体新增确定性路由「这周风险走势 / 本周风险 / 周度复盘 / 本周质量回顾」（说「两周 / 14 天」自动取 14 天）；今日归档未落盘时用本次实时结果补点，周复盘不会缺当天
- **上下文守卫（`services/conversation.py`）**：新增沟通画像 / 回复统计 / 风险走势 / 周度复盘 / 质量回顾等关键词，短问不被上一轮项目名劫持
- **测试**：新增 `tests/test_v1311.py`（14 条：邮件缓存命中 / 扩大时间窗重扫 / 失效重扫 / 不可用 15s TTL / 磁盘重启复用 / 发信后清缓存；总控台缓存命中与 refresh / 部分数据 15s TTL；沟通画像统计、回复率、平均回复时长、who 过滤与路由；风险雷达归档 trend 加载 / `build_risk_radar` 附带今日点 / `weekly_review` Markdown 与实时补点 / 路由不劫持；上下文守卫；`today_cockpit` 定时任务执行分支与类型标签；页面钩子存在性）；全量 `pytest tests` 通过，快评测 5/5 通过（0.6s）

## v13.10.0 (2026-12-28)

### 个人效率第四批：等待回复雷达 + 今日总控台 + 风险雷达 + 语音助手 3.0

- **等待回复雷达（`services/follow_up.py` + `services/outlook_mail.py::fetch_sent_items/fetch_mail_index` + `routes/productivity.py` + `templates/follow_ups.html`，页面 `/follow-ups`，API `GET/POST /api/follow-ups`）**：
  - 读取本机 Outlook 已发送（近 14 天）与收件箱轻量索引，按会话 ID / 规范化主题（去 Re/FW 前缀）匹配回复，列出等待 ≥2 个工作日仍无回复的邮件，显示等待自然日 / 工作日、收件人、项目标签、摘要；
  - 关键修正：所有外发邮件会自动抄送自己，抄送副本会出现在同一会话收件箱，判定回复时排除「发件人是我自己」的副本（邮箱 + 显示名双比对），避免全部误判为已回复；实测扫描已发送 29 封、识别出 7 封真实等待回复邮件（涉及 Arceau Lite 2 / AI Health 1 / Santos 1 等）；
  - 每封邮件可展开生成催办草稿（中文 / 英文自动切换，主题 `Re: 原主题`），支持按收件人筛选（「催一下丰华」），页面一键通过本机 Outlook 发送并自动抄送自己；Outlook 未运行时快速返回明确提示不阻塞
- **今日总控台（`services/today_cockpit.py` + `templates/today.html`，页面 `/today`，API `GET/POST /api/today`）**：
  - 5 路并行聚合（ThreadPoolExecutor）6 块信息：① 主里程碑就绪度（倒计时 + 风险等级 + 缺口）② 行动项逾期 / 3 天内到期 ③ 等待回复邮件 ④ 收件箱未读需回复 / 待办 ⑤ 今日风险变化 ⑥ 近 7 天计划变更；任一子任务失败只影响对应区块；
  - 拼装「今日工作汇报」Markdown 与语音稿（`speech`），页面可一键通过本机 Outlook 发送今日汇报（主题 `今日工作汇报 <日期>`，自动抄送自己）；实测热态 `/api/today` 0.70s（首次冷启动含 Outlook COM 约 10.9s），问「今日总控台」0.65s 返回
- **风险雷达（`services/risk_radar.py` + `templates/risk_radar.html`，页面 `/risk-radar`，API `/api/risk-radar`）**：
  - 对比每个项目「今日快照 vs 昨日（及之前最近一份归档）快照」的 Δ：未解决 CR / BC / Blocker / Critical / FAIL 模块 / 健康分；规则分级——红：Blocker 增加、BC +≥3、健康分 -≥5、新增 FAIL 模块 ≥2、里程碑节点逾期未完成、主里程碑风险恶化、快照 >48h；黄：BC +1~2、Critical +≥3、FAIL +1、健康分 -1~4、快照 >24h、3 天内到期节点；绿：BC 减少 / 退出 FAIL 模块 / 健康分改善；
  - 每日结果落盘 `data/risk_radar/<day>.json` 供次日对比；并入每日早报新增第五节「今日风险变化（风险雷达）」，`build_brief` 返回 `risk_radar` 与 `counts.risk_red/risk_yellow`；
  - 实测：`/api/risk-radar` 0.49s，今日 🔴 2 · 🟡 5（Harmony BC +9（198→207）、Harmony Critical +11（154→165）、Device SW 计划 CP1 节点已逾期 3 天、Harmony 新增 FAIL 模块 Qauntum、Andes BC +1（163→164）等），主里程碑 Arceau_lite · CP2 节点剩余 5 天高风险
- **语音助手 3.0（`desktop_assistant.py` + `templates/knowledge_base.html`）**：
  - 全局快捷键 `Ctrl+Alt+Space`（Win32 RegisterHotKey 独立线程消息循环，可用环境变量 `PT_HOTKEY` 自定义；单键拒绝注册避免干扰正常输入）：唤起悬浮窗并触发 `window.ptOnHotkey()`，正在播报时立即打断并开麦（barge-in），空闲时直接开麦；
  - 系统托盘常驻（pystray + 现有 `agent.ico`，菜单「显示悬浮窗 / 退出」），点最小化收进托盘不占任务栏；托盘提示显示实际生效快捷键；
  - 连续对话开关（`voiceLoopToggle`，localStorage 记忆）：语音提问 → 回答播报自然结束（或未开播报回答完成）后自动续听下一句；无声自动停麦并提示连续对话已暂停；手动点麦仍可单次提问；页面底部提示当前快捷键与托盘状态
  - 自检通过：`python desktop_assistant.py --selftest` 日志依次输出「悬浮窗启动 → 全局快捷键已注册：Ctrl+Alt+Space → 系统托盘图标已启动 → 页面已加载 → 悬浮窗已关闭」
- **智能体入口**：新增确定性路由 `follow_up`（哪些邮件还没回复 / 催一下某某 / 跟进…）、`risk_radar`（风险雷达 / 今日风险 / 比昨天 / 恶化…）、`today`（今日总控台 / 总控台 / 今天要忙什么 / 今日待办…），毫秒级直答；`conversation.py` 上下文守卫新增等待回复 / 催办 / 总控台 / 风险雷达关键词，短问不被上一轮项目名劫持；首页命令面板新增「今日总控台 / 等待回复雷达 / 风险雷达」3 个入口
- **依赖**：`requirements.txt` 新增 `pystray==0.19.5; sys_platform == "win32"`（托盘常驻）
- **实测（v13.10.0 服务）**：`/health` version 13.10.0 status ok，启动 4.9s，内存 42.2MB；`/today` 153ms、`/follow-ups` 26ms、`/risk-radar` 19ms 均 200；`/api/today` 0.70s（热）、`/api/follow-ups` Outlook 未运行时 9ms 明确提示 / Outlook 运行时列出 7 封等待回复、`/api/risk-radar` 0.49s；`ask-stream`「今日总控台」0.65s、「今天比昨天多了哪些风险」0.57s（命中风险雷达，🔴 2 · 🟡 5）、「哪些邮件还没回复」5.1s（真实扫描并列出 7 封等待回复）；快评测 5/5 通过（0.7s）；全量 `pytest tests` 通过
- **测试**：新增 `tests/test_v1310.py`（12 条：等待回复判定 / 排除自动抄送自己的副本 / 已回复不计 / 工作日阈值 / 中英文催办草稿 / 按收件人筛选 / Outlook 不可用提示；风险雷达指标 Δ / 红黄绿分级 / 无基线降级 / 仅里程碑节点逾期与临期 / 早报第五节；今日总控台并行聚合与六段 Markdown / 语音稿；3 条确定性路由与上下文守卫；快捷键解析（单键拒绝）；语音助手 3.0 前后端钩子存在性）；修复 `services/outlook_mail.py`、`services/risk_radar.py` 新增宽泛静默异常（改为 `logger.debug` 留痕）

## v13.9.0 (2026-12-28)

### 个人效率第三批：里程碑就绪度（MR1 倒计时）+ 收件箱简报 + 计划变更通知

- **里程碑就绪度（`services/milestone_ready.py` + `routes/productivity.py` + `templates/milestone_ready.html`，页面 `/milestone-ready`，API `GET/POST /api/milestone-ready`）**：以计划库当前主里程碑为靶心（Santos 自动取 `Santos MR1 plan` 的 MR1 FC → 2027-01-07），把项目快照与 Gate 速率外推合成一张就绪度卡片：
  - 倒计时：自然日 10 天 / 工作日 7 天（扣周末 + 2027-01-01 元旦）；数据快照时间与新鲜度；
  - 风险等级（高 / 中 / 低）+ 判定依据：剩余 ≤10 个工作日且 Blocker/Critical>0 判高风险；Blocker 未清零、FAIL 模块、速率外推 slip/impossible 均给出原因；
  - 指标缺口：未解决 CR 314（Major 256 / Critical 48 / Blocker 7 / Minor 3）、BC 55、FAIL 模块 21/96、健康分 44，以及「每工作日需净关闭 44.9 条 CR / 7.9 条 BC」；
  - 必须清零清单：未解决 Blocker 全列 + Critical 按模块排前 10（CR 单号 / 严重度 / 状态 / 模块 / 标题）；BC 集中模块 Top 5（Apps - iOS 10、FW_蓝牙电话_Call 10、Apps - Companion - Watch 6 …）；
  - 阶段节点条（MR1 start 已完成 → MR1 FC → DF → CF → RRR）与建议动作（DF 紧随 FC 仅 1 天需并行准备、BC 集中模块拉齐 owner 等）；
  - 问「MR1 FC 能按期吗」「距离 MR1 FC 还有多少天」即使不带项目名也会按里程碑名匹配到 `Santos MR1 plan`；页面一键复制正文 / 通过本机 Outlook 发送就绪度邮件（自动抄送自己）
- **收件箱智能简报（`services/inbox_brief.py` + 页面 `/inbox-brief`，API `GET/POST /api/inbox-brief`、`POST /api/inbox-brief/to-action`、`POST /api/inbox-brief/read`）**：
  - 只读取本机 Outlook 未读邮件（不自动改已读），按规则分为「需回复 / 待办 / 知会」三类，识别项目标签（Santos / Arceau Lite / Pasha / MR1 / NFC / Qira / ODM / OTA / iOS …）与截止提示（12月30日 / 明天 / EOD）；
  - 摘要去掉引用历史与 URL、截断 120 字，每条给出建议动作；Outlook 未运行时明确提示原因不抛异常；
  - Outlook 进程检测优先用 psutil（~0.1s），不可用时由 3.1s 降到 0.14s；
  - 页面支持逐封「+ 转行动项」（写入行动项看板，来源 inbox，带发件人 / 项目 / 截止日期）与「标记已读」（用户点击才执行）
- **计划变更通知（`services/plan_diff.py::build_change_notice` + `routes/plans.py` `GET /api/plans/<id>/change-notice` + 页面 `/plan-notice`）**：
  - 读取最新两次保存的 Diff，生成主题 `[计划变更通知] <计划名> 计划调整（时间）` 与完整邮件正文：变更摘要、节点变更明细表（原日期 → 新日期（±N 天）/ 状态变化）、新增 / 删除节点、下游未同步节点、影响提示（CF / Launch / 下游节点）；
  - 最近两次保存一致时明确提示「暂不需要发送变更通知」；页面可编辑主题正文、复制、通过本机 Outlook 发送（自动抄送自己）
- **早报/会前简报增强（`services/morning_brief.py`）**：新增「🎯 主里程碑」倒计时行——计划库当前主里程碑即使超出 7 天窗口也前置提示（如 Santos MR1 plan · MR1 FC 2027-01-07，还有 10 天 / 7 个工作日），`build_brief` 返回 `primary_milestones`
- **智能体确定性路由 + 上下文守卫**：新增「里程碑就绪度 / 能按期吗 / 距离 MR1 FC 还有多少天」「收件箱简报 / 未读邮件」毫秒级路由（发邮件/转发类问法不劫持到收件箱简报）；`conversation.py` 守卫扩展这些关键词；首页命令面板新增 3 个入口
- **测试**：新增 `tests/test_v139.py`（11 条：工作日计算扣周末与元旦、就绪度高/低风险与无计划降级、无项目名按里程碑匹配计划、BC 严重度排序与已完成节点不显示逾期、相邻节点并行准备提示、主里程碑倒计时与早报文本、邮件三类分类/项目标签/截止识别、注入邮件简报 Markdown 与不可用/空收件箱、RE/FW 前缀清理、变更通知有/无变更、确定性路由与项目不劫持、上下文守卫不串项目）；修正 `test_plan_schedule.py`、`test_report_metrics.py` 两处写死 `MR0 FC` 的旧断言为按计划库当前主里程碑校验（MR1 计划入库后主里程碑已切到 MR1 FC）；全量 `pytest tests` 通过
- **实测（v13.9.0 服务）**：`/health` version 13.9.0、boot 4.2–4.7s、内存 32.8–45.5MB；`/milestone-ready`、`/inbox-brief`、`/plan-notice` 页面 200（135ms / 20ms / 18ms）；`GET /api/milestone-ready?project=Santos` 0.20s（MR1 FC / 2027-01-07 / 10 天 / 7 个工作日 / 高风险 / BC 55 / 未解决 314 / Blocker 清单 55 条）；`ask-stream`：「MR1 FC 能按期吗」0.16s、「距离 MR1 FC 还有多少天」0.15s，均命中 Santos MR1 FC；「收件箱简报」Outlook 未运行时 0.14s 内明确返回「Outlook 未运行：打开桌面版 Outlook 后刷新即可读取未读邮件」；`GET /api/brief?scope=Santos` 0.17s，首段出现「🎯 主里程碑：Santos MR1 plan · MR1 FC（2027-01-07，还有 10 天 / 7 个工作日）」；`GET /api/plans/pl_d514910dc2/change-notice` 服务层验证生成 MR1 FC 状态变更通知；快评测 5/5 通过（0.5s）

## v13.8.0 (2026-12-28)

### 个人效率第二批：计划变更 Diff + CR 审批助手（中英） + 一页纸高管汇报 + 中英双语邮件

- **计划变更 Diff（`services/plan_diff.py` + `routes/plans.py`）**：新增 `plan_history` 表（同 `users.db`，`DB_DIR` 优先），计划库每次保存自动记快照（首次跟踪补旧版，内容未变不重复记）；`diff_nodes` 输出节点日期改动（含 ±N 天）/ 新增 / 删除 / 状态变化、里程碑是否移动（CF / FC / Launch / RRR）、下游未同步节点提示；API：`GET /api/plans/<id>/history`、`GET /api/plans/<id>/diff`、`GET /api/plan-changes?days=&scope=`；早报新增「三、计划变更（近 7 天）」小节（原项目快照顺延为四），日报末尾追加「附：计划变更（近 7 天）」不改变原有章节编号；智能体新增确定性路由「计划变更 / 计划 diff / 计划改了什么」；已为现有 4 条计划种入基线快照
- **CR 审批助手（`services/cr_approval.py` + `routes/productivity.py` + `templates/cr_approval.html` `/cr-approval`）**：输入一个或多个 CR 单号（正则提取、去重、保持顺序），直接读各项目快照指向的 CSV（不调模型、毫秒级），输出审批表：新增（近 7 天创建）/ 既有、严重度、状态、是否阻塞当前 MR（Blocker/Critical 未解决→阻塞；Major 未解决→可能阻塞）、是否影响本地化 / 安全 / OTA / 稳定性 / NFC / 蓝牙 / iOS 上架（按标题+模块关键词）、建议结论、可直接复制的中文审批意见与英文 comment；API `GET/POST /api/cr-approval`；智能体路由「EKSANTOS-10291 的审批意见 / CR 审批…」（只问状态不会误触发）；首页命令面板新增入口
- **一页纸高管汇报（`services/one_pager.py` + `templates/one_pager.html` `/one-pager`）**：汇总项目快照（健康分、未解决 CR、Blocker/Critical、FAIL 模块、解决率/通过率、数据新鲜度）、计划里程碑（逾期/7 天内到期）、行动项（逾期催办/跟进）、计划变更，规则拼装（不调模型）；输出 Markdown 预览 + 单页 16:9 紫色主调 PPTX（python-pptx，深紫底 + 紫色 accent + 4 KPI 卡 + 三栏「本周进展 / TOP 风险 / 需决策待跟进」+ 底部计划变更条）；`GET/POST /api/one-pager`（`pptx:true` 返回 `/static/generated/one_pager_*.pptx` 下载地址）；智能体路由「一页纸汇报 / 高管汇报 / 生成 Santos 一页纸汇报」
- **中英双语邮件 + 术语表（`services/mail_bilingual.py` + `templates/bilingual_mail.html` `/bilingual-mail`）**：中文要点 → 英文正式邮件（含英文主题与正文）；三套语气 `odm`（ODM 管理层：明确要求 + 截止时间）、`customer`（客户：礼貌安抚 + 承诺时间点）、`internal`（内部老板：结论先行 + 需决策事项），支持按关键词自动识别语气；内置 22 条术语表（CF / RRR / Quality Recovery Plan / bring-up / ODM / SOW / CR / HLD / PRD / DDS / OTA / L10n / SQR / CWV / MTTF / TestFlight / Bundle ID / eDART / MR / SPM / DRI / ETA），提示词强制统一译法并在页面列出「命中术语」；模型不可用时降级为「英文骨架 + 中文要点」不整封失败；页面可直接调 `/api/email/send`（本机 Outlook，自动抄送自己）发送；统一智能体在「发英文/双语邮件」请求中自动产出英文主题与正文
- **上下文守卫（`services/conversation.py`）**：早报/行动项守卫扩展「一页纸 / 高管汇报 / 计划变更 / 计划 diff / CR 审批 / 审批意见 / 审批助手」，短问不再被上一轮项目名劫持
- **实测（v13.8.0 服务）**：`/health` version 13.8.0、status ok，冷启动 4.6s、内存 46.7MB；`/cr-approval`、`/one-pager`、`/bilingual-mail` 页面 200；`GET /api/cr-approval?ids=EKSANTOS-10291 EKSANTOS-10425` 0.10s（真实数据：10291 既有 Major Closed→同意合入/可关闭；10425 新增→有条件同意）；`GET /api/one-pager?project=Santos` 0.35s（真实快照 健康分 44 / 未解决 314 / BC 55 / FAIL 21/96），`POST /api/one-pager` 生成 PPTX 0.076s（约 30KB，下载 0.005s）；`/api/mail-bilingual` 降级 0.015s，真实模型 ODM 语气 9.0s（英文主题 + 正文，命中 CF / Quality Recovery Plan / ODM / L10n / MR）；`ask-stream` 确定性路由：「生成 Santos 一页纸汇报」首字 0.063s / 总 0.068s（408 字），「EKSANTOS-10291 的审批意见」0.037s / 0.042s（941 字），「Santos 计划变更有哪些」0.015s / 0.019s（当前无变更，基线已种入）；英文邮件智能体流程实测 11.06s 生成英文主题与正文并弹确认卡片，取消后返回「已取消：发送邮件没有执行」（未真实发信）
- **测试**：新增 `tests/test_v138.py`（14 条：Diff 计算 / 历史回填去重 / 最近变更过滤 / 早报计划变更小节 / CR 单号提取 / 新增·既有·已解决判定 / 审批表与 Markdown / 空单号提示 / 一页纸构建与 PPTX 单页 / 语气识别与术语表 / 双语降级稿 / 模型输出解析 / 确定性路由 / 上下文守卫）；回归 `test_v137.py`、`test_silent_except_guard.py`、`test_unified_agent.py`、`test_agent_stream.py`、`test_conversation_v135.py`、`test_multiturn_context.py`、`test_report_render.py`、`test_daily_report_quality.py`、`test_report_actions.py`、`test_report_metrics.py` 全部通过

## v13.7.0 (2026-12-28)

### 个人效率第一批：每日早报 / 会前简报 + 行动项·承诺追踪看板 + 邮件即指令（手机输入口）

- **每日早报 / 会前简报（`services/morning_brief.py`）**：纯规则拼装、不调模型（毫秒级），三段式：① 计划库近 7 天逾期 + 未来 7 天到期节点（会前简报放宽到 14 天并可按项目过滤）；② 行动项逾期 / 3 天内到期 / 无日期未闭环数；③ 各项目快照（未解决 CR、Blocker/Critical、FAIL 模块、健康分、数据新鲜度，>24h 标「⚠️陈旧」）。支持 `GET /api/brief?scope=&ahead_days=`、`GET /api/meeting-brief?project=`；智能体问「早报 / 今日简报 / 会前简报」「行动项 / 承诺追踪」走确定性路由毫秒级直答；`to_speech_text` 去掉 Markdown 符号与 emoji 供 TTS 语音播报
- **定时任务新增两类**：`morning_brief`（每日早报，走既有邮件渲染 + 抄送自己规则）、`mail_command_poll`（每 5 分钟扫 `#指令` 邮件）
- **行动项 / 承诺追踪看板（`services/action_items.py` + `routes/actions.py` + `templates/action_items.html` `/action-items`）**：`action_items` 表（同 `users.db`）；一句话快速添加（自动解析 `@负责人` 与「明天 / 下周五 / 1月22日 / 2027-01-20」等日期）、从会议纪要 / 邮件粘贴文本按规则抽取候选、到期/逾期自动判定与排序、完成/重开/删除、**催办邮件草稿只生成不自动发送**（一键复制）；首页命令面板新增入口
- **邮件即指令（`services/mail_command.py` + `outlook_mail.fetch_recent_inbox / mark_mail_read`）**：手机 Outlook 给自己发主题 `#指令 <问题>` 的邮件 → 定时轮询未读邮件 → 去掉前缀后先过确定性路由表（项目状态/CR/计划进度/早报/行动项毫秒级直答），未命中再交给统一智能体（写操作确认一律自动取消并在回信里说明，不会因一封邮件真发信/建计划/建 CR）→ 本机 Outlook 自动回信（`【指令结果】` 标题，自动抄送自己）→ 原邮件标记已读 + EntryID 去重；只认本机 Outlook 账号 / 自有邮箱 / `PT_MAILCMD_ALLOWED` 发件人；Outlook 未运行时轮询直接跳过不拉起 Outlook；`POST /api/mail-command/poll` 可手动触发，`GET /api/mail-command/status` 看最近一次状态
- **实测（v13.7.0 服务）**：`GET /api/brief` 0.058s（8 个里程碑，其中逾期 2）；`ask-stream` 问「今日早报」首字 **0.137s** / 总 0.14s / 1091 字，问「行动项有哪些」0.05s；`POST /api/action-items` 一句话添加 0.013s（`@舟海` 与 `2026-12-27` 解析正确、逾期判定正确）；`/action-items` 页面 200；定时任务「每日早报」次日 08:30 发邮件给本人，「邮件即指令轮询」每 5 分钟一次，**16:08:45 首次自动执行成功：检查未读 13 封、处理 0 封（收件箱当前无 `#指令` 邮件）**；邮件指令执行链路实测：`Santos 今日状态` 2.16s、`今日早报` 0.15s、写操作类「给丰华发邮件」正确返回「用户取消了操作，未发送邮件」并提示需到桌面端确认；快评测 5/5 通过（共 0.6s）；全量 `pytest tests` 通过（exit 0）
- **测试**：新增 `tests/test_v137.py`（18 条：日期解析、快速添加、紧急度与生命周期、纪要抽取、催办草稿、早报/会前简报/空数据、语音稿去符号、上下文不被早报短问劫持、指令解析、轮询过滤+去重、指令优先走确定性路由、写操作自动取消、回信头、Action Blueprint API、调度分发）；全量 `pytest tests` 通过

## v13.6.0 (2026-12-28)

### 综述两段式 + 确认卡片持久化 + 发信/计划链路评测（附带修掉「取消后还回答已发送」）

- **综述两段式（首字提速）**：明确要「XX 状态综述」时不再干等模型 20+ 秒才出第一个字——`_route_status_row` 先 0.1s 吐出实时 CR 快照，再用 `---` 分隔续流 LLM 综述；`done.answer` 自动把第一段快照拼回去（客户端最终显示以它为准）。实测 `Santos 状态综述` 首字 **24.15s → 0.25s**，总耗时 56.0s → 53.2s（2417 字）
- **综述缓存 stale-while-revalidate**：`kb_synthesis` 新增 `_cache_get_stale`（12 小时内的旧综述不看数据时间戳直接给）+ `_refresh_stale_in_background`（同一「问题 + 项目」只跑一个后台刷新线程，用最新快照重算并写回缓存）：数据刷新后先秒回上次综述，后台再算新的；同一问题 10 分钟内缓存直接命中。实测重复问 `Santos 状态综述` 总耗时 **0.34s**
- **确认卡片持久化（SQLite）**：待确认的发邮件 / 飞书 / 写笔记等卡片在弹出时把「工具 + 参数 + 文案 + 过期时间」落到 `conversation_state`（name=`confirm:<id>`，TTL=240s）；服务重启 / 看门狗拉起后内存等待丢失时，`/api/agent/confirm` 走 `resolve_persisted_confirmation`：
  - 取消 → 直接清理记录，返回已取消（不执行任何动作）；
  - 确认 → 服务端按落库参数补执行该工具（先占位 `executing` 防连点重复执行），结果随响应 `result` 返回；前端把结果追加成一条 AI 回答（带「服务重启后补执行」前缀）
  - 已处理 / 超时 / 非本人 → 仍返回 404 与原来一致；`conversation` 新增通用 `save_state / load_state / delete_state / delete_states_before`
- **修复：取消写操作后仍回答「已发送」**（评测跑出来的真实 bug：`把 Arceau lite 的计划发给丰华` → 取消确认卡片 → 仍然回答「已通过本机 Outlook 发送」/「计划已发送给丰华」）
  - 根因：模型的流式 final 在确认之前就边生成边输出，或者取消后模型自行「汇报成功」，路由因已流式输出而忽略最终回答
  - 修复：① 已有取消的写操作且没有成功写操作时，后续 final 不再流式输出；② 收口时若回答为空 / 宣称已发送已创建 / 异常文本 → 强制改写为「已取消：<工具名>没有执行。」；③ `ask-stream` 的智能体 `done` 事件附带 `answer`，前端本就以 `done.answer` 为准替换显示；评测运行器同步按 `done.answer` 取最终文本
- **评测集扩展（`evals/multiturn.yaml` 6 → 8 个用例）**：新增 `mail_contact_confirm_cancel`（给丰华发邮件→通讯录解析收件人→确认卡片→自动拒绝→必须回答已取消且不能出现「已发送」）与 `plan_mail_confirm_cancel`（把 Arceau lite 的计划发给丰华→确认→取消）；`run_eval.py` 支持 `expect_confirm` / `expect_no_confirm` 断言（确认卡片一律自动拒绝，绝不真发邮件）；`explicit_summary_slow` 首字上限收紧为 1.5s
- **测试**：新增 `tests/test_v136.py`（14 条：两段式首字顺序与 done.answer 拼接、陈旧缓存 12h 上限 / 后台刷新只跑一次 / 过旧走新路径、确认落库→内存丢失后执行 / 取消不执行 / 过期拒绝 / 用户隔离 / drop 清库 / HTTP 持久化端点、取消后不谎报已发送（含流式抑制与异常 final）、SSE done 带 answer）；全量 `pytest tests` 通过
- **实测（v13.6.0 服务）**：评测 **8/8 通过**（5 个快用例共 1.2s；慢用例：`Santos 状态综述` 首字 0.25s / 总 53.24s、重复问 0.34s；`给丰华发邮件` 6.17s、`把计划发给丰华` 9.06s，均正确回答「已取消：发送邮件没有执行。」且未发信）
- **发现待评估**：`create_plan` 目前不经确认卡片直接落库（模型调用即创建）；本轮未改行为，后续可评估是否也要「先确认再保存」

## v13.5.0 (2026-12-28)

### 架构：会话层收口 + 确定性路由表 + 综述降级 + 多轮回归评测

- **新增 `services/conversation.py`（会话状态层）**
  - 把原来散在 `routes/knowledge_base.py`、`services/unified_agent.py` 里的多轮上下文逻辑（待澄清追问合并、指代补全项目、对话块 / 缓存签名）收口到一处；路由与统一智能体里的同名函数改为薄封装（保留旧名供测试与调用方使用）
  - 待澄清追问状态写入 `users.db` 的 `conversation_state(user_id, name, value JSON, updated_at)` 表（与库同路径口径 `DB_DIR` 优先），内存 `CLARIFY_CACHE` 仅作热缓存：服务重启 / watchdog 拉起 / 手机与桌面切换后，反问后的短答（「Santos」「丰华」）仍能自动合并回原问题；15 分钟 TTL 过期自动清理
  - `/api/clear-history` 同时清内存与 `conversation_state`（`conversation.clear_user`）
- **确定性问答路由表（`routes/knowledge_base.py`）**
  - 新增 `_DETERMINISTIC_ROUTES` + `deterministic_route()`：显式优先级 全项目汇总 → 多项目对比 → EBL → 计划进度 → CR 趋势 → 稳定性 → 单项目状态；`ask-stream` 主链路原来的 7 段串行 `if` 与 `_fast_deterministic_answer` 快速路径统一复用这一张表，单个 handler 异常时记录 debug 日志并继续往下试，不再中断整条链路
  - **综述降级**：单项目「状态 / 最近 / 怎么样」这类宽泛问法不再直接进 30–40s 的 LLM 综述，而是先 0.1s 返回实时 CR 快照，并在末尾提示「说『XX 状态综述』可把知识库里的里程碑 / 风险 / 进展串起来」；只有明确要综述（`kb_synthesis.wants_summary`：综述 / 总结 / 梳理 / 详细 / 分析 / 风险 / 汇报 / 周报…）才走流式综述
- **多轮回归评测集（`evals/multiturn.yaml` + `scripts/run_eval.py`）**
  - 6 个对话用例（稳定性→「那未解决的 bug 呢」、反问→「Santos」、全项目状态、Santos 近 20 天 CR 新增/解决、Arceau lite 计划进度、显式综述慢用例），逐轮断言 `contains` / `not_contains` / 首字与总耗时上限（`slow: true` 默认跳过，`--include-slow` 才跑）
  - 运行器对本地服务打 SSE、遇确认卡片自动拒绝（不发真实邮件），输出汇总表与 JSON 报告（`evals/reports/` 已加入 .gitignore）；结束时只清理本次新增的 `kb_chat_history` 行（`id > 开始前最大 id`）与本次写入的 `conversation_state`
  - 用法：`.\venv\Scripts\python.exe scripts\run_eval.py`
- **测试**：新增 `tests/test_conversation_v135.py`（12 条：落库/内存丢失后恢复、TTL 过期、清空、统一智能体别名共用状态、路由表优先级、快照+综述提示、显式综述才流式、doc_filter 跳过、handler 异常继续往下）；全量 `pytest tests` 通过
- **实测（v13.5.0 服务）**：评测 5/5 快用例通过——`Arceau Lite 的稳定性怎么样` 0.1s、`那未解决的 bug 呢` 0.1s、`看一下sos的状态。` → `Santos` 0.1s 快照（v13.4.8 同一链路为 5.4s 首字 / 39.1s 总）、全项目状态 0.1s、Santos 近 20 天 CR 0.1s、Arceau lite 计划进度 0.1s

## v13.4.8 (2026-12-25)

### 修复：上下文联系太差——追问 / 短答 / 指代被当成全新问题

- 根因 1（历史顺序反了）：`/api/ask`、`/api/ask-stream` 把 `_get_chat_history_from_db` 的倒序列表（最新在前）传给知识库：`_build_prompt` 的 `recent[-MAX_HISTORY_TURNS:]` 实际取到的是最旧 5 轮、还按新→旧排；`_retrieve` 的 `for h in reversed(history)` 第一问成了最旧的一问，「短问题联系上文」联系到了最早的对话
- 根因 2（智能体没拿到对话）：`unified_agent.run_stream` 没有 history 参数，路由也没传，模型看不到上一轮聊了什么
- 根因 3（反问后短答丢失）：回答是「你问的是哪个项目 / 请提供收件人的邮箱 / 要发给谁」这类反问时，用户下一句短答（「Santos」「发给我」「丰华」）被当成新问题，原问题直接丢了
- 根因 4（重开看不到历史）：`knowledge_base.html` 的 `loadChatHistory` 把 `/api/chat-history` 返回的 `{status, history}` 当数组遍历，刷新 / 重开悬浮窗后对话区永远是空的
- 修复（历史顺序）：路由新增 `_get_chat_context_turns`（时间正序，最早→最新）；`/api/ask` 与 `/api/ask-stream` 改传正序历史，RAG 链路复用同一份；`knowledge_base._history_oldest_first` 对历史顺序归一化（有 `created_at` 时按时间判断翻转），`_build_prompt` 取最近 `MAX_HISTORY_TURNS=5` 轮并按旧→新排，`_retrieve` 的「短问题联系上文」取到真正最近的一问；对话历史块补了一句「用于理解追问、指代与省略」
- 修复（智能体注入上下文）：`unified_agent.run_stream(..., history=...)` 新增最近对话（最近 3 轮、问题≤120 字、回答≤240 字）注入 `kb_agent._build_prompt(dialogue=...)`；回答缓存键加入上一轮对话签名，避免「那 XX 呢」串用旧答案；系统提示词新增「四、多轮对话」规则（同步精简其它条目，长度 4594 < 4600 上限）
- 修复（待澄清追问合并）：`unified_agent` 新增 `_is_clarify_answer` / `note_clarify` / `merge_pending_clarify` / `clear_clarify`（按用户保存、15 分钟 TTL）：反问式回答记下原问题，下一句 ≤16 字短答自动合并回原问题再执行（如「看一下sos的状态。」→「Santos」→「看一下sos的状态。 Santos」）；用户换成完整新问题时不合并并清掉旧状态；反问记录覆盖 `run_stream` 返回的反问与路由 `_clarify_projects` 的反问
- 修复（指代补全项目）：路由新增 `_context_project_name`：本轮没点名项目、且是「那未解决的呢 / 它稳定性怎么样」这类指代追问时，从上一轮的问题（优先）或回答里找回唯一提到的项目并补到问题上；上一轮提到多个项目或本轮是全局问法（所有 / 对比 / 排行…）时不补
- 修复（清空对话）：`/api/clear-history` 现在同时删 `kb_chat_history` 里该用户的记录并清掉待澄清状态（之前只清内存，清了之后旧话题还会影响新问题）；`/api/chat-history` 支持 `?limit=N`（默认 50、最多 200）
- 修复（前端历史回填）：`loadChatHistory` 兼容 `{status, history}` 与数组两种格式，倒序成时间正序展示最近 20 轮
- 测试：新增 `tests/test_multiturn_context.py` 22 条（历史顺序翻转 / 无时间戳保持 / `_build_prompt` 取最近 5 轮且旧→新；反问判定 7 种；合并与消费、长问题不合并、正常回答清空、TTL 过期；对话块格式化；`run_stream` 注入最近对话并记录反问；指代补全命中 / 跳过已点名项目 / 全局问法 / 多项目歧义 / 上一轮问题优先；`_get_chat_context_turns` 顺序）

## v13.4.7 (2026-12-25)

### 修复：「发个邮件给我，告诉我要完成 iOS 的上架工作」被反问发给谁 / 反问哪个项目

- 根因 1（收件人）：`email_contacts.recipient_from_text` 认「我」的正则要求「发…我」紧挨着，「发个邮件给我」中间夹了「邮件／给」就漏了；小模型调 `send_email` 时 `to` 填了无法解析的泛称，工具报错 → 界面停在「发送邮件 · 失败 / 请提供收件人的邮箱地址或姓名」，再问「发给我」又从头开始
- 根因 2（内容）：这句话是「让模型起草内容」的邮件，旧逻辑只有「口述正文 / 计划库 / 查项目数据」三条路，都不匹配就走「查项目数据」→ 缺项目 key 就反问「是哪个项目（例如 Santos / Arceau Lite）」，用户答「Santos」又被当成新问题去检索知识库
- 修复（收件人）：`email_contacts` 新增 `_SELF_ADDR_PATTERNS` / `_has_self_address`，认全「发个邮件给我 / 发邮件给我 / 给我发邮件 / 发邮件提醒我 / 发我邮箱 / 我自己的邮箱 / 抄送我」等说法；`(?<!告)` 排除「告诉我」、`(?!们)` 排除「我们」，点名了别人（「发个邮件给张伟，告诉他…」）仍发给别人
- 修复（内容）：统一智能体新增「内容生成型邮件」确定性流程（`_is_content_email` / `_content_topic` / `_content_kb_lookup` / `_content_email_flow`）：收件人解析（「我」→ 本人邮箱）→ 检索知识库（只保留与问题确有词语重叠的片段，排除同词不同义的排期片段）→ 模型起草 Markdown 正文 → 弹确认 → 本机 Outlook 发送并自动抄送本人；不再反问项目，也不再被当成查数据 / 查计划 / 发日报
- 兜底：模型调 `send_email` 但 `to` 为空或解析不出来时，`_normalize_action_args` 回到用户原话重新解析收件人；`_force_action` 的邮件分支同样接入内容生成流程；系统提示词补充「我＝本人邮箱」「让起草内容的邮件先 search_knowledge 再 send_email」规则
- 实测：原句走真实接口（SSE → 确认卡片「收件人：本人；主题：iOS 上架工作 - 2026-12-25」→ 确认）约 23 秒完成，确认卡片 15–23 秒内弹出，邮件经本机 Outlook 发出并抄送本人
- 测试：`tests/test_email_contacts.py` 新增 1 条（7 种「发给我」口语 + 「告诉我们」不误判）；`tests/test_unified_agent.py` 新增 5 条（内容邮件判定、主题提取、起草→确认→发送全流程、取消不发信、收件人兜底解析）

## v13.4.6 (2026-12-22)

### 修复：点击右上角置顶按钮卡死无响应

- 根因：置顶按钮经 pywebview 的 window.on_top 切换，其 Windows 实现是在 JS API 回调线程里直接改 WinForms 的 Form.TopMost；跨线程改 WinForms 属性会与 UI 线程互锁，窗口随即无响应
- 修复：改为用 Win32 SetWindowPos 切换 HWND_TOPMOST/HWND_NOTOPMOST（SWP_NOSIZE|SWP_NOMOVE|SWP_NOACTIVATE），不再触碰 pywebview/WinForms 的 TopMost 属性；置顶状态仍正常落盘
- 测试：tests/test_desktop_floating.py 更新置顶持久化用例，断言不再调用 window.on_top 且走 SetWindowPos 路径

## v13.4.5 (2026-12-22)

### 悬浮窗内存优化：空闲自动回收 WebView2 进程树 + 记住窗口档位/置顶

- 空闲内存回收：后台线程每 30 秒检查一次 WebView2 进程树 CPU，连续空闲（周期内 CPU 增量 ≤ 0.5s）时对浏览器/渲染/工具/崩溃上报进程做 EmptyWorkingSet，并整理自身工作集；对话、语音、播报等正在使用时不打扰。实测启动后空闲可从约 320MB 降到几十 MB，交互后再次空闲自动回落
- 窗口状态记忆：切换大小档位或置顶时自动保存到 `data/desktop_window_state.json`，下次打开恢复上次的大小档位与置顶状态（不存窗口坐标，避免不同 DPI 下位置/尺寸漂移）
- 回收节奏可用环境变量调参：`PT_WV_TRIM_FIRST`（默认 20s）/ `PT_WV_TRIM_INTERVAL`（默认 30s）/ `PT_WV_TRIM_MAX_CPU`（默认 0.5s）；`PT_WV_TRIM_DEBUG=1` 可打印每次空闲检查的 CPU 增量
- 测试：`tests/test_desktop_floating.py` 新增 4 条（状态读写与损坏兜底、置顶/尺寸持久化、空闲才回收/忙时跳过、真实进程树辅助函数）

## v13.4.4 (2026-12-22)

### 修复：悬浮窗点击后卡死无响应

- 根因：悬浮窗 WebView2 为省内存用软件渲染（`--disable-gpu --in-process-gpu`），v13.4.3 玻璃主题里大面积 `backdrop-filter: blur(36px)` 与整页 `background-attachment: fixed` 渐变在软件合成下每帧重算模糊，点击/聚焦触发重绘就把渲染进程卡死
- 修复：去掉全部 `backdrop-filter` 与 `background-attachment: fixed`，改用提高不透明度的半透明白面板（.60 / .78 / .88）+ 细亮边 + 内高光 + 柔和投影保持玻璃质感（壁纸是平滑渐变，无模糊观感几乎一致）
- 测试：`tests/test_desktop_floating.py` 增加禁止 `backdrop-filter: blur` 与 `background-attachment: fixed` 回归断言

## v13.4.3 (2026-12-22)

### 悬浮窗 UI 重设计：macOS 浅色玻璃风（glassmorphism）

- 桌面悬浮窗换成浅色磨砂玻璃主题：窗口内柔和彩色壁纸 + `backdrop-filter` 模糊的半透明白色面板，24px 大圆角、细亮边、内高光与双层柔和投影
- 标题栏改为 macOS 风格：左侧红黄绿三色圆点（关闭 / 最小化 / 切换窗口大小），居中标题 + 图标（可拖动），右侧独立置顶按钮
- 对话区适配浅色玻璃：用户消息为 macOS 蓝气泡，AI 回答无框深色正文；代码块、表格、工具步骤、确认卡片、推荐追问、来源抽屉、输入栏全部改为浅色玻璃质感，输入栏聚焦带蓝色光环
- 仅影响桌面悬浮窗（`?floating=1` 且非手机端）；手机端 /m 保持原深色极简；窗口底色同步调整为浅色避免启动闪黑，并强制浅色窗口边框
- 测试：`tests/test_desktop_floating.py` 新增玻璃主题断言（毛玻璃、三色圆点、浅色配色）

## v13.4.2 (2026-12-22)

### 运存优化：语音模型按需加载、闲时释放更积极、悬浮窗 WebView2 瘦身

- 启动不再预加载大模型：语音识别（SenseVoice 约 300MB）改为点麦克风时由 `/knowledge-base/api/speech-warm` 后台预热；知识库 embedding（ONNX 约 420MB）改为首次提问时按需加载（约 1.5s），启动只连库读文档，空闲时进程工作集从数百 MB 降到几十 MB
- 模型闲时释放阈值 30 分钟 → 15 分钟（`KB_IDLE_UNLOAD_SECONDS` / `PT_KB_SENSEVOICE_IDLE_SECONDS` 默认 900 秒，可用环境变量调回）；`release_idle` 现在连 faster-whisper 兜底模型一起释放
- `trim_working_set()` 增加 `msvcrt.heapmin()`：工作集回落后再把 MSVC 堆空闲块还给系统，压低进程「提交大小」
- 桌面悬浮窗 WebView2 瘦身：`--disable-gpu --in-process-gpu` 去掉独立 GPU 进程（约 150MB）、`--renderer-process-limit=1`、V8 堆上限 64MB、关闭后台联网/组件更新等；页面加载后切 `MemoryUsageTargetLevel.Low` 并对自身进程做一次 EmptyWorkingSet + heapmin
- 测试：`tests/test_memory_optim.py` 新增 5 条（闲时阈值、whisper 释放、启动不预加载语音、heapmin 安全调用、悬浮窗省内存参数）

## v13.4.1 (2026-12-22)

### 手机控制：/m 手机极简智能体页 + /mobile 控制台（二维码 + 公网 HTTPS 隧道，手机零安装）

- 新页面 `/m`：复用统一智能体的流式回答 / 确认卡片 / 语音输入 / 边出字边播报，套用悬浮窗的极简黑白布局，并针对触屏、刘海安全区、16px 输入防缩放微调；默认开启语音播报
- 新页面 `/mobile`（首页「手机控制」入口）：同一 Wi-Fi 直连与公网 HTTPS 两种入口的二维码、复制链接、一键开启/关闭隧道、重置手机免密令牌
- 手机免密：`data/mobile_token.json` 持久化随机 token，`/m/entry?t=` 校验后记住登录 7 天（`mobile-` 会话，不挤掉桌面端）；重置令牌后旧链接立即失效；未登录 / 失效链接显示极简扫码提示页 `/m/gate`
- 公网 HTTPS 隧道（`services/mobile_tunnel.py`）：用系统自带 OpenSSH 连 localhost.run 反向转发 `127.0.0.1:5000`，拿到 `https://*.lhr.life`（HTTPS 安全上下文下网页录音可用）；企业网络会拦截 api.trycloudflare.com，故不走 cloudflared；`desired` 落盘，服务重启后自动拉起
- 隧道访问闸门：经隧道（Host 为 `*.lhr.life` 或带 CF 转发头）只放行 `/m*`、静态资源与对话/语音/确认接口，访问设置、数据源、管理、控制台 API 等一律 404，整站不暴露公网
- 依赖：requirements.txt 增加 `qrcode==8.3.1`（本机生成二维码 PNG）；`.gitignore` 忽略 `data/mobile_token.json`、`data/mobile_tunnel.json`、`data/known_hosts_lhr`、`bin/`
- 测试：新增 `tests/test_mobile_access.py` 11 条；全量 pytest 通过

## v13.4.0 (2026-12-22)

### 智能体升级：任务流不再先吐「发不了」的泄气话；口述正文直接发出去

- 流式输出修正：任务请求（发邮件 / 生成计划 / 记笔记 / 发飞书 / 建 CR）里，模型只查了只读数据、还没碰任何行动工具就 final 一句「信息不足，无法直接发送邮件，需要先查询…」时，这句话不再边生成边流给用户（马上会被确定性补跑「查数据 → 弹确认 → 发送」的结果取代）；模型真的调用过行动工具（包括用户点了取消的确认）后的 final 仍照常流式
- 「发给某人」+ 口述正文：`services/unified_agent.py` 新增 `_explicit_message_body()`——「发给丰华：明天评审改到 15:00」「给丰华发一下：本周五我不在」「发给丰华，内容：…」「告诉丰华，明天下午开会」这类指令，冒号 / 逗号后用户口述的文字直接作为邮件正文和主题（取正文前 18 字），不再被当成查数据请求而默认发项目状态摘要
- 防误判：「把 Santos 的稳定性问题发给丰华」「把 Arceau Lite 的新项目计划发给丰华」仍走查数据 / 计划库；「主题：xxx」不当正文；`15:00` 这类时间里的冒号不当正文分隔；「告诉丰华明天开会」这种没有分隔符的表述不硬拆
- 测试：`tests/test_agent_stream.py` 新增 1 条（只读后 final 不流式 + 强制补跑接管）；`tests/test_unified_agent.py` 新增 12 条（口述正文提取正例 5 + 反例 6 + 强制补跑用口述正文而非数据 1）；全量 pytest 通过

## v13.3.46 (2026-12-22)

### 「发给某人」类指令默认走发邮件

- 需求：用户说「发给丰华」「给丰华发一下」「把计划发一份给丰华」「转给王永硕」「抄送我」这类话时经常不带「邮件」二字，之前只有部分说法能识别成发邮件，其他会落到普通问答 / 反问渠道
- 统一智能体 `services/unified_agent.py` 新增 `looks_like_send_to_someone()`：识别「发给 X / 发送给 X / 转发给 X / 转给 X / 抄送给 X / 抄送 X / 寄给 X / 推送给 X / 给 X 发… / 发一份…给 X / 发到 X」等口语，未明确指定飞书 / 微信 / 钉钉 / Teams / 短信等其他渠道时一律默认按发邮件（本机 Outlook）处理；明确说飞书的仍只走飞书通知
- 防误判：「开发到 / 研发到 / 分发到」「抄送谁比较合适」等不会触发；`detect_action_intent` 的邮件意图改用该判断，命中后确定性补跑 send_email 流程（取最近查询结果或项目状态摘要 → 展开确认框 → 本机 Outlook 发送）
- 系统提示词同步加规则：这类指令直接走 send_email，不要反问「用什么方式发」；内容没说时用最近查询结果或项目状态摘要（同时压缩了提示词其余表述，总长仍控制在 4600 字以内）
- 测试：`tests/test_unified_agent.py` 新增 20 条（12 条默认发邮件正例 + 7 条飞书 / 开发到等反例 + 1 条 helper 测试）；相关测试与全量 pytest 通过

## v13.3.45 (2026-12-22)

### 功能改名：「生成计划 / 计划生成器」统一改叫「计划库」

- 导航菜单、页面标题（`/plan-generator` 的 nav_title 与 `<title>`）、首页工具磁贴（原「计划生成」）、组件工具列表、智能助手页标签、里程碑看板/项目工作台/发布检查单/会议纪要里的入口文案，全部改为「计划库」
- 智能体与项目助手的提示文案同步：取计划邮件的页脚改为「以上内容取自『计划库』（计划 id）」，找不到计划时提示「请先在『计划库』里生成并保存计划」；报告门禁提示改为「请在『计划库』中创建并保存」
- 「生成计划」作为动作（AI 帮你生成一份计划、保存按钮、请先生成计划的提示、默认计划名「AI 生成计划」）保留不变
- 路由 `/plan-generator`、接口、数据表均未改动，旧链接与数据完全兼容；README 与部署说明同步更名

## v13.3.44 (2026-12-22)

### 邮件排版优化：智能体发出的邮件改为黑白极简、Outlook 桌面端可见

- 问题：智能体发出的计划邮件顶部一大片空白、表格表头一行看不见字——旧模板的页头 / 表头用了 CSS 渐变紫底白字，Outlook 桌面端（Word 渲染引擎）不支持渐变，白字落在白底上；再加上蓝色左边框、紫色装饰，整体偏「AI 味」
- 方案：`services/agent_tools.py` 新增 `_EMAIL_INLINE_STYLES` / `_email_inline_css` / `_email_kind_label` / `_email_project_title` / `_render_agent_email_html`，`_send_email` 改为统一调用 `_render_agent_email_html`
  - 页头：纯色深色（#1d1d1f）+ 白色标题，左上是 `POTENTIAL TOOLS · 项目计划 / 项目日报 / 项目周报 …` 小标签，下方是项目标题与日期
  - 正文：Markdown 转 HTML 后全部补内联样式（黑白灰），表格表头浅灰底（#f5f5f7）+ 深色字（#1d1d1f），细边框 #e8e8ed；引用块改为灰色左细线 + 浅灰底
  - 外框：浅灰页面底（#f5f5f7）+ 居中白色卡片（最大宽度 820px），页脚「此邮件由 Potential Tools v… · 智能体自动发送」
  - 修复旧版内联样式正则误伤标签的隐患：`<th` 规则不再命中 `<thead>`、`<p` 规则不再命中 `<pre>`
- 测试：新增 `tests/test_email_html_style.py` 10 条（无渐变 / 无紫色、页头纯色深底、表头浅底深字、`<thead>` 与 `<pre>` 不被误伤、表格单元格无多余 `<br>`、页脚带版本号、无上下文时从正文推断项目名、主题关键词决定小标签、标题 HTML 转义）；邮件相关测试与全量 pytest 通过

## v13.3.43 (2026-12-22)

### 发信规则：所有发出的邮件都自动抄送自己

- 需求：发出的所有邮件统一抄送自己（自有邮箱取通讯录里标记 is_self 的联系人）；之前只有手动在收件人里说「抄送我」才会带 Cc
- 统一发信层 `services/mail_transport.py` 新增 `self_cc_address()`（通讯录 is_self 联系人 → 发件邮箱配置 → 本机 Outlook 默认账号兜底）与 `ensure_self_cc(mime_msg)`（幂等：无 Cc 就补上、已有 Cc 就追加、已在 To / Cc / Bcc 里不重复加）
- 在 `send_mail()` 与 `send_via_outlook()` 两处统一注入：设置页测试邮件、/api/email/send、定时任务日报 / 周报、智能体 send_email、报告推送、CR 催办等所有发信入口自动带上自己的 Cc；SMTP 排障兜底时 RCPT 列表同样包含自己；`send_mail` 返回新增 `cc` 字段，消息里写明「已抄送 xxx」
- 确认卡片（`_format_confirm_details`）的 send_email 增加「抄送：xxx（自动抄送你本人）」一行；发邮件成功的回复写明「抄送：xxx（已自动抄送你自己）」；系统提示词同步说明
- 测试：新增 `tests/test_self_cc.py` 12 条（补 Cc / 追加合并 / 幂等 / 已在 To 或 Cc 不重复 / 无自有邮箱时 no-op / send_mail 与 send_via_outlook 交给 Outlook 的 MIME 带 Cc / SMTP 兜底 RCPT 含自己 / self_cc_address 优先级）；全量 pytest 通过
## v13.3.42 (2026-12-22)

### 发计划邮件：从「生成计划」计划库取项目计划，整理成 Markdown 正文发给通讯录里的人

- 场景：「发个邮件告诉丰华，Arceau Lite 的新的项目计划，整理发给丰华」——原来发邮件补跑只认 CR / 稳定性 / 进度 / 文档数据，正文取不到「生成计划」保存的计划（计划在 plans 表，不在 CR 快照里）
- 新增 agent 工具 `get_plan`（`services/agent_tools.py`，接入统一智能体工具清单）：读取计划库某份计划的完整节点（节点名 / 类别 / 日期 / 负责人 / 里程碑 / 状态 / 备注）；不传 plan_id 时按 keyword（项目名先归一成项目 key，如 Arceau Lite → EKARCEAULT；也可点计划名关键词如 Bring up）或 project_key 找，同项目多份取最近更新的那份；模型主动调用时把结果直接转成 Markdown 表再喂回（省 token、好抄进正文）
- `_force_action` 发邮件分支新增「计划邮件」判定（`_wants_plan_email`：问句含 计划 / 排期 / 里程碑 / plan 且不含 CR / 稳定性 / 进度 / EBL / 周报 等数据词）：按项目 key 从计划库取最近更新的计划 → `_format_plan_markdown` 整理成「概要 + 关键计划周期 + 关键里程碑表 + 全部节点表」Markdown → 照常弹确认卡 → 本机 Outlook 发送；计划库里没有该项目计划时明确提示「没有发送，请先在生成计划里保存」，不会误发 CR 快照
- 收件人仍走通讯录解析：「丰华」按拼音命中 杨丰华 yangfh@motorola.com；行动意图识别补充「把 XXX 发给 / 转给 某人」口语说法（省略「邮件」二字也能识别为发邮件任务）
- 系统提示词新增规则：把项目计划 / 排期发出去先 get_plan 再 send_email
- 测试：新增 `tests/test_plan_email.py` 8 条（计划邮件判定 7 组、get_plan 取最新 / 点名 / plan_id / 找不到、真实流程「发个邮件告诉丰华…」确认卡含计划名与节点、同意后发出正文含里程碑表 + 全部节点表 + 状态中文、计划缺失时明确提示且不调用发送）；全量 pytest 通过
- 实数据预演：pl_eab3e34b81「Feature Dev Plan（ARL CP0-CP2）」（EKARCEAULT，26 节点 / 3 里程碑，更新 2026-12-22 12:15）→ 正文 3945 字，主题「Arceau_lite 项目计划：Feature Dev Plan（ARL CP0-CP2） - 2026-12-22」，收件人 杨丰华 yangfh@motorola.com
## v13.3.41 (2026-12-22)

### 智能体再提速：纯问答不再进智能体循环（风险评估等题省 7~8 秒）+ 系统提示词瘦身 22% + 反问误伤修复

- 线上实测（v13.3.40 部署后）：弱模型在纯问答里两轮（含提醒）都不调任何工具——「给我做个 Santos 项目的风险评估」在智能体里耗 7.9s 后回退（首字 10.83s、总 37s）；「帮我按标签看看当前未解决的 CR 分布」耗 6.9s 回退后还被反问「你问的是哪个项目？」。而路由自己的确定性直达 / 综述合成 / 知识库 RAG 本来覆盖这些题
- `needs_tool_agent` 收紧为白名单：纯问答一律不进智能体循环，仅「计划库 / 我的计划 / 计划列表」这类路由没有对应能力（只能靠 agent 工具 `list_plans`）的问题保留进入；任务请求（发邮件 / 生成计划 / 记笔记 / 发飞书 / 建 CR）照旧走智能体 + 确定性补跑
- `_clarify_projects`：跨项目全局问法（标签 / label / 分布 / 排行 / 排名 / 各项目 / 所有项目 / 全部项目 / 对比 / 整体 / 汇总）不再反问「你问的是哪个项目？」，交给后续数据 / 检索链路；普通「当前有哪些未解决的 CR」仍反问
- 系统提示词瘦身：`_agent_tool_lines` 参数说明压到 28 字、工具描述压到 46 字（`_brief_desc`，尽量在标点处截断），`_SYSTEM_TMPL` 按原语义重写（规则、工具名、输出格式、Outlook 说明一条不少）：5474 → 4274 字符（-22%），减少每轮 prefill
- 启动预热：app.py 知识库预热线程里顺带调用 `kb_agent._intent_hint('预热')`，消除首个问题 2.98s 冷启动（加载趋势 / 稳定性 / 进度 / EBL 规则模块）
- 测试：`tests/test_agent_stream.py` 更新 `needs_tool_agent` 门控用例 + 新增提示词瘦身哨兵（<4600 字且工具/规则齐全）、反问误伤用例；全量 pytest 通过
## v13.3.40 (2026-12-22)

### 统一智能体提速：普通文档问答不再空跑智能体（省 5~6 秒）+ final 回答边生成边出字

- 根因 1（白跑两轮）：`Santos 的闹钟功能是怎么设计的` 这类普通文档 / 概念问答，走统一智能体后小模型两轮都直接给 final、不调任何工具（日志「统一智能体未调用任何工具，转默认问答链路」），实测 0→5.89s 全浪费，回退后首字 9.01s；同一问题直接走普通 RAG 首字仅 3.18s
- 新增 `unified_agent.needs_tool_agent(question)`：非任务类问题只有预判要查项目数据（`kb_agent._intent_hint` 命中工具，或措辞含标签 / 稳定性 / CR / bug / blocker / 进度 / 报告 / 趋势 / 评估 / 风险等；英文关键词按整词匹配，`cr` 不误伤 describe / screen）才进智能体循环；否则路由直接落到下方知识库 RAG 流式链路
- 根因 2（整段憋着）：统一智能体 `final` 回答原来是一次性生成完才作为一个 token 发给前端，界面要等整段结束才出字（流式语音播报也跟着等）。新增 `_AnswerSniffer`：用 `get_llm_stream` 流式调用模型，从 JSON 里增量抠出 `"answer"` 字段并按 JSON 规则解码（`\n` `\"` `\uXXXX` / emoji 代理对 / 跨 chunk 截断的转义都处理；工具调用轮次没有该字段则无输出）
- `run_stream` 仅在已拿到工具结果后开启流式 token 事件（首轮被 nudge 重答 / 交回普通链路的 final 不会先闪出来）；历史存在时 `max_tokens` 1400→2200；JSON 被截断但正文已流出的以已输出正文收口，不再重试整段
- 路由 `ask-stream` 的 agent 分支：转发 `token` 事件（前端流式追加 + 流式 TTS 直接生效）；已流式输出时不再整段补发 `final`，也不再在末尾报错时回退普通链路（避免回答追加第二遍）
- 测试：新增 `tests/test_agent_stream.py` 9 条（sniffer 转义 / 代理对 / 逐字符喂 / thought 内伪答案不误取、needs_tool_agent 门控、流式 token 拼回正文、首轮流式抑制、截断收口、路由转发不重复 / 流式失败不回退 / 纯文档跳过智能体）；`tests/test_unified_agent.py` 的 `_patch_llm` 同时接管 `get_llm_stream`；全量 pytest 通过
## v13.3.39 (2026-12-22)

### 检索提速：整库 chunk 快照缓存，单次检索 0.8s → ~0.05s

- 根因：`query()` 每个问题都要 `collection.get(include=[\"documents\", \"metadatas\"])` 拉全库 18580 个 chunk（BM25 命中映射 + 排期/指标/CR/名单语义触发扫描要用），实测冷 2.4s、热 0.8s，占一次检索耗时的 80% 以上，还每次都重新分配几万个对象
- 新增 `KnowledgeBase._get_all_chunks()`：整库 ids/documents/metadatas 取一次缓存在内存（带锁防并发重复取，常驻约 45MB）；`add_document` / `delete_document` 立即失效，`_CHUNKS_CACHE_TTL=600` 秒兜底外部改动；`query()` / `full_text_search()` / BM25 重建统一走它（重建 BM25 时顺带把快照填好，不再取第二遍）
- 实测（独立进程，18580 chunk）：热检索 0.77~0.88s → 0.00~0.13s（示例：Arceau Lite feature list 0.80s→0.00s、排期成员名单 0.78s→0.05s、功耗续航 0.88s→0.13s、稳定性问题 0.77s→0.03s）；进程启动后台预热已完成首次整表读取，用户第一个问题即为热态
- 缓存防膨胀：`_answer_cache` 上限 300 条（`_put_answer_cache` 淘汰最旧；每条带 1024 维 q_emb，无上限时语义缓存逐条点积越来越慢、内存只增不减）、`_embedding_cache` 上限 500 条（超限清空）
- 测试：新增 `tests/test_perf_retrieval.py` 3 条（答案缓存上限淘汰最旧、embedding 缓存上限、连续检索只整表 get 一次）+ `tests/test_bm25_compact.py` 扩充 4 条（快照缓存复用、delete/add 失效、query 复用快照）；全量 pytest 通过

## v13.3.38 (2026-12-22)

### 内存再压一档：BM25 紧凑倒排索引 + 缓存签名不走整表（多组件进程 1.31GB → 1.05GB）

- `SimpleBM25` 重写为 numpy 紧凑倒排索引：词表映射为整数 id，倒排表压成 CSR（`post_off` / `post_docs` uint32 / `post_tfs` uint16），`doc_len`/`idf` 用 float32 数组；原来 325 万个 token 字符串 + 175 万个 Counter 词频常驻的 ~285MB 降到 ~25MB，缓存文件 39MB → 12.4MB
- 检索公式、分词（英文 `[a-z0-9]+` 词 + 中文 2-gram）、k1/b 不变：6 条典型查询与原实现 top20 顺序完全一致、每条分数差 0.00000，速度还快 10~20 倍（0.02s → 0.001s）
- BM25 缓存升级为 `bm25_cache_v2.pkl`，旧的 `bm25_cache.pkl` 不再读取并在重建时自动清理；缓存命中加载 0.06s（旧 1.7s、重建 5.8s）
- 缓存签名不再用 `collection.get(include=[])`（chroma 哪怕只要 ids 也要把整表读进对象，实测多占 ~196MB）：新增 `_collection_ids_fast()` 只读打开 chroma 的 sqlite 取 `embedding_id order by rowid`，顺序与 chroma 返回实测一致（签名相同），只占 ~1MB / 0.01s，异常自动回退 chroma get
- 缓存命中时完全不取 18580 条正文（旧写法每次冷启动都取回 ~270MB）；只有真要重建时才 `get(include=[\"documents\"])` 并在建完后 `del` + `gc.collect()`
- 实测（独立进程，知识库 18580 chunk）：embedder 435MB → 加载 BM25 462MB（旧 987MB）→ 首次检索含 hnsw 707MB（旧 990MB）→ SenseVoice 预热 1024MB（旧 1288MB）→ 识别 1049MB（旧 1315MB）；线上 app.py 进程 1.32GB → 约 1.05GB
- 测试：新增 `tests/test_bm25_compact.py` 7 条（与朴素 BM25 逐条等价、空/异常输入与 pickle 往返、sqlite 签名读取与回退、缓存命中不取正文、缓存未命中建 v2 并清旧缓存、签名不匹配自动重建）；全量 pytest 通过

## v13.3.37 (2026-12-22)

### 内存优化：服务常驻 2.5GB → ~1GB（Embedding 换 ONNX int8，不再加载 torch）

- 根因：知识库 embedding 用 sentence-transformers + torch 跑 bge-large-zh-v1.5(fp32)。实测 `import torch` 就多开 30+ 线程；模型加载后进程 830MB，第一次 encode 后工作集飙到 2.0GB、提交 3.4GB——服务 2.5GB 内存里七成是这个模型
- 改为 onnxruntime 跑权重 int8 量化的 ONNX 模型（`models/bge-large-zh-v1.5-onnx/model_int8.onnx`，311MB，不入库）：会话加载后 RSS ≈ 410MB、任意输入后 ≈ 420MB；单条查询 0.02s（torch 0.18s）、8 条文档 0.12s
- 关键细节：`SessionOptions.enable_cpu_mem_arena=False` 关闭 CPU 内存池——开着时一批 4×400token 会把 RSS 顶到 690MB、32 条到 2.5GB 且不归还；批大小固定 4、最大长度 512；推理加锁，同一时刻只跑一路
- 检索质量核对（知识库 18580 个 chunk，10 条典型提问）：与 torch 版 top10 重合 8.9/10、top1 一致 8/10，相似度分数只差 ~0.005（0.641 vs 0.631）；hybrid 检索 + LLM 生成不受影响
- 兜底：ONNX 模型缺失 / 加载失败自动回退 sentence-transformers；`PT_KB_EMBED_ENGINE=torch` 可手动切回，`PT_KB_EMBED_ONNX_DIR` 可指定模型目录
- 闲时释放：embedding 阈值 60 → 30 分钟（ONNX 重载 ~1.5s）；新增 SenseVoice 闲时释放（30 分钟无语音提问释放 ~300MB），前端「点麦克风」那一刻先调 `/knowledge-base/api/speech-warm` 后台预热，说完即用无感；释放后调 `EmptyWorkingSet` 把空闲堆还给系统
- 依赖：`requirements.txt` 显式声明 `onnxruntime==1.32.0`、`tokenizers==0.23.3`；README 补充本地模型下载说明（models/ 不入库）
- 测试：新增 7 条（模块顶部不 import torch、默认走 ONNX、缺失回退 sentence-transformers、ONNX 输出维度/归一化/相似度、trim_working_set、SenseVoice 闲时释放、speech-warm 接口+前端触发）；全量 pytest 通过

## v13.3.36 (2026-12-22)

### 语音识别提速 20~100 倍：主引擎换成 SenseVoice（sherpa-onnx ONNX int8）

- `services/speech.py`：`transcribe()` 默认走 SenseVoice-Small（非自回归，CPU 上 RTF≈0.025），实测 5 秒中文语音 0.10~0.15 秒出字、40 秒长录音 1.2 秒；原来 faster-whisper large-v3-turbo 实测 4~19 秒（两遍解码最慢近 30 秒）
- 模型目录 `models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/`（239MB，已加入 `.gitignore`，不入库）；可用 `PT_KB_SENSEVOICE_DIR` 指定目录、`PT_KB_ASR_ENGINE=whisper` 切回旧引擎
- faster-whisper 保留为兜底：SenseVoice 模型缺失或识别抛异常时无缝回退，用户无感；平时不加载（省 1.5GB 内存、启动预热 1.3 秒完成）
- 超过 25 秒的录音按最安静位置切片依次识别，避免 SenseVoice 30 秒上限丢尾音；识别器同一时刻只跑一路解码（加锁）
- 纠错规则补齐 SenseVoice 的常见写法：「Sandals / Santus / santos(小写)」→ Santos、小写 blocker / critical / cr → Blocker / Critical / CR；注意用 ASCII 字母边界而不是 `\\b`（中文也算 `\\w`，「Sandals当前」用 `\\b` 匹配不到）
- 前端静音断句 `VOICE_SILENCE_MS` 2.8 秒 → 2.0 秒（介于最早会截断的 1.4 秒和偏慢的 2.8 秒之间）：识别本身已 0.2 秒级，说完到出字 ≈ 2.2 秒
- 依赖：`requirements.txt` 增加 `sherpa-onnx==1.13.8`；启动预热注释同步更新
- 测试：新增 6 条（默认走 SenseVoice 不加载 whisper、SenseVoice 失败回退 whisper、强制 whisper 模式、长音频切片不丢样本、SenseVoice 英文变体纠错、模型缺失优雅报错）；全量 pytest 通过

## v13.3.35 (2026-12-22)

### 智能体「发送日报 / 周报」= 定时任务里那份报告

- 新增 `scheduler.build_report_email()`：与定时任务 daily_report / weekly_report 分支同一套管线现场生成（generate_daily_report → Markdown → HTML → 趋势图内嵌 PNG → 邮件外框），主题 `【项目日报】Santos - 日期`；默认复用现有快照，不触发 eDart 全量刷新
- 抽出 `scheduler._render_report_email_html()`：定时任务执行与智能体发日报共用同一份排版代码，两条入口内容完全一致
- 统一智能体新增确定性流程 `_send_report_email_flow()`：说「发送 Santos 日报 / 把周报发我邮箱」时不再让模型拼 CR 状态摘要，而是找项目定时任务 → 解析收件人（点名的联系人/邮箱优先，没点名默认发本人邮箱）→ 生成同口径报告 → 确认卡片展示来源/收件人/主题/正文 → 通过本机 Outlook 发出
- 支持说法：「发送日报」「发送 Santos 日报」「把 Santos 的周报发我邮箱」「发一份 Arceau Lite 的日报给张三」；只说「发送日报」且存在多个项目定时任务时反问要发哪个项目；「定时任务里有哪些日报」「把日报发到飞书」不会被误判成发日报邮件
- 顺带：确定性发信成功文案与系统提示统一为「本机 Outlook」（不再出现「公共邮箱 SMTP」字样）
- 测试：新增 11 条（意图识别正/反例、走定时任务同口径生成并发送、取消不发、多项目反问、build_report_email 管线同源）

## v13.3.34 (2026-12-22)

### Outlook 自动拉起更稳

- 等待上限 45s → 90s（断开重连后首次冷启动可能较慢）
- 启动 15 秒后若进程已不在，自动再拉起一次
- 实测：优雅退出 Outlook 后发信，4.9 秒自动拉起并发出，通道 outlook
## v13.3.33 (2026-12-22)

### 邮件只走本机 Outlook，彻底去掉公共邮箱发信分支

- mail_transport.send_mail：Outlook 发不出去就直接报错（「邮件只走本机 Outlook，公共邮箱未参与发信，邮件没有发出」）；只有显式设置 PT_ALLOW_SMTP_FALLBACK=1（排障）才允许临时兜底
- scheduler._send_scheduler_email：删掉定时日报自带的整套 SMTP 兜底代码，和其余入口一样直接走 Outlook；实测返回「已通过本机 Outlook 发送」
- 设置页去掉「允许兜底」勾选框，文案改为「邮件只走本机已登录的 Outlook；公共邮箱仅用于连通性排查」
- 新增守卫用例 test_no_module_bypasses_the_outlook_channel：全仓扫描，除 mail_transport 外任何模块不许 .sendmail() / send_via_smtp()
- 顺手修了两类随时间飘的测试：告警日志用固定日期查 recent_events(days=7) 会过期；日报测试没隔离实时计划库导致 _phase_risk 翻转
## v13.3.32 (2026-12-18)

### 发信一律走本机 Outlook（不再静默改用公共邮箱）

- 定位到根因：机器上跑的是「新版 Outlook」(olk.exe)，它不支持 COM 自动化；经典 Outlook 已安装但没在运行，Dispatch 报 80080005 服务器运行失败，旧逻辑于是回退到公共邮箱 SMTP —— 看起来就是「没用 Outlook」
- 新增自动拉起：连不上 COM 时用注册表 App Paths 找到 OUTLOOK.EXE，后台以 /recycle 启动并每 2 秒重连，最多 45 秒（实测 3.9 秒连上）
- 公共邮箱兜底默认关闭：Outlook 发不出去就直接报错，绝不偷偷换通道；需要兜底请在「设置 → 邮件」勾选「允许使用公共邮箱 SMTP 兜底」
- 设置页补开关、提示文案同步更新；send_email 工具要求回答里说明发信通道
## v13.3.31 (2026-12-18)

### 修复：语音播报按钮被撑成椭圆

- 移动端全局样式给 button 加了 min-width:44px，小窗里把 26px 圆形按钮拉成 44×26 的椭圆；已按小窗作用域收回 min-width / min-height，图标居中 13px
## v13.3.30 (2026-12-18)

### 悬浮窗视觉重设计（Apple 式极简黑白）

- 标题栏收到 34px、去掉分隔线，四个窗口按钮改 24px 悬停溶解，图标统一 13px 线条
- 空态垂直居中：标题「有什么要办的？」+ 一行说明 + 三行无框细线示例（hover 只换字色）
- 输入区合并为一条 16px 圆角容器：语音播报 / 输入 / 麦克风 / 发送同处一行，focus 只提亮描边
- 压掉移动端全局样式对 input 的 44px / 16px / #242428 强制覆盖，消除「框中框」
- 对话区去框：用户消息改浅色药丸（右下收角），AI 回答改无边框正文，不再两层深色盒子
- 覆盖 360×520 / 440×640 / 300×400 三档，输入框均可见可点（新增回归断言）
## v13.3.29（修复悬浮窗没有输入框）

- **修复**：悬浮窗里看不到输入框 / 麦克风 / 发送按钮。原因是全站导航栏（52px）在悬浮窗模式下没被真正隐藏（模板内联样式优先级更高），把聊天区整体往下推了 52px，而外壳高度仍按 `100vh - 38px` 计算，导致最底部的输入区被挤出窗口外。
- **改法**：悬浮窗外壳改为固定在自绘标题栏下方（`position: fixed; top:38px; bottom:0`），不再受页面其它元素高度影响；同时隐藏 `#ptNavBar` / `.pt-nav-bar` / `.page-fade` / `.skip-link`，聊天区 `min-height:0` 可正常收缩滚动，输入栏 `flex:0 0 auto` 常驻底部。
- **小窗更紧凑**：悬浮窗隐藏文档统计块，示例只保留 3 条，标题与间距收紧，360×520 首屏即可看到并点击输入框。
- 实测 360×520 / 440×640 / 560×780 / 300×400 四种尺寸：输入框可见、可点击、可聚焦输入；新增布局回归用例。

## v13.3.28（邮件通讯录：语音说姓名直接找到邮箱）

- **新增邮件通讯录**：本地 `data/email_contacts.json` 保存姓名、邮箱、别名、备注、常用标记；支持「设置 → 邮件通讯录」手动添加、搜索、设为常用、删除、批量粘贴导入（姓名, 邮箱 / 姓名 <邮箱> / 邮箱, 姓名），以及「从本机 Outlook 导入」（COM 调用带 25 秒超时，Outlook 卡住也不拖死页面）。
- **语音 / 口语收件人直接解析成邮箱**：发邮件时收件人说「张伟」「老张」「张威」（拼音同音字）都能匹配到通讯录里的邮箱；说「我 / 我自己 / 发我邮箱」→ 通讯录里标记「我的邮箱」的联系人，其次设置里的发件邮箱；多个同名候选时不瞎选，明确列出候选请用户确认；找不到就如实提示，不编造地址。
- **全链路接入**：
  - 统一智能体：新增只读工具 `search_email_contacts`，系统提示支持姓名收件人；确认卡片显示「姓名（真实邮箱）」；模型没调工具时确定性兜底分支也用通讯录解析；通讯录查询不会覆盖「最近一次查询结果」（邮件正文兜底不受影响）。
  - `send_email` 工具与 `/api/email/send` 接口发信前统一解析并记录使用次数（常用的排前面）。
  - 语音识别：通讯录联系人姓名 / 别名自动加入 whisper 初始提示词、hotwords 与 LLM 校对提示，降低人名同音错字。
- 新增依赖 `pypinyin==0.55.0`；新增 `routes/email_contacts.py` API 与 `static/js/page/email_contacts.js` 设置页界面；新增 `tests/test_email_contacts.py` 14 个用例。

## v13.3.27（悬浮窗瘦身 + 图标）

- **窗口更小更紧凑**：默认尺寸 420×680 → **360×520**，三档大小改为 360×520 / 440×640 / 560×780，最小可缩到 300×400；悬浮窗内隐藏头像，标题/描述/输入区字号与间距进一步收紧。
- **新增专属图标**（黑底白线对话气泡，`static/desktop/agent.ico` + `agent.png`）：
  - 窗口任务栏/Alt-Tab 图标；
  - 标题栏左侧显示同款线性 SVG 图标；
  - 桌面快捷方式「智能体悬浮窗」改用该图标。
- **Win11 窗口圆角**（DWM），更像原生悬浮小窗。
- 测试：悬浮窗契约用例补充尺寸与图标校验，全量测试通过。

## v13.3.26（桌面悬浮窗智能体）

- **新增桌面悬浮窗**：`desktop_assistant.py` + 桌面快捷方式「智能体悬浮窗」，一个无边框、始终置顶的小窗（默认 420×680，靠屏幕右侧），内嵌统一智能体页面。
  - 打开前自动检查本地服务 `127.0.0.1:5000`，没起会静默拉起；页面走 `/desktop/entry?token=...` 免密登录本机账号。
  - 自绘极简标题栏（黑白线条图标）：拖动、置顶切换、窗口大小切换（420×680 / 560×780 / 780×900）、最小化、关闭。
  - 悬浮窗内默认开启语音播报，自动放行 WebView2 麦克风权限和音频自动播放；关闭右键菜单与状态栏。
  - 启动器每次生成随机 token 写入运行时 `data/desktop_token.json`，仅本机可读；登录会话标记 `remember_me` 且不写活跃会话表，不会把浏览器端登录挤下线。
- 依赖：`pywebview`（已装入项目 venv）；启动脚本 `悬浮窗.bat`；桌面快捷方式 `智能体悬浮窗.lnk`。
- 测试：新增 `tests/test_desktop_floating.py`（token 登录、错误 token 拒绝、悬浮窗模板钩子、启动器契约），全量测试通过。

## v13.3.25（语音链路：性能 + 准确性再优化）

- **语音播报预取**：流式播报时，当前句在播/在合成，下一句提前向服务端请求语音（`prefetchNext`），句子之间不再有等待空隙；用户停止播报时用 `AbortController` 立刻取消在途合成请求，不再残留后台请求。
- **减少重复润色**：`/api/tts` 不再对文本做两遍 `speech_text`，直接交给 `synthesize()` 内部统一润色。
- **朗读数字更自然**：`speech_text` 去掉千分位逗号（`10,153` → `10153`），避免中文语音把逗号读成停顿。
- **识别更准**：
  - 语音识别改为两遍解码：先 `beam=1` 贪心快速出结果；若结果为空、过短（<4 字）或置信度低（avg_logprob < -0.45），自动用 `beam=3` 复算，兼顾速度与准确率。
  - 热词与初始提示词扩充 Juste / Major / NFC / OTA / 纪要 / 计划 / 邮件 / 日报 / 周报 / 知识库等高频词。
  - 修复“阿尔索莱特”等 Arceau Lite 读音变体未能纠正的问题。
- **语音缓存扩容**：TTS 缓存条数 64 → 128，重复问句回放更快。
- 测试：新增两遍解码、千分位去除、Arceau 变体、流式预取与取消等用例，全量测试通过。

# v13.3.24 — 2026-12-18

## 语音播报边出字边读：回答一开始输出就开念，不再等整段生成完

- **流式播报**：`templates/knowledge_base.html` 新增 `_startStreamTts` / `_ttsExtractPieces`。语音播报开启时，`askQuestion` 收到第一个 `token` 事件就建立播报器并把增量文字喂进去，按句子实时切段、逐段请求 `/knowledge-base/api/tts` 并排队播放（上一段在播时下一段已预取），不再等 `done` 后整段朗读。
- **首句更快出声**：一段话到 22 个字还没遇到句号时，遇到中文逗号 / 冒号也先切一段开读；Markdown 表格行按行整行读成一句、代码块等闭合后再处理，标记符号仍走 `mdToSpeech` 润色（不念下划线/星号/表格线）。
- **收尾与打断**：回答结束 `close()` 把最后没读完的尾巴补读；用户点「停止」或关闭播报开关立即 `stopTts()` 闭嘴；服务端语音接口异常时自动回退浏览器自带语音继续逐段读；流式已读过则落地后不重复朗读整段，流式没读到内容（兜底提示）才在落地后补读。
- 新增 `tests/test_speech.py::test_streaming_tts_starts_on_first_token`；全量测试通过。

# v13.3.23 — 2026-12-18

## PDF快转支持 HTML 文件转 PDF

- **上传即转**：点击上传区、拖拽、或点「Word/HTML 转 PDF」按钮选择 `.html` / `.htm` 文件，后端走 `/upload` 用 Chromium 渲染成 A4 PDF（复用现有 Playwright 渲染工作线程），与 Markdown / Word 转 PDF 同一套「下载PDF」按钮。
- **编码兼容**：自动识别文件声明的 charset（GBK / GB18030 / Big5 / UTF-8），并把旧的 `gb2312` 等声明统一改写为 UTF-8，避免 Chromium 按错编码渲染出乱码；缺 `<html>` / `<head>` 外壳的片段会自动补齐。
- **水印与打印**：沿用自定义水印（默认品牌 + 日期），水印层注入到 `</body>` 前并做 HTML 转义；打印保留背景色，等页面渲染稳定 600ms 再出 PDF。
- 新增 `tests/test_pdf_html.py`（片段包裹、水印注入与转义、GBK/旧 charset 兼容、`/upload` 转 PDF、空文件/非法格式拦截、模板与 JS 支持声明）；全量测试通过。

# v13.3.22 — 2026-12-18

## 语音提问更准、回答不再「牛头不对马嘴」：项目同音字纠正 + 无关旧文档剔除 + 没点名项目先反问

- **Santos 同音字补齐**：`services/speech.py` 热词纠错表新增「三朝 / 三超 / 三潮 / 三巢 → Santos」，并扩展 Arceau Lite（阿搜/阿所莱特）、Blocker（布罗克/布洛客/不罗克）等口语写法；实测「把三朝处理的问题经过有限」→「把Santos处理的问题经过有限」。
- **LLM 保底校对（只在有明显听错痕迹时触发）**：确定性规则跑完后，若仍出现「经过…有限」「有限」结尾、不洛/不罗克等残留痕迹，调用一次模型做同音字校对（4 秒超时、单线程排队）；输出经长度、改动幅度、是否混入问号/句号/「抱歉/未配置」等验收，模型不听话直接丢弃，仍保留规则纠错结果，绝不把模型的「回答」写入提问。
- **回答防幻觉**：`services/ai/knowledge_base.py::_filter_contexts_by_project` 去掉「过滤后为空就把原上下文全塞回去」的兜底——问 Santos 时检索到 Andes / Juste 的旧报告会被整批剔除、直接回答「知识库中没有相关资料」；项目别名补充 桑托斯/三朝/三超/三潮、阿索莱特 及 Juste/Madison/Qira/Moto，`services/kb_agent.py::_tool_search_knowledge` 同步按项目过滤。
- **没点名项目的 CR/问题类提问先反问**：`routes/knowledge_base.py::_clarify_projects` 在「状态类」之外也覆盖 CR/问题类问题；截图里的乱码提问现在会反问「你问的是哪个项目？」，纠正成 Santos 后则 0.1 秒直达 Santos 实时快照答案（未解决 345 个 / Blocker 8 / Critical 53 等）。
- 新增 `tests/test_speech.py` 中 5 个回归用例（同音字纠正、LLM 校对触发与验收、项目过滤不再兜底、澄清反问）；全量测试通过。

# v13.3.21 — 2026-12-18

## 语音输入不再「话没说完就停」：静音断句放宽 + 自适应底噪 + 迟滞阈值

- **停顿判定的耐心从 1.4 秒放宽到 2.8 秒**：浏览器录音（`_startVoiceWatch`）与服务端兜底录音（`_pollServerMic`）统一用常量 `VOICE_SILENCE_MS = 2800`，说到一半思考、换气停顿 1～2 秒不会再被当成「说完了」提前收口。
- **自适应底噪 + 迟滞阈值**：浏览器端改用 RMS 音量而非瞬时峰值，先估环境底噪再用「起说阈值高、续说阈值低」的双阈值——开口时要求更响以避免误触发，开口后轻声和尾音也继续算在说话，不会在句子中间开始倒计时静音。服务端（`routes/knowledge_base.py::_audio_callback`）同样改为双阈值（`_mic_start_threshold` / `_mic_keep_threshold`），并修复「第一帧就是说话声会把底噪阈值抬高、导致轻声开口迟迟识别不到」的问题；底噪只在非说话帧缓慢跟踪，避免被说话声带高。
- **等待/时长上限放宽**：点开后一直没开口的自动取消从 8 秒放宽到 12 秒；单次录音上限从 60 秒放宽到 120 秒。
- 新增 `tests/test_speech.py::test_mic_auto_stop_leaves_room_for_pauses` 覆盖静音阈值常量、安静不误触发、轻声开口可识别、句子中间轻声尾音不断句、真正安静才计静音；全量测试通过。

# v13.3.20 — 2026-12-18

## 语音播报更像真人念稿：不念下划线，符号转口读，条目有停顿

- **不再念「下划线」**：`AI_Health`、`cr_status`、字段名/文件名里的 `_` 统一转成空格分隔的词再交给语音（`AI Health`、`cr status`），下划线不再被逐字读出来。
- **符号按正常人的读法转成口读文本**：`→` 变停顿；`Blocker/Critical` 读成 `Blocker、Critical`；`>=`/`<=`/`!=`/`≥`/`≤`/`×`/`÷`/`℃`/`&`/`~` 转成中文读法；`2026-12-18` 读成「2026年12月18日」；`10-20` 读成「10到20」；`Edge-TTS`、`CR-2026` 连字符转空格；网址只读「链接」；emoji、Markdown 残留符号全部清掉。
- **读起来有停顿和节奏**：Markdown 表格每行读成一句「列1，列2，列3。」；标题、无序/有序条目行尾自动补句号形成自然停顿；有序列表 `1. xxx` 读成「第1、xxx」；重复标点合并。
- **前后端双保险**：前端 `mdToSpeech` 负责 Markdown → 朗读稿（浏览器回退语音也生效），服务端 `services/tts.py::speech_text` 在 `/knowledge-base/api/tts` 合成前再按同一套规则润色（缓存键也基于润色后的文本）。
- 新增 `tests/test_speech.py::test_speech_text_reads_like_a_person` 覆盖下划线、表格、日期、区间、箭头、斜杠、链接、幂等；全量测试通过。

# v13.3.19 — 2026-12-18

## 邮件发送全部改走本机登录的 Outlook：Outlook 为主通道，公共邮箱 SMTP 降为备用

- **主副通道对调**：`services/mail_transport.py::send_mail` 现在优先把同一封 MIME 邮件交给本机已登录的 Outlook 客户端（Outlook COM，借用 Outlook 自己的登录态与 OAuth 投递）；只有本机未检测到 Outlook（非 Windows / 未装 pywin32 / 未装 Outlook）或 Outlook 发送失败时，才改用设置页配置的公共邮箱 SMTP 兜底。两路都失败时，错误信息同时带上 Outlook 与 SMTP 的原因。
- **旧开关废弃**：历史配置 `smtp_mail_config.outlook_fallback=False` 不再能关闭 Outlook，保存设置时自动清除该字段；避免老配置把 Outlook 主通道关掉。
- **所有发信入口统一联动**：设置页测试邮件 `/api/settings/smtp/test`、`/api/email/send`、定时任务 `_send_scheduler_email`（Outlook 失败后仍保留 SMTP 的 DNS 等待与瞬时错误重试）、报告推送 `report_pusher`、CR 催办 `cr_reminder`、智能体 `send_email` 工具、通知配置检查 `notify_config` / `/api/scheduler/notify-config` 的可用性判断全部改为「Outlook 可用即可发」，SMTP 只做备用。
- **设置页改版**：删除「公共邮箱不可用时改用本机 Outlook 发送」复选框，改为说明文字——邮件默认通过本机已登录的 Outlook 发送，下方 SMTP 为备用通道（可只留空全部走 Outlook）；按钮文案相应改为「保存备用 SMTP 配置」「测试 SMTP 连接」「发送测试邮件」，测试邮件返回结果标明实际走的通道。
- **测试**：`tests/test_outlook_mail.py` 重写为验证 Outlook 优先、Outlook 失败回退 SMTP、Outlook 不可用走 SMTP、旧开关失效、双失败报错；`test_cr_reminder.py`、`test_email_report_format.py` 在模拟 SMTP 场景下显式标记本机 Outlook 不可用；全量测试通过。

# v13.3.18 — 2026-12-18

## 统一智能体：把 AI Agent 行动能力和智能知识库合成一个入口

- **一个入口办所有事**：`/knowledge-base` 升级为「智能体」页，首页入口同步合并（原来的「AI Agent」+「智能知识库」两个入口 → 一个「智能体」）。不再需要手动开「智能体」开关，任何问题或任务都走同一个对话框：查项目数据、查知识库文档、发邮件、生成计划、写牛马笔记、发飞书通知、创建 CR 工单。
- **新增 `services/unified_agent.py`**：在 `kb_agent` 只读 ReAct 循环基础上合并 `agent_tools.py` 的行动工具（send_email / create_plan / create_note / send_feishu_notification / create_cr / generate_report / generate_weekly_report / search_by_label / query_unresolved_bc / assess_project_risk / list_plans），同一 JSON 协议里模型先查数据、再调行动工具、最后汇报结果。
- **写操作人工确认**：`send_email` / `send_feishu_notification` / `create_cr` 执行前 SSE 推送 `confirm` 卡片（收件人、主题、正文预览；飞书 webhook 脱敏），前端弹出「确认执行 / 取消」按钮，经 `POST /knowledge-base/api/agent/confirm` 回传；同意才真正执行，取消则如实回复「已取消」；180 秒未确认自动视为取消，等待期间 `: ping` 心跳保活；确认按用户隔离、一次性失效。
- **确定性兜底（小模型不调工具也能办成事）**：真实测试里免费模型常只回「正在准备发送…」/反问项目 key 而不调工具。新增 `_force_action`：任务请求若模型始终没调用任何行动工具，则按意图自动补跑——发邮件：提取收件人邮箱 → 选对数据工具（CR 快照 / 稳定性 / CR 趋势 / 计划进度 / EBL / 知识库）取真实数据 → 弹确认 → 发信并汇报渠道（公共邮箱 or 本机 Outlook）；生成计划：把原文交给 create_plan 解析落库；写笔记 / 发飞书同理。缺收件人邮箱或项目无法识别时直接反问用户，不瞎发。
- **纯问答不退化**：非任务类问题仍先走确定性直达（秒回）；模型没调任何工具时主动交回旧「知识库 RAG」链路；单工具直达与答案缓存保留（只缓存纯问答）；有行动意图的问句（发邮件 / 生成计划 / 写笔记 / 发飞书 / 建 CR）跳过确定性直达与缓存，避免「要它发邮件结果只回一段数据」。
- **前端**：流式过程显示工具步骤轨迹（✓ 查询项目 CR 快照 → ✓ 发送邮件）；回答落地后保留步骤胶囊（失败 / 已取消有区分）；确认卡片样式沿用深色极简；语音提问 / 语音播报 / 导出 / 来源面板全部保留。
- 新增 `tests/test_unified_agent.py` 35 条（意图识别、确认文案与参数补全、邮件确认执行 / 取消、跨用户拒绝、提醒重试、确定性补跑邮件 / 计划 / 笔记、纯问答直达与缓存、SSE 路由事件、确认接口）；全量测试通过。

# v13.3.17 — 2026-12-18

## 公共邮箱发不出去时自动改走本机 Outlook（移植自 IOT 周报邮件教学包）

- **新增 Outlook COM 通道**：`services/outlook_mail.py`（移植自教学包的 `outlook_mail.py`）。借用本机已登录 Outlook 客户端的现代认证（OAuth）真实发信，适配公司网络下 SMTP 出不去 / 535 认证失败 / 554 被拒的情况。保留教学包全部关键细节：`CoInitialize/CoUninitialize` 放 finally、`InternetCodepage=65001` 必须在写 `HTMLBody` 之前设（防中文乱码）、`PR_ATTACH_CONTENT_ID` + `PR_ATTACH_MIME_TAG` 内嵌图 cid 渲染、HTML 无 charset 自动补 meta、普通附件补 MIME 类型、`SendUsingAccount` 匹配 From 账号。
- **统一发信层**：新增 `services/mail_transport.py`，`send_mail()` 统一为 **公共邮箱 SMTP 优先 → 未配置 / 认证失败 / 超时 / 被拒时回退本机 Outlook**；SMTP 改为逐地址 `RCPT` 探测，只给收下的收件人投递一次，避免部分投递后整封报错、重发导致重复收信；535 / 554 / 超时 / 域名解析失败转成中文提示。
- **全入口接入**：设置页测试邮件（`/api/settings/smtp/test`）、`/api/email/send`、定时任务通知（`services/scheduler.py`）、报告推送（`report_pusher.py`）、智能体 `send_email` 工具、CR 催办（`cr_reminder.py`）全部改走 `mail_transport.send_mail`，返回结果带 `channel`（smtp / outlook）与可读说明。
- **通知配置判断**：`notify_config.email_status()` 增加 `outlook_ready`；SMTP 没配全但本机 Outlook 兜底可用时，定时任务 / CR 催办 / 通知前置检查不再误报「邮箱未配置」。`/scheduler/notify-config` 返回 `smtp_configured`（SMTP 或 Outlook 任一可用）+ `smtp_direct` / `outlook_ready`。
- **设置页**：邮件发送设置新增「公共邮箱不可用时改用本机 Outlook 发送」开关（默认开启，存 `smtp_mail_config.outlook_fallback`），下方提示本机 Outlook 是否可用；`GET/POST /api/settings/smtp` 返回 / 保存 `outlook_fallback`、`outlook_available`。
- 新增 `tests/test_outlook_mail.py` 9 条（MIME 拆分含 cid 内嵌图与附件、SMTP 优先、SMTP 失败回退 Outlook、SMTP 未配置直走 Outlook、开关关闭不回退且两路错误都上报、通知配置把 Outlook 兜底算作可用）；`tests/test_cr_reminder.py` 发信断言同步到新发信层。全量测试通过。

# v13.3.16 — 2026-12-18

## 语音播报换神经音色：服务端 edge-tts（晓晓）替代机械的浏览器自带朗读

- **问题**：浏览器 `speechSynthesis` 用的是 Windows 老 SAPI 语音（Huihui / Yaoyao / Kangkang），念得很机械生硬。
- **服务端神经语音**：新增 `services/tts.py`，用 edge-tts（微软 Edge 朗读引擎的神经音色）合成 mp3，默认 **zh-CN-XiaoxiaoNeural（晓晓）**，语速 +6%；可选 xiaoyi / yunxi / yunyang / yunxia 或直接传 `zh-CN-XxxNeural`。无需 API Key，结果按文本做 64 条内存缓存（同一条回答重播不再请求）。
- **新接口**：`POST /knowledge-base/api/tts`，JSON `{text, voice?}` → `audio/mpeg`；空文本 400，合成失败 500 返回可读错误。`requirements.txt` 增加 `edge-tts==7.4.2`。
- **前端播报重写**：`speakAnswer()` 改为逐句向服务端取语音、用 `<audio>` 播放（Blob URL），播当前句时**预取下一句**衔接更顺；「朗读」按钮高亮态、再点停止、切问题/开始录音自动停都保留。服务端语音不可用（断网 / 接口异常 / 自动播放被拦）时自动回退浏览器自带 `speechSynthesis`（`_speakFallback`），离线也能用。
- 新增 `tests/test_speech.py` 2 条（`/api/tts` 正常/空文本/异常路径与音色映射、模板改为神经语音 + 回退钩子）。

# v13.3.15 — 2026-12-18

## 语音识别准确率优化：模型升级 large-v3-turbo、音量归一化、项目热词纠错

- **问题**：small 模型 + 偏轻的电脑麦克风声，项目名/术语经常听错，例如「Santos 的 EBL 数据」被识别成「3投资的EBL数据。」。
- **模型升级**：默认模型 small → **large-v3-turbo**（809M，本机 HF 缓存，`local_files_only` 优先；可用环境变量 `PT_KB_WHISPER_MODEL` 覆盖）。同一段语音实测：small 出「桑托斯项目最近的EBL数据怎么样?」带同音字，turbo 出「Santos项目最近的EBL数据怎么样?」；4 秒语音 12 线程约 5 秒出字（16/20 线程反而更慢，保持 12）。模型加载约 5.5 秒，启动预热线程完成，不占首次使用时间。
- **音频预处理**：`services/speech.py` 新增 `_decode_16k()`，任意格式（webm/ogg/wav/mp4）先经 PyAV 解成 16k 单声道 float32 并**峰值归一化到 0.9**再送识别（原来电脑麦克风录到的声音极其轻，音量过低容易丢字）；解码失败退回传文件路径。
- **解码参数**：`beam_size=3`、`temperature=0.0`、手表项目 `hotwords` + 扩展版 `initial_prompt`（Santos / Arceau Lite / Pasha / Atlas / Harmony / Andes / Qira / Moto / CR / Blocker / Critical / EBL / DOU / bring up / CP0 / CP1 / MR0 / ODM / 固件 / 续航 / 功耗 等），`without_timestamps`。
- **项目热词纠错**：新增 `apply_hotword_fixes()`，识别后按同音错字表纠正：「3投资 / 桑托斯 / 三托斯」→ Santos、「阿索莱特 / 阿尔索莱特」→ Arceau Lite、「阿索 / 阿搜」→ Arceau、「E B L / EBD / EBO」→ EBL、「布洛克 / 布劳克」→ Blocker、「克里提口」→ Critical、「C R / 西二」→ CR、「D O U」→ DOU、普拉萨→Pasha、阿特拉斯→Atlas、哈莫尼→Harmony、安第斯→Andes、奇拉→Qira；单字母被拆开读的（E B L / C R）自动拼合。正常文本不受影响。
- 新增 `tests/test_speech.py` 3 条（热词纠错正反例、轻音归一化、默认模型与热词表）。

# v13.3.14 — 2026-12-18

## 语音提问兜底：内嵌浏览器拒绝麦克风时自动改用电脑麦克风；识别护栏防静音幻觉

- **问题**：在豆包内嵌浏览器里点麦克风，`getUserMedia` 直接 `Permission denied`（WebView 不给授权），只弹「无法打开麦克风」没法用。
- **自动兜底**：前端 `toggleMic()` 拿到浏览器麦克风失败时不再只弹窗，自动切到**电脑麦克风（服务端 sounddevice 录音，不依赖浏览器授权）**，并把选择记在 `localStorage.kb_mic_server`，之后直接走兜底。流程与浏览器录音一致：点一下开始 → 说完静音约 1.4 秒自动结束 → 自动识别 → 自动提问；说话中再点一下可提前结束。
- **后端**：`/api/mic-start` 重置音量状态并记录底噪（EMA 慢跟踪）；`_audio_callback` 逐块算 RMS、检测到说话记 `heard / last_voice`；新增 `GET /api/mic-status` 返回 `level / heard / elapsed_ms / silence_ms / threshold`，供前端做音量监测与自动断句。全程没检测到说话声时 `mic-stop` 直接返回空文本，不再把底噪送去识别。
- **防静音幻觉**：`services/speech.py` 的 `transcribe()` 增加片段级过滤（`no_speech_prob > 0.6 且 avg_logprob < -0.6` 丢弃）和 whisper 常见幻觉字幕黑名单（「请不吝点赞 / 订阅转发 / 打赏 / 字幕由…提供 / Amara.org」等整句命中丢弃），VAD 加 `min_silence_duration_ms=400`。此前纯静音会被识别成「请不吝点赞 订阅 转发 打赏支持明镜与点点栏目」。
- 新增 `tests/test_speech.py` 两条（兜底钩子与 `mic-status` 接口、幻觉 / 低置信片段过滤）。

# v13.3.13 — 2026-12-18

## 语音提问 + 语音播报：点麦克风说话，自动识别成文字并提问，回答自动朗读

- **本地语音识别（常驻 small 模型）**：新增 `services/speech.py`，基于 faster-whisper（CPU int8，线程 `min(12, cpu-2)`）加载单例 small 模型，本机缓存优先（`local_files_only`），带手表项目词初始提示（Santos / Arceau Lite / CR / Blocker / EBL 等），VAD 过滤 + beam 1。启动预热线程里加载模型；实测 6 秒中文语音热转写 **1.5 秒**，识别「Santos 项目最近20天的 CR 新增和解决数据。」原样可用。
- **依赖修正**：`av 19` 与 `faster-whisper 1.2` 不兼容（`metadata_errors` 报错），降级为 `av 15.1.0`。
- **识别接口**：`/knowledge-base/api/speech-to-text` 接收浏览器录音（webm / ogg / wav / mp3 / m4a / mp4），按后缀落临时文件、识别后即删；小于 800 字节直接返回空文本；异常返回可读的 `语音识别失败: …`。`/api/mic-stop` 也改用常驻模型（不再每次请求重建 medium）。识别在后台线程跑，期间回答题、查知识库不卡页面。
- **前端录音提问**：`templates/knowledge_base.html` 重写 `toggleMic()`，改用浏览器 `MediaRecorder` 录音 → 自动音量监测（听到说话后静音约 1.4 秒自动结束，最长 60 秒，8 秒无声自动停止）→ 上传识别 → 文字填入输入框并**自动发送**；录音中按钮红色呼吸态，识别中蓝色忙碌态，输入框占位文案显示「正在听…/语音识别中…」。不再依赖服务端麦克风 `/api/mic-start`。
- **语音播报**：输入框上方新增「语音播报」开关（`localStorage.kb_tts_auto`，开启后每条回答生成完自动朗读）；每条 AI 回答的操作行新增「朗读」按钮（再点一次停止），基于浏览器 `speechSynthesis` 选系统中文语音（Xiaoxiao / Huihui / Yaoyao / Kangkang 等），Markdown 表格 / 标记符号转成口播文本后分句排队朗读；重新提问、开始录音时自动停掉上一条朗读。
- 新增 `tests/test_speech.py`（模板语音钩子、文本清洗、缺文件 / 小文件 / 异常路径）。

# v13.3.12 — 2026-12-17

## 数据源页秒开 + 导入提速：不再等 Chroma 全量元数据，Embedding 改本地缓存加载

- **数据源页卡顿（加载中 → 数据不出来）**：`/knowledge-base/sources` 与 `/api/documents` 都要调 `kb.list_documents()` → `collection.get(include=['metadatas'])`，2 万 chunk 冷启动要 8s、热调 2s，页面首屏被它拖住。新增 `KnowledgeBase._fast_list_documents()`：直接读 Chroma 的 `chroma.sqlite3` 元数据表汇总（实测 0.5s，与 Chroma 结果逐字段一致），并加 10 秒短缓存（入库 / 删除时失效）；`/api/documents` 合并元数据从逐条 SELECT 改为一次查询。
- **数据源页不再同步扫盘**：新增 `kb_sources.dir_stats_fast()`，先返回内存 / 上次落盘（`kb_source_meta` 的 `dir_scan:<id>`）的扫描统计，过期则后台线程刷新；只有从未扫过才同步扫一次。`/sources` 一并补上 `stale`（待更新）字段。实测 `/sources` 8.8s → 0.55s，`/api/documents` ~8s → 0.4s。
- **导入慢（一）模型重载**：`get_embedding_func()` 原来每次加载 `SentenceTransformer('BAAI/bge-large-zh-v1.5')` 都会联网去 hf-mirror 校验配置，遇 429 退避等待 70s+（实测冷加载 42~134s，空闲释放模型后每次导入都重来一遍）。改为 `local_files_only=True` 优先从本机缓存加载（实测 **1.4s**），缓存缺失才联网。
- **导入慢（二）线程数**：推理线程由固定 4 线程改为 `min(12, cpu-2)`（22 核实测 12 线程最快：8 条约 7s，4 线程 18s，20 线程反而 8.6s），单 chunk 从 ~2.3s 降到 ~0.9s，保留其余核心给 Web 服务。
- **导入慢（三）重复归档**：`archive_copy` 对归档已是最新（大小 + mtime 一致）的文件直接跳过，不再每次导入把上百个已索引文件从 OneDrive 重新拷一遍。
- **导入启动不再阻塞**：`start_index` 把 `scan_path(force=True)` 挪进后台导入线程，POST 立即返回「排队中 / 正在扫描目录…」，由进度条轮询接手。
- 新增 `tests/test_kb_speed.py`（sqlite 快速列表 / 短缓存与失效 / 目录统计缓存命中 / 归档不重复拷贝）。

# v13.3.11 — 2026-12-17

## CR 新增 / 解决趋势：确定性表格回答 + 智能体回答格式统一

- 新增 `services/cr_trend.py`：识别「近 N 天 / 最近 N 周 CR 新增、解决、趋势」类问题（排除解决率 / 未解决 / 稳定性等状态类），解析天数（近20天 / 近两周 / 最近7天，上限 120 天），直接读 CR 快照的 `daily_stats` 输出：**一句话结论 → 汇总指标表（新增、已解决、日均、净变化、当前未解决/健康分）→ 每日明细表 → 新增峰值 / 解决高峰 / 最近 7 天观察 → 口径说明**。
- 路由接入：`/api/ask` 与 `/api/ask-stream` 的经典链路、智能体模式的确定性直达都在稳定性分支之前接趋势分支，排在单项目 CR 快照之前（否则「CR 新增」会被 CR 状态截走）。
- 智能体新增第 7 个工具 `query_cr_trend(project_key, days)`，加入预判与单工具直达集合；`_SYSTEM_TMPL` 与`_COMPOSE_SYSTEM` 增加「回答格式（必须）」：结论先行、能用表格就用表格、多条目逐条列 CR 号/模块/严重度、结尾 1–3 条短观察、禁止「包括…等」一笔带过。
- 预判取项目 key 支持无空格写法（「Santos项目的…」也能识别出 EKSANTOS）。
- 新增 `tests/test_cr_trend.py`（正反例识别、天数解析、汇总/明细/观察、缺失快照、智能体预判与直达、确定性直达命中）。

# v13.3.10 — 2026-12-17

## 智能体提速与提准：确定性直达 + 单工具直达 + 答案缓存

- **确定性直达**：智能体模式（agent: true）不再一股脑先交给模型——入口先过 `_fast_deterministic_answer`（全项目汇总 / EBL / 计划进度 / 稳定性 / 单项目 CR 快照），命中直接返回确定性答案，不让模型白跑一轮，也不会被弱模型概括失真。实测：Santos 稳定性 8.5s → 0.18s，bringup 完成度 0.02s，Santos DOU 0.10s。
- **单工具直达**：智能体循环里，若问题预判只需要一个工具（`query_cr_status / query_plan_progress / query_ebl / query_stability`）且工具返回已是完整 Markdown 答案，直接把它作为最终答案，省掉最后一轮 LLM 汇总（少一次调用、少一次编造机会）；多意图问题（如「进度 + EBL」）仍走模型汇总。
- **答案缓存**：智能体答案按 `(user_id, 问题, @引用, 数据版本戳)` 缓存 30 分钟；数据版本戳由 CR 快照（key/total/unresolved/update_time）+ 计划清单实时计算，数据一更新自动失效。重复问题秒回（实测 148s → 0.14s）。
- 新增 `kb_agent.clear_cache()`；`tests/test_kb_agent.py` 增补 4 例（单工具直达 / 多意图不做直达 / 缓存命中不再调模型 / 数据变化后缓存失效），`tests/test_stability_answer.py` 增补 1 例（确定性直达命中稳定性）。

# v13.3.9 — 2026-12-17

## 「XX 有哪些稳定性问题」直接给稳定性专项清单

- 现象：问「Santos 有哪些稳定性问题」，被泛泛答成「未解决的 Bug，包括 Blocker 和 Critical 级别，如开机时长、功耗等」——既没有用快照里已经算好的 stability 专项（死机/重启/冻屏/崩溃），也没列具体条目。
- 修复：`services/stability.py` 新增 `is_stability_question` 与 `answer_for_project(key)`——读项目快照的 `stability` 块（旧快照没有时退回 BC + 模块 Top CR 扫描），直接输出：历史累计命中数 + 四类分布（死机/卡死、重启、冻屏/黑屏、崩溃/闪退）+ 未解决条数 + 未解决清单表（CR 号、标题、类型、模块、状态、严重度）。
- 知识库问答两条链路（`/api/ask`、`/api/ask-stream`）在计划进度之后、CR 状态之前接入稳定性分支：命中即秒回确定性答案，不受小模型概括能力影响；@ 指定文档时不接管。
- 智能体新增第 6 个只读工具 `query_stability(project_key)`，并把「稳定性 / 死机 / 重启 / 冻屏 / 崩溃 / 闪退」加入意图预判与工具路由规则（要求列出未解决条目的 CR 号、模块、严重度）。
- 实测：Santos 命中 1075 条、未解决 22 条（Blocker 1、Critical 4 + Major 等，含 EKSANTOS-10365 / 10364 / 10352 等）；Arceau Lite 当前无命中。新增 `tests/test_stability_answer.py`（22 例）。

# v13.3.8 — 2026-12-16

## 修智能体把「足够」当答案返回

- 现象：智能体模式下问「Arceau Lite的功能list」，模型调完 `search_knowledge` 后 final 输出 `{"action":"final","answer":"足够"}`，页面上整条回答就两个字「足够」。
- 修复：新增回答质量兜底 `_looks_bad_answer`（空 / 少于 12 字 / 思考词如「足够」「好的」「OK」/ JSON 残片）——判为坏回答时不直接给用户，用普通散文 prompt 把工具查到的数据重新汇总一遍；汇总仍异常则退回展示原始查询结果，不再出现无意义短词。
- 新增 `tests/test_kb_agent.py` 用例 16 条（坏回答判定 13 组 + 重汇总 + 兜底）。

# v13.3.7 — 2026-12-16

## 智能知识库升级为问答智能体（工具调用）

- 新增 `services/kb_agent.py`：只读的 ReAct 循环（JSON 协议，不依赖供应商原生 function calling，弱模型也能跑）。模型每轮只输出一个 JSON —— `{"action":"工具名","input":{...}}` 或 `{"action":"final","answer":"..."}`，后端解析、执行工具、把结果回填后再让模型决定下一步，最多 5 步后强制收口。
- 5 个只读工具：`list_projects`（项目清单与 CR 概况）、`query_cr_status`（单项目 CR 快照）、`query_plan_progress`（计划进度 / 完成度，可限定 bring up / Device SW / Device HW / Companion APP / MR0 等范围）、`query_ebl`（EBL / DOU 最新值与固件趋势）、`search_knowledge`（知识库语义检索，返回片段并收集来源）。
- 可靠性与防幻觉：首轮给出「建议调用哪个工具 / 项目 key 可能是谁」的预判提示；模型一步不查就想直接答会被提醒先调工具；重复调用同一工具自动去重；未知工具、非法 JSON、工具无数据都有兜底；模型调用失败则自动退回原普通问答链路。
- 知识库页面输入框上方新增「智能体」开关（药丸按钮，记忆在浏览器本地），开启后请求携带 `agent: true`，`/knowledge-base/api/ask` 与 `/api/ask-stream` 两条链路都支持；智能体执行过程中状态栏实时显示当前在查什么（如「计算 EKARCEAULT 的计划进度…」）。
- 拆分 `services/plan_progress.answer_for(project_key, scope)` 与 `services/ebl_answer.answer_for_project(key)` 作为工具入口，原问答行为不变。新增 `tests/test_kb_agent.py`（16 例）。

# v13.3.6 — 2026-12-16

## DOU / EBL 问题直接给快照数据

- 修「Santos的DOU数据」被旧文档接管：DOU（Days of Use）不在 EBL 关键词里，问题退化成检索，捞到 10-14 的旧异常记录，答成「仅持续 2 天」。现在 DOU / days of use / 使用天数 / EBL / 续航 / 待机 / 电池 都直接读 EBL 页同步的快照，给出最新固件数值、最近 3 个固件趋势与环比，秒回。
- 识别兼容中文紧贴英文的写法（`的DOU数据`）：正则改用 `[a-z0-9]` 前后断言，`\b` 在中英文边界不成立。
- 明确在问 CR / Bug / Blocker / 未解决 / 解决率 / 健康分 时不接管，仍走 CR 快照；未同步数据的项目会明确说「还没有同步」，而不是退回旧文档。
- 知识库问答里给模型注入实时数据的 `ebl_block` 同步支持 DOU 措辞。
- 新增 `services/ebl_answer.py` 与 `tests/test_ebl_answer.py`（14 例）。

# v13.3.5 — 2026-12-16

## 进度类问题不再被 CR 快照接管

- 修「Arceau Lite 的 bringup 完成度是多少」被答成 bug 解决率：原因是「多少」在 CR 状态词表里，项目名一命中就走 CR 快照。现在进度类措辞（bringup / 完成度 / 百分比 / 里程碑 / 进度）单独路由到「计划」模块，直接算节点完成率，秒回且口径固定。
- 完成度 = 已完成节点 / 全部节点，同时给出进行中、延期、未开始的数量与待完成节点清单；只问某一份计划时，附带同项目其它计划的完成度，避免把「器件级 100%」误读成整体完成。
- 明确在问 bug/CR 指标（含 CR、Bug、Blocker、未解决、解决率、健康分）时仍走原 CR 快照，不受影响。
- 新增 `services/plan_progress.py` 与 `tests/test_plan_progress.py`（13 例）。

# v13.3.4 — 2026-12-16

## 修复「老是自动退出登录」

- **SESSION_SECRET 落盘持久化**：以前未配置环境变量时每次启动都生成随机密钥，服务一重启（守护自愈、改代码重启都算）所有 session cookie 立刻验签失败，人就被踢到登录页。现在按「环境变量 → config_oauth.json → `data/session_secret.txt` 自动生成」的顺序取密钥，与 `scripts/watchdog.ps1` 早就约定的密钥文件对齐，两条启动路径共用同一把钥匙。
- **空闲超时 30 分钟 → 12 小时**：`PT_SESSION_IDLE_MIN` 可覆盖（单位分钟，0 表示不按空闲登出），也可写 `config_oauth.json` 的 `session_idle_minutes`。
- **生产环境误判**：不再把「存在 PORT 环境变量」当成生产环境。本地工具被预设 PORT 时会误加 cookie `Secure` 标记，http 下浏览器不回传 cookie，同样表现为反复掉登录。
- 删除 Flask 不生效的 `session.permanent_lifetime` 赋值（实际有效期一直由 `PERMANENT_SESSION_LIFETIME` 控制）。
- 新增 `tests/test_session_persistence.py`（6 例），锁定「跨进程重启后密钥不变」。

# v13.3.3 — 2026-12-16

## 智谱免费模型抗 429：自动退避 + 免费档互切

- 429 处理不再只认智谱 1305：所有 429（非余额/欠费类）先按 2s、4s 退避重试，仍失败再走下一步。
- 免费档过载时自动切换到同供应商的其它免费型号（最多再试 2 个），流式与非流式一致；付费档不参与互切，避免把账单换到别的型号。
- 知识库问答的辅助环节（查询改写、多跳子问题、HyDE）拦截模型错误提示，不再把「模型调用超限」当成检索内容写进答案或缓存；HyDE 命中错误直接跳过，不落盘。
- 429 提示文案改写：说明免费档按分钟计请求数、一次问答会连发多次调用，并建议等待 30–60 秒或改用付费档。
- 修复 `factory.py` 硬编码 `DB_DIR` 导致独立脚本读空库、只返回「AI 服务未配置」的问题。

# v13.3.2 — 2026-12-16

## 设置页可选智谱免费模型

- 智谱（GLM）模型清单补齐免费档：GLM-4.7 Flash、GLM-4.5 Flash、GLM-4.6V Flash（视觉）、GLM-4 Flash（轻量），统一带「免费」标记，默认模型仍是 GLM-4.7 Flash。
- `/api/ai-models` 改为「动态清单 + 静态元数据」合并：服务商 `/models` 返回裸 ID 时用本地中文名与说明覆盖；官方长期免费的模型即使服务商未返回也保留可选，避免免费档在设置里消失。
- 设置页切换服务商时的本地模型表与后端保持一致。

# v13.3.1 — 2026-12-15

## 全站性能与 UI 体检：首页不再等 CDN，移动端恢复滚动

- 首页 Tailwind 由运行时 CDN 改为本地构建产物（`static/css/tailwind.build.css`，11KB），首屏 DOM 从 1.9s 降到 0.42s，断网也能正常渲染。
- 新增 `static_gzip.py`：静态资源按需 gzip（`components.js` 60.7KB→17.8KB，`mermaid.min.js` 3.26MB→995KB），并补 `Vary: Accept-Encoding`；WhiteNoise 缓存从 0 提升到 1 小时。
- PDF 快转首屏 3.32MB→16KB：mermaid 改为按需加载，渲染完成后再触发水印/预览重排。
- 限流分桶：页面导航独立计额（600/min），不再被 API 调用挤到 429；触发时返回深色提示页而不是裸 JSON。
- 修复移动端 `mobile-enhanced.js` 把 `body` 高度锁成视口高的问题——此前手机上整页无法滚动，首页「全部工具」被裁掉，本次 36 个页面复检全部可滚动、无横向溢出。
- 修复移动端项目助手看不到「查询」按钮、研发健康度看板底部表单按钮高度错位。

# v13.3.0 — 2026-12-15

## 转型成效：把「有没有用」变成四个数字

对应 SPM AI Transformation 的第三条原则 **Outcome Before Activity**：报告数量、问答次数只是 activity，说明在用；要回答的是「事情有没有更早被摆上桌、摆上来的是不是被关掉了、人的时间有没有真的省下来、治理动作有没有发生」。

- 新增 `services/outcome.py`：按 ISO 周汇总四项产出——提前摆出的行动项与平均提前天数、本周关闭与闭环率、替代人工整编次数与工时、门禁签核次数；同时给出与上周的环比和近 8 周序列。全部用本地已有记录（`report_action_ledger` / `report_action_runs` / `project_gate_signoff`）计算，不触网、不调 LLM。
- 新增 `GET /api/project/outcome?project_key=&weeks=`：不传 project_key 时按全部项目汇总，weeks 上限 26 周。
- 项目状态助手底部新增「转型成效」卡：一句结论 + 四个数字（各带环比与说明）+ 可展开的周明细表与口径说明。
- 口径写在页面上、可被质疑：提前量按「首次出现到截止日」的天数、闭环率按「本周关闭 ÷ 周初在册」、工时按「日报整编次数 × 25 分钟」、签核含通过 / 放宽 / 驳回。
- 新增 8 条测试 `tests/test_outcome.py`（空库降级、周归位、提前量均值、闭环率、工时换算、签核计数、环比、窗口上限、跨项目隔离）。

# v13.2.0 — 2026-12-15

## 阶段门禁：把「能不能过这一关」变成可签核的证据

对应 SPM AI Transformation 的第一条原则 **Standardize Before Automate**：NPI 每个阶段的准入项必须在工具里定义清楚，判定要带 Evidence，发 Gate 结论要留 Sign-off。此前这些阈值只散在代码常量里，Gate 结论停留在人的口头。

- 新增 `db/gates.py`：两张表 `project_gate_item`（阶段准入项配置）与 `project_gate_signoff`（签核记录，只追加不改写），沿用 `db/dependencies.py` 的建表与 upsert 写法。
- 新增 `services/gates.py`：CP0 / CP1 / MR0 / SR6 / Launch 五套默认模板，每阶段 4–5 项——Blocker 清零、未解决 BC 不超阈值（CP0≤20 / CP1≤10 / MR0≤5 / Launch=0）、FAIL 模块清零、外协依赖全部交付，外加一项需要人签的判断项（设计评审归档、认证测试计划、量产固件签核、发布说明与回滚方案、上架材料齐备）。
- 判定自动跑：指标项直接从本地快照取数并给出证据（「未关闭 Blocker 9 条」），达成 / 卡住 / 待处理三态；判断项没有签核就永远是 pending，不允许「没人签但算过」。
- 新增 `GET /api/project/gates` 与 `POST /api/project/gates/sign`：签核分三态——通过 / 放宽（客户同意放行）/ 驳回；`met` 必须带依据文本，否则拒绝；三态都留痕，最新一条生效，历史可查。驳回是一次明确结论，不会被当成「还没签」。
- 项目状态助手首屏新增门禁卡：当前阶段（自动对齐里程碑计划里的下一个 Gate）、就绪度、一句话结论、逐项状态与证据、内联签核输入框，顶部可切换查看其他阶段的预判。
- 新增 11 条测试 `tests/test_gates.py`（重复初始化幂等、指标项判定、无人签核即 pending、签核后转 ready、证据必填、状态校验、最新签核生效、依赖台账联动、无 Gate 计划时回落到 CP0、阶段顺序为 NPI 顺序而非字母序）。

# v13.1.0 — 2026-12-15

## 风险决策卡：把「四问」钉到项目首屏

对应 SPM AI Transformation 的第二条原则 **Insight Before Reporting**：AI 不能只汇整 CR、Schedule 和品质数据，必须直接回答「当前最大的风险是什么 / 为什么 / 谁处理 / 是否影响交付」。

- 新增 `services/risk_brief.py`：四问的唯一取数点，复用 `report_judgement`（结论与风险）、`forecast`（Gate 速率外推）、`dependencies`（外协越线）、`commitment`（承诺兑现）和快照里的经办人明细，全部本地计算、不触网、不调 LLM。
- 新增 `GET /api/project/risk-brief?project_key=XXX`：只读本地快照与台账，几十毫秒返回，任何一块失败只让该块降级。
- 项目状态助手首屏在项目名下方直接展示这张卡：结论色标 + 一句话判断 + 风险 1/2/3（带证据 CR 单号）+ 为什么（存量、7 日净增、最老天数、模块集中度）+ 谁在处理（经办人、条数、最老天数）+ 是否影响交付（Gate、逾期天数、预测缺口）+ 下一步动作与责任人。
- 日报的执行摘要同步补齐「为什么 / 谁在处理 / 是否影响交付」三问，与页面读同一份结论，避免两处口径不一致（Q1 已由原有「三个风险」覆盖）。
- 新增 6 条测试 `tests/test_risk_brief.py`（空快照降级、四问字段、未指派归集、无 Gate 时 impact=unknown）。

# v13.0.6 — 2026-12-15

## AI 问答：长报告不再渲染成残表和空白块

- **根因一：HTML 块保护用错了方法。** `renderMD()` 原来用非贪婪正则把 `<table>`/`<div>` 切成块再还原，遇到 `div` 套 `div`、`table` 套 `div` 就在第一个闭标签处截断，剩下的碎片既匹配不到保护规则又被当普通文本处理，页面最终渲染出「表头空白 + 只剩 0 个」的残表和大片空白。
- 改为**逐行平衡扫描**（`splitHtmlBlocks()`）：按同名标签的开闭计数把整块取出，支持嵌套、跨行、单行，markdown 预处理也不会再碰到 HTML 内容（原来 `Apps - iOS` 这类带 ` - ` 的单元格会被当成列表项拆断）。
- **根因二：表格样式把布局搞坏了。** 之前给 `table` 加 `display:block + overflow-x:auto` 想做横向滚动，结果列宽计算失效，窄弹窗里表头被挤成「开数)」这种碎片。改为正常 `display:table`，溢出交给新增的 `.pa-table-scroll` 外层容器滚动。
- **根因三：带编号的标题被打散。** `## 1. 执行摘要` 被有序列表规则拆成一行裸 `##` + 一行 `1. 执行摘要`。标题行现在整行不参与列表拆分。
- 流式渲染改 120ms 节流，每帧只渲染结构完整的内容（未闭合的 `table`/`pre` 先截断），18KB、19 张表的放行报告不再逐 token 全量重建 DOM。
- 防御：空表头表格自动用首行数据补表头；趋势图容器在无数据或画布尺寸为 0 时收起高度，不再留 300px 空白。

# v13.0.5 — 2026-12-15

## 点「查询」不再进度条一闪就结束

- **根因一：缓存 TTL 太长。** `SNAP_TTL` 原来是 12 小时，上午拉过一次，全天点查询都秒回缓存，进度条从 3% 直接跳到 100% 然后消失，看起来像没干活。改为 **15 分钟**：只挡「刚拉过又连点」的重复请求，超过 15 分钟就真去 eDart 重拉。
- **根因二：轮询把自己限流了。** `/api/task-status` 每 900ms 轮一次，访客配额只有 60 次/分钟，长任务期间光轮询就能吃满，同页面其它请求随即 429，`startLoad` 的 catch 直接收起进度条并报「请求过于频繁」。已把 `/api/task-status` 加入限流豁免（只读、无副作用），轮询间隔放宽到 1.5s。
- 命中缓存时不再静默：进度条走满 100%，文案写明「已复用 2026-12-15 15:19 的快照 · 点「刷新」拉取最新」，停 1.6 秒再收起；真拉取完成则显示「已更新到 … 的快照」。

# v13.0.4 — 2026-12-15

## 项目状态助手：点「查询」不再闪到另一个页面

- 根因：查询成功后 `applySnapshot()` 直接给 `.pa-page` 加 `ready`，整块把「快照台」换成「完整明细」，页面高度从 3106px 骤降到 1706px，视觉上就是瞬间跳页。
- 改为**就地更新**：还在快照台时，查询结果直接落到右侧总览（`PaOps.renderFromSnap()`），版式不变、滚动位置不动；已经在明细里才原地刷新明细。
- 「完整明细」改为显式入口：快照台右侧新增按钮（原来那个按钮语义是打开未解决 CR 抽屉，已改名为「未解决明细」）；明细页新增「← 快照台」返回按钮，两态可自由切换。
- 切换加 180ms 淡入（`paResultIn`），并在切换/渲染后重绘趋势图，避免隐藏容器里画布尺寸为 0 导致图表空白。
- `state.userRequested` 改为一次性标记，后台自动刷新不再动首屏。

# v13.0.3 — 2026-12-15

## BC 突增预警只盯 Arceau Lite

- 新增 `BC_SPIKE_PROJECTS = ('EKARCEAULT',)`：`_check_bc_spike()` 先按项目过滤，其它项目 BC 涨得再快也不发预警。
- 规则描述同步为「当前仅 Arceau Lite」，`/scheduler` 预警页可见。
- 后续要扩项目，把 EK 号加进这个元组即可；清空则恢复全项目监控。
- 测试：原有用例改用 EKARCEAULT，新增「Santos 一天涨 9 条也不报」。

# v13.0.2 — 2026-12-14

## 生产默认关闭 reranker：省 1.5GB 常驻、问答快约 20 倍

- `KB_RERANK_ENABLED`（默认 `0`）：生产不再加载 `bge-reranker-base`。依据是 P1-3 的实测——NFC 主题 recall 0.70→0.80，但 MRR 0.570→0.362、top1 0.300→0.100，单条 165ms→4084ms，模型本身常驻 1.06GB。
- `scripts/kb_eval.py` 的 `--rerank` 会显式打开，A/B 随时可复现；`--no-rerank` 行为不变。
- 实测预热完成后的常驻内存 **3720MB → 2220MB**（省 1.5GB，模型释放后更低）。空闲释放机制（`KB_IDLE_UNLOAD_SECONDS`，默认 60 分钟）保留。

# v13.0.1 — 2026-12-14

## 知识库召回第二轮：0.820 → 0.920

- 指标触发不再**覆盖**命中文档的分数（原来一律 1.5/1.9，量纲高于真实 RRF 分 0.5~1.9，导致"标题带功耗"压过语义相关）：已有向量/BM25 名次只 +0.15，仅关键词命中的给 0.5 基础分。
- 指标白名单补 `pwr / power / battery / 电池 / 电源`；`ARL-FR-PWR-001_Power_Management_HLD` 这类英文命名的规格书原来完全不在候选里。
- 同一文档按「问题英文词命中数 → 正文长度」挑 best chunk，不再取第一个命中（往往是封面范围表）。
- HLD / FR / SPEC 设计文档给 1.20 保底分，让"功耗策略怎么定、待机电流多少"回到合同值文档，而不是测试报告。
- 问题含「模拟 / 仿真 / simulation」时，`Schedule Simulation` 允许入池并给 2.1 分；名额治理新增 `sim` 优先级（原来它正文没有"甘特图"字样，任何排期问题都看不到它）。
- 落选者降级分 1.98 → 1.90：1.98 高于绝大多数 RRF 分，等于"假降级"，被降级的 9 份文档仍霸占 normal 前 12 条。
- `tech_intent` 补「依赖关系 / 跨模块 / 冲突报告 / 评审结论 / 评审记录 / 规格书 / 需求文档」，当日项目快照不再回答"依赖关系怎么描述"。
- 实测：recall@5 **0.820 → 0.920**、MRR 0.567 → 0.570、未命中 9 → 4；NFC 主题 0.70 → 1.00、排期 0.80 → 0.90。修复 nfc-03 / nfc-10 / nfc-09 / plan-03 / ebl-08。
- 剩余 4 条已在 `docs/kb_eval_baseline.md` 定性：gate-05（同项目规格书抢答）、gate-04 / cert-07（疑似库内无答案，待确认）、plan-08（问题过泛，组合视图在 `/multi-monitor`）。

# v13.0.0 — 2026-12-14

## Decision-ready：判断在系统这一侧做完

### 日报判断层与承诺闭环（P0-1）
- `services/report_judgement.py`：日报首节直接给结论 / 3 条风险 / 3 个动作，不再只是数据罗列。
- `services/commitment.py`：昨日承诺未闭环项自动带进今日日报，缺跟进会被点名。

### 组合视图（P0-2）
- 新增 `/multi-monitor` 与 `/api/portfolio/weekly`：6 个项目按健康分排序，stale 标灰，一页看清。
- `services/forecast.py` 做 Gate 速率外推；`services/dependencies.py` 建外部依赖台账（谁在等谁）。

### 主动预警（P0-3）
- `services/alerts_rules.py`：5 条规则（日报未生成 / 快照过期 / BC 突增 / Gate 逾期 / 投递连续失败），6 小时静默、飞书直推，`/scheduler` 第 4 个 tab。
- 不做自动补发：错过由用户手动补发。

### 静默异常治理（P1-1）
- 新增 `services/safe.py` 与 `scripts/silent_except_audit.py`：宽泛 `except` 从 65 处清零，`tests/test_silent_except_guard.py` 防反弹。

### eDart 请求收敛（P1-2）
- 新增 `services/edart_cache.py`：字段映射落盘 7 天、多候选合并成一条 `or` JQL、归一化 JQL 的 120 秒内存缓存；429 退避基数 3s。
- 实测单轮日报 `/search` 6 页 → 2 页、429 3 → 0、26.9s → 12.4s；`/health` 暴露 `edart` 计数。

### 知识库检索评测集（P1-3）
- 新增 `tests/fixtures/kb_eval.jsonl`（50 条 × 5 主题）、`scripts/kb_eval.py`（recall@5 / MRR / top1，`--compare` 掉 3pt 判 GATE FAIL），全量 29.9s、不调 LLM。
- 修掉两个真 bug：排期/指标语义触发把全库命中 chunk 全量塞进 boosted（95 条 / 1963 条），普通名额被算成 0、精排彻底旁路。按文档收敛 + 空表过滤 + 名额上限后，recall@5 0.560 → 0.820、耗时 46.0s → 29.9s。
- 实测 bge-reranker-base 负收益（165ms → 4084ms，MRR 0.570 → 0.362），回归口径改为 `--no-rerank`。
- 基线写入 `docs/kb_eval_baseline.md`，9 条未命中逐条定性。

### AI 用量与成本归因（P1-4）
- `ai_utils.usage_tag()`（contextvars）+ `call_ai` / `call_ai_stream` 的 `project_key` / `feature` 参数；流式在生成器内设置标签。
- 8 类入口打标：chat / translate / vision / excel_analysis / cr_analysis / test_report / knowledge_graph / tools；识图直连供应商也补记用量。
- `GET /api/ai/usage?days=N` 按供应商 / 项目 / 用途三维汇总，附预算状态；`GET|POST /api/ai/usage/budget` 读写月度阈值（0 = 不限制）。
- 新增预警规则 `ai_budget`：超阈值只提醒不阻断，指纹按月份 + 维度做 6 小时静默；设置页可见用途分布与阈值。

### 测试
- 434 → 450 条全绿；新增 `test_kb_boost_guard.py`（8 条）、`test_ai_usage_attribution.py`（8 条）。

# v12.0.0 — 2026-12-03

## Observable & Accountable：可追溯、可观测、可降级

### 发布基线（P0-1）
- Git 仓库初始化（`main`），首提交并打 `v11.1.0` 基线 tag；`.githooks/pre-commit` 做暂存文件密钥扫描。
- 新增 `scripts/release.ps1`：版本/CHANGELOG 单源校验、工作区干净校验、`compileall`、`pytest`、`git archive` 出包、打 tag、SHA256。
- `deploy_local.ps1` 新增 `-ExpectedTag`，部署前校验发布包 tag 与目标一致。
- CI 增加 `ruff check` advisory（失败不阻塞）。

### 任务归属与审计（P0-2）
- 任务新增 `owner_id`，历史任务幂等迁移为 `owner_id=1`。
- `list_tasks(user)` 按归属过滤，管理员可见全部；run/update/delete/resend/toggle 越权返回 403。
- 创建、修改、删除、执行、补发、启停均写 `audit_logs`。

### 通知配置前置校验（P0-3）
- 新增 `services/notify_config.py`：按任务实际通道判断邮件/飞书配置是否完整。
- 保存任务遇未配置返回 409 与 `missing`，前端可“仍保存”（标 `delivery_blocked`）或跳转设置页。
- 新增 `POST /api/settings/smtp/test` 与设置页“发送测试邮件”；补发失败时引导去配置。

### 运行可观测性（P1-1）
- 新增 `services/observability.py` 与 `GET /api/system/metrics?days=7`：任务成功率、失败 Top3、接口 P50/P95/慢接口 Top5、watchdog 启动次数、通知投递成败。
- 仪表盘新增“运行健康”卡片，异常项在卡片下方直接列出。

### AI 多供应商降级（P1-2）
- `capabilities.resolve_chain()` 支持主 + 备用；备用配置读设置页 `ai_fallback`，环境变量 `AI_FALLBACK_*` 兜底。
- 非流式与流式调用仅在超时/5xx/429/额度错误时切备用一次；流式首字节后不再切换，避免重复输出。
- 新增 `data/ai_usage.jsonl` 台账（provider/model/token/延迟/是否降级），`GET /api/ai-usage` 与设置页用量表。
- 设置页新增“备用供应商”配置区，API Key 加密存储、只回掩码。

### 数据质量门（P1-3）
- 新增 `services/data_quality.py::check_snapshot`：新鲜度、总数与模块合计勾稽、BC 数量与清单一致性、关键字段缺失率。
- 日报/周报生成前自动检查，不通过时在标题下标注“数据待核验（N 项）”，不阻断生成。
- 新增 `GET /api/report/quality?project_key=` 供页面预检。

### 验证
- `pytest tests -q`：311 → 316 用例，0 失败，1 跳过。
- 发布包 `releases/Potential-tools-12.0.0.zip` 由 `release.ps1` 生成并记录 SHA256。

# v11.1.0 — 2026-12-03

## Reliable Delivery：跑得住、送得到、换得掉

### 守护自愈
- `scripts/watchdog.ps1` 重写：30 秒巡检；连续 3 次 `/health` 失败才重启；日志 5MB 轮转；启动 300 秒超时；20 秒启动冷却。
- `app.py` 增加反向守护：watchdog 进程缺失时每 60 秒检查，180 秒未恢复则自动拉起，形成应用与守护互保。
- 计划任务重复触发受限于管理员权限，登录触发 + 双进程互保作为等效方案。

### 冷启动
- `/health` 增加 `components.knowledge`（`loading/ready/error`）、`boot_seconds`、`knowledge_ready_at`。
- 知识库模型保持后台预热，端口先监听；实测从进程启动到端口可用约 14 秒。

### 通知补发
- 执行结果新增 `deliveries` 分通道状态（`ok/failed/skipped` + `reason`）。
- 邮件 HTML / 飞书文本按任务落盘 `data/scheduler/artifacts/`，每类保留最近 10 期。
- 新增 `POST /api/scheduler/tasks/<id>/resend`：只补发最近一次成功产物，不重跑任务、不新增笔记。
- 任务列表显示通道状态点，失败时可点“补发”；补发历史写回日志 `resend_history`（保留 5 次）。

### AI 能力注册表
- 新增 `services/ai/capabilities.py`：服务商、模型别名、固定温度、视觉模型、动态 `/models` 发现（6 秒超时、1 小时缓存、失败回退静态清单）。
- Kimi 系列固定 `temperature=1`，不再靠 400 试错；`kimi-k2.6` 等旧 ID 自动迁移。
- 设置页新增“刷新模型”，`/api/ai-models?refresh=1` 获取服务商真实模型。

### 部署与备份
- 新增 `scripts/deploy_local.ps1`：数据备份、代码快照、覆盖升级、60 秒健康校验、失败自动回滚。
- 新增 `scripts/restore_backup.ps1` / `restore_backup.py`：恢复到独立目录，复制表结构、恢复调度文件、执行 `integrity_check`。
- 每日备份补 `data/scheduler/tasks.json`、`logs.json` 与 `uploads` 清单。
- 云主机旧部署已停止并标记只读快照。

### 验证
- `pytest tests -q`：新增 `test_scheduler_resend`（6 个用例）、`test_ai_capabilities`（8 个用例）。
- 冷启动与杀进程自愈演练记录见 `docs/RELIABILITY_DRILLS.md`。

# v11.0.2 — 2026-11-20

## OneDrive 无权限也能用

- **本地 OneDrive 备份模式**：没有 Azure 应用注册权限时，自动探测本机 `OneDrive` / `OneDriveCommercial` 同步目录，把知识库原始文档直接写入 `<OneDrive>\Potential-tools-KB`，由 OneDrive 桌面客户端自动上传；无需 OAuth 凭据。
- **模式自动切换**：已绑定 Graph OAuth 时走云端 API；未绑定但本机存在 OneDrive 目录时走本地同步目录；两者都不可用时才显示配置指引。
- **页面状态**：本地模式显示“本地 OneDrive 文件夹”，按钮为“同步”，不再出现“未配置”死按钮。
- 显式目录可用 `ONEDRIVE_LOCAL_DIR` 覆盖；OAuth 仍作为可选方式保留。

# v11.0.1 — 2026-11-20

## 云盘切换与运行可靠性

- **知识库云盘**：移除坚果云 WebDAV（`services/webdav_cloud.py` 删除），改为 Microsoft OneDrive（Graph OAuth）。绑定走 Microsoft 账号授权，token 加密存于 `app_config`；原始文档备份到 `Potential-tools-KB`。配置项 `ONEDRIVE_CLIENT_ID` / `ONEDRIVE_CLIENT_SECRET` / `ONEDRIVE_REDIRECT_URI` / `ONEDRIVE_FOLDER`。
- **知识库后台同步**：项目状态同步改为进程内队列，同一项目只保留最新待同步快照，日报保存和快照刷新不再等待切片/嵌入。
- **计划库读取**：计划列表 60 秒缓存，保存/删除即失效；项目名改为词边界匹配，避免 `Santos` 误配到其他含该子串的计划。
- **运行可靠性**：watchdog 改为 `/api/scheduler/status` HTTP 健康检查，连续 2 次失败才重启；watchdog 与 app runtime 日志按大小轮转。
- **开发依赖**：`requirements-dev.txt` 增加 `ruff` / `mypy`。
- **修复**：恢复上一提交中被清空的 `services/plan_schedule.py` 与两份测试文件。

# v11.0.0 — 2026-11-12

## 一个项目，一个工作台

这一版把项目从“值班台里的一行”变成可独立打开的首页：健康、计划、行动、证据在一页里，项目上下文跟着走，每个区块自己说明数据有多新。

- **项目工作台**：新增 `/project/<KEY>` 与 `GET /api/project/<KEY>/workspace`。workspace 只编排既有 `pa_snapshot`、`health_score`、`mm_insights.build_plan_dashboard`、`report_actions.ledger_summary`，不复制健康分/计划算法；未知 Key 返回 404 和候选项目列表，不落到 Santos。
- **四块一页**：`Now / Plan / Next / Evidence`。Now 保留健康分、趋势、四项统计与优先 BC；Plan 显示软件计划、模块到期/延期/逾期、下一节点与口径；Next 给 3 条可执行动作；Evidence 列出来源与时间。
- **上下文 SSOT**：`/project-assistant` 与 `/plan-generator` 启动时都优先读 `?project`，再回退本地最近项目；值班台计划行改为“项目工作台 → `/project/<KEY>`”与“计划生成器 → `/plan-generator?project=<KEY>`”，运行路径不再默认 EKSANTOS。
- **区块级新鲜度**：快照 24h、计划 24h、行动台账 7d；每块返回 `as_of / source / state / age_hours / max_age_hours`，缺失显示“缺失”、过期显示“旧”，stale 只影响对应区块。
- **计划实际完成日**：节点新增 `doneDate`；`doneDate` 存在时以实际完成日对 CWV 判按期/延期，`basis=actual`；缺失时仍用计划日期代理，`basis=plan`；同模块混用时 `basis=mixed`。计划生成器节点抽屉可填写“实际完成日期”，完成口径随状态和日期即时联动。
- **Next 3**：按逾期 → 优先级 → due 排序，页面显示编号、Owner、Due、来源、Gate 与 P1/逾期标记。
- **项目内只读 Copilot**：`/api/project/chat` 把 workspace 摘要压进系统提示，回答可引用健康、计划、Next 3 与各区块时间；提示词明确“只引用数字/时间，缺失就说缺失，本工作台只读，可基于 Next 3 解释优先级但不新增行动、不执行写操作”。
- **错误与空态**：未知项目 Key 显示“未找到项目 + Key”和候选项目列表，四块改为明确错误文案，Ask 禁用并说明原因；网络失败同样不再停留在“读取中”。
- **移动端**：390 首屏只保留项目头 + Now，Plan/Actions/Evidence 顺序下移；头部压缩为项目选择 + 双按钮，风险标题改为换行；1440/1024/390 无横向溢出、无 pageerror。
- **测试与版本**：新增 7 条 workspace 测试（actual/plan/mixed、freshness、Next 3、doneDate、AI context），全量 **208 passed**；`/health` 200，版本 `11.0.0`。

**本版不做**：重做 `/multi-monitor` 组合视图；第二套设计系统；为无计划项目造计划；权限/SSO/多租户；自动创建 CR 或自动发报告。

---

# v10.10.0 — 2026-11-12

## 计划可信，值班台能追

这一版把“计划数字代表谁”写清楚，并让计划行可以继续往下查；不重做值班台，不铺新工具页。

- **计划显式关联**：计划 `meta.projectKey` 优先于计划名模糊匹配；显式 Key 指向不存在的项目时进入 `invalid_links`，不再静默回退名称匹配。仍保持一份计划最多主关联一个项目。
- **覆盖口径单列**：`GET /api/project/insights` 新增 `data.coverage`，区分 `linked / unlinked_project / no_plan / unlinked_plan / invalid`；恒等式为 `linked_count + unlinked_project_count + no_plan_count = project_count`。
- **当前真实口径**：7 个项目中 3 个已关联，Pasha Row 有候选计划但未分配上（`unlinked_project`），Andes / Harmony / Atlas 无计划；`unlinked_plan_count = 0`。首屏 KPI 显示 `3/7 项目 · 29/35 节点 · 5 逾期`，`83%` 不再被读成全组合。
- **首屏可跳转**：第 5 个 KPI 支持点击、Enter / Space，跳到 `#mmpPlansTitle`；1440×900 首屏完整露出计划区标题与 meta，第一行贴底提示继续滚动。
- **页脚拆状态**：分别输出“无计划 / 计划未关联 / 未匹配计划 / 显式关联失效”，空项不显示；Pasha Row 与无计划项目不再共用一句“未关联”。
- **计划行钻取**：每行提供“项目助手 → `/project-assistant?project=<KEY>`”与“计划生成器 → `/plan-generator`”；行本身仍不可点击，避免与左侧项目选中混淆。
- **计划生成器可修正关联**：画布 meta 增加“关联项目”下拉，读取 `/api/project/overview` 的项目 Key / 显示名；保存写入 `meta.projectKey`，旧计划打开时保留未知 Key 并标记“未找到项目”。
- **移动端与细节**：计划行桌面 56→63px（+7），390 保持 153px；计划区 1440 高度 264px；健康图例 11→12px；1120 以下 KPI note 允许换行，不挤压五卡高度。
- 新增 `tests/test_mm_plan_links.py` 6 条；全量 **201 passed**。`/health` 200，`/multi-monitor` 1440/1024/860/768/560/390 无横向溢出、无 pageerror。

**本版不做**：趋势标签去色；整体重排；为无计划项目造计划；改健康阈值；值班台内编辑计划；节点实际完成日 `doneDate / basis` 与移动端脚注折叠，留 10.10.1。

---

# v10.9.0 — 2026-11-11

## 报告读得对、动作接得住、项目不认错

- **周报真正周环比**：`_load_baseline` 新增 `lookback_days`，日报仍取昨日、周报取上周同日；
  gap 从“目标基线日”而不是报告日计算，拿不到上周同一天时显式写 `无基线`，
  不再用昨日数据冒充“近 7 天”环比。周报质量指标表头改为
  `指标 / 上周基线 / 当前 / 周环比 / 目标 / 差距 / 趋势`。
- **行动台账**：新增 `report_action_ledger`（项目级状态）与 `report_action_runs`
  （每期 action 集合）。日报/周报的 issue、功能性 Blocker、模块冲刺动作都有稳定
  `action_key`，跨期输出 `new / carried / overdue / cleared`，并带 `First Seen`；
  关闭只认证据：CR 不再未解决、模块回到 PASS、功能性 Blocker 归零；
  仅“本期没进前 3 条”不会自动关闭。`due` 以首次提出为准，不随每次生成往后滚。
- **项目上下文不再默认 EKSANTOS**：新增
  `resolve_project_context`（文本显式项目 > 请求上下文 > 最近项目 > 返回候选）。
  AI 规划、`query_project_status`、`create_cr`、简易计划器、前端 FormData
  全部接入；没有项目时明确要求选择，不再生成错项目报告或把 CR 建到错项目。
- **项目助手行动台账面板**：`GET /api/project/action-ledger` + 深色只读卡片，
  显示 open / overdue / cleared、状态、Owner、Due、Gate、首次提出；
  空态“生成一次日报后开始记录”，宽屏与 390px 均不撑破页面。
- **对外措辞分离**：AI 最终结果把独立项目 Key 换成显示名（`EKSANTOS` → `Santos`），
  但保留 `EKSANTOS-9047` 这类 CR 号与反引号内 JQL / Key；内部字段不替换。
- **主题契约**：补 `docs/THEME_CONTRACT.md`，明确深色为唯一交付主题，
  浅色不可达时不伪造截图验收。
- **邮件 390 不溢出**：周报行动表 8 列在 600px 以下只保留优先级 / 行动 / Owner /
  截止日 / 状态，Gate / 完成标准 / 首次提出 隐藏；固定布局 + 断词，390px 页面无横向溢出。
- 新增 `test_weekly_baseline.py` 4 条、`test_project_context.py` 5 条、
  `test_action_ledger.py` 8 条、`test_project_wording.py` 4 条；全量 **187 passed**。

**本版不做**：新增工具页 / 导航改版、暗色邮件主题、全站浅色主题、
统一日报英文 / 周报中文、批量拉 Jira changelog、改指标定义、改计划库数据、
行动项手工关闭 / 编辑（留 10.9.1）。

---

# v10.8.0 — 2026-11-11

## 周报同构与对外身份统一

- **周报六段同构**：`generate_weekly_report` 重写为与日报同一套高管结构
  （执行摘要 / 关键问题 / 行动项与决策 / 里程碑就绪 / 质量指标 / 附录），
  `WEEKLY_REPORT_SECTIONS` 同步更新；正文由 4,647 字符扩到 10,000+ 字符；
- **行动项可执行**：每条 P1/P2 动作带 Owner、Due、保护 Gate、完成标准；
  决策项带决策人、截止日、Gate 与延迟影响；Due 继续封顶到 gate 前最后一个工作日；
- **指标同源**：健康分、Blocker / Critical / BC、累计关闭率、当期未解决率、
  模块通过率、近 7 天新增 / 解决全部取自 `_snap_metrics`，基线与日报同一套；
- **对外身份统一**：邮件主题 / 头部、飞书 5 类推送、任务结果统一显示项目显示名
  `Santos`；内部 JQL、幂等键、缓存继续用 `EKSANTOS`；
- **发送邮件断链**：`project_assistant.js` 从 `/mail-assistant` 改为 `/email-assistant`，
  `email_assistant.js` 识别 `body` 查询参数并预填正文与主题；
- **项目助手去紫**：`project_assistant.css` / `project_assistant_dashboard.css` /
  趋势图系列色从 `#8b7cf6` 改为 `#0071e3`，不再出现紫色 token；
- **标题按词截断**：新增 `_shorten_title`，英文动作标题在词边界收尾，不再切到单词中间；
- 新增 `tests/test_weekly_report.py` 8 条 + 飞书显示名 1 条；全量 **165 passed**。

---

# v10.7.1 — 2026-11-11

## 日报排版

- 牛马笔记 `static/noteNB/v6-premium.css` 追加报告排版覆盖段：正文 15px / 1.75、
  正文列宽 820px、首枚 `h2` 30px、`h3` 19px、段落 12px 下边距；
- 表格恢复 `display:table` + 100% 宽，13px / 1.55 / `tabular-nums`；
  表头不换行、单元格允许折行，修复宽表横向溢出与 Priority/Owner 被拆成竖排；
- 邮件外框去掉紫色渐变，改 `#1d1d1f` 深色头 + 白底正文卡，`report-content`
  使用同一套字阶、表格密度与斑马纹；
- 暗色模式与 768px 以下分支同步；
- 仅渲染层改动，日报正文与口径不变。

---

# v10.7.0 — 2026-11-11

## 周报口径与日报对齐

- 新增 `未解决率（当期）`（未解决/全部，目标 ≤10%）与 `累计关闭率`（all-time），
  删除含糊的 `解决率`，不再把历史累计关闭率当成当期关闭速度；
- 周报基础信息增加 `当前阶段` 与 `下一 Gate`（名称、日期、剩余工作日）；
  下周计划改为「保护 MR0 FC：3 个工作日内关闭 11 个 Blocker，需 3.7 条/工作日」；
  风险段增加 Gate 风险，与日报的 Gate Burn-down 同一口径；
- 修复风险段布尔误判：`if fail_rate := ... > 0.3` 让占比恒算成 `100.0%`，
  改为显式 `fail_ratio` / `open_rate` 判断；
- 未解决率已低于目标时写「保持」，高于时写「压到」；
- 新增 `tests/test_report_metrics.py` 1 条；全量 **151 passed**。

---

# v10.6.0 — 2026-11-11

## 日报口径一致性与 Gate 可达成性

- **截止日与 gate 对齐**：新增 `_business_day_before` / `_business_days_between`，
  P1 动作与全部决策的 Due 封顶到 gate 前最后一个工作日（Santos `2026-11-13`），
  不再出现「before the gate」而日期在 gate 之后；P2 保持 +10 工作日（`2026-11-25`）。
- **Gate Burn-down**：摘要新增 Blocker 数（含 functional）、剩余工作日、每日需关闭数、
  最近一版净变化与 on-track 判定。
- **Mixed 解释中性化**：先列 worsening、再列 improving，末尾给 7 日未解决净变化。
- **关闭率口径拆分**：`Resolve Rate %` → `Cumulative Closure %`（≥80 all-time）
  + 新增 `Open Rate %`（≤10，越低越好）；摘要与 Quality Impact 同步。
- **里程碑延误差值**：in-progress 且 days<0 改 `Start slipped Nd vs plan; no actual start recorded.`；
  Milestone Assessment 补 Entrance criteria（0 Blocker / 0 functional Blocker 及当前值）。
- **里程碑归属与排版**：新增 `_milestone_for_due`，P1/决策归属 `MR0`、P2 跨到 `CF`；
  决策表新增 `Gate Protected` 列；SLT 三条各自成句；报告头改
  `Detail 48h | Trend 7d | Chart Nd`；Top Defect 追加 owner 与 due。
- 测试：`tests/test_plan_schedule.py` 增至 5 条，`tests/test_report_metrics.py` 跟进新标签；
  全量 **150 passed**。

---

# v10.5.1 — 2026-11-11

## 日报主里程碑改由计划库驱动

- 新增 `services/plan_schedule.py`：按项目名读取 `/plan-generator` 计划库，
  取当前阶段（最晚 in-progress 里程碑所属分类）之后的里程碑序列；
- Primary Milestone 从 `dev_stage_config.json` 的静态阶段改为计划库的当前 gate：
  Santos 由 `CF` → **`MR0`**，下一个 gate 为 `MR0 FC 2026-11-16`；
- 第四节由旧的 `SR4/FC / SR5 / SR6 / CF / RRR` 配置表改为计划库表：
  `MR0 start(10-26, in-progress) → MR0 FC(11-16) → DF(11-17) → CF(11-24) → RRR(12-02) → Launch(12-10)`；
- 无计划库的项目（如 Harmony）继续回退到 `milestone_config.json`，行为不变；
- `data/dev_stage_config.json` 的 EKSANTOS 阶段同步改为 `MR0`，看板与日报口径一致；
- 新增 `tests/test_plan_schedule.py` 3 条；全量 **149 passed**。

---

# v10.5.0 — 2026-11-11

## 日报可执行性：动作有主有期，判定不再打架

### 1. Action Items 不再是占位清单

- 每条 Blocker 动作带 issue owner 与建议截止日（P1 +3 个工作日，P2 +10 个工作日，自动跳过周末）；
- 合并重复动作：删除「逐条 Close + 泛化 Resolve functional blockers」的双写，仅保留剩余项汇总；
- 模块攻坚动作的 Owner 从模块 top defect 的 developer 推导，缺失才写 `Module Owner`；
- 实测 Santos：6 条动作全部有 Owner / Due Date，`Not Available` 归零。

### 2. DECISIONS NEEDED 可直接拍板

- Decision Owner 改为角色：`Program Manager + FW Lead` / `Quality Lead` / `Program Manager / SLT`；
- Required By 给出 +5 个工作日日期，不再留空。

### 3. 总判定统一，允许 Mixed

- 原来 `Risk Trend` 只看未解决总数，`Overall Quality Trend` 直接复读，出现「Blocker 恶化、总体改善」；
- 现在同时看 Blocker / Critical / BC / Stale / Reopen / 解决率 / 模块通过率，
  改善与恶化并存时输出 `Mixed`，并列出各方向的前两项；
- Critical 的 Readiness Expectation 从 `Not Defined` 改为 `0 at gate`，Trend 有明确判据；
- `Most Important Quality Gap` 更名为 `Top Defect Owned For Closure`，不再把 issue 标题叫成 gap。

### 4. 证据标注补齐

- 报告头注明 `Chart Window: 14/30 Days`，不再出现「48 小时窗口 + 30 天图」的误读；
- 附录明确 `daily stats run through <date>`；
- FAIL 模块表头写明 `Top 12 of N` 或 `all N`；
- Blocker 对账改为「all N reconciled」或明确 `coverage gap X`，不再用容易被误读的 top-N 抽样表述；
- 旧归档缺 `created` 时，Data Confidence 直接标注 `Stale comparison starts today`；
- 里程碑历史行的 `Not Available` 改为 `Historical gate; closure record not in this snapshot`，当前 gate 写明 Blocker/Stale 是关键路径。

### 5. 测试

新增 `tests/test_report_actions.py` 5 条：动作 Owner/Due、两个总判定一致、附录覆盖标注、
旧归档识别、工作日顺延。全量 `pytest tests -q` **146 passed**。

---

# v10.4.0 — 2026-11-11

## 报表可审计：历史对比、Stale/Reopen、唯一健康分

v10.4 不加工具页，只把日报/周报里「有数字但不可核对」的格子补齐。

### 1. 健康分只剩一套实现

- `generate_daily_report` / `generate_weekly_report` 删除各自的内联评分公式，
  统一调用 `services/health_score.py`；
- Blocker 数取 `health_score` detail，Critical 取快照 `severity_totals`；
- 实测七个项目日报分数与 `/api/project/overview` 完全一致（19/19/30/42/45/45/80）。

### 2. Quality Metrics 的 Previous / Change / Trend 不再全空

- 通过 `snapshot_history` 取「快照日前一天」为基线；缺失时回退到最近 ≤7 天的一份，
  并在报告里标明基线与覆盖天数；超过 7 天则明确输出 `Not Available (原因)`；
- 9 行指标全部有 Previous / Change / Trend，趋势按「越低越好 / 越高越好」分别判定；
- 实测 EKHARMONY：Blocker 20→18、Critical 114→95、BC 134→113、
  解决率 60.6→68.0、今日 1/1→4/19，趋势 Improving。

### 3. Stale Critical 用真实创建时间

- 修复快照 `unresolved_bc.created` 一直为空：取分析器的 `create_date`（旧字段名兼容）；
- 未解决 BC 中创建超过 30 天的计入 Stale，附录给出数量与最老 5 条；
- 七个项目重建后 EKHARMONY 实测 11 条 stale。

### 4. Reopen 用快照状态真算

- 不再整行 `Not Available`：统计当前未解决中状态含 `Reopened` 的条目（时点口径），
  附录注明「不是 reopen 事件计数」；
- EKHARMONY 1 条、EKSANTOS 30 条。

### 5. 周报趋势图与日报统一

- 周报第四节改用同一套内联 SVG（蓝新增 / 绿解决），移除紫色 `#8B5CF6` 柱状图；
- 日报图表数据 ≥30 天时自动切 30 天窗口，标签间隔 5 天。

### 6. 新增 Data Confidence 一行

Executive Summary 增加快照时间、对比基线日期、历史覆盖天数、排除的非 Bug 数；
无基线时显式写 `baseline unavailable (原因)`，不冒充昨日。

### 7. Review Resolved 改为可配置开关

`Review Resolved` 默认仍按未解决处理（避免被 `resolved` 子串误判为终态）；
只有设置 `PA_REVIEW_RESOLVED_TERMINAL=1` 才视为终态，等 eDart 流程确认后一行切换。

### 8. 测试

新增 `tests/test_report_metrics.py` 9 条：历史填充、无基线降级、旧快照回退、
stale 日期缺失、健康分一致、30 天图表、Review Resolved 开关、周报 SVG、快照不变量。
全量 `pytest tests -q` **141 passed**。

### 七个项目重建实测（2026-11-11）

| 项目 | Bug / 非 Bug | 未解决 | 未解决 BC | FAIL / 模块 | 健康分 |
|---|--:|--:|--:|--:|--:|
| EKHARMONY | 568 / 100 | 177 | 109 | 21/25 | 19 |
| EKANDES | 599 / 51 | 191 | 105 | 26/37 | 19 |
| EKATLAS | 20987 / 2839 | 1628 | 341 | 74/150 | 30 |
| EKSANTOS | 9962 / 236 | 352 | 77 | 25/95 | 42 |
| EKPASHA | 5258 / 159 | 246 | 30 | 11/64 | 45 |
| EKPASHALOC | 1386 / 21 | 100 | 22 | 13/64 | 45 |
| EKARCEAULT | 1 / 9 | 1 | 0 | 0/1 | 80 |

---

# v10.3.3 — 2026-11-11

## 项目日报：Bug 每日新增/解决折线图 + Executive Summary 一行 CR 总状态

日报正文（Markdown，落牛马笔记）第 1 节末尾新增两块内容：

- **内联 SVG 折线图**（`_generate_daily_bug_svg`）：近 14 天 Bug 每日新增与每日解决两条系列，
  蓝 `#0071e3` / 绿 `#16a34a`，带 0 起始 Y 轴刻度、日期轴与末值标注；数据只取快照里
  已按 Bug 单过滤的 `daily_stats`，与 KPI / 快照同源。
- **一行 CR 总状态**（Executive Summary 最后一条）：Bug 总数 · 未解决数（占比）· 未解决 BC
  （Blocker / Critical）· 模块通过率 · 健康分 · 被排除的非 Bug 单数量，口径与值班台一致。

顺带修正日报里 Blocker 数的口径：原先从模块 `top_list` 抽样累加（EKHARMONY 少算 1 条），
改为读快照 `severity_totals` 的 `total - resolved`；`Schedule Impact` 与
`Blocker & Critical Accounting` 同步改用真实数，并注明 top-N 采样捕获了几条 ID。

# v10.3.2 — 2026-11-11

## 评分口径收窄：健康分 / FAIL 模块 / 未解决率 / BC 只统计 Bug 单

eDart 的同一个项目里混着 Bug、Story（需求）、Task、Engineering Work、Check List、
Sub-task、Epic 等类型的单据。此前评分把全部单据一起当 CR 算，导致：

- 未解决率的分母被需求单撑大，缺陷密度被稀释；
- 需求类单据一旦挂了 Blocker/Critical 字段，会被当成 BC 计入；
- 模块只要有一条需求单带 BC 就判 FAIL，模块通过率失真。

v10.3.2 起，健康分、模块 FAIL、未解决数、未解决 BC 全部只吃 **Bug 单**；
非 Bug 单仍保留在快照 CSV 与模块明细里，但不参与任何评分。

### 1. 数据源头带上 Issue Type

`jira_client.issues_to_rows` 输出的 CSV 从 11 列扩到 13 列，新增 `Issue Type`
（紧跟 Summary）与 `Priority`（紧跟 Fix Version/s），历史 11 列 CSV 的表头仍被
回收策略识别。分析链路（`_analyze_issue_sheet` 与 `_analyze_issue_sheet_fast`）
同步把 `issue_type` 带进 `all_issues`。

### 2. 判定函数集中在 cr_status_summary

新增 `is_bug_issue(issue)`：类型含 bug/defect/缺陷/故障/问题单 → Bug；
含 story/task/requirement/feature/checklist/check list/epic/engineering work/
sub-task/app launchcal/需求/检查/任务/特性 → 非 Bug；类型为空按 Bug 处理（兼容
旧 CSV 与用户上传的导出，避免未解决数突然腰斩）。

### 3. 快照聚合只吃 Bug 单

`build_project_snapshot` 先过滤出 `bug_issues`，再用它计算模块汇总、未解决分布、
`unresolved_bc`、严重度分布；快照新增 `bug_total` / `non_bug_total` /
`non_bug_types` / `severity_totals` / `csv_rows`，`stats` 新增
`total_all` / `bug_total` / `non_bug_total` / `type_unknown`。
快照 `total` 与 `stats.total` 现在都等于 Bug 单数，`csv_rows` 记录原始行数。
老化分析、模块明细抽屉、AI 上下文（`project_assistant`）同步只算 Bug 单，
AI 回答里会带上「另有 N 条需求/任务/checklist 不计入」的口径说明。

### 4. 前端标明口径

值班台详情 KPI 的「CR 总数」改为「Bug 单」，并在 KPI 下新增一行说明：
「统计口径：只计 Bug 单；另有 N 条需求 / 任务 / checklist 等非 Bug 单不计入评分」。

### 五个项目的实测对照（同一批数据，重建后）

| 项目 | Bug 单 / 非 Bug | 未解决 | 未解决 BC | FAIL / 模块 | 健康分 |
|---|---|---|--:|--:|--:|--:|
| EKHARMONY | 566 / 100 | 234 → **181** | 115 → **113** | 21/26 → **21/25** | 17 → **19** |
| EKANDES | 599 / 51 | 229 → **192** | 141 → **105** | 26/38 → **26/37** | 18 → **19** |
| EKATLAS | 20986 / 2839 | 1730 → **1632** | 353 → **341** | 74/157 → **74/150** | 31 → **30** |
| EKSANTOS | 9962 / 236 | 383 → **353** | 77 → **75** | 27/98 → **26/95** | 41 → **41** |
| EKPASHA | 5258 / 159 | 250 → **246** | 31 → **30** | 12/67 → **11/64** | 45 → **45** |
| EKPASHALOC | 1386 / 21 | 108 → **100** | 24 → **22** | 13/64 → **13/64** | 45 → **45** |
| EKARCEAULT | 1 / 9 | 9 → **1** | 8 → **0** | 1/2 → **0/1** | 10 → **80** |

EKHARMONY 的 100 条非 Bug 单里 Story 91、Task 8、Engineering Work 1；
其未解决共 231 条，其中 56 条不是缺陷单。EKARCEAULT 是体检型项目，
10 条单据里 9 条是 Check List，收窄后只剩 1 条 Major Bug，分数因此回升。

### 测试

pytest 131 passed；新增 `test_bug_only_scoring_excludes_story_and_checklist`，
覆盖 Story / Check List 不计入 BC 与 FAIL、空类型按 Bug 处理。

---

# v10.3.1 — 2026-11-11

## 口径补齐：Severity 用 Priority 兜底、Review 终态不再阻塞、历史快照 CSV 收敛

v10.3.0 留下的三个口径问题按工程最优方案一次收掉，EKHARMONY 重建实测：

| 指标 | v10.3.0 | v10.3.1 |
|---|--:|--:|
| CR 总数 | 666 | 666 |
| 未解决 | 260 | **234** |
| 未解决 BC | 130 | **115** |
| FAIL 模块 | 22 / 26 | **21 / 26** |
| 健康分 | 15 | **17** |
| `unknown` 严重度 | 50 | **0** |

### 1. Severity 为空时用 Priority 兜底（不再有 50 条「未知」）

eDart 的 Severity 是自定义字段，历史数据里有一批单据该字段为空，旧口径把它们记成
`unknown` 且不计入 BC——一条 P0 单据可能因为字段空着就完全不影响健康分。

现在快照构建时按 `issue key → priority.name` 补齐：只补缺失、不覆盖已有 Severity，
补过的条目记 `severity_raw` 与 `severity_source=priority`，并在快照里写
`severity_fallback_count`。实测 EKHARMONY 补了 99 条，`unknown` 归零，
bc_unresolved 与模块 FAIL 全部按补齐后的严重度重算。

### 2. `Review Invalid` / `Review Won't Fix` 计为终态

这两个状态是评审给出的结论（非问题 / 不修复），继续计入未解决会让 FAIL 模块和健康分
长期虚高。`cr_status_summary._RESOLVED_KW` 增加 `won't fix` / `invalid` 及中文等价词，
KPI、模块判定、老化分析、AI 回答同步生效。实测 EKHARMONY 未解决 260 → 234
（Review Won't Fix 10 + Review Invalid 8，另有 8 条状态在两次拉取间发生了流转）。

### 3. 历史快照 CSV 收敛到「每项目最近 3 份」

`build_project_snapshot` 每次重建都会生成新 `excel_<id>.csv`，累计到本轮已有 547 份 / 2.0 GB。

- 新增台账 `data/pa_csv_manifest.json` + `register_snapshot_csv()` / `_prune_project_csvs()`：
  每次落盘登记当前文件，按项目只保留最近 `CSV_KEEP_VERSIONS=3` 份，仍被快照引用的不删；
- 回收只认「表头与 `issues_to_rows` 生成结果完全一致 + 首行 Issue key 前缀等于该项目」的文件，
  用户自己上传的 Jira/Excel 导出（表头不同，36 份约 1.0 GB）一份没动；
- 一次性清理（脚本 `_pa_gc_csv.py`，日志 `data/pa_gc_20261111.json`）：
  删除 **488 份 / 945.8 MB**，uploads 从 547 份 2009 MB 降到 59 份 1063 MB。

### 4. 测试

`tests/test_pa_consistency.py` 增至 10 条（新增 Priority 兜底、Review 终态、
每项目保留 3 份、用户上传不被回收），全量 **130 passed**。

---

# v10.3.0 — 2026-11-11

## 性能与口径：一套健康分、一套已解决口径、缓存与 CSV 不再无界

本轮只做两件事：让同一个指标在所有页面算出同一个数；让快照生成和长期运行不再越跑越重。

### 1. 健康分从三套算法收敛成一套（差 15 分的根因）

同一份 EKHARMONY 快照，三个页面给出两个分数：

| 口径 | 位置 | EKHARMONY | EKANDES |
|---|---|---|---|
| 规范实现（V10.0 声明） | `services/health_score.py` | 15 | 15 |
| 概览列表（旧） | `pa_snapshot.list_snapshot_summaries` | 30 | 33 |
| 多项目监控（旧） | `routes/project_assistant.multi_monitor` | 30 | 33 |

- 概览旧公式没有 30% / 20% 阈值，且完全漏掉 blocker 扣分（最多 15 分）；
- 多项目监控旧代码从 `snap['crs']` 数 blocker，而快照契约里**从来没有** `crs` 字段，
  所以 blocker 恒为 0，回退读 `stats.critical_count` 也读不到；
- 详情页 / AI 报告用的是第三套内联写法，blocker 取自 `summary`、模块数取自
  `stats['modules']`，与前两者又不同源。

现在 `list_snapshot_summaries`、`multi_monitor`、`generate_stat_answer` 全部调用
`health_score(snap)`，`blocker_count` 也取自它的 detail。实测 7 个项目概览与规范算法
逐项相等（15/15/31/42/45/45/80），多项目监控两项目同为 15、blocker 20/64。

### 2. 已解决口径统一（Verified 不再被算回未解决）

- `services/project_assistant.py` 的 `all_unresolved` 采集原来只排除
  `Resolved/Closed/Done`，`Verified`（已验证）的 CR 会重新进入未解决集合，
  与 KPI 的 `stats.unresolved` 对不上；现在统一走 `cr_status_summary._is_resolved`。
- `pa_snapshot.analyze_issue_aging` 原来用 `_RESOLVED_MARKERS` 做子串匹配，把
  `deferred` / `取消` / `延期` 也算已解决，导致老化桶的未解决数小于首页 KPI；
  现在同样走 `_is_resolved`，该常量已删除。实测重建后老化 `unresolved = 260`，
  与 `stats.unresolved = 260` 一致。

### 3. AI 回答不再用抽样冒充全量

「未解决问题状态分布」原先基于 `每模块 top5 + 未解决 BC 清单` 这个子集，却按
全量口径措辞。现在快照构建时算好 `unresolved_status_counts` /
`unresolved_severity_counts`（覆盖全部未解决 CR），问答优先读它，并在文案里标明
「全量未解决 N 条」。实测状态合计 260 = KPI 260；严重度 blocker 20 + critical 110
= `bc_unresolved` 130。多项目监控的 `critical_count` 也从「恒 0」改为读该分布。

### 4. 快照生成 106.7s → 31.4s

- 最大的浪费是构建末尾同步知识库：`sync_to_knowledge_base` 实测 **58.2s**
  （首次还加载 embedding 模型），一直阻塞接口返回。改为后台 daemon 线程单飞执行，
  失败只记日志。
- Jira 分页从 `page_size=100` 提到 500（实测 eDart 接受 500/页，666 条从 7 次请求
  降到 2 次，减少 429 概率）。
- 剩余耗时主要是 Jira 拉取本身（429 重试）与 CSV 解析（3.2s），属于外部依赖。

### 5. 缓存与磁盘不再无界

- `_AGING_CACHE`（32 条）与 `_MODULE_CR_CACHE`（8 条）按 `ts` 淘汰最旧，
  不再随「每次重建生成新 `csv_file_id`」无限增长。
- 新快照落盘时回收上一份快照独占的 CSV：只删「曾被该快照引用、且当前没有任何快照
  引用」的文件，用户自己上传的 `excel_*.csv` 不动。实测连续两次重建后
  `uploads` 文件数恒为 547，旧 `excel_0543d4674cfbfb63.csv` 被删除。

### 6. 前端健康分档位与后端对齐

`static/js/page/pa_ops.js::healthLevel` 从 75/45 改为 80/60，与 `health_label`
及详情页环形图一致；此前 75–79 分的项目在列表里是绿色、进详情却显示「关注」。

### 7. 快照补 `health` 字段，前端不再算第四套

`renderHealthScore` 原来在前端自己遍历 `snap.modules[].top_list` 数 blocker——而
`top_list` 只保留每模块前几条，blocker 数天然偏小，详情环形图和列表又对不上。
现在 `build_project_snapshot` 落盘时写入 `snap.health = {score,label,blocker_count,detail}`，
`load_snapshot` 对缺该字段的老快照读取时用同一算法补算（不落盘）；
`renderHealthScore` 优先读 `snap.health.score`，本地公式降级为兜底。

### 8. 测试

新增 `tests/test_pa_consistency.py`（7 条）：概览分数等于规范算法、问答分数一致、
`Verified` 已解决 / `Review *` 未解决、缓存上限、CSV 只回收无引用文件、
老快照读取补 `health`、老化未解决数等于 KPI。全量 `pytest tests -q` **127 passed**。

### 已知遗留（未在本轮改动）

- 未解决 CR 中仍有 50 条 `Custom field (Severity)` 为空，会被记为 `unknown`
  而不计入 BC；是否用 Priority 兜底需要口径确认。
- `Review Invalid` / `Review Won't Fix`（各 8 条）目前仍算未解决。它们是否算终态
  需要产品口径，暂不擅改，否则会动到 FAIL 模块与健康分。

# v10.2.1 — 2026-11-10

## 版本口径对齐 + 假按钮清零 + 拖放归属 + 审计进仓库

迭代方案见 `docs/v10.1-迭代方案-2026-11-10.md`，路线图见 `ROADMAP_10.1.md`。

### 1. 版本单一来源回到真实状态

`version.py` 从 `10.0.0` 改为 `10.2.1`：此前 CHANGELOG 已写到 v10.2.0，页面徽标却仍读
`v10.0`，属于「文档在跑、版本号没跟上」。同步把 `version.py` 注释里的发布同步对象指向
`ROADMAP_10.1.md`。

### 2. `/project-assistant`「完整明细」不再是个假按钮

实测证据：点击后 `#paProjectInput` 仍是 `EKHARMONY`、`.ops-h1` 仍是 `Harmony`，页面零变化
——它原来只做了「重查同一个项目」（`pa_ops.js:438`）。

- 服务端 `services/pa_snapshot.py::module_cr_rows` 支持 `module='*'`：按项目口径汇总，
  `totals` 直接取快照顶层 `total` / `stats.unresolved` / `stats.bc_unresolved`，`items`
  合并全部模块的未解决 CR，`search_url` 的 JQL 去掉 `component` 条件；
- 前端「完整明细」改为 `openCrDrawer('*', {scope:'all'})`，抽屉标题显示「全部模块」；
- `openCrDrawer` 增加 `opts.scope` / `opts.focusId`，`setCrHeader` 对 `'*'` 单独取标题。

### 3. 未解决 BC 表整行真的有响应

`bcTable()` 的每一行带 `data-module` / `data-id` / `role=button` / `tabindex=0`：
点击（或 Enter / 空格）打开该模块抽屉、切到「全部未解决」，并把目标那条
`scrollIntoView` 后加 `.is-focus` 高亮（`inset 2px` 强调条 + raised 底色），
避免「点进去了但看不出点的是哪条」。

### 4. 拖放归属：有落点的页面自己接，其余仍走全站选工具

`static/js/v5-ux.js` 增加 `[data-v5-drop-local]` 豁免：`dragenter` / `dragover` / `drop`
遇到带该属性的祖先直接 return，不再弹全站「选择要打开的工具」、不再跳工具页。

标了豁免的位置：`plan_generator` 的 `ocrUploadArea` / `sheetUploadArea` / `composeBar`、
`workflow_editor` 的画布、`excel_analysis` 与 `md2pdf` 的 `uploadArea`（后两者原本没有落点，
本轮补了 drop → `input.files` → `change` 的接法）。

### 5. 全站审计进仓库

新增 `scripts/site_audit.py`：45 页逐页量「<12px 可见文字 / 横向溢出 / 宽出视口 / 按钮数 /
透明按钮 / console error」，输出 `audit.json` + 整页截图，有退化时退出码 1。
参数 `--out` / `--base` / `--pages` / `--no-shots` / `--wait`。

### 6. 补测试

新增 `tests/test_plans_and_pa_contract.py`：`_fill_dates` 只补空不覆盖且跳周末、
`parse_excel` 中英文表头与无表头退化、`module_cr_rows('*')` 与快照 KPI 同口径、
未知模块要报错。全量 `pytest tests -q` → 120 passed。

### 7. 文档

新建 `ROADMAP_10.1.md`（本方案的 9 条与勾选状态）；`docs/v10.1-迭代方案-2026-11-10.md`
保留提案原文，便于对照「提了什么、做了什么」。

# v10.2.0 — 2026-11-09

## 计划生成器闭环重做（截图 / 表格 / 文本 / 模板四路 + Agent 同库 + 服务端同步）

设计与实现记录见 `docs/计划生成器重构-2026-11-09.md`。

### 1. 新增服务端计划库 `routes/plans.py`

独立 `plans` 表（`id / user_id / name / project_type / start_date / source / nodes(JSON) /
meta(JSON) / created_at / updated_at`，索引 `idx_plans_user`），与页面共用同一份数据：

- `GET /api/plans`、`POST /api/plans`、`GET|PUT|DELETE /api/plans/<id>`，未登录 401「请先登录」；
- `POST /api/plans/parse`：文本 → 节点（优先模型结构化，失败回退规则解析）；
- `POST /api/plans/import`：CSV / XLSX 上传解析，中英文表头别名匹配，无表头退化为
  「第0列节点名 / 第1列工期 / 第2列日期」；
- `save_plan` 统一补日期：有起始日期或任一节点已有日期时按「上一节点 + 工期×7 自然日、
  跳周末」只补空不覆盖。

### 2. 前端整体重写 `templates/plan_generator.html`

两栏结构：左栏计划库（服务端列表 + 新建空计划 + 同步状态），右侧「生成区 + 画布」。

- 四路输入共用一套生成流程：截图 OCR、Excel/CSV、自由文本、模板；
- 生成即落库（`POST /api/plans`），后续编辑走 `PUT`，800ms 去抖自动保存；
- 未登录时回退 `localStorage`，登录后一次性迁移旧数据并清 key；
- 节点抽屉：节点名 / 负责人 / 状态 / 工期 / 日期 / 依赖 / 说明 / 子任务增删勾选 / 删除节点；
- 表格整行点开抽屉，主表 7 列，里程碑与状态用中性徽标，时间线改灰轴。

### 3. 视觉按 unslop 重做

4px 栅格、Ink 深色令牌（页底 `#0b0d14` / 卡 `#11141c` / raised `#1a1e28`）、单一米白强调、
发丝边 `rgba(238,240,245,.08)`、无渐变无发光、圆角分级、唯一 easing
`cubic-bezier(.22,1,.36,1)`；同时清掉旧样式泄漏（里程碑棕橙行、橙色时间线卡、表头底色、
左栏吸顶压住按钮、抽屉被导航条盖住标题、390 档横向溢出）。

### 4. Agent 窗口同能力同库

- `services/agent_tools.py` 新增两个 Tool：`create_plan`（按 nodes 或 text/sheet_text/image_text
  生成并落库，占位节点名自动丢弃、漏填的日期/负责人用原文补齐、一次任务重复调用会被提示）与
  `list_plans`（工具总数 17 → 19）；
- `routes/ai.py`：`/agent/execute` 读取 `file_data`（base64）+ `file_name`，在作用域内用
  `parse_excel` 解析成节点制表文本注入，任务尾部追加「要用 create_plan，禁止占位名」的提示；
- `templates/agent_chat.html`：附件选择支持 `image/*,.xlsx,.xlsm,.csv`，标签改「上传图片 / 表格」，
  按扩展名分流到识图或表格通道。

验证（详见重构文档）：后端解析自测、HTTP CRUD、浏览器端到端（生成 / 落库 / 抽屉写回 / 390）、
Agent SSE 两次真实会话（文本与 xlsx 附件）都落进同一份计划库。

# v10.1.10 — 2026-11-09

## 登录与同步审计后的三项修复

审计报告见 `docs/登录与同步审计-2026-11-09.md`（第七节为修复记录）。

### 1. 五个工具页接入统一导航与同步

`workflow_editor.html`、`data_sources.html`、`scheduler.html`、`workspaces.html`、
`excel_weekly.html` 原来各自画了一根「返回首页 + 标题」的顶栏，既不 include
`_navbar.html`、也没有 `_USER_PREFIX`，于是这五个页面上看不到登录 / 退出 / 通知铃，
`v5-sync.js` 也不加载（访客与登录拿到同一份 HTML）。

- 四个普通页：删掉自带顶栏（含 `返回首页` / `返回工作台` 链接与标题块），
  `<body>` 后 `{% include '_navbar.html' %}`；
- `workflow_editor.html`（整屏应用布局）：加 include、删 `header-left`（返回按钮 + `<h1>`），
  `.header` 由 `space-between` 改 `flex-end` 只留右侧工具栏，
  `.main` 由 `calc(100vh - 56px)` 改 `calc(100vh - 108px)`（52px 导航 + 56px 工具栏）；
- `app.py` 四处 `render_template` 补 `nav_title`：`数据源管理` / `团队协作空间` /
  `定时任务管理` / `Excel 周报自动生成`。

验证：5 页逐页两种身份抓包，`nav=Y / gLogin=Y / uLogout=Y / bell=Y / syncJS=Y /
prefix="u1_"`，`PAGES_OK 5/5`；Playwright 1440×900 渲染五页导航 52px、内容紧接导航、
无横向溢出。

### 2. 更正：后台页对访客本来就是 302，不是 200

审计脚本用 requests 默认跟随 302，把 `/admin/users`、`/admin/performance` 的跳转后登录页
记成了「200 直出」。`allow_redirects=False` 重测为 `302 → /login`，登录后 `200`。
`auth.admin_required` 无需改动，报告里那节已改写。

### 3. 知识库两个 LLM 接口加结果缓存

`/knowledge-base/api/graph`（37.9s）、`/knowledge-base/api/insights`（46.7s）每次请求都在
请求内同步调 LLM。`routes/knowledge_base.py` 新增按「用户 + 文档签名」的缓存：

- `_KN_LLM_CACHE` / `_KN_LLM_LOCK` / `_KN_LLM_TTL = 900`；
- `_kb_signature(docs)` = `(文档数, sorted(标题, 分类, chunk_count))`；
- `_cached_llm_payload(kind, user_id, docs, compute)`：签名相同且未过期直接返回；签名相同
  但已过期则先返回旧结果、daemon 线程后台刷新；签名变化同步重算。

实测：`graph 37.89s → 0.06s`、`insights 46.65s → 0.08s`，响应新增 `"cached"` 字段，
两次 payload 除该标志外完全一致。首次请求仍需等模型往返，此后 15 分钟内秒回。

# v10.1.9 — 2026-11-09

## 修「进 /plan-generator 显示未登录」：页面缓存把一个人的导航发给所有人

`cached_render()` 原来把 `plan_generator.html`、`excel_analysis.html`、`md2pdf.html`
登记为「不含动态用户信息的静态模板」，用模板名当缓存键做**全局缓存**。但这三个模板都
include 了 `_navbar.html`，导航里的登录按钮 / 用户名 / 通知图标完全随访问者变化：

- 访客先访问 → 缓存里存的是「未登录」版导航；
- 之后已登录的人进来 → 直接拿到访客那份 HTML，页面上就是未登录状态；
- 反过来若登录用户先访问，访客会看到别人名字，属于信息泄露。

现在 `_STATIC_TEMPLATES` 置空，所有页面统一按 `模板:uid` 分用户缓存，两个身份各存一份。

验证（服务重启后，先访客后登录）：
访客版 200 / 93876 字节 / 含登录入口、无用户标识；登录版 200 / 94956 字节 / 无登录入口、
含用户标识，`SAME_HTML False`；`/api/user/info` 返回 `logged_in: true`。

顺带确认：`SESSION_SECRET` 由 `.env` 提供（46 位），进程重启不会变；用同一密钥铸造的
会话 cookie 打运行中的服务被正常接受，因此重启本身不会把已登录用户踢下线。

# v10.1.8 — 2026-11-09

## 修掉 OCR「模型不存在（1211）」：视觉模型不再写死成豆包

截图识别计划、Ctrl+V 粘贴识图两条入口都打 `/api/ocr`，后端把视觉模型写死成
`doubao-seed-1-6-250615`，而当前账号的 AI 配置是智谱 `open.bigmodel.cn` + `glm-4-flash`，
智谱不认识豆包模型名，于是返回 `1211 模型不存在`，界面再把上游 JSON 原样弹出来。

- `ai_utils.py` 新增 `VISION_MODELS_BY_PROVIDER` 与 `resolve_vision_models()`：
  候选顺序为「用户显式配置的 `vision_model`」→「服务商默认视觉模型」→
  （仅在认不出服务商时）当前文本模型兜底。智谱 → `glm-4v-flash`、DashScope → `qwen-vl-plus`、
  火山方舟 → `doubao-seed-1-6-vision-250815`。已知服务商下不再把文本模型混进候选，
  纯文本模型接不了 `image_url`，混进去只会多一次必然失败的请求（实测智谱回 1210）。
- `routes/tools.py` 的 `/api/ocr` 改为按候选逐个尝试，`max_tokens` 按模型给上限
  （`glm-4v` 系列上限 1024，其余 2000）。
- 免费视觉模型是瞬时限额：`glm-4v-flash` 会间歇返回 `429 / 1113 余额不足或无可用资源包`，
  实测 8 次里 5 次成功、失败后 10~25 秒恢复。因此 429/1113/5xx 走长退避重试
  （4s → 9s → 14s → 19s，最多 5 次），而不是直接把错误抛给用户。
- 错误文案改成中文可读：模型不可用 / 请求太频繁 / 鉴权失败 / 服务不可用 / 没识别出来，
  上游原始 JSON 只进日志；未预期异常也不再外露异常文本。
- `services/ai/knowledge_base.py` 的 `analyze_image_with_ai`（AI Agent 识图工具）原本也写死
  `glm-4v-flash`，改成同一套候选解析，换服务商不会再踩同一个坑；限流同样退避重试。
- `static/js/components.js` 的 OCR 弹窗：识别失败时禁用「复制文字」，避免复制到错误文案。

验证：用 user_id=1 的真实智谱配置打 `/api/ocr`，FormData 入参 200（识别出「生成计划 / 我的计划」）、
JSON 入参 200；同图直连旧模型名仍复现 `400 / 1211`，新模型 `glm-4v-flash` 200。服务已重启。

# v10.1.7 — 2026-11-09

## 全局修一个误伤：`[class*="title"]` 把副标题一起染白加粗

`templates/_navbar.html` 里那条全站标题收敛把 `color / font-weight:600 / letter-spacing:normal`
用 `!important` 套在 `[class*="title"]` 上，于是任何 class 里含 `title` 子串的元素都被当成标题：
`.mm-subtitle`（multi-monitor 副标题）、`.plugins-subtitle`、`.reports-subtitle`、`.page-subtitle`
全部拿到主文字色 + 600 字重，和正标题拉成同一层，说明文字读起来像第二个标题。

- 选择器收窄成 `[class*="title"]:not([class*="subtitle"]):not([class*="sub-title"]):not([class*="Title"])`，
  `[class*="Title"]` 同样排除 `Subtitle`。
- 新增一条副标题排版：`color #a3a9b8 / font-weight 400 / 13px / line-height 20px`。
- 实测受影响页面：`/multi-monitor`、`/plugins`、`/ai-reports`、`/label-filter` 的副标题从
  「#eef0f5 / 600」变成「#a3a9b8 / 400 / 13px」，标题 → 说明的层级重新成立；`/login` 自带的 14px 副标题保留。

## multi-monitor 头部：标题 → 8px → 说明 → 24px → 表

- `html body .mm-page` 抬一级特异性，`min-height: calc(100vh - 48px)`（页面已挂 48px 静默导航，
  原来的 `100vh` 会让页面多出一屏 48px 的滚动），上内边距 48 → 32。
- 标题 28px / 500 / 行高 34 / `margin-bottom 8`；副标题 13px / 400 / `#a3a9b8` / `margin 0`。
  这些值都带 `!important`，因为全局标题收敛与 `mobile.css` 里对 `h2`、`[class*="title"]` 的
  `!important` 规则会把页面自身的 `margin-bottom:12px`、`font-weight` 压掉。
- 小屏（≤720px）：页边距 24/16/64，标题降到 24px / 行高 30。

## /ai-agent 接上全站统一导航，并去掉重复的身份层

原来 `/ai-agent` 是唯一没有 `_navbar.html` 的自建壳：页面自己拼了「← / AI Agent / 新对话」三条信息，
和侧栏的「AI Agent / 智能任务执行助手」重复，且全站导航缺席。

- `templates/agent_chat.html` 的 `<body>` 改为 `class="is-quiet-nav ag-shell"` 并 `{% include '_navbar.html' %}`，
  与 `/multi-monitor` 使用同一套 48px 静默导航。
- `body.ag-shell` 立成 `display:flex; flex-direction:column`，`.app-container` 改 `flex:1 1 auto; min-height:0`，
  底部输入框不再被挤到视口外（改前 1440×900 下 `docH 921`，输入框下半截被裁）。
- 顶栏删掉重复的返回箭头与「AI Agent」产品名，只留当前对话名 + 角色选择器 + 状态点；内边距 16 → 10。
- 就绪状态点去掉 `animation: pulse 2s infinite`（常亮），改 `opacity:.9`。
- 残色收口：`.history-item.active`、`.agent-role-btn` 的 `#cfc8ff` → `#eef0f5`；
  步骤条 running 态 `#8b7cf6` + `rgba(139,124,246,.55)` → `#6f9bb5` + `rgba(111,155,181,.55)`；
  输入框 focus 边框与状态点 JS 赋值同步改信息蓝；两处 `font-size:10px` → 11px。

## 工具名不再把内部 id 当界面文案

侧栏「可用工具」直接渲染 `query_project_status`、`search_by_label` 这类 snake_case tool id，
且只列前 8 个、后面是一句不可点的「还有 9 个」。

- `routes/ai.py` 的 `list_agent_tools()` 增加 `display_name` 字段，由模块级
  `TOOL_DISPLAY_NAMES`（17 条 tool id → 中文动作名：查项目状态 / 列出项目 / 按标签查问题 /
  查模块状态 / 查未解决 BC / 分析 CR 趋势 / 评估项目风险 / 生成报告 / 生成周报 / 建 CR /
  识别图片 / 检索知识库 / 搜索笔记 / 新建笔记 / 发邮件 / 发飞书通知 / 查系统状态）产出；
  缺失时回退到 `TOOL_CATEGORY_NAMES` 的中文分类名，不再露 id。
- `agent_chat.html` 的 `loadTools()` 改用 `tool.display_name`；「其余 N 个」改成可点开的按钮，
  点击后追加剩余 9 个（17 个全部可见，按钮自身移除）。
- 工具标签不再是 `--ag-mono` 等宽字体（中文用等宽读起来很散），改 12px / `#a3a9b8`；
  展开入口做成无底色文本按钮，hover 转 `#eef0f5`。

## /login 链接紫色收口

`static/css/page/login.css` 的 `.switch-link a` 与 `.privacy-agree a` 仍是 `#8b7cf6`，
在 Ink 深色登录页上是唯一一处紫色，改 `#6f9bb5`。

# v10.1.6 — 2026-11-09

## 图表层去 AI 紫：`chart-library` 调色板统一到信息蓝

`static/js/chart-library.js` 的 `PALETTE` 以 `#8b7cf6`（靛紫）打头，甘特条的「进行中」也用同一紫色，
`static/js/page/dashboard.js` 的 MTTF 折线则是 `#8b7cf6` 线 + `rgba(139,124,246,.10)` 面积，
三处在深色 Ink 主题里读作「AI 味紫」，且与同页 Bug 趋势的红绿、效率趋势的绿同一层级互相抢注意力。

- `chart-library.js`：`PALETTE.primary` 首色、`severity.info`、`renderGantt` 的 `progress>50` 分支
  三处 `#8b7cf6` → `#6f9bb5`（Ink 信息蓝），`PALETTE` 里的淡紫 `#cfc8ff` → `#b9c3d1`。
  甘特条因此变为「未开始灰 / 进行中信息蓝 / 已完成绿 / 延期红」四态，一色一义。
- `page/dashboard.js`：MTTF 折线 `borderColor #8b7cf6` + `rgba(139,124,246,.10)` →
  `#6f9bb5` + `rgba(111,155,181,.10)`，与「134.2h / +4.4% 较上次」的数字层级一致。
- 验证：`node --check` 两个文件均通过；`/dashboard` 1440 重拍后折线为信息蓝、甘特条四态分明，
  `docW 1440` 无溢出、无 pageerror。

## 首屏构图：工具页空态垂直居中，消除底部死空带

`/test-report`、`/excel-analysis`、`/cr-analysis`、`/bug-trend`、`/project-info`、`/md2pdf`
在未上传文件时只有一个上传卡，卡片贴在顶部，下方留出 380~430px 的纯空区域
（unslop Layout 明令禁止的 first-screen dead empty band）。

改法是在各模板 `<head>` 末尾追加一段带标记 `<!-- first-screen-compose -->` 的样式，
只对 `.container` 生效，不动结构与逻辑：

```css
@media (min-height: 640px) {
  .container { min-height: calc(100vh - 116px); display: flex; flex-direction: column; justify-content: center; }
}
```

内容超出一屏时（md2pdf 起底 1258px、有结果后）该规则自然失效，不会把结果区推到屏幕外。
实测 1440×900：test-report 卡上下留白各约 253px（原为上贴导航、下留 420px），
excel-analysis 上下各约 239px，bug-trend / project-info 分别为 214 / 201px；`docH` 均回到 900，无横向溢出。

## `knowledge-graph` 图谱配色：从 iOS 糖果色改回 Ink 仪器视图

节点原本由后端 `NODE_TYPES` 的 iOS 系统色（`#ff3b30` 红 / `#34c759` 绿 / `#007aff` 蓝 / `#af52de` 紫）
直接填充为直径 32~44px 的实心圆，外加 2px 纯白描边与 10px 白色粗体字，96 个节点（其中 82 个 Bug）
在画布上铺成一片红绿噪点，属于「每个元素都在高亮，于是没有一个突出」。

前后端一起收口：

- `routes/knowledge_graph.py` 的 `NODE_TYPES` 色值收敛到 Ink：Bug `#e5484d`、需求 `#6f9bb5`、
  模块 `#4cc38a`、人员 `#b08d57`、版本 `#d9a05b`、用例 `#7fa3bb`、风险 `#a8363a`。
  这些色只用于描边与图例色点，不再作为大面积填充。
- `static/js/knowledge_graph.js` 节点绘制：实心类型色填充 → 中性面 `#1a1e28` + 1.5px 类型色描边；
  选中/悬停才升到 `#242935` 填充 + `#6f9bb5` 2px 描边，光晕由 15px 硬投影降为 8px 淡蓝；
  去掉纯白描边（原 2px `#fff` 是「糖果感」主因）。
- 节点半径 18/22/16 → 20/24/18（命中判定同步 24/20），标签 10px 粗体 → 11px/500 且不越过 11px 下限。
- 标签密度：有关联的节点、模块节点、悬停/选中节点才显示名称，其余只留节点本身；
  实测当前数据 0 条关系，画布从「96 个标签互相压字」变成 14 个模块名可读、其余节点可悬停查看。
- 关系线去掉类型色：默认 `rgba(163,169,184,.55)` 1px、`.45` 透明度，高亮才用 `#6f9bb5` 2px；
  原实现是 8 种关系各自一个 iOS 色。
- `导出 PNG` 底色 `#ffffff` → `#0b0d14`（原来导出的是一张白底图）。
- 研发能力画像表去掉 `👤 ` 前缀 emoji，`assigned_count` 的 `#8b7cf6` 紫字 → `#6f9bb5`。

## v10.1.5 补充（全局污染源清理）

### `static/css/de-ai.css` — 浅色清理表改为 Ink
该文件是旧浅色主题的全站「de-AI」清理表（单行压缩、34 组 `!important`），被 20 个以上模板引用，
在深色主题下持续输出白色卡片、纯黑实心按钮、红底 `.danger`、浅色表格线与黑色滚动条，是
plan-generator 工具按钮「黑底白字」、`.danger` 红底白字、白卡残留的真正来源。逐条替换为 Ink：

- `.card/.panel/.stat-card/.upload-area/.result-card` 白底 → `#11141c` + 发丝线，去投影与 hover 位移
- `.action-btn:not(.danger):not(.secondary)` / `.btn-primary` / `.tool-btn` 纯黑实心 → 透明底 + `rgba(238,240,245,.12)` 边 + `#eef0f5` 字
- `.btn-ghost/.btn-secondary` 白底黑字 → 透明 + 发丝线 + `#a3a9b8`
- `.btn-danger/.danger` 红底白字 → 透明底 + `#e5484d` 字 + 淡红边
- 输入框 / 选择框 / 文本域边框 `rgba(0,0,0,.1)` → `rgba(238,240,245,.10)`，focus 环去 AI 靛紫
- `td,th` 边框 → 发丝线；`.dropdown-menu/.modal/.toast` 去黑色投影
- 导航条白底 `#fff` → `#0b0d14`，导航内文字 `rgba(0,0,0,.8)` → `rgba(238,240,245,.8)`，登录按钮黑底 → 米白底深字
- `h1-h3` 与 `[class*=title]` 的 `#1a1a1a` → `#eef0f5`
- 搜索框白底 → `#11141c`；头像边、滚动条 → 发丝线 / `rgba(238,240,245,.16)`

验证：plan-generator 工具按钮计算值由 `rgb(26,26,26) / #fff` 变为
`rgba(0,0,0,0) / rgb(238,240,245)` + `rgba(238,240,245,.12)` 边；全站审计 `low` 由 2 → 0。

### `static/css/page/mttf_dashboard.css` — 容器宽度被导航内联样式压掉
`templates/_navbar.html` 第 12-44 行内联 `body .container{max-width:100%!important; padding-left/right:12px!important}`（特异性 `(0,1,1)`）
压过页面 CSS 的 `.container{max-width:1120px}`。改写为 `html body .container{max-width:1120px!important; margin:0 auto!important;
padding-top:24px!important; padding-bottom:48px!important; padding-left:32px!important; padding-right:32px!important}`（`(0,1,2)`，
padding 四条单写以躲开 `_navbar` 的分项 `!important`）。
实测：`container x=160 w=1120 padding 32/32`、`upload-zone x=192 w=1056`。

## v10.1.5 — 2026-11-09

### 全站 34 条路由的 Ink 体检：四页仍写死浅色，外加一批「深色下才暴露」的全局污染

按 `_all_pages_audit.py`（34 路由 × 1440/390 双档）逐页量 docW / 溢出 / 六类病灶，结论是没长出新 slop（hue 渐变仅 1 处、glow 0、emoji 0、390 下 34 页全无横向溢出），病都集中在**页面级 CSS 还写着浅色**与**全局样式把深色页当浅色页刷**两件事上。

- `mttf_dashboard.css`（原 5096 字节单行压缩）整篇重写：`body` #fff → `#0b0d14`，两块 1416×203 / 1416×208 的 `rgba(255,255,255,.95)` 上传/粘贴区长条改 `#11141c` + 发丝虚线（条内对比度 1.14 → 正常）；`stat-card` 去图标只留 mono 26 tabular 数字；`failure-bar` 32px 圆柱改 6px 细条；时间线 2px 实线 + 10px 实心点改 1px 发丝线 + 7px 空心环；表格去斑马纹
- `merit.css` 整篇重写：`body` #fff → `#0b0d14`；`total-merit` 白卡改 `#11141c`，去 `letter-spacing:2px` 与 `uppercase`，数字 mono 28 tabular；`reset-btn` 改透明 + 发丝线 + 32 高；木鱼/木槌保留（全页唯一 moment），动效收敛到 `cubic-bezier(.22,1,.36,1)`
- `plugins.css` 整篇重写（6196 字节 → 约 250 行）：三张 389×239 白插件卡与 stat 卡改 `#11141c`（`stat-value` 对比度 1.09 → 正常）；`permission-tag` 从亮绿底 + 10px 改透明底 + 1px 发丝线 + 11.5px；`status-badge` 彩底白字药丸改纯文字染色；`category-filter` radius 20 → 6；`install-btn` 去绿改米白；`modal-content` 白卡 → `#141823`。`plugins.js` 新增 `PERM_NAMES`，把后端枚举 `database / database_write / routes / pages / tools / network / filesystem` 译成「数据库只读 / 数据库读写 / API路由 / 前端页面 / 工具调用 / 网络访问 / 文件系统」，卡片与配置面板共用
- `team_detail.css` 整篇重写：两张 920 宽纯白卡改 `#11141c` + 发丝线；`td-btn` `radius:980 → 8`；`td-role-badge` 药丸改纯文字；`td-data-type` 去 `uppercase` 与字距、10 → 11.5 mono；`modal-box` 白卡 → `#141823`
- 全局 `pt-team-share-btn`（119×35 / `radius:980`，由 `static/js/team-share.js` 注入、五页共用）：按钮改 32 高、6 圆角、透明底发丝边，弹窗/数据条/输入/主次按钮/toast 一并改 Ink
- `static/css/mobile.css`：`[data-theme=dark] .label` 从 `.badge/.label/.tag` 的灰底组拆出，单独 `background:transparent!important`——全站 29 个模板 158 处 `.label` 此前都被刷了一层 `rgba(255,255,255,.08)` 灰底色块（merit 的「总功德」「今日功德」两块灰条即此）
- `static/css/mobile.css`：`[data-theme=dark] .btn-success` 从亮绿实心白字改 `transparent` + `#4cc38a` 字 + 淡绿发丝边——`md2pdf` 的「下载PDF」在深色下被染成亮绿实心、`opacity:.5` 的禁用态把白字冲淡到 2.22
- `templates/index.html`：`.hero-btn-primary / .hero-btn-secondary`（含 hover）加 `!important`——探针量到「查看全部工具」的计算色是 `rgb(163,169,184)` 而不是模板写的 `#0b0d14`，元凶是 `design-system.css` 的全局 `a{color:var(--ds-link)}`（与 `.hero-btn-primary` 同特异性但后加载）
- `static/css/ops.css`：`.ops-index-score.danger / .good / .warn` 补 `background:transparent!important`——`pa_ops.js` 的 `healthLevel()` 返回的是 `danger` 而 ops.css 只定义了 `bad`，撞上组件库全局 `.danger` 的红底白字，`project-assistant` 左侧快照列表里 28 / 34 变成两个 17×17 实心红块；`.ops-moddots` 窄屏 `9px → 11px`
- `plan_generator.css`：主按钮与 `action-btn.primary` 改米白实心 + 深字（`color` 加 `!important`，否则被 `mobile.css` 的 `[data-theme=dark] button{color:inherit}` 顶成与底色同色的「隐形按钮」）；`tab-btn.active` / `edit-toggle.active` 改 `#1a1e28` + 内描边；9 个同权重工具按钮由 raised 块改透明发丝线，只留「保存计划」一个 primary；时间线轴 3px → 1px、圆点 24/30px → 10/12px
- `ai_assistant.css`：`.ai-badge` 改透明底 + 11.5px + 去圆角；新增 `.ai-container .btn.btn-sm{min-height:28px;padding:0 10px;font-size:12.5px;border-radius:6px}`（`+ 新对话` 原为 65×19）；`.quick-action` radius 20 → 6
- `project_assistant.html`（样式全内联，无同名 CSS）：30 余处归一——10px → 11px、`radius:980/20` → 4px、去 `uppercase` 与字距、`#F43F5E/#F87171/#FCA5A5` → `#e5484d`、`#10B981/#34D399/#4ade80/#6EE7B7` → `#4cc38a`、`#F59E0B` → `#d9a05b`
- `mttf_dashboard.css` 的容器：`.container{max-width:1120px!important;margin:0 auto!important;padding:24px 32px 48px!important}`——`design-system.css` / `mobile.css` 对 `.container` 有更强的 `max-width:100%`，重写的 1120 会被压掉，截图上上传区从左边缘 12px 一路铺到 1428
- `team_detail.css` 补 `.toast:empty{display:none}`——空的 `.toast` 被渲染成导航下一个 30×26 可见小方块
- 两个真 bug（与视觉无关，顺手修）：`team_detail.js` 里 `{{ current_user.id if current_user else 0 }}` 出现 3 次，静态 JS 不被渲染 → `Unexpected token '{'` 整文件不执行，改读 `window.__PD__.current_uid`；`collab_v2_workspace.js` 的 `var shareCode = 'window.__PD__.share_code'` 是字符串字面量（把整串当分享码传），改 `(window.__PD__ && window.__PD__.share_code) || ''`
- `team_detail.js` 的 `loadTeam().catch` 只改标题，三个 tab 永远停在「加载中…」：改为把成员/数据/设置三个容器写成「无法加载团队数据」空态并隐藏 `#tdTabs`
- 复验：全站重跑审计，改动页六类病灶全 0；`_verify_pages.py` 对 10 个改动页两档量 tiny/low/light/pills 均为 0（唯 `md2pdf` / `plan-generator` 390 各 1 个 324~332×44 的米白主按钮，属深色主题下 primary 的既定形态），`docW` 1440/390 无溢出、无 pageerror；`_jinja_check.py` `templates 51 bad 0`，六个改动 JS `node --check` 全 0
- 判定保留：`workflow-editor` 唯一的 gradient 是 `.canvas-container` 的点阵网格（`radial-gradient` + `background-size:20px`），属画布底纹而非装饰性色相渐变

## v10.1.4 — 2026-11-09

### /ai-agent 执行过程与结果卡片：从"AI 演示稿"改成一张值班记录

「评估项目风险等级」那张回答态里，整页铺到 1690 宽、步骤左侧两根 3px 亮绿竖条、五个数字五种颜色、`High-risk` 与 `风险评分: 75/100` 两个彩色药丸、因素用 `•` 挂在 11px 上、建议单独做成一块淡紫底的圆角条——是同一年前的模板词汇，跟已经收干净的列表行完全不是一套语言。

- 度量：`.message.agent:not(.ag-welcome)` 加 `max-width:760`。此前只看 `.message` 的 85%，2264 宽屏上单条回答铺到 1690，五个 KPI 被 `repeat(auto-fit, minmax(70px,1fr))` 均分到每格 300+，数字间空出大片死白
- 提问气泡：`.message.user` 改 `max-width:560` + `text-align:right`，气泡转 `display:inline-block`、内文 `text-align:left`——八个字的问句不再撑成一条 950（宽屏 1650）的深色空条
- 步骤轴：`.step-item` 的 `border-left:3px` 彩色实心柱删除，改 `.steps-block::before` 一根 1px `rgba(238,240,245,.10)` 竖线贯穿全组；`②` 圆底改 15×15 细环（`top:-28px` 压在线轴上），完成态只把 `✓` 染成正色、失败 `✗` 负色、运行 `⟳` accent，环本身不再填色
- 步骤文字：`step-tool` 由 13/600 白色改 mono 11.5 `#7a8296`（工具标识符是元信息），`step-reasoning` 由 12 灰改 13/20 `#a3a9b8`——人话在上、机器名在下
- 结果卡：`.result-card` 去掉自己那层底与边框（原来是卡里套卡），只留标题行 + 一条发丝线；标题 12.5/500 次文字色；`risk-badge/trend-badge` 从 `padding 2/8 + radius 10 + 彩色底` 改回一行文字，`::before` 补 `·` 与标题同排，`High-risk` 经 `riskLabel()` 译成「高风险」，评分改 `.num` mono tabular
- 五个数字：`stat-item` 由五块 `rgba(...,.03)` 圆角小格改成一排左对齐数字 + 1px 竖分隔（首格无分隔），数值 mono 17 tabular、**统一 `#eef0f5`**，语义色只留在标题的「高风险」一个词上；≤640 时 `.result-stats` 塌成「标签 …… 数值」+ 发丝横线的列表（390 下不再出现 3+2 错位、隔行悬空的竖线）
- 风险因素：去掉 `•` 前缀与 11px 小字，改 12.5/20 `#a3a9b8` + 行间发丝线；`.risk-level` 14/600 → 13/500 只染一个词；`risk-recommendation` 的 `rgba(238,240,245,.06)` 圆角块 + `#C7D2FE` 淡紫字改左侧 2px 发丝线 + 12.5 正文
- 同批收掉的旧词汇：`.thinking-block` 的底/框/12 圆角与 `#cfc8ff` 淡紫标题改一行说明；`.bc-item / .kb-item / .project-item` 的色底药丸行改 30 高发丝线行（`bc-sev` 10px 彩色药丸改 mono 11.5 + `sevTone()` 只染字）；`.formatted-result-*` 四种彩色块改文字 + 左侧 2px 线，`report` 的 `#cfc8ff` 改 `#cfd4de`
- `formatGenericResult` 里最后一处 `JSON.stringify(data, null, 2)` 兜底删除，改 `kv-list` 键值对齐行（mono 键 132 宽 + 值，≤8 行），无标量字段时交给 `renderPayload` 说一句人话
- `formatProjectList` 改为调 `renderProjectList`——步骤里那 7 个项目与最终答案的列表从此是同一个渲染，不再一个只有名字、一个有分数
- 思考过程收口：`settleThinking()` 在 `execution_completed` / `execution_failed` / 流结束三处调用（幂等）。有步骤时标题变「思考过程 · N 步（· M 步失败）」、正文 160ms 淡出后隐藏，整块从 43 高收到 18 高一行灰字；没有步骤的单发回答保留正文但压成单行省略号，不再是一块停在「正在分析…」的过期文案
- 验证（Playwright，真实数据 Santos 10163/419/77/24/74、评分 75/100、三条因素）：1440 与 2264 下 `msgW 760`（原 1690）、`railWidth 1px`、`iconSizes ['15x15']`、`statValueColors` 只剩 1 种、`badgeBg rgba(0,0,0,0)`、`badgeRadius 0px`、`borderLeftOnStep 0px`、`bulletsLeft 0`、`jsonLeak false`、`overflowX false`、`pageerror` 空；390 下 `msgW 358`、五条数字行、`docW 390`、无横向溢出
- 影响面核查：欢迎态（1440）复测未变，`_ci_local.py` `ALL_PASS`、`_jinja_check.py` `templates 51 bad 0`；`agent.css` `served 15176 / disk 15176 MATCH`（改完即重启，避开 WhiteNoise 启动时索引大小的旧长度截断）

## v10.1.3 — 2026-11-09

### /ai-agent 回答不再甩编排信封，且「列出所有已同步的项目」真能跑通

一条 "列出所有已同步的项目" 的输出是一整行横向溢出的 JSON：`{"task":…,"subtasks":[{"result":{"error":"未指定项目名称…"}}]}`。三层病叠在一起——编排层的 `success` 只看子任务跑完不看结果、`list_projects` 导入了一个不存在的函数、前端兜底直接 `JSON.stringify` 整包。

- 服务端：`services/pa_snapshot.py` 新增 `list_snapshot_summaries()`，把 `/api/project/overview` 原本内联 50 行的读盘与健康分计算搬进服务层（口径逐字段不变：`100 - min(bc*5,40) - min(unresolved/total*100*0.2,20) - min(fail/modules*100*0.25,25)`，按分数升序）；路由改为直接调它，页面卡片与 Agent 回答从此是同一份数
- `services/agent_tools.py`：`_list_projects` 由 `from services.project_assistant import list_snapshots`（该函数全仓不存在，必然 ImportError）改为读 `list_snapshot_summaries()`，输出 `key/name/health_score/total/unresolved/bc_unresolved/fail_modules/age_hours` 紧凑行；两个工具描述改成可判别的口径——`list_projects` 注明"不需要项目Key…问'有哪些项目''列出所有项目'时用这个"，`query_project_status` 注明"必须先有明确项目Key…只是列出所有项目时不要用这个"
- `services/multi_agent.py`：`general` 角色原写死 `query_project_status` 且 `tool_input` 硬塞 `AUTO_DETECT`，必然返错；描述含 `所有项目/列出/有哪些项目/项目列表` 时改走 `list_projects`
- 前端 `formatResult` 重写：不再 stringify。`escText`（转义 + `\n → <br>`）、`scoreTone`、`renderProjectList`（`{N} 个已同步项目 · 按健康分排序` + 30 高 mono 行 `key | name | 分数`）、`renderPayload`（依次取 `content/answer/text/message/report/summary/markdown`，遇 `projects` 走列表，遇 `error` 走提示色，认不出的形状给一句"已返回结构化结果…可在执行记录中查看明细"）、`formatResult`（识别 `subtasks` 信封逐条取可读体，`st.error` 走负色、`result.error` 走暖色提示，全无可读体时写"本次执行没有返回可读结果（N 条子任务失败）"）
- `static/css/agent.css` 新增 `.res-meta / .res-label / .res-err(--ag-neg) / .res-hint(--ag-warm) / .res-proj-list / .res-proj(30 高发丝线行) / .res-key(mono 11.5,104 宽) / .res-name / .res-score(mono 12 tabular,右对齐)`，列表 `max-width:560` 与聊天列同宽，分数不再被甩到面板边缘
- 验证（后端直测）：`list_projects` 返 7 个项目（Harmony 30 / Andes 34 / Atlas 46 / Pasha Row 53 / Santos 53 / Pasha 54 / Arceau_lite 82）；协作编排 `env_agents ['general']`、`env_result_count 7`、无 error；`/api/project/overview` 与 helper 逐项目健康分比对 `PARITY OK n=7`，字段集与顺序完全一致
- 验证（前端 Playwright）：1440 下 7 行 × 30 高、`listW 560`、`rawJsonLeak false`、`overflowX false`；390 下 `listW 304`、无截断、`tinyText 0`、`docW 390`；错误信封渲染为 13px 暖色一句、不含 `subtasks`；未知形状 48 字符说明、不含花括号
- 排查记录：改完 CSS 后 `served 14307 / disk 14347`，diff 显示服务端返回的是磁盘内容的**前缀**（在 `@media` 里被切断于 `.app-con`）。根因是 WhiteNoise 在启动时索引文件大小、之后按旧长度截取；重启令其重扫后 `14347/14347 MATCH`。这也解释了 v10.1.1 记录的"`@media (max-width:960px)` 整段失效"——当时看到的就是被截断的副本，不全是陈旧缓存

## v10.1.2 — 2026-11-08

### /ai-agent 收尾：顶栏归一 + 干掉讲两遍的能力清单

- 顶栏改为全站导航栏形态：`34×34` 图标框（左箭头）+ `1×20` 竖分割 + `AI Agent`（15/500）+ 当前会话名（mono 12），页内控件全部收到右侧 `chat-header-right`（角色选择器 34 高透明发丝线、状态为 5×5 点 + mono 11 文本）；高度 56 → 52，padding 24 → 16，与他页 `pt-nav-bar` 同构
- 删除欢迎消息里的 `.ag-can` 4 项能力清单（与底部 4 个快捷指令语义重合，同一批能力讲两遍），能力说明统一由 `ag-sub` 段承担
- 4 个快捷指令从输入框上方移到标题下方，成为首屏唯一的可点列（仍是同一批文案，点一下填进输入框）；样式由 `padding 6/12 + radius 16 药丸 + #cfc8ff 淡紫` 改 `28 高 / radius 6 / 透明底 / 10% 发丝线 / #a3a9b8`，hover 才转 `#eef0f5`；输入区上方不再有指令条，只剩一个输入框
- 文案块高度 182（eyebrow + 30px 标题 + 说明 + 指令列），与 420×380 的快照卡垂直居中（两者中心同在 y 418），左右两栏不再一高一低
- 验证（Playwright）：1440×900 下 `header 52`、`homeBox 34×34`、`sep 1×20`、`chName 15px`、`roleBtn 34`、`statusText 11px`、`quickCmds h28 r6 rgb(163,169,184)`、`ag-can 0 处`、`copy 644×182`、`rowH 40`/7 行、`toolClipped []`、`overflowX false`；390×844 下 `docW 390`、`.chat-title` 隐藏、`copy 358×211`（指令折 3+1 行）、`live 358×380`、`tinyText []`、无横向溢出
- 说明：顶栏是"照全站导航栏的形态重绘"，本页仍未 `{% include '_navbar.html' %}`——该 partial 会带 `body .main-content { width:100% !important; padding-left:12px !important }` 与 `overflow-x:hidden`，直接引入会压坏 264px 侧栏的 flex 外壳

## v10.1.1 — 2026-11-08

### /ai-agent 首屏与侧栏：从"浮块 + 清单"改成项目值班台

- 首屏栅格对齐：`.ag-intro` 改 `minmax(0,1fr) 420px` + gap 56 + `max-width:1160` 居中，并给欢迎消息加 `.ag-welcome` 放开模板 `.message` 的 85% 宽度限制——文案 644、快照卡 420，左缘 292 / 右缘 1412 对称，不再是一块浮在暗场里的岛
- 快照行重做：删掉与分数语义重复的 `health_status` 圆点，改为 `项目键 | 项目名 | 健康分条 | 分数`；条宽按满分 100 取（`score / 100 × 56px`），`<50` 暖色、`<80` 次文字色、`>=80` 语义正色；行高 34 → 40
- `.ag-can` 从 2×2 带编号的白框格降为一行 4 个「·」小点清单，不再与底部指令抢视觉；eyebrow 由「AI Agent · 值班台」改「项目状态 · 本地快照」，脚注改「健康分取自最近一次同步」
- 侧栏：`.agent-status-item` 34 高、无底色；`agent-avatar` 由 28 圆底改 20×20 细框透明底；状态点 5×5；`#toolsList` 由 `1fr 1fr` 双列改单列（原来 6 个工具名被截成 `query_project_s…`），只渲染前 8 个 + 「还有 N 个」真实计数
- 侧栏伸缩：`.history-list` 由 `flex:0 0 auto` 改 `flex:1 1 auto; min-height:0; overflow-y:auto`，空列表经 `:not(:has(*))` 不占位——历史多时不再把多 Agent / 工具区顶出侧栏
- 输入框占位由「输入任务，或用 @ 指定专家」改「输入任务，@ 指定专家」，390 下不再被截
- 验证（Playwright）：1440×900 下 `msg/intro 1120`、`copy 644`、`live 420×380`、`rowH 40`、7 条刻度 17/18/26/30/30/30/46、`toolClipped []`、`overflowX false`；390×844 下 `docW 390`、侧栏 `none`、`intro 358` 单列、`tinyText []`、无横向溢出
- 排查记录：`agent.css` 的 `@media (max-width:960px)` 整段失效并非语法问题，而是服务端返回了 11962 字节的陈旧副本（磁盘 12412），重启后恢复一致——改 `static/` 后必须重启再比对字节数

## v10.1.0 — 2026-11-05

### 阶段十补：全站 UI/UX 去 AI 味重构（unslop 方法论）

依据 unslop（由 Damir Sokolovsky / @heydamir 创作，CC BY 4.0）的九遍方法论对全站 UI 做去 AI 味重构，统一深色 Ink ramp。

- 新增 `static/css/tokens.css`：Ink 色阶（sidebar `#07080d` / page `#0b0d14` / card `#11141c` / raised `#1a1e28`）、三档文字（`#eef0f5/#a3a9b8/#7a8296`）、发丝线（主文字 8%）、唯一 accent `#8b7cf6`、语义色（正 `#4cc38a` / 负 `#e5484d`）、4px 间距栅格、圆角阶梯、字号六档、动效 160/220/400ms + `cubic-bezier(.22,1,.36,1)`、分区刻度线签名
- `theme.css` 引入 tokens；主按钮/导航由品牌紫渐变改为米白底深字；导航头像渐变收敛为纯 accent
- `components.css`：历史弹窗分区标题去掉大写 + 宽字距
- `index.html` hero：删渐变标题/色雾/漂浮✦光点/药丸徽章/卡片渐变/发光球/顶部渐变线；标题 44px 实色、副标题改为"项目状态、CR 风险与知识检索，一屏看完"；hero 卡片改中性面 + 单紫 accent + 线性图标 + 等宽数字；About 区 emoji 换线性 SVG
- `multi_monitor.html`：📊🔔⚙️ emoji→线性 SVG、📌 移除、主按钮紫渐变→米白
- `knowledge_base.html`：整组浅色玻璃→深色覆盖；📁💬🎤 emoji→线性 SVG
- `notes.html`：v6-premium 浅色→深色覆盖（跟随页面主题而非系统）
- `project_assistant.html`：快捷提问/BC 弹窗/FAB 的 emoji→文字或线性 SVG；`.pa-stat` 渐变条→语义纯色；`.pa-btn`→米白；新增克制覆盖块
- `_navbar.html`：追加全站长尾页统一深色收敛（标题实色、去渐变文字/大写宽距/glow、具名过渡）
- P2 协作页与全站长尾：批量去除全部模板 UI chrome 的装饰性 emoji（按钮/标题/导航图标前缀清零）；`agent.html` 独立导航去除 🤖🧠🚀⚡ 等 emoji、主按钮紫渐变改米白底深字
- 验证：五主屏 Playwright 截图确认深色中性化；pytest 114 条全绿

### 二轮：JS 动态内容 emoji 清零 + 深色覆盖回归修复

- 模板层装饰性 emoji 清零至仅剩合法状态字形（`agent_chat` 的 ✓✗ 步骤状态、`knowledge_base` 的 ✕ 关闭符），51 个模板无残留 UI chrome emoji
- `knowledge_base.html`：文档分类图标 map（🐛📋📅📄🖼️🧪📁）、头像/麦克风/反馈/导出/云盘状态等 JS 动态注入的 emoji 全部换成统一 lucide 风格线性 SVG
- `agent_chat.html`/`workflow_editor.html`/`data_sources.html`/`plugins.html`/`excel_analysis.html` 等：JS 图标/分类/状态 glyph 换中性色点或文字，并同步删除 `config.icon`/`typeInfo.icon` 等已失效引用（避免渲染 `undefined`）
- `agent.html`：⏭️ 跳过 → 跳过；`agent_chat.html` 错误前缀 ❌ 移除
- **深色覆盖回归修复**：`knowledge_base` / `notes` 页实测 body 被 `design-system.css` 的 `body,html{background:var(--ds-bg)}`（白色）压过而渲染为白底；分别以高特异性选择器与 `<body>` 内联样式强制回 Ink page 色，`/knowledge-base`、`/notes`、`/project-assistant` 实测 body 均恢复 `#0b0d14`
- `static/css/de-ai.css`：移除遗留浅色主题的 `body` 线性渐变强制规则，避免与统一深色冲突
- 验证：Playwright 截图确认 agent/workflow/knowledge-base/notes 深色无 emoji、无 `undefined`；pytest 114 条 + compileall/secrets/version 四门禁全绿

### 三轮：主题控制器默认 dark + 独立工具页深色归一（全站深色收尾）

- `static/js/page/_navbar.js`：主题默认由 `"auto"`（跟随系统，无头 Linux 判浅）改为 `"dark"`，catch 分支同样兜底 `"dark"`，覆盖 multi-monitor/plugins/notes/excel-weekly 等加载 `_navbar` 的页
- `static/js/components.js`：`ToolboxTheme` 默认与末尾立即执行的主题 IIFE 均由 `"auto"` 改为 `"dark"`，覆盖 dashboard/excel-analysis 等加载 components.js 的页——实测两页 dataTheme=dark、body `#1c1c1e`
- 独立工具页深色归一：`templates/data_sources.html` / `alerts.html` / `workspaces.html` 三页为完全自包含（无共享设计系统、自带内联浅色 CSS）的独立页，以颜色映射脚本整体转换为 Ink 深色 ramp——页面 `#0b0d14`、卡片 `#11141c`、raised `#1a1e28`、发丝线 `#1a1e28`、主按钮米白底深字、accent `#8b7cf6`、语义色（正 `#4cc38a` / 负 `#e5484d`）降饱和、类型/角色徽章用低饱和 tinted 底
- 实测（Playwright 计算色）：dashboard / multi-monitor / excel-analysis / plugins body `#1c1c1e`；data-sources / alerts / workspaces body `#0b0d14`、主按钮 `#eef0f5` 底深字、卡片 `#11141c`——7 个遗留浅色页全部归一深色
- 验证：Playwright 全站主题探针 + 计算色 + 截图确认；pytest 114 条全绿

### 四轮：首页遗留——重复"请先登录"toast 去重

- 未登录访问首页时，`ux-enhancements.js` 的 fetch 拦截器对两个 `/api/` 401 响应（body `{"error":"请先登录"}`）各弹一条错误 toast，同文案栈叠为两条"✕请先登录×"
- `static/js/ui-polish.js` 的 toast 构建器（`.toast-container`/`.toast`/`.toast-icon`/`.toast-content`/`.toast-close`，即首页实际生效的实现）加入同文案去重：容器内已存在相同 `.toast-content` 文本且未退出的 toast 时，不再重复插入，返回既有节点
- 验证（Playwright 未登录态访问 `/`）：`toast-container` 内 toast 由 2 条降为 1 条，容器高 122→58，右上浮层不再重叠；首页截图确认

### 五轮：历史 slop 残留治理 + 图表主题化 + 全站旧色收口

- **历史 slop 残留**：`project_assistant.html` 内联 `<style>`（实际生效层）渐变规则 51→9 并清空 `backdrop-filter` blur 26 处；`plugins.html` 删除不存在的 `style.css` 引用；`md2pdf.html` 巨型斜置水印迁入「实时预览」面板内（保留 `#watermark` 节点供 `updateDate()` 写入）、面板头实心色块换线性 SVG、上传区中性线性图标、清理 8 处空 `<span>`
- **疑似 JS 损坏排查**：`components.js` 报 `Unexpected end of input` 实为 WhiteNoise 内存中的陈旧副本（磁盘 60387 字节 vs HTTP 60163），重启后恢复一致——结论：改 `static/` 后必须重启服务
- **暗色根因**：`design-system.css` 的 `[data-theme=dark]` 仍用 Apple 灰阶（`--ds-bg:#1c1c1e`、`--accent:#0a84ff`），且 `body,html{background:var(--ds-bg)!important}` 全局强制，导致 `/md2pdf`、`/dashboard` 等 body 为 `rgb(28,28,30)`；该 dark 块 29 项变量整体改为 Ink ramp，`--ds-accent-text` 改 `#0b0d14`；`admin_users.css`、`translator.css` 按灰阶映射同步 Ink 化
- **`/excel-analysis`**：模板 `maxUploadMb` 渲染为空值 → 加 `config.MAX_CONTENT_LENGTH // 1024 // 1024` 兜底；`excel_analysis.css` 浅色渐变改 `#11141c` + 发丝线、输入边 `#d2d2d7`→hairline、聚焦环改 `rgba(139,124,246,.16)`
- **`/dashboard`**：两个入口卡内联蓝/紫渐变改中性面 + 发丝线；`.pa-entry-ic` 由空色块补线性 SVG（脉搏 / 文档放大镜）；折线图去掉面积填充
- **Chart.js 不渲染根因**：全仓 7 处硬编码 `cdn.jsdelivr.net/npm/chart.js@4.4.1` 在本机不可达，且 `catch` 只 `console.warn`，静默失败导致 canvas 恒为 300×150；全部改为本地 `/static/vendor/chart.umd.min.js`，重启后图表恢复
- **图表主题化**：`chart-library.js` 38 处 Apple 系统色→Ink 语义色；`PALETTE.primary` 首色由 `#000000` 改为 `#8b7cf6` 并打散重复紫，`closed` 改 `#7a8296`；MTTF 黑线→accent；甘特条 label 改 `#a3a9b8`、进度数字改深字
- **全站旧色收口**：30 个 JS 文件 + 32 个 CSS 文件（含 `page/*`）统一 Apple 系统色到 Ink（`#ff3b30→#e5484d`、`#34c759→#4cc38a`、`#007aff/#0a84ff/#0071e3→#8b7cf6`、`#ff9500→#d9a05b` 及对应 rgba）
- **首页缺陷**：巨型 POTENTIAL 字标因 Tailwind 任意透明度类不生效而不透明 → 内联 `rgba(238,240,245,.045)`；tab 改中性面 + 下划线；`Sign in` 改米白底深字；头像渐变改中性面；`.glass` 去 `backdrop-filter` 改纯深底 + 发丝线；toast 容器由右上 `top:12px` 改右下 `bottom:24px`、宽度收至内容宽、背景 `#11141c` + hairline
- **toast 图标**：`.toast`（ui-polish）与 `ToolboxToast`（components）两套构建器的 `i / ✓ / ✕ / !` 字符图标全部换为内联线性 SVG（check / circle-alert / triangle-alert / info），`tb-toast` 彩色左边框改 1px hairline，关闭按钮 hover 由 `#1a1a1a` 改 `#eef0f5`
- **排版**：字体栈前置 Windows 可用的 `Segoe UI Variable Text/Display`（原 `-apple-system` 在 Windows 回落微软雅黑），34 个文件统一；全站 `font-weight:700/800/900` 共 96 处收敛到 600
- **动效**：37 处 `:hover` 的 `translateY(-Npx)` 抬升与 `scale(1.0x)` 放大移除，仅保留颜色/阴影/边框变化
- 验证：17 路由 Playwright 计算色探针（渐变仅剩首页中性遮罩与 `#paHealthCircle` 语义 conic 环、所有 `box-shadow` 无彩色 glow、`pageerror` 全部为空）；`/dashboard` 图表 canvas 恢复 722×240 等真实尺寸；pytest 114 条 + compileall/version/secrets 四门禁 `ALL_PASS`

### 六轮：灰阶映射收尾 + toast 容器几何 + 空态可读性

- **旧灰阶全局映射**：`#2c2c30/#1a1a1e` 系列非 Ink 灰阶按 ramp 映射（`#2c2c30→#11141c`、`#1a1a1e→#0b0d14`、`#f0f0f2→#eef0f5`、`#9b9ba3→#a3a9b8`、`#6b6b73→#7a8296`、`#64d2ff→#8fb3d9`），14 个文件共 132 处；`/project-assistant` 的 `.pa-result`（原 `rgb(44,44,48)`）与 `.pa-search`（原 `rgb(44,44,46)`）回落深色
- **toast 容器几何根因**：`theme.css` 的 `body .tb-toast,body .pt-toast,body [class*="toast"]` 用属性选择器命中**容器** `.tb-toast-container`，给整列容器上了 `rgba(30,30,36,.92)` 底色与 blur，容器被 `top:12px/bottom:16px` 同时约束撑成满高深色遮罩；选择器收窄为 `.tb-toast/.pt-toast/.toast`，并在 `theme.css` 末尾建立单一来源的容器几何（`fixed` + 右下 `24/24` + `height:auto` + 透明背景 + `pointer-events:none`），toast 本体 `#11141c` + 单发丝线 + `0 8px 24px rgba(0,0,0,.32)`、`pointer-events:auto`
- **toast 重影**：`components.js` 的 `ToolboxToast` 去重条件原要求旧 toast 仍带 `tb-toast-show`，过期节点被移出该态后同一句「请先登录」会叠加两条；放宽为只比对 `.tb-toast-msg` 文本
- **`/excel-analysis` 上传区**：`.upload-area` 内 `DIV.icon` 被别处全局 `.icon` 规则撑成 1260×74 的深色横条；追加 `excel_analysis.css` 覆盖（`.icon` 透明底 + `width:auto`、file input 去底色/描边/阴影、`h3`/`p` 与 hover 中性化）
- **`/project-assistant` 空态可读性**：破折号占位符（`.pa-head h2` 22px、`.pa-trend-hero-value span` 44px、`.pa-stat .v` 30px）在纯深底上被读成白色长条 → 统一 `#a3a9b8`、字重 600；`.pa-bc-detail-btn` 由红底红字改中性 `#1a1e28` + 发丝线（严重度已由卡片 `red` 语义色承担）；`.pa-stat` 系列卡片去除 `linear-gradient` 底、顶部色条与径向光斑伪元素、hover 抬升与彩色 hover 边
- **模板内联层动效收口**：`project_assistant.html` 内联 `<style>` 中剩余 22 处 `translateY(-Npx)` 悬停位移清零（FAB 的 `translateY(-3px) scale(1.05)`、BC 列表项 `translateX(4px)`、模块箭头发光一并移除），主按钮 hover 由纯白改 `#d6dbe4`
- 验证：`/excel-analysis` 上传区横条消失、toast 单条落右下；`/project-assistant` 占位符与卡片同主面、详情按钮中性；17 路由计算色探针 `err=[]`、`gradN` 仅剩首页中性遮罩与健康度语义环、`glowN=0`；pytest 114 条 + compileall/version/secrets 四门禁 `ALL_PASS`

### 七轮：第三套 toast 归一 + 首页首屏陈述

- **第三套 toast 收口**：`ux-enhancements.css` 里还留着一份旧实现（`.toast-container{top:20px;right:20px}`、`.toast{background:#fff;border-left:4px solid #000}` + 四色 4px 左彩边）。容器改右下 `24/24`、`align-items:flex-end`、`max-width:380px`、`pointer-events:none`；`.toast` 改 `#11141c` 面 + 单发丝线（取消 4px 彩边）+ `0 8px 24px rgba(0,0,0,.32)` + `pointer-events:auto`；info 边色 `#5ac8fa→#8fb3d9`。至此三套 toast（`ui-polish.js`、`components.js` `ToolboxToast`、`ux-enhancements.css`）几何与配色一致
- **首页首屏陈述**：首屏原为「导航 → 4 张卡片 → 工具索引」，卡片与工具区之间一段无内容空带，且无一句说明产品做什么。在卡片上方补 `h1 34px/600`「把研发流程收进一个工作台」+ 副标题「项目状态、CR 风险、图表与知识检索，一屏看完」（沿用此前版本已存在的表述，未新增功能描述）
- **`md2pdf.css` / `excel_analysis.css` 浅色规则核验**：两文件仍各有 3～4 处 `background:#fff` 与 4～18 处浅色渐变（`.header`、`.upload-area`、`.summary-card`、`.btn-organize` 等），均为早期浅色主题基调；元素级亮色扫描（`lum>170` 且面积 `>4000px²`）在 `/excel-analysis`、`/md2pdf`、`/project-assistant`、`/` 只命中屏外 `a.skip-link` 与 `md2pdf` 米白主按钮（设计内），确认这些值在深色路由下不产生可见亮块，本轮不改写以免破坏 dark 覆盖层级
- 验证：首页 toast 右下单条、首屏有标题与副标题；`/dashboard` 图表与卡片无回归；`/dashboard`、`/` 探活 `err=[]`

### 八轮：全站链接色根因 + 工具页层级与图表修复 + 空图标位补齐

- **全站链接色根因**：首页与各长尾页的链接计算色偏亮紫（`rgb(169,157,251)`），来源是 `design-system.css` 的 `[data-theme="dark"] a{color:var(--ds-link)!important}` 与 `mobile.css` 同类强制规则。先去 `!important`、把 `--ds-link` 定为次级文字 `#a3a9b8`、`a:hover` 用 `--ds-text`；`mobile.css` 同步。实测 `#heroMoreList a` = `rgb(163,169,184)`
- **首页首屏与工具索引**：巨型字标由 `absolute top-1/2` 垂直居中改为贴底 `bottom:-48px`，不再压住工具链接；工具索引 13 条收敛——分组标题 12px/500/`#7a8296`、分组点由 `#5e6ad2` 改 `#7a8296`、`toolsDiv` 改 `grid repeat(auto-fill,minmax(150px,1fr))` + `gap 4px 12px`、链接 `font-family:inherit` + 左对齐 + `#a3a9b8`、hover `#1a1e28/#eef0f5`
- **移动端小字**：390px 宽 `<11px` 文本由 20/7/17 处清零——`.tool-badge`（`page/index.css`）改 11px 安静文字、`.ai-footer-hint` 10px→11px、`/dashboard` 入口卡 9 条、`page/dashboard.css` 追加组件级覆盖（根因：`[data-theme="dark"] div,p,span{color:inherit}` 让 `<a>` 内文本继承链接色）；`_mob_probe.py` 五路由 390/768 全 `over=0`、无亮块、`err=[]`
- **`.pt-nav-login` 白底按钮**：计算色仍 `rgb(26,26,26)`，根因两条 `mobile.css` `!important` 与 `design-system.css` 的 `background:0 0!important`；改为透明底 + `#eef0f5!important` + 圆角 9 + hover 中性面
- **模板深色收口**：`workflow_editor.html` 首屏样式块整段重写为 Ink（点阵画布改中性 `radial-gradient`）；`scheduler.html` 整体重写；`agent_chat.html`（发送/上传按钮补内联 SVG、头像填缩写、角色图标改 8px 圆点）；`multi_monitor.html`（首屏布局与中性面收敛、13 处 `backdrop-filter` 清除、最后 4 处蓝调转中性）；`knowledge_base.html` 生效层（L233 覆盖块 + L342 段）全量收口；`agent.html` / `alerts.html` / `data_sources.html` / `workspaces.html` 同步
- **模板语法修复**：早期 emoji 清理脚本误伤 Jinja，`share.html`、`share_expired.html`、`weekly_report.html` 共 10 处损坏；修复后 `templates 51 / bad 0`
- **空图标位补齐**：12 个模板的空 `<div class="icon">` 位补线性 SVG（文件 / 上传 / 文件夹 / 收件箱 / 日历 / 时钟 / 对话 / 关闭 / 奖杯，统一 1.4 描边 + `#7a8296`），`merit.html` 补齐 `#achIcon` 常量；复核 13 文件残留 0
- **`/project-info` 层级**：工具栏白底按钮根因是 `de-ai.css` 的 `.tool-btn{background:#1a1a1a!important}` 与页面 `--accent` 紫底规则叠加；在 `_navbar.html` 追加语义分级（primary 米白 `#eef0f5` + `#0b0d14` 字、info/warning/success `#1a1e28` + 发丝线、danger `#1a1e28` + `#e5484d` 字）；空态/上传区统一 `h3 15px/600`、正文 13px、图标描边 `#7a8296`、`opacity:1`
- **`/scheduler` 图表空白**：`loadChart()` 对 `document.getElementById('trendChart')` 调 `getContext('2d')`，而模板里该节点是 `<div>` → TypeError 被 `catch` 吞掉；改为 `position:relative;height:300px` 容器 + `<canvas>`，Chart.js 由 CDN 改本地 `/static/vendor/chart.umd.min.js`，四数据集（日报 `#8b7cf6` / 周报 `#8fb3d9` / 成功 `#4cc38a` 虚线 / 失败 `#e5484d` 虚线）、`pointRadius:0`、`tension:.3`、grid `rgba(238,240,245,.05)`；实测 canvas `1294×300` 正常绘制。全仓 canvas 审计：`ALL_CANVAS_OK`
- **`/3d/network`、`/3d/scatter`**：路由为带斜杠形式（`app.py` `/3d/scatter`、`/3d/network`），两页背景 `#0a0a0f` 统一为 Ink page `#0b0d14`
- **用户资料弹窗**：`#ptUserModal` 内联浅色（`#f9f9f9` 面 / `#666` 字 / `#000` 按钮 / 浅边）在 `_navbar.html` 内以 `body #ptUserModal` 前缀收口为 Ink，避免全局误伤
- **`app.py`**：404 / 405 内联错误页改深色（此前为白底黑字）
- 验证：17 路由 Playwright 计算色探针 `err=[]`、`glowN=0`、渐变仅剩语义项（首页底部中性遮罩、`#paHealthCircle` conic 环、workflow 点阵、multi-monitor 网格）；`/project-info` 按钮与空态计算值符合预期；`/scheduler`、`/project-info`、`/test-report`、`/3d/network` 截图目视确认；pytest 114 条 + compileall/version/secrets 四门禁 `ALL_PASS`

### 九轮：移除首页 3D 装饰体系 + 死文件清理 + 首页 Ink 收口

**3D 体系移除**（`templates/index.html`，66159 → 约 40000 字节）
- 删头部三段 3D 资源引用（`three.min.js` / `3d-characters.js` / `3d-animals.js`）；全文件 `THREE` 出现 0 次，Three.js 在首页从未被使用
- 删「3D破框悬浮元素」整块 `<style>`（`.card-3d-wrap` / `.card-3d-element` / `@keyframes float3d` / `float3dBreathe` / `.sphere-3d` / `.glass-3d` / `.jelly-3d` / `.contact-shadow` / `.rim-light`）、`.card-3d-image` hover 两处、6 个 `display:none!important` 选择器、`.card-animal-container` 块
- 删 JS 3D 常量区（`CLOUD_SVG`/`ROBOT_SVG`/`PLANET_HALO_SVG`/`FLOWER_SVG`/`HEART_MONSTER_SVG`/`MAIN_ANIMALS`/`MAIN_TAGS`/`BUDDY_IMAGES`/`CARD_GRADIENTS`）、`getCard3DElement()`、3D 动物初始化注释
- **残留死 JS 清理**：`fanTransforms`（`rotate(-16°/-8°/8°/16°)` + `translateY(24/48px)` 扇形排列）、`cardZIndex`、`bindHover()`（未调用且引用未定义的 `shadowColors`，mouseenter 把卡片抬 `35px`、放大 `1.12`、加彩色 glow，mouseleave 又把扇形旋转写回）、`groupColors`（仅定义未使用）、`.animate-float` + `@keyframes floatUp`
- **结构缺陷修复**：删 `.card-animal-container` 块时遗留未闭合的 `<style>` 与注释（`3D动物容器 - 确保可见`），紧接 `</head>`；已删除，`<style>/</style>` 回到 3 对 3

**死文件清理**（删除前逐项核实引用为 0；原件已备份）
- 删除：`static/noteNB/v5-glass.css`、`static/md2pdf/index.html`、`static/md2pdf/glass-style.css`、`static/js/3d-characters.js`、`static/js/3d-animals.js`、`static/images/3d-characters/`（cloud/heart/planet/robot/sunflower 共约 18.4MB）、`test_pa.html`、`test_pa.js`、`test_home.html`
- 保留：`static/js/vendor/three/three.min.js`（`/3d/network`、`/3d/scatter` 现役引用）；`static/js/log_root_cause_ai.js`（`page/log_analyzer.js` 的 `ensureAIScripts()` 现役加载）；`static/css/page/index-hero.css`（`body:has(#hero-section)` 作用域内仍承载首页 nav/footer 覆盖）
- `templates/agent_chat.html`：删指向不存在文件的 `<script src="/static/vendor/tailwindcss.js">`（该 404 长期存在，页面样式由自带 CSS 提供，删除后 `/ai-agent` 渲染与交互无变化）

**首页 Ink 收口**
- `index-hero.css`：`body:has(#hero-section)` 底色 `#0a0a0f` → `#0b0d14`、文字 `#f0f0f5` → `#eef0f5`；nav 底 `rgba(10,10,15,.85)` → `rgba(11,13,20,.85)`、发丝线改米白；footer 强制 `#000` → `#0b0d14`；删无元素引用的 `.hero-float` + `@keyframes heroFloat`（6s 循环浮动）；`transition:all` 改具名属性
- `index.html`：footer 行内底色 `#0a0a0f` → `#0b0d14`、白色透明度统一米白（`rgba(255,255,255,x)` → `rgba(238,240,245,x)`，共 15 处、带空格变体一并处理）；`#visitCounter` 去 `backdrop-filter: blur(16px)`（改 `#11141c` 实面 + 发丝线）、去 `text-transform:uppercase`、`font-weight:700` → `600`、淡紫 `#a78bfa` → 中性文字色，并合并两处重复定义
- hero 卡片 hover：`.hero-card:hover` 去 `translateY(-4px)` 与重阴影；`#heroCards a:hover` 去 `translateY(-8px)`；`.card-icon-wrap` 去 `scale(1.08)` + 阴影发光；第三张卡的靛蓝边框 `rgba(130,143,255,.9)` 与 `0 0 32px rgba(94,106,210,.2)` 紫光改为同级 hairline；`renderHeroCards` 内联 hover 去 `translateY(-4px)`
- 实测（1440×900，重启后）：body `rgb(11,13,20)`、footer `rgb(11,13,20)`、`#visitCounter` `rgb(15,16,17)` 且 `backdrop-filter:none`、hero 卡片 4 张、hover 前后 `transform:none`（无位移无放大）、`c3d=0`、`canvas=0`、`window.THREE=undefined`、`pageerror=[]`

**验证**
- `templates 51 / bad 0`；`ALL_CANVAS_OK`；六路由（`/`、`/ai-agent`、`/project-assistant`、`/3d/network`、`/md2pdf`、`/notes`）全 200、`pageerror=[]`、body 均 `rgb(11,13,20)`；`/3d/network`、`/3d/scatter` 的 Three.js 渲染不受影响
- pytest 114 条 + compileall/version/secrets 四门禁 `ALL_PASS`

### 十轮：首页巨型水印与空带收口

- **删巨型字标**：`#hero-section` 内 `bottom:-48px`、`text-[280px]`、`tracking-[-14px]`、`rgba(238,240,245,.045)` 的 `POTENTIAL` 元素——它被 `overflow:hidden` 裁剩上半截，正好横在「团队协作」组的 邮件助手/团队/工作区/我的活动/数据源/设置 六条链接上，标签虽 `pointer-events:none` 不影响点击，但把链接压到几乎读不清
- **删两处无引用的死样式**：`templates/index.html` 的 `.bg-watermark`（`color:rgba(238,240,245,.02)` / `letter-spacing:-2px`，全仓 0 元素使用）、`static/css/page/index-hero.css` 的 `.hero-bg-text`（`top:50%`、`font-size:220px`、`color:rgba(238,240,245,.025)`，全仓 0 元素使用）
- **随水印暴露的空白收口**（元素是 `absolute`，删除不影响文档流，页高不变；空白由区块 padding 造成）：卡片容器 `pb-16 → pb-12`、`#heroMoreTools pb-28 → pb-12`、`#aboutSection py-16 → pt-12 pb-16`。卡片底到「全部工具」标题的间距收到 108px，文档高 1989 → 1893
- **首页最后一处 accent 误用**：About 眉标 `text-purple-300/80` → `#7a8296`（muted 文字角色）；实测 `rgb(122,130,150)`
- **`switchNavTab` 激活态**：`bg-purple-500/25` + `border-purple-400` + `shadow-[0_0_16px_rgba(139,92,246,0.35)]` 改为 `bg-white/[0.08]` + `border-white/[0.16]`，移除紫光；实测点击「全部工具」后按钮 `rgba(255,255,255,.08)`、`box-shadow:none`
- 删除后全仓 `bg-watermark` / `hero-bg-text` / `POTENTIAL` 命中均为 0；`templates 51 / bad 0`；首页 `status 200`、`pageerror=[]`、`bg=rgb(11,13,20)`、水印节点 0、卡片 4 张、hover `transform=none`；四门禁 `ALL_PASS`
### 十一轮：删除残留备份 + 强制深色 + 去首页遮罩

用户一次性拍板三件事：`.bak` 文件算死文件、手动选过 `light` 时强制覆盖为深色、首页底部黑色渐隐层不留。

- **删残留备份**：`templates/project_assistant.html.bak_20261106015249`（128432 字节，v10.0.0 重构期手工备份）先拷到过程目录 `_deleted_backup\templates\` 再删；该项目本就未被 git 跟踪，删除不产生 deletion 记录
- **强制深色 · 变量层**：`static/css/theme.css` 的 `:root,[data-theme=light]` 76 个变量整体换为 `[data-theme=dark]` 的深色值（并补 6 个 radius/transition 常量），使 `:root`、无 `data-theme` 属性、显式 `light` 三种情形拿到同一套 Ink；同文件 `#0D0E12`×2 → `#0b0d14`、`#F5F5F7`×1 → `#eef0f5`
- **强制深色 · 运行时守卫**：`templates/_navbar.html` 首个 `meta theme-color` 后插入同步内联脚本——把 `localStorage[(window._USER_PREFIX||"")+"toolbox_theme"]` 与 `<html data-theme>` 都钉成 `dark`，`DOMContentLoaded` 再跑一次，并用 `MutationObserver` 监听 `data-theme` 属性变化反复纠正；两处 `theme-color` 由 `#1d1d1f` 改 `#0b0d14`
- **撤掉切换入口**：`_navbar.html` 删 `#ptThemeBtn`（moon/sun 两个图标按钮）；`templates/settings.html` 的亮色/暗色/跟随系统三个 `mode-btn` 收成一个 `dark`（`active`）+ 「全站统一深色，不提供亮色模式」说明；`static/js/components.js` 删命令面板「切换深色模式」「切换浅色模式」两条（59658 → 59142 字符）
- **设置页按钮样式**：`static/css/page/settings.css` 的 `.mode-btn:hover{border-color:#1d1d1f}` → `rgba(238,240,245,.16)`，`[data-theme=dark] .mode-btn.active{background:rgba(255,255,255,.1);border-color:#fff}` → `rgba(238,240,245,.08)/rgba(238,240,245,.16)`（`#fff` 白边在深色面上过亮）
- **首页底部渐隐层**：`templates/index.html` 删 `#hero-section` 内 `bg-gradient-to-b from-transparent via-black/20 to-transparent` 遮罩元素及其注释；全页 `bg-gradient-to-b` 命中 0，文档高保持 1893（遮罩是 `absolute`，不影响文档流）
- **登录页深色化（本轮验证新暴露）**：`/settings` 未登录会重定向到 `/login`，而 `login.html` 只有深色 `body` + 白色 `#fff` 卡片（`账号登录` 白字压在白卡上几乎不可读）。`static/css/page/login.css` 全量改深色：卡片 `#11141c` + `rgba(238,240,245,.08)` 发丝线、输入框 `#1a1e28`、主按钮 `#eef0f5` 底 `#0b0d14` 字、游客按钮 `#1a1e28` + hairline、toast `#11141c` 面、`transition:all` 改具名；`templates/login.html` 的 `<html>` 加 `data-theme="dark"`、三处 `theme-color` `#0D0E12` → `#0b0d14`、footer 隐私链接 `#0071e3` → `#a3a9b8` 下划线

**验证**
- 首页（1440×900，重启后）：`status 200`、`pageerror=[]`、`html[data-theme]=dark`、`localStorage.toolbox_theme=dark`、`body rgb(11,13,20)`、`#ptThemeBtn` 不存在、`bg-gradient-to-b` 全页 0、文档高 1893
- 覆盖测试：页面内写 `toolbox_theme=light` 并手动 `data-theme=light`，600ms 后已被守卫改回 `dark`；刷新后仍 `dark`，`pageerror=[]`
- 登录页（`/settings` → `/login?next=%2Fsettings`）：`data-theme=dark`、卡片 `rgb(17,20,28)`、标题 `rgb(238,240,245)`、主按钮 `rgb(238,240,245)` 底 `rgb(11,13,20)` 字、游客按钮 `rgb(26,30,40)`
- 设置页静态断言（未登录无法直接到达，核模板与样式）：`mode-btn` 1 个且 `active`、`setThemeMode('light')` 与 `('auto')` 均为 0、说明文案在位
- `theme.css`：`#f5f5f7` / `#0D0E12` 均 0 命中，`--tb-bg-primary:#0b0d14` 落在 `:root` 块
- `templates 51 / bad 0`；四门禁 `ALL_PASS`


### 十二轮：清两处旧账（强调色盘 / project_assistant 旧底色）

用户「一起清掉」，指向十一轮交付时点名的两处历史遗留。

- **删强调色盘**：`templates/settings.html` 的「强调色」整块删除——8 个 Apple 色板圆形色块（`#0071e3` `#5856d6` `#af52de` `#ff2d55` `#ff9500` `#34c759` `#00c7be` `#5ac8fa`），外观设置只剩「主题模式 · 暗色」+ 说明，区块描述由「自定义主题模式和强调色」改为「全站统一深色，强调色固定为紫」
- **前端去绑定**：`static/js/page/settings.js`（20980 → 20420 字符）删 `setAccentColor()` 整个函数（原本会 `documentElement.style.setProperty("--accent", 色值)` 并 POST `accent_color`，是唯一能把全站 accent 改成蓝/红/橙/绿的入口）、删 `loadThemeSettings` 里的 `currentAccent` 回填与 `.color-swatch` 高亮循环；`document.querySelectorAll(".mode-btn")` 的 active 判定由 `e.dataset.mode===t.theme_mode` 改为恒 `true`（旧账号存着 `theme_mode='light'` 时，唯一那个 dark 按钮不会亮）
- **样式清理**：`static/css/page/settings.css`（5750 → 5289 字节）删 `.color-row`、`.color-swatch`、`.color-swatch:hover`（空规则）、`.color-swatch.active`（`#1d1d1f` 边 + 双环）、`.color-swatch.active::after`（白勾点）
- **后端默认色归口**：`routes/api.py` GET `/api/settings/theme` 的 `accent_color` 兜底 `#0071e3` → `#8b7cf6`（2 处：未登录分支与空偏好分支），避免历史账号拿回蓝色
- **project_assistant 旧底色**：`static/css/project_assistant_dashboard.css` 2 处 `#0A0A0F !important`（`html,body` 与 `--pa-bg`）→ `#0b0d14`；`templates/project_assistant.html` 的 `#0A0A0F` 之外，另有一处被忽略的同源旧底色——「最终视觉优化覆盖层」里 `html, body { background:#0A0E1A !important }`，它排在后面对 `html` 生效，实测页面顶部仍露深海军蓝（`rgb(10,14,26)`），一并改 `#0b0d14` 并把注释从「深海军蓝 + 霓虹绿」改为「Ink 深色」
- **站内最后一处蓝色强调**：`project_assistant.html` 机器人气泡内的链接色与引用左边框 `#0071e3` → `#6b5bd2`（浅气泡底色上对比从约 3.9:1 提到约 5.6:1，同时归入紫系）；`project_info.html` 测试数据表「组件」列 `#0071e3` → `#6b5bd2`

**验证**
- `/project-assistant`：`status 200`、`pageerror=[]`、`body` 与 `html` 背景均为 `rgb(11,13,20)`（改前 `html` 为 `rgb(10,14,26)`）、`--accent` 为 `#8b7cf6`、`.color-swatch` 节点数 0
- 全仓（排除 `vendor`/`noteNB` 第三方打包产物）`#0A0A0F`、`#0a0a0f`、`#0A0E1A`、`color-swatch`、`setAccentColor` 命中均为 0；`templates` 下 `#0071e3` 亦为 0（剩余仅 `report_builders.py`、`routes/analysis_*.py` 的导出报告配色，与 `优化分析报告.html` 历史产物）
- `settings.js` 用 `new Function(src)` 做语法解析返回 `ok`；`/login`、`/settings`（重定向至 `/login?next=%2Fsettings`）`pageerror=[]`
- 设置页模板：`color-row` 0、`color-swatch` 0、`mode-btn` 1
- `templates 51 / bad 0`；`compileall` rc=0；四门禁 `ALL_PASS`

### 十三轮：旧底色 `#0D0E12` 全量归 Ink

用户「替换」。`#0D0E12` 是重置归深色时留下的一层近似底色，与 Ink page `#0b0d14` 差 2 个色阶，肉眼在小面积上几乎无差，但在卡片与页面交界处会露边。

- 全仓扫描命中 **47 文件 142 处**：`static/manifest.json` 2 处、`static/css/page-transition.css` 2 处、`templates/_navbar.html` 4 处（含 BOM）、`agent.html` 4 处、`excel_weekly.html` 2 处、`project_assistant.html` 5 处，其余 41 个模板各 3 处
- 以逐文件字节读写的替换脚本处理（保 BOM、不重写换行），142 处全部改 `#0b0d14`
- 验证：重启后四页 Playwright，`status 200`、`pageerror=[]`、`body`/`html` 均为 `rgb(11,13,20)`；渐变计数 0（`/project-assistant` 仅剩 `#paHealthCircle` 的语义 conic 环）；`docH` 首页 1893 / dashboard 1560 / scheduler 1446 / project-assistant 1336
- `templates`、`static/css/page-transition.css`、`static/manifest.json` 下 `#0D0E12` 归零；`templates 51 / bad 0`；四门禁 `ALL_PASS`

### 十四轮：空态本体 + 首页字号层级

用户「替换，但是我感觉现在没啥设计」，随后在 A/B/C 三个提案里选「A C都做」。诊断结论是「没设计」的根因不在配色，而在空态与字号层级——配色层已经收干净了，剩下的空白与残骸把页面撑成了未完成品。

**A. `/project-assistant` 空态由残骸改为真空态**

- 残骸成因：模板末尾覆盖层 CSS 写着 `html body div.pa-page section.pa-result { display:block !important }`，**结果区无条件可见**——未加载任何快照时，`h2#paProjTitle` 的占位「—」、`#paProjMeta` 的「—」、88px 健康度圆环的一条横线、两张 KPI 卡的「−」、600×450 空卡、空白的「模块健康度分布」整块露在外面
- `templates/project_assistant.html`：`.pa-wrap` 之后新增 `#paEmptyState`——标题「输入项目 Key 查看状态」22px/600、描述「从 Jira 拉取 CR 与模块数据，生成健康度快照、未解决 Bug 趋势和模块状态分布」14px/1.65 `#a3a9b8`（max-width 420）、`#paEmptyPicks` 快捷项容器、末行提示「也可以直接在顶部搜索框输入项目 Key」12px `#7a8296`
- 判据改为按状态显隐：`section.pa-result` 默认 `display:none !important`，仅 `.ready` 时 `display:block !important`；`.ready` 时 `#paEmptyState { display:none }`；`.pa-empty-picks:empty` 也隐藏
- 默认值收口：`#paProjTitle` 的 `—` → `项目状态`，`#paProjMeta` 的 `—` → 空
- **不删任何节点，只用 CSS 显隐**：`applySnapshot` 里 `$('paStatTotal')` 等引用保持非 null，不新增报错面
- `static/js/project_assistant.js` 新增 `renderEmptyPicks(list)`：从 `/api/project/list` 取前 4 个真实项目渲染按钮（名称 + 小写 Key），点击后回填搜索框并复用现有 `startLoad(false)` → `/api/project/load` 链路；`loadProjectList()` 成功分支追加调用
- 快捷项样式：`#1a1e28` 底 + `1px solid rgba(238,240,245,.10)` + 圆角 10 + `8px 14px` 内边距 + 14px 字，hover `#242935`；Key 行 11px `#7a8296`
- 兼容：`localStorage[PREFIX+'pa_last_project']` 存在时仍自动 `fetchSnapshot` → `applySnapshot` → 加 `ready` → 结果区显示、空态隐藏
- 同页收口浮层「AI 问答」：`#8b7cf6` 实心药丸 + 白色文字（对比 3.33:1，不合格）+ bouncy `cubic-bezier(0.34,1.56,0.64,1)` + `:active` 上移放大，是全页唯一的高饱和色块，抢走空态的注意力。改为 Ink 面 `#1a1e28` + 发丝线 + 主文字色、圆角 10（不再是 pill）、图标降为 `#a3a9b8`、`:active` 位移归零、过渡改具名 `background-color/border-color` 150ms
- 同页字重残留：该模板还有 25 处 `font-weight: 700/800`（历史上「96 处 → 600」只覆盖了共享 CSS，未覆盖这个 120k 的大模板），全部降为 600，模板内 `700/800/900` 归零

**C. 首页字号层级**

- `h1`：`34px` 固定 → `clamp(30px, 3.6vw, 44px)`、`line-height` 1.2 → 1.15、`letter-spacing` −0.02em → −0.03em（大字号才收紧字距）
- 副标题：`15px/22px` → `clamp(15px, 1.2vw, 16px)/24px`，上边距 10 → 12
- 「全部工具」链接：`padding 5px 12px` → `7px 12px`、`13px` → `14px`
- 两处 `font-family: Inter` → `inherit`：本机无 Inter，原来一直在回落到系统栈
- 小屏补齐：首页 `h1` 加 `class="hero-headline"` 并在页内加 `@media` 覆盖（≤768px 32px / ≤480px 26px）。原因是 `static/css/mobile.css` 的两条 `!important` 规则（`.page-header h1,h1{font-size:20px}` / `18px`）把首页标题一起压到了 18px，与 14px 正文只差 4px，层级被压平；`.hero-headline` 特异性更高，不改 `mobile.css` 避免影响全站

**验证**
- `/project-assistant`（1440×900）：空态可见 `true`、结果区可见 `false`、快捷项 4 个且为真实项目（`MotCam and Adobe Scan Integration / ADOBE`、`BIL Compliance ADATA / BILADATA`、`BIL Compliance CALCOMP / BILCALCOMP`、`BIL Compliance UFPE CIN / BILCIN`）、`#paProjTitle` 为「项目状态」、`#paProjMeta` 为空、`docH` 1336 → 974、`pageerror=[]`
- `/`（1440×900）：`H1:44px:600`、`docH` 1893 → 1961（字号变大带来的自然增长）；`/`（390×844）：`H1:26px:600`（改前 18px），`docH` 3186
- `/project-assistant`（390×844）：空态宽 318、`docH` 914、快捷项 4 个
- 四页统一断言：`status 200`、`pageerror=[]`、`background 均为 rgb(11,13,20)`、`gradient 0`、可见元素 `font-weight>=700` 计数为 **0**、`--accent=#8b7cf6`
- 首页可见文本实测：14px 42 个 / 13px 14 个（顶部导航 4 个 tab、Sign in、4 个卡片标签、About 眉标、页脚、新建对话）/ 12px 10 个（工具区组标题、About 三行、版本行）/ 11px 6 个（能力卡百分比、访问计数、AI 页脚提示）
- `templates 51 / bad 0`；`compileall` / `version` / `secrets` / `pytest` 四门禁 `ALL_PASS`
- 当时未处理（下一轮「一起做」补齐）：首页四张能力卡上的 65%/60%/45%/95% 进度圈是写死的历史数据、B 提案（工具区改两列索引）未授权

> UI 重构方法论与部分代码处理参照 **unslop by Damir Sokolovsky (@heydamir)，CC BY 4.0**。

### 十五轮：首页能力卡去假进度环 + 工具区两列索引

十四轮收尾时留下的两处未授权项，用户回「一起做」，一并处理。

**A. 删除能力卡假进度圈**

- 四张能力卡右上角原本各有一个 52×52 迷你进度环，数值 `85% / 60% / 45% / 95%` 是写死的，与卡片下方真实数字（`14 可用工具 / 5 内置模板 / 318 未解决BUG / ∞ 知识容量`）没有任何对应关系，属于纯装饰填充（unslop「stat cards 是数字，不要塞 sparkline 或迷你环」）
- `mainTools` 数组删掉 `color`（`#a78bfa`/`#34d399`/`#60a5fa`/`#fbbf24`，本来就没有被消费）与 `progress`
- 渲染函数删掉 `circumference / progressOffset / miniRing` 整段 SVG 环计算与 `52px` 环容器；标题行右侧改为 16px 线性箭头 `class="card-arrow"`（`#7a8296`、静止 `opacity:0; translateX(-4px)`），复用页内已有的 `#heroCards a:hover .card-arrow` 规则——箭头只在悬停卡片时出现，提示这是一个可进入的入口

**B. 工具区由四列文本流改为两列目录索引**

- 原状：`#heroMoreList` 是 `flex flex-wrap`，每组工具用 `repeat(auto-fill, minmax(150px, 1fr))` 排成 4 列；组标题是 `4px` 圆点 + `12px` 灰字（`#7a8296`），与 14px 的工具项之间几乎没有层级差，整块看起来像一张稀疏的文本表，且容器只 `820px` 宽、居中后两侧各留 300+ px 死白
- 结构：容器改为 `#heroMoreList{display:grid; grid-template-columns:1fr 1fr; gap:40px 56px; align-items:start}`，JS 侧按插入顺序把 5 组切成两列（左 `V9.0 新功能` 7 项 + `研发效能` 8 项；右 `AI 助手` 9 项 + `数据分析` 3 项 + `团队协作` 6 项，共 33 项）
- 层级：组标题提到 `14px/600` `#eef0f5`，去掉了无意义的小圆点；工具项 `14px/400` `#a3a9b8`，`line-height 21px`、`padding 6px 10px`，hover `#1a1e28` 面 + `rgba(238,240,245,.10)` 发丝线 + 主文字色，过渡具名 `color/background-color/border-color` 160ms `cubic-bezier(0.22,1,0.36,1)`；`onmouseenter/onmouseleave` 内联写法全部删除，改由 `.tool-index .tool-link` 的 CSS 承担
- 窄屏：`@media (max-width:820px)` 断为单列，`gap` 收到 28px
- 对齐：`#heroMoreTools` 容器 `max-w-[820px]` → `max-w-[1040px]`（配 `px-5` 后内容区正好 1000，与能力卡容器的左右边缘对齐，实测两侧均从 220px 起、宽 1000）

**C. 能力卡由 4 列挤压改为 2×2**

- 排版时发现卡片的实际有效宽度只有 240px：`static/css/page/index-hero.css` 用 `#heroCards{display:flex !important}` 覆盖了 JS 侧写的 `repeat(2,1fr)`，四张卡在 1000px 里挤成一行，减去图标 56 + 间距 24 后描述区仅剩 160px，中文描述被硬折成两行且紧贴卡片边线；同时 `#heroCards a{padding:0 !important}` 把卡片内边距清零，内容整个贴边
- 改为 `display:grid` + `repeat(2, minmax(0,1fr))` + `width:100%` + `max-width:1000px`，`@media (max-width:768px)` 断为单列；卡片内容层补 `padding:28px`、`height:100%`，`align-items:stretch` 让同一行的两张卡等高
- 效果：每张卡 472px 宽，描述回到一行，数字与标签同一行，卡片不再是四根"细条"

**验证（1440×900 / 390×844）**
- `/` 桌面：`status 200`、`pageerror=[]`、`gradient 0`、可见元素 `font-weight>=700` 计数 **0**、`docH` 1961 → 2309；卡片 `cards=4 / 进度环 circle 数 0 / 百分比文本 0 / 箭头 4`；工具区 `cols=2 / links=33 / groups=5 / 组标题=V9.0 新功能·研发效能·AI 助手·数据分析·团队协作`、`colRect=220|472,748|472`、`cardsLeft=220 cardsW=1000`、`listLeft=220 listW=1000`（卡片与目录左右边缘完全对齐）；「全部工具」标题 `14px:600:rgb(238,240,245)`
- `/` 390：`docH` 3925、卡片单列堆叠（宽 350、`padding 28`）、工具索引单列、`circles=0 / pct=0 / arrows=4`、`H1:26px:600`
- 字号分布（桌面）：14px 48 / 13px 14 / 12px 4 / 11px 2（12px 由改前 10 个降至 4 个，工具组标题从 12px 提到 14px）
- `templates 51 / bad 0`；`compileall` / `version` / `secrets` / `pytest` 四门禁 `ALL_PASS`
- 已知未处理：`/` 在 390×844 下顶部导航的「全部工具」「关于」被挤成竖排、`Sign in` 折行（`_navbar.html` + `mobile.css` 的既有移动端断点问题，非本轮引入）；工具区右列比左列多 3 项，底部约 130px 不齐（33 为奇数、分组是原子单位，未强行拆分）

> UI 重构方法论与部分代码处理参照 **unslop by Damir Sokolovsky (@heydamir)，CC BY 4.0**。

### 十六轮：首页从"干净"推到"有方向"（unslop 第 4 步 + moment）

用户的第四次同类反馈是「还是老问题，感觉很丑没有设计，到底有没有调用 skill 进行设计」。这一轮先承认问题：前十五轮确实读了 unslop 的 `SKILL.md` / `signs.md` / `tokens.md`，但只用到了它的**去 slop 清单**，跳过了两个真正决定"设计感"的部分——

1. `SKILL.md` **Run it 第 4 步：先写 direction 五行再动手**（没有方向，所有决定都退回默认值，结果就是"到处一个样"）
2. `SKILL.md` **"The difference between slop and craft is where the richness goes"**：丰富度只放在 1–2 个内容 moment，其余 chrome 保持安静（没有 moment，整屏就只有底色和文字，干净但没有高潮）

**Direction（本轮五项，写死在 `templates/index.html` 的实现里）**

- **Product**：把 CR 风险、Bug 趋势、项目健康度、知识检索收进一屏，给研发 PM 每天打开看
- **Character**：冷静、精确、带刻度感
- **World**：夜班控制台的仪表面板
- **Moments**：首屏一条仪表读数带——四个读数取真实数字（`14` 可用工具 / `5` 内置模板 / `318` 未解决 BUG / `∞` 知识容量），配上下发丝线与状态点
- **Signature**：4px 状态方点，全站统一（读数带、运行状态、About 事实区）

**A. 首屏由"居中标题 + 四张同构卡"改为"左对齐标题 + 仪表读数带"**

- 删掉原居中说明块（`max-w-900 + text-center`）与整个 `#heroCards` 容器（四张卡各自一个图标、一句描述，等宽同构，是典型模板骨架）
- 新首屏 `.hero-wrap`（`max-width:1040px`、`padding:24px 20px 0`，内容区 1000 与下方目录左右边缘对齐，实测均起于 220px）：
  - `.hero-eyebrow` 两侧对齐——左「研发工作台」，右 `.hero-status`（`.hero-dot` 5×5 方点 `#4cc38a` + `v10.0 · 服务运行中`，等宽数字）
  - `.hero-headline` `clamp(32px,4vw,52px)` / `1.12` / `600` / `-0.03em` / 左对齐，桌面实测 52px
  - `.hero-sub` `16px/26px` `#a3a9b8`，`max-width:520px`
  - `.hero-readout` 四列 grid，上下各一条 `rgba(238,240,245,.10)` 发丝线；`.readout-cell` `padding:22px 0 20px` + 右发丝线 `.06`；`.readout-num` 等宽 `tabular-nums`、`clamp(28px,3vw,38px)`、字重 `500`、`#eef0f5`；`.readout-label` `12px #7a8296` + 4px 状态点
  - `@media (max-width:860px)` 读数带转 2×2（第 2 格去右线、第 3 格去左内边距、第 3/4 格去底边）；`@media (max-width:480px)` 隐藏 `.hero-status`、`.hero-sub` 转 `15px/24px`
- `renderHeroCards()` 重写：取 `#heroReadout`（缺容器时 `console.error` 后 return），渲染四个 `.readout-cell`；原 `mainTools` 图标表 + 卡片渲染整段 **72 行**（`icons` 四个 26×26 SVG、`card.style.*` 13 行、`onmouseenter/leave`、`arrowSVG`、`contentHTML` 等）整段删除
- `static/css/page/index-hero.css` 清理：`#heroCards` 的 8 条规则（含十五轮刚加的 `display:grid !important`）、`#heroCards a::before/::after`、六项 `#heroCards a .hc-*`、`#heroMoreTools{margin-top:60px !important}`、768 断点两条 `#heroCards` 规则全部移除——这些规则在元素删除后已成为死代码，且 `!important` 会持续压住后续布局
- 首页 `.nav` 去掉 `backdrop-filter: blur(20px) saturate(180%)` 与半透明底，改纯色 `#0b0d14` + 下沿发丝线（去玻璃模糊，符合长期口径）；内联 `<style>` 里 `#heroCards a` 的圆角/悬停/`nth-child(3)` 高亮等 **8 条死规则**同步删除

**B. 工具目录：两列 → 四列按组精确分配**

- 两列时左 15 项、右 18 项，底部差约 130px；试过 `column-count:3` 的自动均衡，但 `break-inside:avoid` 让组块不可拆，浏览器只能按组填，结果 15 / 8 / 9 更歪
- 最终按组精确分配到四列：`V9.0 新功能`(7) / `研发效能`(8) / `AI 助手`(9) / `数据分析`(3)+`团队协作`(6)=9，四列项数 7/8/9/9，底部差收敛到几十像素
- 目录整体降为次要信息：`gap:0 32px`、组标题 `13px/600`、工具项 `13px/22px`、`padding:4px 10px`、`margin:0 -10px`（hover 面板外扩不推挤文字）、hover `#1a1e28` + 发丝线；高度 `794 → 380`（`docH 1989 → 1537`）
- 断点：`860px` 转 2 列（`row-gap:24px`）、`560px` 保持 2 列（`column-gap:20px`，350 宽下每列 165，13px 最长项「研发知识图谱」78px 不折行）、`359px` 转单列

**C. About 段由"居中眉标 + 三张同构卡 + 版本胶囊"改为左对齐两栏事实表**

- 删掉居中眉标、`text-center` 的三卡栅格（每张 `w-10 h-10` 图标 + 13px 标题 + 12px 段落、等宽等构）、末尾的 `rounded-full` 版本胶囊（与首屏右侧 `.hero-status` 重复）
- 新结构 `#aboutSection`（`max-width:1040px`、`padding:0 20px 72px`）→ `.about-inner`（顶部发丝线、`padding-top:40px`、两栏 `minmax(0,1fr)`、`gap:64px`）：
  - 左栏 `.about-eyebrow`「关于」`12px/18px #7a8296`、`.about-title`「关于 Potential Tools」`28px/1.2/600/-0.02em`、`.about-desc` `14px/24px #a3a9b8` `max-width:420px`
  - 右栏三条 `.about-fact`（`padding:14px 0`、`border-bottom rgba(238,240,245,.06)`、末条无底边）：`.about-fact-k` `12px #7a8296`、`.about-fact-v` `14px/22px #cfd4de`，内容为「核心功能 / 技术栈 / 开源」
  - `@media (max-width:860px)` 断为单列、`gap:32px`
- 整页因此只保留两处结构语言：发丝线分栏 + 等宽数字，与首屏读数带同源

**D. 390 宽顶栏崩溃修复**

- 现象：`nav.glass` 高 56px，但内部容器实测 94px——logo 折两行、「全部工具」「关于」竖排、「Sign in」折行，导航条压不住内容
- 处理：`@media (max-width:480px)` 下内边距 `32 → 16`、logo `18 → 15px` 且 `nowrap`、收起第 2/3 个页签（`nth-child(2)` / `nth-child(3)` 隐藏，首页本就在这两处内容所在页面）、右侧按钮组 `gap 12 → 8`、`Sign in` 内边距收到 14px
- 结果：顶部单行，`Potential Tools / 首页 / 搜索 / Sign in` 全部不折行

**验证（1440×900 / 390×844，`_v16_probe.py`）**
- `/` 桌面：`status 200`、`pageerror=[]`、`gradient 0`、可见 `font-weight>=700` 计数 **0**、`heroCardsAlive=false`
- 首屏：`H1 52px / 600 / rgb(238,240,245) / 左对齐`、`.hero-sub 16px`、读数带 `4` 格 = `14 / 5 / 318 / ∞`，标签 `可用工具 / 内置模板 / 未解决 BUG / 知识容量`，`readoutRect = 220|304|1000|110`
- 布局：`wrapRect = 200|104|1040|310`、`listRect = 220|507|1000|380`、`toolLinks 33`、`toolCols 4`、`docH 1369`（十五轮 2309 → 1989 → 本轮 1369）
- `/` 390：`H1 26px / 600`、读数带 2×2 `20|273|350|183`、工具目录 2 列、`docH 2114`（上轮 3925）
- `blur 8` 为残留：`_navbar.html`（含 `theme.css` 的 `#ptNavBar`）与 `#ptSyncPanel` / toast 等仍带 `backdrop-filter`，首页自身 `.nav` 已不含
- 已知未处理：`#0071e3` 仍留在导出报告配色（`report_builders.py` / `routes\analysis_common.py` / `routes\analysis_excel.py`）与历史产物 `优化分析报告.html`；`project_assistant.html` 的 `.pa-msg.bot .pa-bubble` 浅色气泡、`project_info.html` 测试数据表整块浅色仍待授权

> UI 重构方法论与部分代码处理参照 **unslop by Damir Sokolovsky (@heydamir)，CC BY 4.0**。

### 十七轮：首屏补上 product view（unslop 第 8 步 Visuals）

> UI 重构方法论：unslop by Damir Sokolovsky (@heydamir)，CC BY 4.0

用户第五次反馈「感觉还是没什么设计」。复盘：前十六轮只执行了「去 slop 清单」与第 4 步 direction 五行，一直跳过 **第 8 步 Visuals**——首屏没有任何属于这个产品自己的东西，只有标题、数字和链接文字，本质仍是一页文档。

**A. 首屏由"左对齐标题 + 读数带"改为"左侧陈述 + 右侧真实运行面板"**

- 新 `.hero-split`：`grid-template-columns:minmax(0,1fr) 440px`、`gap:56px`、`align-items:center`（非对称分栏，两栏垂直居中对齐，不再堆叠居中）
- 左 `.hero-lead`：`.hero-eyebrow`「研发工作台」、`.hero-headline` 两行（`<br class="hero-br">` 在「把研发流程」后断行，`clamp(30px,3.6vw,46px)`/`1.14`/`600`/`-0.03em`）、`.hero-sub` `15px/24px` `#a3a9b8` `max-width:440px`、`.hero-actions` 两个动作——`.hero-btn-primary`「查看全部工具」米白 `#eef0f5` 底深字、`.hero-btn-secondary`「项目状态」透明 + 发丝线 + `#a3a9b8`
- 右 `.hero-live`：`#11141c` 面 + `1px rgba(238,240,245,.10)` 边 + `12px` 圆角 + `18px 20px 0` 内边距；`.live-head` 左「自动运行」`12px #7a8296`、右 `.live-meta` 状态（4px 发丝方点 + `正常 · 5 个任务`）；`.live-list` 每行 `grid 1fr auto`，`状态点 + 任务名(13px #cfd4de) + 下次运行(12px mono) + 成功率(12px mono)`，行间 `.06` 发丝线；`.live-foot` 底部链接 `/scheduler`
- 响应式：`≤900px` 单列（面板降为 0 高限制，排在按钮之后）；`≤480px` 副标 `14px/23px`、按钮 `38px`、`.hero-br` 隐藏（标题单行）

**B. 数据全部真实，取不到就隐藏**

- `renderHeroCards()` 内新增 `renderHeroLive()`：`fetch('/api/scheduler/health')`，按返回的 `data.tasks` 渲染
- 实测渲染结果：`EKSANTOS每日日报 11-07 07:00 · 92%`、`EKSANTOS每周周报 11-13 18:00 · 100%`、`Santos CR状态同步 11-06 19:22 · 100%`、`Santos 模块状态 11-07 09:50 · 100%`、`Santos CR数据更新 11-06 19:22 · 91.7%`
- 接口失败、非 200 或 `tasks` 为空 → `#heroLive` 加 `.is-off` 整块隐藏，不留空盒子、不显示占位文字
- 任务名经 `esc()` 转义，成功率取 `success_rate`，整数不带小数位

**C. 删掉读数带（其中的数字经查不实）**

- 移除 `#heroReadout` 及 `.hero-readout/.readout-cell/.readout-num/.readout-label/.readout-dot` 全套规则（含 860 / 480 三组媒体查询）
- 原读数 `14 可用工具` 与实际 `33` 不符，`318 未解决 BUG` 无数据来源，均为写死值，随首屏改版一并下线

**实测**（`_v16_probe.py`，探针字段改为 `liveRows/liveNames/liveStats/liveMeta/liveHidden/liveRect/splitRect`）

- 桌面 1440：`splitRect 220|128|1000|333`、`liveRect 780|128|440|333`、`liveRows 5`、`liveMeta 正常 · 5 个任务`、`H1 46px/600/rgb(238,240,245)/start`、`docH 1415`、`gradient 0`、`bold 0`、`toolLinks 33`、`toolCols 4`、`errors []`
- 390：`liveRect 20|335|350|333`、`liveRows 5`、`H1 26px`、`docH 2325`、`errors []`
- 门禁：`ALL_PASS`（`[version]` 曾拦下首屏写死的 `v10.0`，已改为不显示版本号）

**已知未处理**：右侧面板只反映调度器一类真实数据；CR / Bug 的真实可视化仍缺——`/api/dashboard/stats` 的 `bug_trend`、`mttf`、`version_progress` 均为写死占位，不可用于首屏；900px 以下面板排在按钮之后，首屏长度增加。

### 十八轮：三页值班台（项目助手 / AI Agent / 多项目监控）

> UI 重构方法论：unslop by Damir Sokolovsky (@heydamir)，CC BY 4.0

沿用十七轮首页确立的 direction（产品：穿戴/手机研发值班台；性格：冷静、精确、仪器般克制；世界：夜班控制台 → Ink 色阶；signature：6px 圆状态点 + mono 元信息），把「首屏必须有真实 product view」推到另外三个屏。

**A. 数据地基：新接口 `GET /api/project/overview`**

- `routes/project_assistant.py` 新增只读接口：只读 `data/project_cache/*.json`，不触网；30s 内存缓存，`force=1` 绕过；按 `health_score` 升序返回
- 字段：`key/name/total/unresolved/bc_unresolved/fail_modules/pass_modules/modules/resolve_rate/pass_rate/generated_at/age_hours/health_score/health_status`
- 实测 200 / 3406B / 7 个项目：EKHARMONY 31 · EKANDES 33 · EKATLAS 46 · EKPASHALOC 53 · EKSANTOS 53 · EKPASHAS 54 · EKARCEAULT 82
- 三页首屏一律读本地快照；`POST /api/project/multi-monitor` 实测 >180s 仅完成 3/7，不用于首屏

**B. `/project-assistant`：空态改为「索引 + 详情」值班台**

- 新建 `static/css/ops.css`（Ink 色阶 + `.ops-*` 组件，并对模板内 `html body div.pa-page …` 覆盖式内联样式做同等特异性覆盖）
- 新建 `static/js/page/pa_ops.js`：`overview` → 左侧 7 项索引（状态点 / mono key / 名称·快照年龄 / 健康分）；`/api/project/snapshot/<KEY>` → 右侧详情（H1 + mono 元信息、四格 stats、近 30 天双线 SVG、FAIL 模块前 10 横条 +「另有 N 个」、BC 表前 8 行）
- 顶栏换 `pa-ops-toolbar`：左「项目状态 / 根因分析」双 tab，右 Key 输入 + 查询 + 四个报表按钮
- 删掉模板里「2 秒后自动点生成」的 AUTOLOAD：它会让首屏卡在 `/api/project/load` 与「正在提交任务…」，并把 `state.loading` 锁死导致用户点查询无响应
- 健康分色阶由 `>=80/>=60` 改为 `>=75 good / >=45 warn / <45 danger`，46 分的 Atlas 不再误标红
- 趋势图网格 `rgba(238,240,245,.10)`、画布 220px；模块条 3px → 6px，轨道 `.06`
- `#paEmptyPicks` 隐藏；`state.userRequested` 守卫 `applySnapshot`

**C. `/ai-agent`：欢迎页换「左文案 + 右真实快照」**

- 整篇重写 `static/css/agent.css`：Ink 变量 `--ag-*`；侧栏 264px、去 `backdrop-filter`；`new-chat-btn` 34px 中性按钮；多 Agent 行 34px、圆点 6px；`#toolsList` 由 16 个药丸改成 2 列 mono 11px 文本；顶栏 56px；输入区 12px 圆角卡片 + 34px 米白发送键
- 新建 `static/js/page/agent_live.js`：`/api/project/overview` → `#agLiveList` 7 行 + `#agLiveStamp`
- `.ag-intro` `minmax(0,1fr) 384px` + `align-items:center` + `min-height:calc(100vh - 216px)`，首屏垂直居中，消掉中段死空带
- 输入框 `min-height:48px`、`align-items:center`；占位文案由「输入任务需求，或用 @ 提及Agent（如：@CR分析专家 分析趋势）...」缩为「输入任务，或用 @ 指定专家」，不再与「上传图片」叠压
- `loadTools()` 工具名空格换 `_`

**D. `/multi-monitor`：删假数据，首屏改 7 行快照对比表**

- 删写死铃铛 badge「3」、写死头像「王」、无 handler 的假搜索框；`renderStats` 内 `↓ 较昨日下降 2%` / `↑12%` 等假趋势连同 `trendHtml` 分支一并删除
- 新增 `<section class="mm-live" id="mmLive">`：7 列（项目 / CR 总数 / 未解决 / 未解决 BC / FAIL 模块 / 解决率 / 健康度），`#mmLiveBody` 由 `static/js/page/mm_live.js` 填真实行；行点击回填 Key；`#mmLiveReload` 重读
- 新建 `static/css/mm.css`：`.mm-page` 1440 上限、`.mm-header` 26px/500 标题、`.mm-live` 14px 面板、`.mm-live-row` 44px、解决率细条、健康度 `.danger/.warn/.good`、`#mmLoadBtn` 米白主键、2px 进度线；≤960px 收 3 列
- 删重复页名：原 `.mm-topbar` 里的「多项目监控」与导航栏重复，整块下线，页头改为「七个项目，一张表看完」
- 模板内联样式用 `html body div.mm-page …` 压住了本文件，末尾补一段同等/更高特异性覆盖，并给行高与标题字重加 `!important`

**实测**（`_p4_one.py`，1440×900 + 390×844）

- `/project-assistant`：`docH 1699 / docW 1440`、H1「Harmony」`30px/500 @ (332,193)`、首屏无进度线；390 `docH 1960 / docW 390`
- `/ai-agent`：`docH 900 / docW 1440`、H1 `32px/500 @ (292,340)`（居中前为 110）、`blur 1 / grad 0 / bold 0`；390 `docH 844 / docW 390`、H1 `24px @ (16,106)`
- `/multi-monitor`：`docH 973 / docW 1440`、H1 `26px/500 @ (56,121)`、`.mm-live` `bg rgb(18,21,30) / border .10 / radius 14`、行高 `44px`；390 `docH 844 / docW 390`
- `_jinja_check.py`：`templates 51 bad 0`

**收尾（同一轮追加）：四项遗留清零**

- 三页 `401`：`static/js/v5-sync.js` 加三层守卫——`O()` 在 `window._USER_PREFIX === ""`（明确未登录）时直接 `return` 并 `enabled=false`；`p()` 在 `h()` 之后二次检查 `r.enabled`；`S()` 改为 `if(!r.enabled||!r.online) return true`。`/ai-agent` 的第二次 401 来自 `/api/ai/agent/history`，`<body>` 首行注入 `window.__AG_SIGNED_IN`，`loadHistory()` 未登录直接返回。复测三页 `httpErr 0`
- 玻璃模糊：`theme.css` 导航栏 `rgba(26,29,36,.92)+blur(24px)` 改 `#0b0d14` 实底 + 发丝线；头像紫底改 `#1a1e28`；同步面板 / 搜索弹窗 / 用户弹窗去 blur 改 `#11141c`。`_navbar.html` 同款规则同步，并把 `body [class*="toast"]` 的 `blur(20px)` 去掉——`/multi-monitor` 最后 1 处 blur 就来自这条通配规则覆盖 `.mm-toast`
- 700 字重：`mm.css` 末尾追加 `html body div.mm-page b, strong { font-weight: 500 !important }`
- `/ai-agent` 侧栏：5 条 `.agent-status-item` 删掉「等待任务 / 空闲」文本，只留头像字 + 名称 + 8px 中性点；`.active / .thinking` 去掉 `animation: pulse` 循环

复测（`_p4_clean.py`）：三页 `blur / grad / bold` 全部为空；`_p4_verify4.py`：PA `1719/1440`、MM `973/1440`、AG `900/1440`，`httpErr` 均为 `0`

- `/ai-agent` 侧栏另修两处上一轮遗留：`.history-list` 空时 `flex:0 0 auto`，不再撑出 310px 死空（多 Agent 区从 y 440 上移到 125）；侧栏改为纵向 flex + `overflow:hidden`，`.tools-panel` 改 `flex:0 1 auto`，17 个工具全部落在 368–640px 内，不再被切到视口外

**收尾（同一轮追加）**

- 静字号归集（`_p4_tiny.py`，遍历无子元素的可见文本节点并按 `fs<11` / `11≤fs<12` 分桶）：三页实际 `<11px` 为 **0**，11–11.9px 分别为 PA 17 / AG 42 / MM 11，全部是 mono 元信息——索引条目的项目名与快照时间、图表日期刻度、Agent 头像字与工具名、表头与坐标轴标签，符合 11px 下限口径，不再上调
- 唯一真正低于 11px 的是 `/ai-agent` 顶栏角色下拉按钮里的 `<span style="font-size:10px">▼</span>`，替换为同尺寸 12px 内联 SVG chevron（`stroke-width:1.5`、`opacity:.6`），与全站单一线形图标口径一致
- `/multi-monitor` 剩余 11.5px 三处提到 12px：`.mm-live-head em`、`.mm-live-row.is-head div`、`.mm-memory-add / .mm-memory-clear`；`ai-footer-hint` 11px 属全站 AI 抽屉的免责提示，未动
- 静态资源版本号统一：`multi_monitor.html` 的 `mm.css / mm_live.js` 与 `agent_chat.html` 的 `agent.css / agent_live.js` 由硬编码 `?v=dev-1793945289` 改为 `?v={{ STATIC_VERSION }}`，与 `project_assistant.html` 一致；实测三页渲染为同一 `dev-1793950827`，随重启自动更新，旧样式表缓存问题消除
- 复测：三页 `<11px` 全为 0；`_p4_verify4.py` PA `1719/1440`、MM `973/1440`、AG `900/1440`，`httpErr` 均为 `0`

**收尾（同一轮追加）：`/multi-monitor` 顶部导航压静 + 小屏修正**

原状态是两套标题并存：右上 8 个带 1px 边框的功能方块 + 登录，紧挨页面自己的 26px 标题。导航改成一条安静的行：

- `<body>` 加 `mm-body` 标记，`mm.css` 末尾新增作用域块：导航高 48 / `#0b0d14` / 底部发丝线 `.06`；隐藏 `.pt-nav-title` 与 `.pt-nav-sep`（页名已由 `.mm-title` 承担，不再重复）；图标按钮与回首页 30×30、去边框、透明底、`#7a8296`，hover 才出 `rgba(238,240,245,.05)` 底与 `#eef0f5` 字；图标 16px 线形、右侧间距 4；登录去边框 13px `#a3a9b8`
- 导航 sticky 失效：`_navbar.html` 的 `html, body { overflow-x: hidden !important }` 让 `body` 成为滚动容器，`position: sticky` 相对 body 而非视口 → 加 `html:has(body.mm-body){overflow-x:hidden}` + `html body.mm-body{overflow:visible!important}`
- `.mm-header` 的 `margin-bottom / padding-bottom` 计算值为 0：根因是 `multi_monitor.html` L11 的 `* { margin:0 !important; padding:0 !important }` 全局通配重置（用 `target.matches(sel)` 遍历 `document.styleSheets` 才扫到）。改抬到 `html body div.mm-page .mm-header` + `!important`，分隔带 `rgba(238,240,245,.06)` 回归
- ≤960px 表格少隐藏一列：三列网格里塞了 项目 / CR 总数 / 未解决 / 健康度 四项，健康度折到第二行。补隐藏 `c2:nth-child(2)`，只留 项目 / 未解决 / 健康度
- ≤960px 内容宽被压到 278px：模板内联 `.mm-page` 的 56px 左右内边距带 `!important`，小屏不收敛。收到 16px 后搜索区恢复 358px，输入框由 32px 窄条变 316px 整行，两个按钮平分下一行
- ≤960px「本地快照」两字词被挤成上下两行 → `white-space: nowrap`
- ≤620px 导航右侧 8 个入口要 444px 必然溢出 → 只留回首页与账号

实测（`_p5_check3.py`）：MM `docH 969 / docW 1440`、`nav y=21 h=48 sticky`（滚动 200px 后 `y=0`）、`header y=125 h=73 pb=20 mb=20`、`#mmLive y=218`；390 `docH 913 / docW 390 / clientW 390`、`inputW 316`、`badge 单行`。PA `1719/1440`、AG `900/1440` 未受影响。`_jinja_check.py` `templates 51 bad 0`，`_ci_local.py` `ALL_PASS`

导航未滚动时仍有 `y=21` 的同色留白（公共导航在全站都存在，PA 同样 `y=21`），与页面背景同色、无边框，视觉无痕，本轮只记录不追改

**收尾（同一轮追加）：导航规则抽成公用 + 三页标题收一档 + 删掉重复输入**

这一轮先用 `_p6_audit.py` 对三页做只读度量，把"看着像问题"的逐条实测，再决定改哪些。落地的三条：

- **导航压静抽成公用块**：上一轮写在 `mm.css` 里的那套规则搬进 `templates/_navbar.html` 末尾新增的 `<style>`，作用域从 `body.mm-body` 改为 **`body.is-quiet-nav`**，只有显式打了这个标记的页面受影响，全站其余二十多个页面不变。`multi_monitor.html` 的 body 改为 `mm-body is-quiet-nav`（`mm-body` 保留，`mm.css` 的页面级规则还依赖它），`project_assistant.html` 的 body 改为 `is-quiet-nav`；`mm.css` 原块整段删除，只留一行注释指向新位置
  - 顺带补 `box-sizing: border-box`：同一套规则在 MM 量到 48、在 PA 量到 49（PA 没被模板的通配重置改成 border-box），补上后两页都是 48
  - PA 同样吃到 sticky 的修复：`body` 不再是滚动容器后，滚动 300px 时 `#ptNavBar` 的 `y` 由 21 落到 0
- **三页标题收一档**：MM `.mm-title` 26→28px（line-height 32→34，两处一起）、AG `.ag-copy .ag-h1` 32→30px（line-height 1.18→1.2）、PA `.ops-title` 30px 不动。现在是 28 / 30 / 30，页级标题不再是一个 26 一个 32
- **删掉 PA 重复的项目 Key 输入**：`project_assistant.html` 删掉 `ops-index-foot` 整块（`#paOpsKey` + `#paOpsGo`），`pa_ops.js` 末尾的 `DOMContentLoaded` 绑定整段换成注释。左下那个输入框和顶栏 `paProjectInput` + `paLoadBtn` 做的是同一件事，右侧详情本来就由左侧索引驱动
- **PA 趋势图例放大**：`.ops-keyline` 由 10×2px 改为 14×3px（圆角 1→2、右间距 6→7）。图例的全部作用就是区分"新增（灰）"与"解决（紫）"两条线，2px 高度下紫色在深底上读不出来，等于没有图例

审计里另外三条判定**不该改**，实测后撤回：

- **AG 多 Agent 圆点**（5 个同色 `rgba(238,240,245,.24)`）：`agent_chat.html` L1760 有 `dot.className = 'agent-status-dot ' + status`，`.active`（`#4cc38a`）与 `.thinking`（`#d9a05b`）是真实状态，审计只测到闲置态所以误判。这 5 个点正好是 direction 里的 signature，保留
- **AG 侧栏 17 个工具名**：`truncated: 0`，17 个名字完整可见，是真实能力清单而非截断缺陷。要不要收敛成更少是可读性取舍，不是错误
- **AG 首屏中部留白**：`.ag-copy` 与 `.ag-live` 的中心都在 y=422，是 split 版式里文字块对齐视觉块中心的正常结果，不是死空带

实测（`_p5_check3.py` / `_p6_sticky.py`）：MM `docH 969 / docW 1440`、`nav y=21 h=48 sticky`（滚动 200 后 `y=0`）、`header y=125 h=75`（标题 28px 撑高 2px）、`#mmLive y=220`；PA `docH 1714 / docW 1440`（原 1719）、`nav h=48`、滚动 300 后 `y=0`、`.ops-index` `sticky y=72`；AG `docH 900 / docW 1440`；MM 390 `docH 913 / docW 390`、`inputW 316`、`badgeH 17`。`_jinja_check.py` `templates 51 bad 0`，`_ci_local.py` `ALL_PASS`

### 十九轮：模块榜换成字符刻度条（unslop effects 落地）

`effects.md` 给字符点阵指定了「数据 / 监控」字符集 `. · : | + ▪`，但它的示例是拿一张图逐像素选字符——这套系统没有图可处理，硬贴就是新增装饰。改成把这个字符集当**刻度**用：PA 模块榜每行 `▪` 的个数直接等于该模块的未解决 BC 数，后面补淡色 `·` 到全场最大值 19。

- `static/js/page/pa_ops.js` `moduleBars()`：`ops-modbar`（按百分比给宽度的实心条）换成 `ops-moddots`，`▪` 计数即 `open_bc_count`，`·` 补足到 `max`
- `static/css/ops.css`：新增 `.ops-moddots`（mono 11px、字距 1.5px、`#cfd4de`；`·` 用 16% 淡色作刻度背景），删除 `.ops-modbar` / `.ops-modbar > i` 两条规则；620px 以下降到 9px、字距 0
- 结果：`Apps - Companion - Pin` 19 个方块、`FW-BT` 16 个、`FW-AI` 14 个，可以直接数，不必再读百分比

实测（`_p7_shot.py`）：桌面 11px / 字距 1.5px、模块榜 10 行；390 下 9px / 字距 0、列宽 108px 完整显示不截断。`_ci_local.py` `ALL_PASS`

### 定时计划删不掉（运行时数据被版本控制还原 + 静默失败）

反馈：页面上删定时计划，删完又回来。排查结论——删除接口本身正常（临时任务建→删→连拉三次都不复活），真正的原因是 `data/scheduler/tasks.json` 被 git 跟踪，而提交流程里有 `git checkout -- data/scheduler/tasks.json`，每次提交都把文件还原成仓库快照，删掉的任务随之复活。`.gitignore` 此前只忽略了同目录的 `logs.json`，漏了 `tasks.json` 与 `idempotency.json`。

- `.gitignore`：补 `/data/scheduler/tasks.json`、`/data/scheduler/idempotency.json`，与已有的 `/data/scheduler/logs.json` 归到同一段「运行态与内部数据」
- `git rm --cached data/scheduler/tasks.json`：运行时数据移出版本控制，磁盘文件保留；另存 `data/scheduler/tasks.example.json` 作部署模板（剥掉 `last_run`/`run_count`/`success_count`/`fail_count`/`consecutive_fail_count`/`last_success_at`/`last_product_at`/`snapshot_age_hours`/`last_error` 等运行态字段，收件邮箱换 `you@example.com`）
- `services/scheduler.py` `delete_task()`：id 不存在时返回 `False`，不再无条件返回成功
- `routes/scheduler.py`：id 不存在返回 `404`，异常返回 `500`（原来一律 `200`，前端无从判断）
- `templates/scheduler.html` `deleteTask()`：校验 `res.ok` 与 `body.status`，失败时 `alert` 出具体原因，不再静默刷新

实测：`DELETE /tasks/task_not_exist_0000000000` → `404 {'status':'error','error':'任务不存在或已被删除'}`；建 `__verify_del__` → 删除 `200` → 连续拉取 3 次均不含该任务；5 条真实任务（EKSANTOS日报/周报、Santos CR状态同步/模块状态/CR数据更新）完好；页面点删除端到端通过（卡片 1→0、总数回到 5）。`_ci_local.py` `ALL_PASS`

### 点「立即执行」收不到日报（执行成功但没回音 + 串行写坏任务文件）

反馈：`/scheduler` 页点「立即执行」，没有收到日报。排查后确认**不是没执行**——`logs.json` 首条记录显示 21:06:39 触发、21:16:34 完成、`email_sent: true`，邮件确实交给 SMTP 了；第二次点击被 20 小时幂等键挡掉（`email_deduped: true`，键 `daily_report:EKSANTOS:email:2026-11-08`）。真正的问题是三件事叠加：

1. **一次执行要 10 分钟，前端只回一句"已触发"**：`run_task_now()` 是 fire-and-forget，起线程后立刻返回。日报分支先 `_ensure_fresh_snapshot()` 拉 eDart 全量（1 万条 CR），再生成报告、发邮件，页面上没有任何进展反馈，用户体感就是"没反应"。
2. **拉数据会超时并被并发放大**：`edart_config.json` 里没有 `timeout` 字段，实际用代码默认 **120s** 配 8 次重试。全量分页单页响应大，120s 不够；同一时刻日报与「Santos CR数据更新」各起线程拉同一个项目，互相拖到双双 `ReadTimeout`（21:17 那次 3 次尝试全失败）。
3. **`tasks.json` 被并发写成交错残片**：`_save_tasks` / `_save_log` 是 `open(path,'w')` 后直接 `json.dump`，调度器线程与 HTTP 线程同时写会写出 `[...] {...}` 这种既不是数组也不是对象的文件；下一次 `json.load` 抛异常、`_load_tasks` 吞掉异常返回空列表，任务就从界面上整片消失。

修复：

- `services/scheduler.py` `_ensure_fresh_snapshot()` 返回四元组 `(snap, state, age, error)`，`degraded` 时带上真实异常文本；日报/周报分支写 `snapshot_error`，message 改为「⚠️ 数据刷新失败（原因前 80 字），使用 N.Nh 前的旧快照」——原来只写"刷新失败"，日志里查不到原因
- `services/scheduler.py` 新增 `_running_lock` / `_running_tasks`：`_execute_task` 改为加锁占位的包装（原函数体更名 `_execute_task_unlocked`，并保留返回值），同一任务重复触发直接跳过；`run_task_now()` 执行前查集合，忙时返回「该任务正在执行中，请等本次完成后再看结果」
- `services/scheduler.py` 新增 `_FILE_LOCK`（RLock）与 `_atomic_write_json()`：`_save_tasks` / `_save_log` 改为先写同目录 `.tmp` 再 `os.replace` 原子换入；`create_task` / `update_task` / `delete_task` / 调度器推进 `next_run` / 执行完更新统计，五处"读-改-写"整段持锁
- `services/jira_client.py` `DEFAULT_CONFIG` 补 `timeout=240`、`max_retries=4`、`min_interval=1.0`（原来 120s×8，既频繁超时，又能把一次刷新拖到十几分钟）
- `routes/scheduler.py`：`/tasks/<id>/run` 遇到「正在执行中」返回 `409 {'status':'busy'}`
- `templates/scheduler.html` `runTask()` 重写：按钮置灰显示「执行中」、`title` 提示 5–10 分钟；每 8s 轮询 `/logs?task_id=&limit=1`，用 `_tsNow()` 与 `started_at` 比对，命中后弹「执行完成/执行失败 + message」；最长 15 分钟；`finally` 恢复按钮文案并刷新列表；409 单独提示

实测：`pytest tests/test_scheduler_reliability.py` 23 条全过；8 线程 × 12 轮增删压力测试 0 写错 0 坏读，最终仍是 4 条真实任务；页面点「立即执行」→ 按钮「执行中」置灰 → 8s 后弹「执行完成 / CR超时提醒：共49条」→ 按钮复原；连点两次第二次返回 `409 busy`；快照已于 21:29:42 刷新成功（`total 10163`）

遗留：邮件由 QQ 个人邮箱 `smtp.qq.com` / `3906818942@qq.com` 发往用户的企业邮箱（收件地址已脱敏），SMTP 接受成功不等于进收件箱，企业网关拦截/延迟投递未验证（无收件箱访问能力）。同一天再次手动触发会被 20 小时幂等键挡掉、不再重发，手动触发是否绕过 dedupe 属产品口径，未定。

### 二十轮：知识库改成两栏外壳，空态换成真实库构成

审计结论：`/knowledge-base` 的问题在**布局**，不在配色。`.kb-fullpage` 用 `max-width:900px; margin:0 auto` 把整个应用缩成居中的窄列，400px 抽屉只在 `openDrawer()` 时浮在主区上面——1440 下主区只剩 900、右栏直接叠压；中间的 `.kb-empty` 是一个 56px 线框气泡加两行字，却占掉 712px 高的滚动区。

- `templates/knowledge_base.html`：删掉两层 `<style>`（浅色玻璃主题 + 只补 7 个选择器的深色补丁）合并成单层 Ink 令牌样式；`.kb-fullpage` 整段换成 `.kb-shell` 两栏——左侧问答台 `flex:1`，右侧常驻 340px 文档库（`border-left` 发丝线），不再用浮动抽屉压主区；899px 以下右栏改回 `position:fixed` 抽屉 + 遮罩，宽屏在 `loadDocs()` 之后直接 `classList.add('open')`
- 清掉审计出的全部 slop：`body` 紫→粉→米三色 `linear-gradient`、`h1 font-weight:700`、全 pill 圆角 + `backdrop-filter:blur(12px)`、hover `translateY(-1px)`、输入框白 .5 加 `blur(20px)`、抽屉白 .7 加 `blur(30px)`、麦克风红底 `pulse` 循环、`@keyframes kb-blink` 光标、六色马卡龙文档图标底（`renderDocs` 的 `colors` 表）、7 个分类共用同一个文件 SVG 的 `icons` 表、历史弹窗整块 `#fff`、消息气泡里的通配 `* { color: … !important }`。实测 `blurAny false`
- 空态从「假设库里是空的」改成**真实库构成**：新增 `renderInventory()` 把 `/api/documents` 的真实结果算成 `28 篇文档 · 1,614 个片段`，再按分类降序画出 10 格刻度（项目计划 10 / 项目状态 7 / 其他 5 / CR数据 3 / 技术文档 2 / SOP操作指南 1）。沿用十九轮 PA 模块榜的刻度签名，但把字符改成 4px 竖条——12px 下 `▪` 与 `·` 的实际渲染分辨不出
- 刻度按**当前最大分类归一化**：`max` 由依赖降序排序的 `rows[0][1]` 改为 `reduce` 显式取最大值，`on = max(1, round(n / max * 10))`——最多的一类永远满 10 格，其余按比例。当前真实数据最大类别恰好 10 篇，与「1 篇 1 格」结果相同；用 37 / 18 / 2 的伪造集实测渲染为 10 / 5 / 1 格
- 对话态三处修复：`.kb-chat > .kb-msg` 在纵向 flex 里被 `margin:0 auto` 压成 shrink-to-fit，用户气泡只剩 198px、问题折两行，补 `width:100%`；`createStreamBubble` 的 `.kb-loading-*` 整套样式在重写时漏搬，进度区只剩裸 block（「正在分析上下」逐字折行），按 Ink 重写为一行状态 + 横排三步，并删掉那条假进度条；`renderMD` 的行首锚点被后端 `\r\n` 顶掉，`- ` 项目符号原样漏在正文里，改为先归一行尾、允许前导空白，连续空行压到两个
- 回答里的浅色残渣收口：`[来源N]` 标签从 `#f5f5f5` 白底改成 Ink 半透明底；参考来源的 `⬇ 下载` 蓝色药丸（`#3b82f6` / `#eff6ff` / `#bfdbfe`）改成无底色下划线链接，并从块外移进列表行内（原来逐个掉到下一行）

实测（`_kb_chat.py` / `_kb_chat2.py` / `_kb_chat3.py`）：1440 下 `.kb-msg` 760、用户气泡一行 198、加载态气泡 354 且三步横排 320×20、真实回答 `• [CR单号] …` 列表成立、参考来源三条各一行；390 下 `docW 390` 无横向溢出、加载态气泡 320 单行。`pageerror` 为空
- 文档行：54.25px 玻璃卡 → 44px 中性行（22px 线框图标无底色、13px 标题、等宽 `分类 · N 片段`），`历史/删除` 默认 `opacity:0`，`itemBg` 透明
- 顶栏：全 pill 药丸 → 30px 发丝线按钮，主按钮米白底深字，`清缓存/重建索引` 走 `kb-btn-quiet`，中间加 1px×16px 竖分割，右侧补一个 `文档库` 开关；窄屏下 title 单行、actions 横向滚动、quiet 组收起
- `templates/_navbar.html`：全局容器宽度重置规则里删掉 `body .kb-main`——它带 `padding-left/right:12px !important`，把本页的 24px 内边距压成 12px
- `static/css/mobile.css` 的 `[data-theme="dark"] button { color: inherit }` 带属性选择器（0,1,1），压过 `.kb-btn` / `.kb-send`（0,1,0），把发送按钮文字色继承成与背景同色（`#eef0f5` 底 + `#eef0f5` 字）。把按钮规则作用域到 `.kb-shell` 下（0,2,0）修掉，**没有用 `!important`**

实测（`_kb_after.py` / `_kb_diag2.py` / `_kb_sendcolor.py` / `_kb_smoke.py`）：1440 下 `mainW 1100 / sideW 340` 并排、`itemH 44`、`iconBg rgba(0,0,0,0)`、`blurAny false`、`docCount 28`、`sideCount "28 篇"`、`mainPad 0px 24px`、`sendColor rgb(11,13,20)`、`histOpacity 0`；390 下 `sideOpen false`、`mainW 390`、标题单行不折。功能冒烟：抽屉关→开重载 28 条、搜索 `20 条结果` 底色 `rgb(17,20,28)`、示例按钮填充正常、`ERRORS []`。`_jinja_check.py` `templates 51 bad 0`，`_ci_local.py` `ALL_PASS`

## v10.0.0 — 2026-11-05

### 阶段十：可信交付（数据契约 / 无人值守 / 证据链 / 工程基线）

#### P1 数据契约与产物校验
- 新增 `services/snapshot_contract.py`：快照结构检查、勾稽检查、文档与报告断言入口
- 快照唯一落盘入口 `_save_snapshot` 接入契约校验，不合格直接 `ContractError` 拒绝落盘
- 知识库 `add_document` 改为写后回读校验，不一致回滚到覆盖前内容
- 日报/周报生成后跑六段式结构断言（含表格分隔行、无 `None` 单元格）

#### P2 无人值守可靠性
- 新增 `services/scheduler_reliability.py`：失败分类（fatal / retryable）、指数退避重试（最多 3 次尝试）、幂等键、失败告警
- 任务执行落 `attempts` / `retry_history` / `alert_channels`，重试耗尽后飞书+邮件各告警一次
- 新增 `GET /api/scheduler/health` 与页面"任务健康看板"（成功率、连续失败、最近产物、下次执行、快照年龄）
- 数据新鲜度门禁：`fresh / refreshed / degraded` 三态，超 26h 先刷新、失败则降级并在正文标注数据时间
- 保留 `CATCHUP_GRACE_SECONDS=180` 宽限窗口，重启不补发历史任务

#### P3 证据链与可追溯
- 新增 `services/health_score.py`：健康度单一实现，状态同步与页面共用同一口径
- 新增 `services/kb_citation.py`：知识库问答强制附"引用来源"（文档标题 + 数据时间 + 可点回 `doc_id`），依据不足明确拒答；拒答识别从 4 个固定短语扩到 11 个标记
- 新增 `services/agent_trace.py`：工具名 / 入参摘要 / 出参摘要 / 耗时 / 成败 / 错误摘要写入 `agent_execution_steps.trace`，导出时渲染为"调用留痕"行；敏感值脱敏
- 新增 `services/snapshot_history.py`：每日快照归档到 `data/project_cache/history/<KEY>/<YYYY-MM-DD>.json`，保留 30 天，支持与上周同日对比
- 新增三个接口：`GET /api/project/history`、`/api/project/history/day`、`/api/project/history/compare`（参数 `project_key`，`day` 可选）
- 项目状态文档头部固定携带数据时间与判定口径；日报/周报抬头带快照时间戳

#### P4 工程基线
- 新增 `pytest.ini` 与回归集 90 条：契约 22、调度可靠性 23、证据链/版本 45
- 新增 `.github/workflows/ci.yml`（lint + test）与 `deploy-railway.yml`（测试通过才部署）
- 新增 `version.py` 作为版本单一来源，页面/邮件/日志统一读 `version_label()`
- `services/project_assistant.py` 按域拆分：`pa_snapshot` / `pa_report` / `pa_alert` / `pa_common` / `pa_config`，主模块 3044 → 1503 行，路由层调用方式不变，拆分前后 6 份报告逐字节一致
- `routes/analysis.py` 按域拆分：2361 行 → 54 行入口 + `analysis_common`（共享头与 11 个模块级辅助函数）+ `analysis_test_report`(7 路由) / `analysis_excel`(18) / `analysis_cr`(8) / `analysis_edart`(4)；endpoint 名不变，拆分前后路由表 38 条 rule+endpoint+methods 逐字节一致，`test_client` 抽样各域状态码均符合预期
- 新增 `scripts/scan_secrets.py` 与 `.githooks/pre-commit`：密钥/内部域名扫描 + 暂存 `.py` 语法检查，命中即阻断

#### 修复
- `db.agent_v2.update_step` 对 dict 形式的 `trace` 未做 JSON 编码，会抛 `sqlite3.ProgrammingError`，已修
- `kb_citation.is_insufficient` 漏判"知识库中没有…，无法提供"类软拒答，导致引用块被挂在拒答上，已修
- `kb_citation.is_insufficient` 改为只看开头两句：正文小节的"暂无数据/变化趋势没有足够依据"属局部免责，此前会误判整篇有效回答为拒答（抽样中 EKSANTOS Blocker 问答被误判、引用被清空），已修
- `kb_citation.build_citations` 只读嵌套 `metadata`，在线检索返回的是扁平字段（`title`/`doc_id`/`category`），导致 `citations` 恒为空，已改为两种结构都兼容
- 知识库答案缓存命中时只回 `answer`/`contexts`，丢掉 `citations`/`insufficient`，造成"答案里有引用块、接口字段为空"，已修
- `pa_alert` 老化预警依赖的 `analyze_issue_aging` 在全仓库不存在，改为缺失时静默跳过该分支，其余预警照常

### v10.0.0 收尾（2026-11-05 晚）

#### 修复
- 知识库检索排序偏向旧文档：问题"EKSANTOS 未解决 Blocker 有多少"曾答 8（引用"Santos的状态"），与当日快照 16 不一致。`query()` 增加数据新鲜度处理——48h 内数据的文档进入 boosted 池（2.2 分），超过 168h 的降权 0.35；同时把项目范围过滤提前到排序前，避免其它项目的当日快照占满 top_k。复验：引用第 1 条为"项目状态 - Santos（EKSANTOS）· 2026-11-05 18:23"，答案 16
- 回答口径新增两条强制规则：`15 时效优先`（冲突时以数据时间最新来源为准，旧值标注历史）、`16 严重度口径不许混用`（"未解决 BC（Blocker+Critical）"是合计口径，问 Blocker 只取"未解决 Blocker"行）。修复同日问答把 83（BC 合计）当成 Blocker 数
- `analyze_issue_aging` 由"缺失 + 静默跳过"改为真实实现（`services/pa_snapshot.py`）：复用快照 CSV，按创建日期统计未解决 CR 的 7/14/30 天分桶，返回 `aging_*_days` 的 count 与 TOP5 明细，按 `csv_file_id` 缓存 1h；`services/project_assistant.py` 重新导出，`routes/project_assistant.py:549` 的 `pa.analyze_issue_aging` 与 `pa_alert` 的老化预警同时生效。实测 `POST /api/project/aging-analysis`（EKSANTOS）：total 10134、unresolved 418、>7d 368、>14d 285、>30d 176
- CI 版本单一来源门禁误报：原规则把模板注释里的历史 `v8.0/v2.1` 与文档中的"10.0 路线图"一起判为硬编码。改为只校验"版本常量不得在 `version.py` 之外重复定义"+"模板非注释行不得硬编码当前版本号"，四条门禁本地复刻全绿（compileall / version / secrets / pytest）
- `weekly_report` 任务 `task_1790671263487`（EKSANTOS每周周报）此前 `enabled=false` 已停跑，经 `POST /api/scheduler/tasks/<id>/toggle` 恢复启用，下次执行 2026-11-06 18:00

#### 技术统计
- 改动文件：`services/ai/knowledge_base.py`（`_context_epoch` + 时效 boost + 规则 15/16）、`services/pa_snapshot.py`（`analyze_issue_aging` 及配套）、`services/project_assistant.py`（导出）、`.github/workflows/ci.yml`（版本门禁口径）

### v10.0.0 收尾（第二轮，同日）

#### 修复
- `generate_weekly_report` 结尾重复定义 `snap_data_time`（与抬头同一取值），删除重复赋值
- `tests/test_scheduler_reliability.py` 新鲜度用例改为 `with _snapshot_patch(...)` 上下文管理，用例结束还原 `load_snapshot / snapshot_age_hours / build_project_snapshot`，不再依赖执行顺序；真实快照引用改为导入时捕获的 `_ORIG_LOAD_SNAPSHOT`，不再写在文件末尾
- 新增 `tests/test_aging_analysis.py`（4 条）：空 key、无快照、缺 CSV 三条错误分支 + 7/14/30 天分桶与 1 小时缓存的成功路径
- 新增 `tests/test_report_render.py`（2 条）：日报/周报 markdown 经 python-markdown（邮件同款渲染器）必须产出 `<table>`，并校验表格前有空行、表头未缩进（历史上表格退化成管道符文本的坑）
- 新增 `requirements-dev.txt`（`-r requirements.txt` + `pytest==9.2.0`），CI 两个 job 统一改用该文件安装，去掉单独的 `pip install pytest`

#### 技术统计
- 回归集 90 → **96 条**，全绿；本地四门禁 `ALL_PASS`

### v10.0.0 收尾（第三轮，同日）

#### 修复
- `query_unresolved_bc` / `query_module_status` 统计恒为 0：真实快照里严重度是 `blocker` / `critical`（早期按 `B` / `C` 短码匹配），模块判定是 `fail` 布尔（早期按 `status` 文本匹配）。新增 `_sev_key()` / `_module_failed()` 归一化，两种写法都兼容。真实会话复验：Blocker 16 / Critical 67 / 总数 83，FAIL 26 / PASS 72，与快照一致
- Agent 执行记录导出 Markdown 一直 500：接口调用 `agent_v2.get_execution_steps()`（不存在，实际是 `get_steps()`）；同时 `trace` 从库里取回是 JSON 字符串，`trace_line()` 按 dict 读会抛异常。改为先 `parse_trace()` 再做留痕行。实测执行 33 导出 200 / 6402 字节 / 3 条留痕，含工具名、OK、耗时、入参出参摘要
- 牛马笔记预览宽表格被挤在 720px 内：`.nb-preview-pane table` 改为块级 + 横向滚动，单元格不折行（实测 7 列日报表 scrollWidth 2572 / clientWidth 519，可横向滚动，表头与列宽正常）

#### 新增
- 知识库按日保留历史版本：覆盖写 `project_status_<KEY>` 之前，把上一版正文归档到 `data/kb_archive/<doc_id>/<YYYY-MM-DD>.md`（同日多次同步只留一份），保留 90 天自动清理；`list_archived()` 供回溯。归档落纯文本，不进向量库，不影响检索排序
- `tests/test_kb_archive.py`（5 条）、`tests/test_agent_tools_severity.py`（5 条）

#### 工程
- 根目录 46 个 `_*.py` 临时脚本移入 `scratch/` 并加入 `.gitignore`；远程 `codex/test-report-pdf-format`（内容已被 v10.0 取代）打 `archive/test-report-pdf-format-20260813` tag 后删除分支；git 代理写入仓库级 local 配置，命令不再需要 `-c http.proxy=...`

### v10.0.0 收尾（第四轮，同日）

#### 修复
- 全局异常处理把 404/405 吞成 500：`handle_exception` 对 `HTTPException` 一律返回"服务器内部错误"。改为保留原状态码，`/api/*` 与 JSON 偏好返回 JSON，其余返回极简 HTML 404 页。实测 `/api/nope-xyz` → 404 `{"error":"请求的资源不存在"}`（中文文案），`POST /api/ai/agent/executions/33/export` → 405，未知页面 → 404 HTML
- DataSourceManager 单例初始化顺序错误：`__new__` 先 `_load()`、`__init__` 才建 `_sources`，启动必报 `加载数据源配置失败: 'DataSourceManager' object has no attribute '_sources'`，`data/data_sources.json` 里的配置从未加载进来；且 `__init__` 每次构造都会重置 `_sources`。改为 `__new__` 里先建容器再读盘、`__init__` 仅在缺失时初始化。实测启动后 `SOURCES={'ds_1790162693_0': '公司jira'} COUNT=1`，与配置文件一致
- 导出 Markdown 的创建时间是裸 epoch（`1793887063.3651083`）：新增 `_format_ts()`，输出 `2026-11-05 21:57`；字符串/空值原样保留
- 归档历史无入口：知识库文档行新增"历史"按钮与只读弹窗（日期列表 + 正文预览），后端补 `GET /knowledge-base/api/archive`（按 doc_id 列版本，可列全部有归档的文档）与 `GET /knowledge-base/api/archive/<doc_id>/<date>`（参数白名单 + 目录穿越校验 + 日历合法性）

#### 新增
- `tests/test_platform_hardening.py`（5 条）：404 语义、导出时间格式、数据源单例加载、归档列表/读取/非法参数

#### 已知问题（未在本轮处理）
- 启动日志出现 `注册插件路由失败 custom-dashboard: View function mapping is overwriting an existing endpoint function`，且"已加载 3 个插件"打印两次 —— 插件被重复注册，尚未定位到重复加载入口
- GitHub Actions 真实结果仍取不到：private 仓库匿名 API 404、无 `GITHUB_TOKEN` / `gh` CLI，MCP 只有 PR 级 `get_check_runs`（当前无 PR）；CI 结论以本地四门禁复刻为准

#### 技术统计
- 回归集 109 → **114 条**，全绿；本地四门禁 `ALL_PASS`


#### 技术统计
- 新增文件：`version.py`、`pytest.ini`、`services/{snapshot_contract,scheduler_reliability,health_score,kb_citation,agent_trace,snapshot_history,pa_snapshot,pa_report,pa_alert,pa_common,pa_config}.py`、`routes/{analysis_common,analysis_test_report,analysis_excel,analysis_cr,analysis_edart}.py`、`scripts/scan_secrets.py`、`.githooks/pre-commit`、`tests/*`、`.github/workflows/ci.yml`
- 版本号：9.x → 10.0.0

## v9.x — 历史版本（据 git 提交记录补记）

> 说明：v8.0.0 在仓库内无对应 CHANGELOG 段落，以下按提交信息汇总，不臆造细节。

- **v9.3.3** — 日报新增管理决策摘要（Decision Needed）小节
- **v9.3.2** — 修复 AI 回答状态显示为 New；收敛功能性问题关键词避免筛选为空；Key Issues 与功能性问题 TOP5 表格化；修复定时任务执行次数不更新、老化预警恒为 0
- **v9.3.1** — 修复竞品分析邮件内容为空
- **v9.3** — 新增定时任务系统、飞书机器人通知、5 种新任务类型、数据刷新
- **v9.1** — 项目状态自动同步知识库、牛马笔记排序优化、健康度详情弹窗
- **v9.0** — 健康度卡片圆形化、全局深色主题、导航栏贴顶、项目状态助手结构优化

## v7.0.0 — 2026-08-25

### 阶段七：体验深化与可访问性

#### 移动端体验优化
- 增强 mobile.css，新增 300+ 行移动端适配规则
- 图表容器自适应高度（桌面 420px → 平板 240px → 手机 200px）
- 表单多列布局在移动端自动变单列
- 固定宽度面板（历史记录、同步面板等）在移动端全宽显示
- 首页导航栏移动端适配：分类栏横向滚动、Logo文字隐藏、搜索框收缩
- 标签页/选项卡支持横向滚动，防止溢出
- 代码块/预格式化文本支持横向滚动
- 按钮组在移动端自动换行并等宽分布
- 上传区域内边距在移动端收紧
- 数据表格优化：首列固定支持、触摸滚动优化
- 侧边栏移动端抽屉式适配
- 步骤指示器横向滚动支持
- 触摸设备优化：移除 hover 残留、添加 active 缩放反馈
- 底部安全区域适配（iPhone 刘海/底部条）
- iOS 输入框聚焦防缩放（font-size: 16px）
- 甘特图/时间线横向滚动支持
- 知识图谱 Canvas 移动端高度适配
- 日志查看器移动端字体优化
- 统计卡片网格移动端两列/单列自适应
- 打印样式优化：隐藏导航栏

#### 数据可视化增强
- 通用图表库 chart-library.js 新增数据标签插件（不依赖外部库）
- 新增数字格式化工具：formatNumber（千分位）、formatCompact（万/亿缩写）
- 统一 tooltip 数字格式化，所有图表自动应用
- Y 轴刻度自动缩写（k/万/亿），大数据量更清晰
- data_viz 新增「显示数据标签」切换选项
- 图表配色统一黑色系强调色，符合设计规范

#### 工作流自动化修复
- 修复 pipeline.js 变量名错误：logData → logResult，导致周报日志分析汇总失效
- 修复 weekly_report.html JavaScript 语法错误：字符串未闭合，导致站会→周报数据流转完全失效
- 验证会议纪要→项目计划数据流转正常
- 验证站会助手→周报数据流转正常

#### 可访问性优化
- 新增跳过导航链接（Skip to content），键盘用户可快速到达主内容
- 导航栏添加 role="navigation" aria-label="主导航"
- 所有图标按钮添加 aria-label，SVG 添加 aria-hidden="true"
- 用户信息区域支持键盘操作（role="button" tabindex="0" Enter/Space 触发）
- 新增减少动画偏好支持（prefers-reduced-motion），尊重用户系统设置
- 焦点状态样式已存在并统一：2px 实线轮廓 + 偏移

#### 技术统计
- 修改文件：8 个（1 app.py + 1 CHANGELOG + 2 模板 + 4 CSS/JS）
- 新增代码：约 500 行
- 版本号：6.0.0 → 7.0.0

## v6.0.0 — 2026-08-25

### 阶段六：最终打磨与发布

#### UI/UX 统一
- 为全部 18 个工具页面补全导航栏标题（nav_title），导航栏不再空白
- 全站清除紫色/靛色主题残留，统一为黑色系强调色（符合黑色按钮白字规范）
- 移除所有装饰性玻璃拟态效果：theme.css 的 .tb-header / .tb-nav-bar、mobile.css 导航栏、excel_analysis.css / md2pdf.css / de-ai.css 的 header
- 上传进度条紫蓝渐变改为纯黑色
- test_report.css 独立紫/靛主题整体改为黑色系
- 修复首页 JS 动态生成卡片的硬编码白色背景，改用 CSS 变量自动适配暗黑模式

#### Bug 修复与验证
- 验证 localStorage 数据隔离：所有 key 均带 `u{user_id}_` 前缀，无遗漏
- 验证暗黑模式覆盖：14 个 CSS 文件完整覆盖 [data-theme="dark"]，暗色模式链接色调整为蓝色以提升可读性
- 修复 ux-enhancements.css 中 toast 默认边框色和拖拽高亮色的紫色残留

#### 技术统计
- 修改文件：12 个（1 路由 + 1 模板 + 9 CSS + 1 app.py）
- 版本号：5.4.0 → 6.0.0

## v5.3.0 — 2026-08-21

### 迭代3：移动端 + 协作

#### 移动端响应式适配
- 新增统一 Apple 风格导航栏（`_navbar.html`），应用到全部 21 个页面
- 新增 `mobile.css`，覆盖 768px / 480px / 360px 三档断点
- 导航栏支持：主题切换（明/暗/跟随系统）、用户信息、设置入口、登录入口
- 移动端优化：触摸区域 ≥44px、iOS 防缩放、表格横向滚动、模态框全宽、安全区域适配
- 横屏适配、超小屏（≤360px）适配、减少动画无障碍支持

#### 协作功能
- 共享工作空间：8位分享码、权限设置（查看/编辑）、7天过期、成员管理
- 评论系统：实时评论、Ctrl+Enter 快捷发送、评论删除权限控制
- 实时同步：5秒轮询机制，新评论和成员变化实时更新
- 分享面板：一键创建分享链接、复制链接、权限选择
- 评论侧边栏：滑入式面板、在线协作者列表、成员角色标识
- 自动注入：所有工具页面自动添加「分享」按钮，无需手动配置
- 数据库新增 3 张表：`shared_workspaces` / `workspace_comments` / `workspace_members`
- 12 个 API 端点：创建/获取/加入/更新/删除工作空间、评论 CRUD、轮询同步
- 共享页面 `/share/<code>` 支持匿名访问

### 迭代4：打磨 + 上线

#### UI/UX 打磨
- 新增 `polish.css`：自定义滚动条、文本选区、平滑滚动、焦点状态
- 页面入场动画（fade-in-up）、卡片交错动画
- 按钮按下反馈（scale 0.97）、链接预取、骨架屏加载动画
- 工具类：flex 布局、间距、文字截断（1/2/3行）、文字样式
- 打印样式优化、高对比度模式支持、减少动画偏好支持
- 首页保留原有导航，其他页面统一使用新导航栏

#### 性能优化
- 新增 `performance.js`：图片懒加载（IntersectionObserver）、链接预取（悬停150ms）
- 滚动事件 rAF 节流、全局防抖/节流工具函数
- 服务端：HTML 页面 60s 短缓存、静态资源缓存策略优化
- 安全头：新增 `Permissions-Policy`、`X-Content-Type-Options`、HSTS 等

#### Bug 修复
- `/share/` 路径加入公开访问列表，共享链接无需登录即可查看
- 分享按钮注入增强：支持 10 种选择器兜底，无 header 时创建浮动按钮
- 模板语法全部通过 Jinja2 编译验证（23 个模板）
- 所有路由注册验证通过（11 个协作路由）

### 技术统计
- 新增文件：8 个（2 模板 + 1 蓝图 + 2 CSS + 2 JS + 1 变更日志）
- 修改文件：23 个（21 模板 + app.py + db.py）
- 新增代码：约 3500 行
- 数据库表：新增 3 张
- API 端点：新增 12 个
