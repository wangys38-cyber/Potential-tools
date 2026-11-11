# -*- coding: utf-8 -*-
"""项目状态快照 / 知识库文档的数据契约（10.0 · P1）。

为什么需要这一层：
    2026-11 发现「项目状态」知识库文档长期把 FAIL 模块、PASS 模块、Blocker 数量、
    严重程度全部算成 0，而整条链路一路返回成功。根因是格式化层读的是快照里
    不存在的字段（`status` / `name` / `severity` / `key`），缺失值被当成空，
    再被格式化成 0 与空单元格——错误没有消失，只是变得安静。

    契约层把这种失败提前：
        结构不对 → 立刻抛 ContractError，而不是安静地算出 0。

三个入口：
    assert_snapshot(snap)                 快照落盘前
    assert_kb_doc(markdown, snap, score)  文档写库前
    assert_stored_text(text, snap, score) 写库后回读
"""

import re

DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$')
STAT_KEYS = ('total', 'unresolved', 'bc_unresolved', 'modules', 'fail', 'pass')


class ContractError(ValueError):
    """契约不满足。errors 逐条可读，便于日志直接定位到字段。"""

    def __init__(self, target, errors):
        self.target = target
        self.errors = list(errors or [])
        msg = '%s 契约校验失败（%d 项）：%s' % (
            target, len(self.errors), '；'.join(self.errors[:8]))
        super(ContractError, self).__init__(msg)


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _text(v):
    return str(v if v is not None else '').strip()


def structure_errors(snap):
    """只做逐字段的类型/存在性检查，不涉及字段之间的勾稽关系。"""
    errors = []
    if not isinstance(snap, dict):
        return ['快照类型应为 dict，实际为 %s' % type(snap).__name__]

    if not _text(snap.get('project_key')):
        errors.append('project_key 缺失或为空')
    if not _text(snap.get('project_name')):
        errors.append('project_name 缺失或为空（文档标题会退化成 KEY）')

    gen = snap.get('generated_at')
    if not isinstance(gen, str) or not DATE_RE.match(gen.strip()):
        errors.append('generated_at 应为 "YYYY-MM-DD HH:MM"，实际 %r' % (gen,))

    if not _is_num(snap.get('built_ts')):
        errors.append('built_ts 缺失或不是数字')

    total = snap.get('total')
    if not _is_int(total) or total < 0:
        errors.append('total 应为 >=0 的整数，实际 %r' % (total,))

    stats = snap.get('stats')
    if not isinstance(stats, dict):
        errors.append('stats 缺失或不是 dict')
        stats = {}
    for k in STAT_KEYS:
        v = stats.get(k)
        if not _is_int(v) or v < 0:
            errors.append('stats.%s 应为 >=0 的整数，实际 %r' % (k, v))

    modules = snap.get('modules')
    if not isinstance(modules, list):
        errors.append('modules 应为 list，实际 %s' % type(modules).__name__)
        modules = []
    for i, m in enumerate(modules):
        if not isinstance(m, dict):
            errors.append('modules[%d] 不是 dict' % i)
            continue
        if not _text(m.get('module')):
            errors.append('modules[%d].module 缺失（模块名为空会导致分组错乱）' % i)
        if not isinstance(m.get('fail'), bool):
            errors.append('modules[%d].fail 应为 bool，实际 %r' % (i, m.get('fail')))

    ubc = snap.get('unresolved_bc')
    if not isinstance(ubc, list):
        errors.append('unresolved_bc 应为 list，实际 %s' % type(ubc).__name__)
        ubc = []
    for i, it in enumerate(ubc):
        if not isinstance(it, dict):
            errors.append('unresolved_bc[%d] 不是 dict' % i)
            continue
        if not _text(it.get('id')):
            errors.append('unresolved_bc[%d].id 缺失（BC 清单无法溯源）' % i)
        if 'sev' not in it and 'sev_raw' not in it:
            errors.append('unresolved_bc[%d] 既无 sev 也无 sev_raw（严重度列会空白）' % i)

    return errors


def consistency_errors(snap):
    """字段之间的勾稽关系。只在结构检查通过后调用，避免重复报错。"""
    errors = []
    stats = snap.get('stats') or {}
    modules = snap.get('modules') or []
    ubc = snap.get('unresolved_bc') or []

    total = snap.get('total')
    if stats.get('total') != total:
        errors.append('stats.total(%r) 与快照 total(%r) 不一致' % (stats.get('total'), total))
    if stats.get('modules') != len(modules):
        errors.append('stats.modules(%r) 与实际 modules 数量(%d) 不一致'
                      % (stats.get('modules'), len(modules)))
    if stats.get('fail', 0) + stats.get('pass', 0) != stats.get('modules'):
        errors.append('stats.fail(%r) + stats.pass(%r) != stats.modules(%r)'
                      % (stats.get('fail'), stats.get('pass'), stats.get('modules')))

    actual_fail = sum(1 for m in modules if m.get('fail') is True)
    if actual_fail != stats.get('fail'):
        errors.append('标记 fail 的模块有 %d 个，但 stats.fail=%r'
                      % (actual_fail, stats.get('fail')))

    if stats.get('unresolved', 0) > stats.get('total', 0):
        errors.append('stats.unresolved(%r) 大于 stats.total(%r)'
                      % (stats.get('unresolved'), stats.get('total')))

    if stats.get('bc_unresolved', 0) > 0 and not ubc:
        errors.append('stats.bc_unresolved=%r 但 unresolved_bc 清单为空（BC 会显示成 0）'
                      % (stats.get('bc_unresolved'),))

    return errors


def snapshot_errors(snap):
    errors = structure_errors(snap)
    if not errors:
        errors.extend(consistency_errors(snap))
    return errors


def assert_snapshot(snap, target='项目快照'):
    errors = snapshot_errors(snap)
    if errors:
        raise ContractError(target, errors)


def _fail_pass_counts(snap):
    modules = snap.get('modules') or []
    fail_n = sum(1 for m in modules if m.get('fail') is True)
    return fail_n, len(modules) - fail_n


def kb_doc_errors(markdown, snap, score):
    """知识库文档入库前的结构断言：必需小节、关键数字、无 None 残留。"""
    errors = []
    md = markdown if isinstance(markdown, str) else ''
    if len(md) < 200:
        errors.append('文档过短（%d 字符），疑似生成失败' % len(md))

    stats = snap.get('stats') or {}
    total = snap.get('total')
    unresolved = stats.get('unresolved')
    bc = stats.get('bc_unresolved')
    fail_n, pass_n = _fail_pass_counts(snap)
    key = _text(snap.get('project_key'))
    name = _text(snap.get('project_name'))

    for section in ('## 一、核心指标', '## 二、健康度评分构成',
                    '## 三、模块状态', '## 四、未解决 BC 问题清单'):
        if section not in md:
            errors.append('缺少小节 %s' % section)

    if '# 项目状态 - %s（%s）' % (name, key) not in md:
        errors.append('标题行与快照不一致（期望 # 项目状态 - %s（%s））' % (name, key))

    if '健康度评分：** %s/100' % score not in md:
        errors.append('健康度评分未写入或与计算结果不一致（期望 %s/100）' % score)

    for label, value in (('| Bug 总数 |', total),
                         ('| 未解决 Bug |', unresolved),
                         ('| 未解决 BC（Blocker+Critical） |', bc),
                         ('| FAIL 模块 |', fail_n),
                         ('| PASS 模块 |', pass_n)):
        if '%s %s |' % (label, value) not in md:
            errors.append('核心指标行缺失或数值不一致：期望 %s %s' % (label, value))

    if '### FAIL 模块（%d 个）' % fail_n not in md:
        errors.append('FAIL 模块小标题数量不一致（期望 %d 个）' % fail_n)
    if '### PASS 模块（%d 个）' % pass_n not in md:
        errors.append('PASS 模块小标题数量不一致（期望 %d 个）' % pass_n)

    if _text(snap.get('generated_at')) not in md:
        errors.append('文档未携带数据时间 %r' % (snap.get('generated_at'),))

    if re.search(r'\|\s*None\s*\|', md) or 'None/100' in md:
        errors.append('文档中出现 None 单元格，说明有字段取空后未兜底')

    return errors


def assert_kb_doc(markdown, snap, score, target='知识库文档'):
    errors = kb_doc_errors(markdown, snap, score)
    if errors:
        raise ContractError(target, errors)


def readback_markers(snap, score):
    """写库后回读要比对的关键标记（均为短行，不会被知识库分块切断）。"""
    stats = snap.get('stats') or {}
    fail_n, pass_n = _fail_pass_counts(snap)
    return [
        '# 项目状态 - %s（%s）' % (_text(snap.get('project_name')), _text(snap.get('project_key'))),
        '健康度评分：** %s/100' % score,
        '| Bug 总数 | %s |' % snap.get('total'),
        '| 未解决 Bug | %s |' % stats.get('unresolved'),
        '| 未解决 BC（Blocker+Critical） | %s |' % stats.get('bc_unresolved'),
        '| FAIL 模块 | %d |' % fail_n,
        '| PASS 模块 | %d |' % pass_n,
        '### FAIL 模块（%d 个）' % fail_n,
        '### PASS 模块（%d 个）' % pass_n,
    ]


def stored_text_errors(stored_text, snap, score):
    """回读校验：知识库里读回来的内容必须包含全部关键标记。"""
    text = stored_text or ''
    if not text.strip():
        return ['回读内容为空（文档可能未真正写入）']
    missing = [m for m in readback_markers(snap, score) if m not in text]
    if missing:
        return ['回读缺少关键标记：%s' % m for m in missing[:6]]
    return []


def assert_stored_text(stored_text, snap, score, target='知识库回读'):
    errors = stored_text_errors(stored_text, snap, score)
    if errors:
        raise ContractError(target, errors)


# ---------------------------------------------------------------- 报告结构

_TABLE_SEP_RE = re.compile(r'^\|[\s\-:|\u2014]+\|$')


def _duplicate_and_order_errors(markdown, sections):
    errors = []
    pos = -1
    for s in sections:
        cnt = markdown.count(s)
        if cnt == 0:
            errors.append('缺少段落 %s' % s)
            continue
        if cnt > 1:
            errors.append('段落重复 %d 次：%s' % (cnt, s))
        idx = markdown.find(s)
        if idx < pos:
            errors.append('段落顺序错乱：%s 出现在上一段之前' % s)
        pos = idx
    return errors


def _table_errors(markdown):
    """表格完整性：一个表格块的首行之后必须紧跟分隔行。"""
    errors = []
    lines = markdown.splitlines()
    in_table = False
    for i, raw in enumerate(lines):
        ln = raw.strip()
        is_row = ln.startswith('|') and ln.endswith('|') and ln.count('|') >= 3
        if is_row:
            if not in_table:
                nxt = lines[i + 1].strip() if i + 1 < len(lines) else ''
                if not _TABLE_SEP_RE.match(nxt):
                    errors.append('第 %d 行是表格但缺少分隔行' % (i + 1))
            in_table = True
        else:
            in_table = False
    return errors


def report_structure_errors(markdown, sections, min_len=300):
    """日报/周报结构断言：六段齐全、顺序正确、表格不断、无 None 残留。"""
    md = markdown if isinstance(markdown, str) else ''
    errors = []
    if len(md) < min_len:
        return ['报告过短（%d 字符），疑似生成失败' % len(md)]
    errors.extend(_duplicate_and_order_errors(md, sections))
    errors.extend(_table_errors(md))
    if re.search(r'\|\s*None\s*\|', md):
        errors.append('报告表格里出现 None 单元格')
    return errors


def assert_report_structure(markdown, sections, target='报告'):
    errors = report_structure_errors(markdown, sections)
    if errors:
        raise ContractError(target, errors)
