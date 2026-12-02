# -*- coding: utf-8 -*-
"""回答的数字核验。

思路：模型负责推理和组织，数字必须来自证据。回答生成后，把其中的每个
数字、日期拿出来，到证据（检索到的片段 + 实时数据块）里找出处：

- 找得到      → 通过
- 找不到      → 记为「待复核」，附在回答末尾提示用户

例外（不算编造）：
- 模型自己推算的值，要求它在数字后紧跟「（推算）」「约」等标记；
- 列表序号、版本号、CR 单号、周数这类不是「数据」的数字；
- 10 以内且紧跟量词的计数（如「3 条」「4 个模块」）。
"""
import re

# 独立的数字：前面不是字母/小数点/连字符（排除 V1.101、EKSANTOS-9836、W47），
# 后面不是字母/小数点（排除 E62、3mA），也不是日期或区间的一部分
_NUM = re.compile(r'(?<![A-Za-z0-9_.\-/#])(\d[\d,]*(?:\.\d+)*)(?![A-Za-z0-9_.月日年号]|\s*[年月日号]|\d*[-/:]\d)')
_DATE_YMD = re.compile(r'(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)')
_DATE_MD = re.compile(r'(?<![\d/.-])(\d{1,2})/(\d{1,2})(?![\d/.-])')
_DATE_CN = re.compile(r'(\d{1,2})月(\d{1,2})日')
# 仅证据侧使用：计划表里的「09-18」「9-18」
_DATE_MD_DASH = re.compile(r'(?<![\d.\-/])(\d{1,2})-(\d{1,2})(?![\d.\-/])')

# 数字后紧跟这些词，说明是模型给的计数/序号，不是从资料里抄的数据
_COUNT_SUFFIX = re.compile(r'^\s*[条款类项点大步位名个行句层级组家处周]')
# 数字前有这些词，说明模型已声明是约数/推算
_EST_PREFIX = re.compile(r'(约|大约|推算|估算|近|超过|不到|至少|最多)\s*$')
_CITE = re.compile(r'\[(?:来源|实时数据)?\d*\s*\]|［\d+］')
_LIST_MARKER = re.compile(r'^\s*(?:[-*]\s+)?(?:\d+[.、)]|>\s*|\|)\s*')


def _norm(n):
    return n.replace(',', '')


def _nums(text, evidence_side=False):
    """文本里所有可核验数字 → {(规范化字符串), (float 值)}

    evidence_side=True 用于证据：带单位的数（623.33ms、18mA、2.4%）先去掉单位再取，
    回答里写成「623.33」或「2.4%」都能对上。
    """
    out = set()
    if not text:
        return out
    plain = _CITE.sub('', text)
    if evidence_side:
        plain = re.sub(r'(?<=\d)\s*(ms|mAh|mA|mm|dBm|dB|Mbps|fps|MHz|Hz|Day|days|%|％|℃|°C)', '', plain)
        # 证据里带符号的变化量（-24.1%、+30.2%）：回答常写成「下降 24.1%」，取值比对
        for raw in re.findall(r'[+\-－]\s*(\d[\d,]*(?:\.\d+)*)', plain):
            s = _norm(raw)
            out.add(s)
            try:
                out.add(('f', float(s)))
            except ValueError:
                pass
    for raw in _NUM.findall(plain):
        s = _norm(raw)
        out.add(s)
        try:
            out.add(('f', float(s)))
        except ValueError:
            pass
    return out


def _dates(text, loose=False):
    """文本里的日期 → {(年|None, 月, 日)}；带年份的另记一条不带年份的，方便跨年匹配。

    loose=True 只用于证据侧：计划表里常见「09-18」「9-18」这种写法。
    """
    out = set()
    if not text:
        return out
    plain = _CITE.sub('', text)
    for y, m, d in _DATE_YMD.findall(plain):
        y, m, d = int(y), int(m), int(d)
        if 1 <= m <= 12 and 1 <= d <= 31:
            out.add((y, m, d))
            out.add((None, m, d))   # 回答里常写成「11月25日」，不带年份也要能对上
    for m, d in _DATE_MD.findall(plain):
        m, d = int(m), int(d)
        if 1 <= m <= 12 and 1 <= d <= 31:
            out.add((None, m, d))
    for m, d in _DATE_CN.findall(plain):
        out.add((None, int(m), int(d)))
    if loose:
        for m, d in _DATE_MD_DASH.findall(plain):
            m, d = int(m), int(d)
            if 1 <= m <= 12 and 1 <= d <= 31:
                out.add((None, m, d))
    return out


def _has_num(evidence, s):
    if s in evidence:
        return True
    try:
        return ('f', float(s)) in evidence
    except ValueError:
        return False


def unverified(answer, evidence_texts, limit=12):
    """返回回答里找不到出处的数字/日期（按出现顺序去重）。

    evidence_texts: 证据文本列表（检索片段、实时数据块等）。
    """
    text = str(answer or '')
    if not text:
        return []
    ev_num, ev_date = set(), set()
    for e in evidence_texts or []:
        ev_num |= _nums(str(e), evidence_side=True)
        ev_date |= _dates(str(e), loose=True)

    bad = []
    body = text.split('**数字核验**')[0]
    for line in body.split('\n'):
        line = _LIST_MARKER.sub('', line)
        for m in _DATE_YMD.finditer(line):
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if not (1 <= mo <= 12 and 1 <= d <= 31):
                continue
            if (y, mo, d) in ev_date or (None, mo, d) in ev_date:
                continue
            tok = m.group(0)
            if tok not in bad:
                bad.append(tok)
        for pat in (_DATE_MD, _DATE_CN):
            for m in pat.finditer(line):
                mo, d = int(m.group(1)), int(m.group(2))
                if not (1 <= mo <= 12 and 1 <= d <= 31):
                    continue
                if (None, mo, d) in ev_date:
                    continue
                # 属于带年份日期的一部分（2026/11/24 会同时被两种写法命中），上面已核过
                if _DATE_YMD.search(line[max(0, m.start() - 3):m.end() + 3]):
                    continue
                tok = m.group(0)
                if tok not in bad:
                    bad.append(tok)
        for m in _NUM.finditer(line):
            raw = m.group(1)
            s = _norm(raw)
            rest = line[m.end():]
            before = line[:m.start()]
            if _COUNT_SUFFIX.match(rest) and '.' not in s and int(s) <= 9:
                continue                                   # 「3 条」「4 个」
            if _EST_PREFIX.search(before) or re.match(r'\s*[（(]?(推算|估算)', rest):
                continue                                   # 模型已声明是推算
            if _has_num(ev_num, s):
                continue
            if raw not in bad:
                bad.append(raw)
    return bad[:limit]


_CITE_AHEAD = re.compile(r'\s*\[(?:来源\d|实时数据)\]')
# 数字后面紧跟这些符号单位时，角标放在单位之后（96.5%[实时数据]）
_UNIT_TAIL = re.compile(r'\s*(%|％|℃|°C)')


def annotate(answer, blocks, limit=60):
    """给回答里的数字补来源角标。

    只在数字只属于一个证据块（唯一出处）时才插，避免把多来源的数标错。
    blocks: [(label, text)]，label 形如 '来源1' / '实时数据'。
    """
    text = str(answer or '')
    if not text or not blocks:
        return text
    num_owner = {}
    for label, body in blocks:
        for s in _nums(str(body or ''), evidence_side=True):
            if not isinstance(s, str):
                continue
            num_owner.setdefault(s, set()).add(label)
            try:
                num_owner.setdefault(_norm('%.6g' % float(s)), set()).add(label)
            except ValueError:
                pass

    # 模型已经写过的日期不补（标题里的"截至 2026-11-24"不需要角标）
    total = 0
    out_lines = []
    for line in text.split('\n'):
        # 表格行不逐个数字挂角标：表下已有「数据来源：…」一行，行内角标只会打断阅读
        if line.lstrip().startswith('|'):
            out_lines.append(line)
            continue
        if total >= limit or '数字核验' in line or re.match(r'\s*\|[\s:|-]+\|\s*$', line):
            out_lines.append(line)
            continue
        inserts = []      # (位置, 标签)
        used = set()      # 一行里同一来源只标一次，避免表格每个数字都挂角标
        spans = [m.span() for m in _DATE_YMD.finditer(line)] + \
                [m.span() for m in _DATE_MD.finditer(line)] + \
                [m.span() for m in _DATE_CN.finditer(line)]
        for m in _NUM.finditer(line):
            raw = m.group(1)
            s = _norm(raw)
            end = m.end()
            if any(a <= m.start() < b or a < end <= b for a, b in spans):
                continue                                   # 是日期的一部分
            rest = line[end:]
            if _CITE_AHEAD.match(rest):
                continue                                   # 模型已标过
            before = line[:m.start()]
            if _EST_PREFIX.search(before) or re.match(r'\s*[（(]?(推算|估算)', rest):
                continue
            if _COUNT_SUFFIX.match(rest) and '.' not in s and s.isdigit() and int(s) <= 9:
                continue
            owners = num_owner.get(s)
            if not owners and s.replace('.', '').isdigit():
                owners = num_owner.get(_norm('%.6g' % float(s)))
            if not owners or len(owners) != 1:
                continue
            label = owners.pop()
            if label in used:
                continue
            used.add(label)
            um = _UNIT_TAIL.match(rest)
            pos = end + (um.end() if um else 0)
            inserts.append((pos, label))
        if not inserts:
            out_lines.append(line)
            continue
        new = line
        for pos, label in sorted(inserts, reverse=True)[:max(0, limit - total)]:
            new = new[:pos] + ('[%s]' % label) + new[pos:]
        total += len(inserts)
        out_lines.append(new)
    return '\n'.join(out_lines)


def verify_note(answer, evidence_texts, limit=12):
    bad = unverified(answer, evidence_texts, limit=limit)
    if not bad:
        return ''
    return ('\n\n---\n**数字核验**：以下 %d 处数字或日期在原始资料里没有直接出处，'
            '可能是推算或有误，引用前请复核：%s。\n' % (len(bad), '、'.join(bad)))
