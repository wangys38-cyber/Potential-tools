# -*- coding: utf-8 -*-
"""中英双语邮件 + 术语表（v13.8.0）。

用户（英语较弱）先写中文要点 → 由模型按指定语气生成英文正式邮件，并附上：
- 中文要点整理（确认用）；
- 英文主题 + 英文正文；
- 全文中命中的项目术语表（中英对照），保证 CF / RRR / Quality Recovery Plan 等
  在对外邮件中译法一致。

三套语气：``odm``（ODM 管理层：明确要求 + 截止时间）、``customer``（客户：礼貌 + 安抚 +
承诺时间点）、``internal``（内部老板：结论先行 + 需决策事项）。

公开 API::

    GLOSSARY / TONES
    detect_tone(text) -> 'odm' | 'customer' | 'internal'
    glossary_used(text) -> [{'term','zh','en'}]
    generate_bilingual_mail(points, tone='internal', recipient='', sender='', use_llm=True) -> dict
    format_markdown(result) -> str
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 术语表：term（邮件中出现的规范写法） → 中文说明 + 英文全称/释义
GLOSSARY: List[Dict[str, str]] = [
    {'term': 'CF', 'aliases': ['code freeze', 'FC'], 'zh': '代码冻结', 'en': 'Code Freeze'},
    {'term': 'RRR', 'aliases': ['release readiness review'], 'zh': '发布就绪评审', 'en': 'Release Readiness Review'},
    {'term': 'Quality Recovery Plan', 'aliases': ['质量恢复计划', 'QRP'], 'zh': '质量恢复计划', 'en': 'Quality Recovery Plan (QRP)'},
    {'term': 'bring-up', 'aliases': ['bring up', 'bringup', '点灯'], 'zh': '样机首次点亮/调试', 'en': 'Bring-up'},
    {'term': 'ODM', 'aliases': ['原始设计制造商', '供应商'], 'zh': '原始设计制造商（代工厂）', 'en': 'Original Design Manufacturer'},
    {'term': 'SOW', 'aliases': ['statement of work', '工作说明书'], 'zh': '工作说明书', 'en': 'Statement of Work'},
    {'term': 'CR', 'aliases': ['change request', '变更请求'], 'zh': '变更请求/缺陷单', 'en': 'Change Request'},
    {'term': 'HLD', 'aliases': ['high level design', '概要设计'], 'zh': '概要设计', 'en': 'High-Level Design'},
    {'term': 'PRD', 'aliases': ['product requirement', '产品需求文档'], 'zh': '产品需求文档', 'en': 'Product Requirements Document'},
    {'term': 'DDS', 'aliases': ['detailed design', '详细设计'], 'zh': '详细设计规范', 'en': 'Detailed Design Specification'},
    {'term': 'OTA', 'aliases': ['over the air', '空中升级'], 'zh': '空中升级', 'en': 'Over-The-Air (OTA) update'},
    {'term': 'L10n', 'aliases': ['localization', '本地化', '多语言'], 'zh': '本地化', 'en': 'Localization (L10n)'},
    {'term': 'SQR', 'aliases': ['software quality review', '软件质量评审'], 'zh': '软件质量评审节点', 'en': 'Software Quality Review'},
    {'term': 'CWV', 'aliases': ['customer will verify', '客户验证'], 'zh': '客户验证', 'en': 'Customer Will Verify'},
    {'term': 'MTTF', 'aliases': ['mean time to failure', '平均无故障'], 'zh': '平均无故障时间', 'en': 'Mean Time To Failure'},
    {'term': 'TestFlight', 'aliases': ['test flight'], 'zh': '苹果 TestFlight 测试', 'en': 'TestFlight'},
    {'term': 'Bundle ID', 'aliases': ['bundle identifier'], 'zh': 'iOS 应用唯一标识', 'en': 'Bundle Identifier'},
    {'term': 'eDART', 'aliases': ['edart'], 'zh': '缺陷跟踪系统', 'en': 'eDART issue tracking system'},
    {'term': 'MR', 'aliases': ['mr0', 'mr1', 'mr3'], 'zh': '市场发布里程碑', 'en': 'Market Release (MR0/MR1/MR3 ...)'},
    {'term': 'SPM', 'aliases': ['project manager', '项目经理'], 'zh': '软件项目经理', 'en': 'Software Project Manager'},
    {'term': 'DRI', 'aliases': ['directly responsible'], 'zh': '直接责任人', 'en': 'Directly Responsible Individual'},
    {'term': 'ETA', 'aliases': ['预计完成时间'], 'zh': '预计完成时间', 'en': 'Estimated Time of Arrival'},
]

TONES: Dict[str, Dict[str, str]] = {
    'odm': {
        'label': 'ODM 管理层',
        'greeting': 'Dear ODM Management Team,',
        'closing': 'Best regards,',
        'desc': '正式、直接、明确要求与截止时间；每项要求写清交付物、负责人和时间节点，必要时说明升级路径。',
    },
    'customer': {
        'label': '客户',
        'greeting': 'Dear Customer,',
        'closing': 'Best regards,',
        'desc': '礼貌、专业、带安抚；先表达重视与歉意，再说明已采取的措施、时间点和后续沟通节奏，避免内部代号堆砌。',
    },
    'internal': {
        'label': '内部老板',
        'greeting': 'Hi,',
        'closing': 'Best regards,',
        'desc': '结论先行、简明扼要；列出关键数据、风险与需要老板决策/支持的事项，不铺陈过程。',
    },
}


def detect_tone(text: Any) -> str:
    t = str(text or '').lower()
    if any(k in t for k in ('客户', 'customer', 'pasha', '用户', 'consumer', '消费者')):
        return 'customer'
    if any(k in t for k in ('odm', '舟海', '供应商', '管理层', 'management', 'vendor', '代工')):
        return 'odm'
    return 'internal'


def glossary_used(text: Any) -> List[Dict[str, str]]:
    """找出文本里命中的术语，返回术语表中英对照（用于提示与核对）。"""
    low = ' ' + str(text or '').lower() + ' '
    out: List[Dict[str, str]] = []
    for g in GLOSSARY:
        names = [g['term']] + list(g.get('aliases') or [])
        hit = False
        for name in names:
            n = name.lower()
            if re.fullmatch(r'[a-z0-9 ]+', n):
                # 英文/缩写按词边界匹配，避免 mr 命中 mr0 之外的单词
                if re.search(r'(?<![a-z0-9])' + re.escape(n) + r'(?![a-z0-9])', low) or (
                        n in ('mr0', 'mr1', 'mr3') and n in low):
                    hit = True
                    break
            elif n in low:
                hit = True
                break
        if hit:
            out.append({'term': g['term'], 'zh': g['zh'], 'en': g['en']})
    return out


def _glossary_prompt_block() -> str:
    lines = ['固定术语译法（必须遵循）：']
    for g in GLOSSARY:
        lines.append(f"- {g['zh']} → {g['term']}（{g['en']}）")
    return '\n'.join(lines)


def _parse_llm_email(raw: str, tone: str, sender: str) -> Dict[str, str]:
    """把模型输出拆成 subject / body。兼容 'Subject: xxx' 首行或纯正文。"""
    text = str(raw or '').strip()
    text = re.sub(r'^```[a-zA-Z]*\s*', '', text)
    text = re.sub(r'\s*```$', '', text).strip()
    subject = ''
    m = re.search(r'^\s*(?:Subject|主题)\s*[:：]\s*(.+)$', text, flags=re.M)
    if m:
        subject = m.group(1).strip()
        # 去掉主题行及其后的空行
        text = (text[:m.start()] + text[m.end():]).lstrip('\n')
    # 去掉模型可能输出的中文说明行（若整行无英文字符且不是落款分隔）
    lines = [ln for ln in text.splitlines()]
    body = '\n'.join(lines).strip()
    if tone == 'odm' and not re.search(r'dear\s', body[:200], flags=re.I):
        body = TONES['odm']['greeting'] + '\n\n' + body
    if not re.search(r'(best regards|kind regards|sincerely)', body[-160:], flags=re.I):
        body = body.rstrip() + f"\n\n{TONES[tone]['closing']}\n{sender or ''}".rstrip()
    return {'subject_en': subject, 'body_en': body}


def _fallback_english(points: str, tone: str, subject: str, sender: str) -> Dict[str, str]:
    """模型不可用时的降级稿：保留中文要点，套英文正式骨架，避免整封邮件生成失败。"""
    spec = TONES.get(tone, TONES['internal'])
    bullets = [ln.strip(' -•\t') for ln in str(points or '').splitlines() if ln.strip()]
    body = [spec['greeting'], '']
    if tone == 'customer':
        body += ['Thank you for your patience and support. Please find the latest update below:', '']
    elif tone == 'odm':
        body += ['Please find the required actions and timeline below:', '']
    else:
        body += ['Here is the latest update and the items that need your decision/support:', '']
    for b in bullets:
        body.append(f'- {b}')
    body += ['', 'Please confirm the owner and ETA for each item above.', '',
             spec['closing'], sender or '']
    return {'subject_en': subject or 'Project Update', 'body_en': '\n'.join(body).strip()}


def generate_bilingual_mail(points: str, tone: str = 'internal', recipient: str = '',
                            sender: str = '', subject: str = '',
                            use_llm: bool = True) -> Dict[str, Any]:
    """中文要点 → 英文邮件草稿（含术语表与中文要点确认）。"""
    pts = str(points or '').strip()
    t = tone if tone in TONES else detect_tone(pts)
    spec = TONES[t]
    used = glossary_used(pts)
    subj_zh = subject or _default_subject(pts, t)
    result: Dict[str, Any] = {
        'tone': t, 'tone_label': spec['label'],
        'recipient': recipient or '', 'sender': sender or '',
        'points_zh': pts, 'glossary': used,
        'subject_zh': subj_zh, 'subject_en': '', 'body_en': '',
        'source': 'fallback',
    }
    if use_llm and pts:
        try:
            from services.ai.knowledge_base import get_llm_response, _is_llm_error_text
            sys_prompt = (
                f"你是资深项目助理，负责把中文要点写成可直接发送的英文正式商务邮件。收件人语气：{spec['label']}。\n"
                f"风格要求：{spec['desc']}\n"
                f"称呼固定使用：{spec['greeting']}；落款固定使用：{spec['closing']}。\n"
                + _glossary_prompt_block() + "\n"
                "输出格式：第一行 `Subject: <英文主题>`，空一行后只输出英文正文；不要输出中文、解释或代码块标记。"
            )
            prompt = f"收件人：{recipient or '（未指定）'}\n发件人：{sender or '（未指定）'}\n主题参考：{subj_zh}\n\n中文要点：\n{pts}"
            raw = get_llm_response(prompt, system=sys_prompt, temperature=0.2, max_tokens=1500)
            if raw and not _is_llm_error_text(raw):
                parsed = _parse_llm_email(raw, t, sender)
                if parsed.get('body_en'):
                    result.update(parsed)
                    if not result['subject_en']:
                        result['subject_en'] = subj_zh
                    result['source'] = 'llm'
                    return result
        except Exception as e:
            logger.warning('双语邮件生成失败，使用降级稿: %s', e, exc_info=True)
    fb = _fallback_english(pts, t, subj_zh, sender)
    result.update(fb)
    return result


def _default_subject(points: str, tone: str) -> str:
    first = next((ln.strip() for ln in str(points or '').splitlines() if ln.strip()), '')
    first = re.sub(r'^(请|麻烦|帮忙|给我|帮我)', '', first)
    # 取第一个语义分句，避免把长句从单词中间截断
    first = re.split(r'[，,。；;\n]', first)[0].strip()
    if len(first) > 40:
        cut = first[:40]
        if ' ' in cut[20:]:
            cut = cut[:cut.rfind(' ')]
        first = cut
    first = first or '项目更新'
    if tone == 'customer':
        return f"关于「{first}」的进展说明"
    if tone == 'odm':
        return f"关于「{first}」的要求与时间节点"
    return f"关于「{first}」的进展与需支持事项"


def format_markdown(result: Dict[str, Any]) -> str:
    lines = [f"## 英文邮件草稿 · 语气：{result.get('tone_label')}", '']
    if result.get('recipient') or result.get('subject_zh'):
        lines.append(f"- 收件人：{result.get('recipient') or '未指定'}")
        lines.append(f"- 中文主题：{result.get('subject_zh') or ''}")
    lines += [f"- 英文主题：**{result.get('subject_en') or '(未生成)'}**", '']
    lines += ['### 英文正文（可直接复制）', '', '```text', result.get('body_en') or '', '```', '']
    lines += ['### 中文要点（发送前核对）', '', result.get('points_zh') or '（无）', '']
    gl = result.get('glossary') or []
    if gl:
        lines += ['### 命中术语表', '', '| 中文 | 英文规范写法 | 说明 |', '|---|---|---|']
        for g in gl:
            lines.append(f"| {g['zh']} | {g['term']} | {g['en']} |")
        lines.append('')
    if result.get('source') == 'fallback':
        lines += ['> 模型暂不可用，以上为降级稿（中文要点保留，英文骨架已套好），可手动润色后发送。', '']
    return '\n'.join(lines).strip() + '\n'