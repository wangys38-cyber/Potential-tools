# v10.7.1 — 日报排版（字体阶 / 间距 / 段落 / 表格）

## 背景

日报正文的结构已经稳定（V10.6 / V10.7 修完口径），但牛马笔记与邮件共用的是
一套很旧的排版：正文 14px、标题只有 24/19/16px、段落 `0.8em` 上下边距、
表格被 `white-space:nowrap` 锁成横向溢出，读起来像把 Markdown 直接倒进页面。

这一版只改渲染层，不动报告口径与正文生成逻辑。

## 改动

1. **牛马笔记 `static/noteNB/v6-premium.css`**
   在原有两行长 CSS 之后追加「报告排版覆盖」段：
   - 正文 15px / 行高 1.75，页边距 `32px 40px 56px`，正文列宽 820px；
   - 字阶断开：报告首枚 `h2` 30px（当页面标题）、`h2` 22px、`h3` 19px、`h4` 15px；
     标题统一 600 字重，`h1`/首枚 `h2` 带 1px 分隔线；
   - 段落 `margin:0 0 12px`、列表 `li` 6px、`hr` `24px 0 20px`，去掉原来 `0.8em` 的松散节奏；
   - 表格恢复 `display:table`、`width:100%`、13px / 1.55、`tabular-nums`；
     `th` 不换行，`td` 允许 `overflow-wrap:break-word`，斑马纹 `#fbfbfd`；
   - 暗色与 `max-width:768px` 分支同步。
2. **邮件外框 `services/scheduler.py`**
   去掉 `#8B5CF6 → #6366F1` 紫色渐变与紫色表头/左边框，改为 `#1d1d1f` 深色头 +
   白底正文卡；`report-content` 使用与笔记同一套字阶、表格密度和斑马纹。

## 实测

- `.nb-preview-pane`：`15px / 26.25px / 32px 40px 56px`；
- 首枚 `h2`：`30px / 39px / margin-bottom 18px / 1px` 分隔线；
- `h3`：`19px / 24.7px / margin 28px 0 12px`；
- 表头：`12.5px / 8px 10px / nowrap`；单元格：`13px / 8px 10px / normal`；
- 日报预览截图 `_typo_daily_top.png`、表格近景 `_typo_table.png` 已按暗色模式核对。

## 不做

- 不改日报/周报正文语言（英文日报 + 中文周报仍是现状，等拍板）；
- 不改 Markdown 生成器与报告字段；
- 邮件只做 HTML 外框排版，收信端实际渲染依赖客户端，未做真机收信截图。
