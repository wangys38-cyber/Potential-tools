"""CR 催办：筛选未解决 CR、按 owner 汇总、渲染邮件并通过系统 SMTP 发送。"""
from __future__ import annotations

import base64
import html
import json
import os
import re
import smtplib
import ssl
import threading
import uuid
from datetime import datetime, date
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import db
from services import org_profile
import logging

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[1]
CACHE_DIR = BASE_DIR / 'data' / 'project_cache'
STORE_PATH = BASE_DIR / 'data' / 'cr_reminder.json'
ACCOUNT_DIRECTORY_PATH = BASE_DIR / 'data' / 'cr_reminder_contacts.json'
PROJECT_META_PATH = CACHE_DIR / '_projects.json'
VALID_SEVERITIES = ('blocker', 'critical', 'major')
SEVERITY_LABELS = {'blocker': 'Blocker', 'critical': 'Critical', 'major': 'Major', 'minor': 'Minor', 'trivial': 'Trivial'}
SEVERITY_RANK = {'blocker': 0, 'critical': 1, 'major': 2, 'minor': 3, 'trivial': 4}
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
PROJECT_KEY_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')

_STORE_LOCK = threading.RLock()
_SEND_LOCK = threading.Lock()


def _now_text() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        with path.open('r', encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_store(data: Dict[str, Any]) -> None:
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE_PATH.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, STORE_PATH)


def load_store() -> Dict[str, Any]:
    with _STORE_LOCK:
        store = _read_json(STORE_PATH)
        if not isinstance(store.get('projects'), dict):
            store['projects'] = {}
        if not isinstance(store.get('history'), list):
            store['history'] = []
        return store


def save_store(store: Dict[str, Any]) -> None:
    with _STORE_LOCK:
        _write_store(store)


def _project_names() -> Dict[str, str]:
    meta = _read_json(PROJECT_META_PATH)
    names = {}
    for item in meta.get('projects', []) if isinstance(meta.get('projects'), list) else []:
        key = str(item.get('key') or '').upper()
        if key:
            names[key] = str(item.get('name') or key)
    return names


def list_projects() -> List[Dict[str, str]]:
    names = _project_names()
    projects = []
    for path in sorted(CACHE_DIR.glob('*.json'), key=lambda p: p.stem.lower()):
        key = path.stem.upper()
        if key.startswith('_'):
            continue
        if not PROJECT_KEY_RE.match(key):
            continue
        data = _read_json(path)
        if not data.get('unresolved_bc') and not data.get('stats'):
            continue
        projects.append({
            'key': key,
            'name': names.get(key) or str(data.get('project_name') or key),
            'unresolved': len(data.get('unresolved_bc') or []),
        })
    return projects


def _cache_path(project_key: str) -> Optional[Path]:
    key = (project_key or '').strip().upper()
    if not PROJECT_KEY_RE.match(key):
        return None
    path = CACHE_DIR / f'{key}.json'
    return path if path.is_file() else None


def load_project(project_key: str) -> Dict[str, Any]:
    key = (project_key or '').strip().upper()
    path = _cache_path(key)
    if not path:
        raise ValueError('项目不存在或尚未生成快照')
    data = _read_json(path)
    if not data:
        raise ValueError('项目快照为空，请先刷新项目数据')
    names = _project_names()
    data['_display_name'] = names.get(key) or str(data.get('project_name') or key)
    data['_key'] = key
    data['_source_url'] = str(data.get('source_base_url') or '').rstrip('/')
    data['_generated_at'] = str(data.get('generated_at') or data.get('built_ts') or '')
    return data


def _severity(value: Any) -> str:
    raw = str(value or '').strip().lower()
    return raw if raw in SEVERITY_LABELS else (raw or 'unknown')


def _parse_date(value: Any) -> Optional[datetime]:
    text = str(value or '').strip()
    if not text:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d', '%Y/%m/%d %H:%M:%S', '%Y/%m/%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _age_days(value: Any) -> Optional[int]:
    dt = _parse_date(value)
    if not dt:
        return None
    return max(0, (datetime.now().date() - dt.date()).days)


def _owner_key(raw: Any) -> str:
    value = str(raw or '').strip()
    return value if value else '__unassigned__'


def _owner_name(key: str, binding: Dict[str, Any] | None = None) -> str:
    binding = binding or {}
    if binding.get('name'):
        return str(binding['name'])
    if key == '__unassigned__':
        return '未指派'
    local = key.split('@')[0]
    local = re.sub(r'^zhouhaismart_', '', local, flags=re.I)
    local = re.sub(r'_tmp$', '', local, flags=re.I)
    return local.replace('_', ' ').strip() or key


def _valid_email(value: Any) -> bool:
    return bool(EMAIL_RE.match(str(value or '').strip()))


def _is_temp_email(value: Any) -> bool:
    return bool(org_profile.managed_temp_regex().match(str(value or '').strip()))


def _load_account_directory() -> Dict[str, Dict[str, str]]:
    """Load EDART temp-account -> real-email directory, keyed by lowercase temp email."""
    payload = _read_json(ACCOUNT_DIRECTORY_PATH)
    raw_mapping = payload.get('mapping') if isinstance(payload.get('mapping'), dict) else {}
    clean: Dict[str, Dict[str, str]] = {}
    for key, value in raw_mapping.items():
        if not isinstance(value, dict):
            continue
        temp = str(key or '').strip().lower()
        email = str(value.get('email') or '').strip()
        if not temp or not _valid_email(email):
            continue
        clean[temp] = {
            'email': email,
            'name': str(value.get('name') or '').strip(),
            'source_sheet': str(value.get('source_sheet') or '').strip(),
        }
    return clean


def _binding_project(store: Dict[str, Any], project_key: str, create: bool = False) -> Dict[str, Any]:
    projects = store.setdefault('projects', {}) if create else store.get('projects', {})
    project = projects.get(project_key)
    if not isinstance(project, dict):
        if not create:
            return {}
        project = {}
        projects[project_key] = project
    return project


def _normalize_binding(raw: Dict[str, Any]) -> Dict[str, Any]:
    owners = raw.get('owners') if isinstance(raw.get('owners'), dict) else {}
    clean_owners = {}
    for key, value in owners.items():
        if not isinstance(value, dict):
            continue
        entry = {}
        if _valid_email(value.get('email')):
            entry['email'] = str(value['email']).strip()
        if str(value.get('name') or '').strip():
            entry['name'] = str(value['name']).strip()[:80]
        if entry:
            clean_owners[str(key)] = entry
    cc = raw.get('cc')
    if isinstance(cc, str):
        cc = [x.strip() for x in re.split(r'[,;，；\s]+', cc) if x.strip()]
    if not isinstance(cc, list):
        cc = []
    return {
        'owners': clean_owners,
        'cc': [str(x).strip() for x in cc if _valid_email(x)],
        'signature': str(raw.get('signature') or '').strip()[:500],
    }


def get_bindings(project_key: str) -> Dict[str, Any]:
    store = load_store()
    return _normalize_binding(_binding_project(store, project_key))


def save_bindings(project_key: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    key = str(project_key or '').strip().upper()
    if not _cache_path(key):
        raise ValueError('项目不存在或尚未生成快照')
    binding = _normalize_binding(payload or {})
    store = load_store()
    project = _binding_project(store, key, create=True)
    project.update(binding)
    project['updated_at'] = _now_text()
    save_store(store)
    return binding


def _item_url(data: Dict[str, Any], issue_id: str) -> str:
    base = str(data.get('_source_url') or '').rstrip('/')
    return f'{base}/browse/{issue_id}' if base and issue_id else ''


def _normalize_item(raw: Dict[str, Any], data: Dict[str, Any], binding: Dict[str, Any],
                    directory: Optional[Dict[str, Dict[str, str]]] = None) -> Dict[str, Any]:
    issue_id = str(raw.get('id') or raw.get('key') or '').strip()
    severity = _severity(raw.get('sev') or raw.get('severity'))
    raw_owner = raw.get('developer') or raw.get('assignee') or raw.get('owner')
    owner_name_hint = ''
    if isinstance(raw_owner, dict):
        owner_name_hint = str(raw_owner.get('displayName') or raw_owner.get('name') or '').strip()
        raw_owner = raw_owner.get('emailAddress') or raw_owner.get('email') or owner_name_hint
    owner_key = _owner_key(raw_owner)
    owner_binding = (binding.get('owners') or {}).get(owner_key) or {}
    directory_entry = (directory or {}).get(owner_key.strip().lower()) or {}
    if owner_name_hint and not owner_binding.get('name'):
        owner_binding = dict(owner_binding, name=owner_name_hint)
    if directory_entry.get('name') and not owner_binding.get('name'):
        owner_binding = dict(owner_binding, name=directory_entry['name'])
    raw_email = owner_key if _valid_email(owner_key) else ''
    if _is_temp_email(owner_key):
        # 临时账号以 EDART 账号目录为权威来源；只有与目录不同的人工绑定才视为显式覆盖。
        # 目录缺失时不信任历史绑定，避免误发到临时地址或过期邮箱。
        directory_email = str(directory_entry.get('email') or '').strip()
        binding_email = str(owner_binding.get('email') or '').strip()
        if directory_email:
            if binding_email and binding_email != directory_email:
                email = binding_email
                email_source = 'binding'
            else:
                email = directory_email
                email_source = 'directory'
        else:
            email = raw_email
            email_source = 'unmatched'
    else:
        email = str(owner_binding.get('email') or '').strip()
        email_source = 'binding' if email else ''
        if not email and directory_entry.get('email'):
            email = directory_entry['email']
            email_source = 'directory'
        if not email and raw_email and not _is_temp_email(raw_email):
            email = raw_email
            email_source = 'developer'
        if not email:
            email = raw_email
            email_source = 'unmatched' if raw_email else 'missing'
    email_bound = bool(EMAIL_RE.match(email)) and email_source in ('binding', 'directory', 'developer')
    return {
        'id': issue_id,
        'title': str(raw.get('title') or raw.get('summary') or '').strip(),
        'module': str(raw.get('module') or raw.get('component') or '').strip(),
        'severity': severity,
        'severity_label': SEVERITY_LABELS.get(severity, severity.title()),
        'status': str(raw.get('status') or '').strip(),
        'owner_key': owner_key,
        'owner_name': _owner_name(owner_key, owner_binding),
        'owner_email': email,
        'email_bound': email_bound,
        'email_source': email_source,
        'created': str(raw.get('created') or '').strip(),
        'updated': str(raw.get('updated') or '').strip(),
        'age_days': _age_days(raw.get('created')),
        'url': _item_url(data, issue_id),
    }


def get_unresolved_items(project_key: str) -> List[Dict[str, Any]]:
    data = load_project(project_key)
    binding = get_bindings(data['_key'])
    directory = _load_account_directory()
    items = [
        _normalize_item(raw, data, binding, directory)
        for raw in (data.get('unresolved_bc') or [])
        if isinstance(raw, dict)
    ]
    items.sort(key=lambda x: (SEVERITY_RANK.get(x['severity'], 9), -1 * (x['age_days'] or 0)))
    return items


def _severity_counts(items: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    counts = {key: 0 for key in VALID_SEVERITIES}
    for item in items:
        if item.get('severity') in counts:
            counts[item['severity']] += 1
    return counts


def _smtp_summary() -> Dict[str, Any]:
    try:
        cfg = db.get_config('smtp_mail_config') or {}
    except Exception:
        cfg = {}
    return {
        'configured': bool(cfg.get('smtp_host') and cfg.get('username')),
        'username': str(cfg.get('username') or ''),
        'from_name': str(cfg.get('from_name') or ''),
        'smtp_host': str(cfg.get('smtp_host') or ''),
        'smtp_port': int(cfg.get('smtp_port') or 587),
        'password_set': bool(cfg.get('password')),
    }


def build_overview(project_key: str) -> Dict[str, Any]:
    key = (project_key or '').strip().upper()
    data = load_project(key)
    binding = get_bindings(key)
    items = get_unresolved_items(key)
    owners_map: Dict[str, Dict[str, Any]] = {}
    for item in items:
        owner = owners_map.setdefault(item['owner_key'], {
            'key': item['owner_key'],
            'name': item['owner_name'],
            'email': item['owner_email'],
            'bound': item['email_bound'],
            'email_source': item['email_source'],
            'count': 0,
            'severity_counts': {k: 0 for k in VALID_SEVERITIES},
        })
        owner['count'] += 1
        if item['severity'] in owner['severity_counts']:
            owner['severity_counts'][item['severity']] += 1
        if not owner['email'] and item['owner_email']:
            owner['email'] = item['owner_email']
        owner['bound'] = owner['bound'] or item['email_bound']
    owners = list(owners_map.values())
    owners.sort(key=lambda x: (-(x['severity_counts'].get('blocker', 0)), -x['count'], x['name'].lower()))
    missing = [o for o in owners if not o.get('bound')]
    history = [h for h in load_store().get('history', []) if isinstance(h, dict) and h.get('project') == key][:8]
    return {
        'project': {
            'key': key,
            'name': data.get('_display_name') or key,
            'source_url': data.get('_source_url') or '',
        },
        'generated_at': data.get('_generated_at') or '',
        'unresolved_total': len(items),
        'severity_counts': _severity_counts(items),
        'owners': owners,
        'owner_count': len(owners),
        'missing_email_count': len(missing),
        'missing_owners': [{'key': o['key'], 'name': o['name'], 'count': o['count']} for o in missing],
        'items': items,
        'bindings': {
            'cc': binding.get('cc') or [],
            'signature': binding.get('signature') or '',
        },
        'smtp': _smtp_summary(),
        'history': history,
        'projects': list_projects(),
    }


def select_items(project_key: str, mode: str = 'severity', severities: Optional[List[str]] = None,
                 cr_ids: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    items = get_unresolved_items(project_key)
    if mode == 'custom':
        ids = {str(x).strip() for x in (cr_ids or []) if str(x).strip()}
        if not ids:
            raise ValueError('自定义发送至少需要选择一条 CR')
        selected = [item for item in items if item['id'] in ids]
        found = {item['id'] for item in selected}
        missing = sorted(ids - found)
        if missing:
            raise ValueError(f'以下 CR 不在当前未解决列表：{", ".join(missing[:5])}')
        return selected
    clean = [str(x).strip().lower() for x in (severities or []) if str(x).strip()]
    clean = [x for x in clean if x in VALID_SEVERITIES]
    if not clean:
        raise ValueError('请至少选择一个严重度')
    return [item for item in items if item['severity'] in clean]


def _groups(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    groups: Dict[str, Dict[str, Any]] = {}
    for item in items:
        group = groups.setdefault(item['owner_key'], {
            'owner_key': item['owner_key'],
            'owner_name': item['owner_name'],
            'email': item['owner_email'],
            'bound': item['email_bound'],
            'email_source': item['email_source'],
            'items': [],
            'severity_counts': {k: 0 for k in VALID_SEVERITIES},
        })
        group['items'].append(item)
        if item['severity'] in group['severity_counts']:
            group['severity_counts'][item['severity']] += 1
        if not group['email'] and item['owner_email']:
            group['email'] = item['owner_email']
        group['bound'] = group['bound'] or item['email_bound']
    result = list(groups.values())
    result.sort(key=lambda g: (
        -g['severity_counts'].get('blocker', 0),
        -g['severity_counts'].get('critical', 0),
        -len(g['items']),
    ))
    for group in result:
        group['count'] = len(group['items'])
        group['missing_email'] = not group.get('bound')
    return result


def _selection_label(selected: List[Dict[str, Any]], mode: str = 'severity') -> str:
    counts = _severity_counts(selected)
    parts = [f'{SEVERITY_LABELS[k]} {counts[k]}' for k in VALID_SEVERITIES if counts[k]]
    label = ' / '.join(parts)
    if mode == 'custom' and label:
        return f'自定义选择（{label}）'
    return label


def build_groups(project_key: str, mode: str = 'severity', severities: Optional[List[str]] = None,
                 cr_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    data = load_project(project_key)
    items = select_items(project_key, mode=mode, severities=severities, cr_ids=cr_ids)
    groups = _groups(items)
    return {
        'project': {'key': data['_key'], 'name': data.get('_display_name') or data['_key']},
        'items': items,
        'groups': groups,
        'total': len(items),
        'recipient_count': len(groups),
        'severity_counts': _severity_counts(items),
        'selection_label': _selection_label(items, mode),
    }


def _format_date(value: Any) -> str:
    dt = _parse_date(value)
    return dt.strftime('%Y-%m-%d') if dt else '—'


def _render_email(project: Dict[str, Any], group: Dict[str, Any], selection_label: str,
                  signature: str = '') -> Dict[str, str]:
    item_count = len(group['items'])
    counts = group.get('severity_counts') or {}
    mix = ' / '.join(f'{SEVERITY_LABELS[k]} {counts[k]}' for k in VALID_SEVERITIES if counts.get(k))
    subject = f'[{project["name"]}][CR 催办] {item_count} 个未解决 CR 请尽快处理'
    if mix:
        subject += f'（{mix}）'

    greeting = f'Hi {group["owner_name"]}，'
    intro = (
        f'以下 {item_count} 个 CR 仍处于未解决状态，请尽快处理，并在 Jira 中更新状态或回复预计完成时间。'
    )
    if counts.get('blocker'):
        intro += f' 其中 Blocker {counts["blocker"]} 个，请优先处理。'

    plain_lines = [
        greeting,
        '',
        intro,
        '',
    ]
    for item in group['items']:
        line = f'- [{item["severity_label"]}] {item["id"]} {item["title"]}'
        meta = []
        if item.get('module'):
            meta.append(f'模块：{item["module"]}')
        if item.get('status'):
            meta.append(f'状态：{item["status"]}')
        if item.get('created'):
            meta.append(f'创建：{_format_date(item["created"])}')
        if meta:
            line += f'（{", ".join(meta)}）'
        plain_lines.append(line)
        if item.get('url'):
            plain_lines.append(f'  {item["url"]}')
    plain_lines.extend([
        '',
        f'本次范围：{selection_label}',
    ])
    if signature:
        plain_lines.extend(['', signature])
    plain_lines.extend(['', '此邮件由 Potential Tools CR 催办自动发送。'])
    text = '\n'.join(plain_lines)

    rows = []
    for item in group['items']:
        sev = item['severity']
        sev_class = f'sev-{sev}' if sev in VALID_SEVERITIES else 'sev-other'
        link = html.escape(item.get('url') or '#')
        title = html.escape(item.get('title') or '')
        cr_id = html.escape(item.get('id') or '')
        rows.append(
            '<tr>'
            f'<td class="cr-id"><a href="{link}">{cr_id}</a></td>'
            f'<td><span class="sev {sev_class}">{html.escape(item.get("severity_label") or "")}</span></td>'
            f'<td class="cr-title">{title}</td>'
            f'<td>{html.escape(item.get("module") or "—")}</td>'
            f'<td>{html.escape(item.get("status") or "—")}</td>'
            f'<td class="num">{html.escape(_format_date(item.get("created")))}</td>'
            '</tr>'
        )

    signature_html = f'<p class="signature">{html.escape(signature).replace(chr(10), "<br>")}</p>' if signature else ''
    html_body = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f2f4f7;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;color:#1f2937;">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f2f4f7;padding:24px 12px;">
<tr><td align="center">
<table role="presentation" width="760" cellspacing="0" cellpadding="0" style="width:100%;max-width:760px;background:#ffffff;border:1px solid #e5e7eb;border-radius:12px;overflow:hidden;">
<tr><td style="background:#0f1115;padding:20px 24px;color:#f8fafc;">
<p style="margin:0 0 6px;font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:#9ca3af;">CR Reminder · {html.escape(project['name'])}</p>
<h1 style="margin:0;font-size:22px;line-height:1.3;font-weight:600;color:#f8fafc;">{item_count} 个未解决 CR 请尽快处理</h1>
<p style="margin:8px 0 0;font-size:12px;color:#cbd5e1;">{html.escape(project.get('key') or '')} · {html.escape(mix or 'Unresolved')}</p>
</td></tr>
<tr><td style="padding:24px;">
<p style="margin:0 0 8px;font-size:14px;">{html.escape(greeting)}</p>
<p style="margin:0 0 18px;font-size:13px;line-height:1.7;color:#374151;">{html.escape(intro)}</p>
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;font-size:12px;">
<thead><tr style="background:#f8fafc;color:#475569;text-align:left;">
<th style="padding:8px 8px;border-bottom:1px solid #e5e7eb;">CR</th>
<th style="padding:8px 8px;border-bottom:1px solid #e5e7eb;">级别</th>
<th style="padding:8px 8px;border-bottom:1px solid #e5e7eb;">标题</th>
<th style="padding:8px 8px;border-bottom:1px solid #e5e7eb;">模块</th>
<th style="padding:8px 8px;border-bottom:1px solid #e5e7eb;">状态</th>
<th style="padding:8px 8px;border-bottom:1px solid #e5e7eb;">创建</th>
</tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
<p style="margin:18px 0 0;font-size:11px;color:#6b7280;">本次范围：{html.escape(selection_label)}。请直接在 Jira 更新状态；如需补充说明，请回复本邮件。</p>
{signature_html}
</td></tr>
<tr><td style="padding:14px 24px;background:#f8fafc;border-top:1px solid #e5e7eb;color:#94a3b8;font-size:11px;line-height:1.6;">
此邮件由 Potential Tools CR 催办自动生成。数据来源：项目 CR 快照（{html.escape(str(project.get('generated_at') or '—'))}）。
</td></tr>
</table>
</td></tr>
</table>
<style>
.sev{{display:inline-block;padding:2px 7px;border-radius:4px;font-size:11px;font-weight:600;white-space:nowrap}}
.sev-blocker{{background:#fee2e2;color:#b91c1c}}
.sev-critical{{background:#ffedd5;color:#c2410c}}
.sev-major{{background:#fef3c7;color:#92400e}}
.sev-other{{background:#e5e7eb;color:#475569}}
.cr-id a{{color:#0f4c81;text-decoration:none;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;white-space:nowrap}}
.cr-title{{max-width:260px;line-height:1.5}}
td{{padding:9px 8px;border-bottom:1px solid #f1f5f9;vertical-align:top;color:#374151}}
.num{{white-space:nowrap;color:#6b7280}}
.signature{{margin:20px 0 0;padding-top:14px;border-top:1px solid #e5e7eb;font-size:12px;color:#475569;line-height:1.7}}
</style>
</body></html>'''
    return {'subject': subject, 'text': text, 'html': html_body}


def preview(project_key: str, mode: str = 'severity', severities: Optional[List[str]] = None,
            cr_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    result = build_groups(project_key, mode, severities, cr_ids)
    binding = get_bindings(result['project']['key'])
    groups = []
    sample = None
    for index, group in enumerate(result['groups']):
        email_msg = _render_email(
            {'name': result['project']['name'], 'key': result['project']['key'], 'generated_at': ''},
            group, result['selection_label'], binding.get('signature') or '',
        )
        if index == 0:
            sample = {
                'owner_name': group['owner_name'],
                'email': group.get('email') or '',
                'subject': email_msg['subject'],
                'text': email_msg['text'],
            }
        groups.append({
            'owner_key': group['owner_key'],
            'owner_name': group['owner_name'],
            'email': group.get('email') or '',
            'count': group['count'],
            'severity_counts': group['severity_counts'],
            'missing_email': group['missing_email'],
            'subject': email_msg['subject'],
        })
    return {
        'project': result['project'],
        'total': result['total'],
        'recipient_count': result['recipient_count'],
        'severity_counts': result['severity_counts'],
        'selection_label': result['selection_label'],
        'groups': groups,
        'missing_email_count': sum(1 for g in groups if g['missing_email']),
        'cc': binding.get('cc') or [],
        'sample': sample,
    }


def get_smtp_config(include_password: bool = False) -> Dict[str, Any]:
    cfg = db.get_config('smtp_mail_config') or {}
    result = {
        'configured': bool(cfg.get('smtp_host') and cfg.get('username')),
        'smtp_host': str(cfg.get('smtp_host') or ''),
        'smtp_port': int(cfg.get('smtp_port') or 587),
        'username': str(cfg.get('username') or ''),
        'from_name': str(cfg.get('from_name') or ''),
        'use_tls': bool(cfg.get('use_tls', True)),
        'password_set': bool(cfg.get('password')),
    }
    if include_password:
        result['password'] = cfg.get('password') or ''
    return result


def save_smtp_config(payload: Dict[str, Any]) -> Dict[str, Any]:
    cfg = db.get_config('smtp_mail_config') or {}
    cfg['smtp_host'] = str(payload.get('smtp_host') or '').strip()
    cfg['smtp_port'] = int(payload.get('smtp_port') or 587)
    cfg['username'] = str(payload.get('username') or '').strip()
    cfg['from_name'] = str(payload.get('from_name') or '').strip()
    cfg['use_tls'] = bool(payload.get('use_tls', True))
    new_password = str(payload.get('password') or '').strip()
    if new_password:
        cfg['password'] = base64.b64encode(new_password.encode('utf-8')).decode('utf-8')
    elif not cfg.get('password'):
        cfg['password'] = ''
    if not cfg['smtp_host'] or not cfg['username']:
        raise ValueError('SMTP 服务器和发件邮箱不能为空')
    if not _valid_email(cfg['username']):
        raise ValueError('发件邮箱格式不正确')
    db.set_config('smtp_mail_config', cfg)
    return get_smtp_config()


def test_smtp_connection() -> None:
    cfg = _load_smtp()
    server = _connect_smtp(cfg)
    try:
        server.noop()
    finally:
        try:
            server.quit()
        except Exception:
            logger.warning("[silent] test_smtp_connection 忽略异常", exc_info=True)


def _load_smtp() -> Dict[str, Any]:
    cfg = db.get_config('smtp_mail_config') or {}
    if not cfg.get('smtp_host') or not cfg.get('username'):
        raise ValueError('请先在邮箱绑定中配置发件邮箱（SMTP）')
    return cfg


def _connect_smtp(cfg: Dict[str, Any]) -> smtplib.SMTP:
    host = str(cfg.get('smtp_host') or '').strip()
    port = int(cfg.get('smtp_port') or 587)
    use_tls = bool(cfg.get('use_tls', True)) or port == 587
    context = ssl.create_default_context()
    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=25, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=25)
        server.ehlo()
        if use_tls:
            server.starttls(context=context)
            server.ehlo()
    password = ''
    if cfg.get('password'):
        try:
            password = base64.b64decode(cfg['password']).decode('utf-8')
        except Exception:
            password = ''
    if password:
        try:
            server.login(str(cfg.get('username')), password)
        except Exception:
            try:
                server.close()
            except Exception:
                logger.warning("[silent] _connect_smtp 忽略异常", exc_info=True)
            raise
    return server


def send_reminders(project_key: str, mode: str = 'severity', severities: Optional[List[str]] = None,
                   cr_ids: Optional[List[str]] = None, confirm: bool = False,
                   operator: str = '') -> Dict[str, Any]:
    if not confirm:
        raise ValueError('发送前需要确认收件人和 CR 范围')
    result = build_groups(project_key, mode, severities, cr_ids)
    if not result['items']:
        raise ValueError('当前筛选没有未解决 CR')
    groups = result['groups']
    missing = [g for g in groups if not g.get('bound')]
    if missing:
        names = '、'.join(g['owner_name'] for g in missing[:8])
        raise ValueError(f'以下 owner 尚未绑定邮箱：{names}。请先在邮箱绑定中补全')
    cfg = _load_smtp()
    if not _SEND_LOCK.acquire(blocking=False):
        raise RuntimeError('已有催办邮件正在发送，请稍后再试')
    binding = get_bindings(result['project']['key'])
    cc = [x for x in (binding.get('cc') or []) if _valid_email(x)]
    from_name = str(cfg.get('from_name') or cfg.get('username') or '').strip()
    sender = str(cfg.get('username') or '').strip()
    generated_at = load_project(result['project']['key']).get('_generated_at') or ''
    project_ctx = {
        'name': result['project']['name'],
        'key': result['project']['key'],
        'generated_at': generated_at,
    }
    started_at = _now_text()
    send_results = []
    server = None
    try:
        server = _connect_smtp(cfg)
        for group in groups:
            try:
                message = _render_email(project_ctx, group, result['selection_label'], binding.get('signature') or '')
                msg = MIMEMultipart('alternative')
                msg['From'] = formataddr((str(Header(from_name, 'utf-8')), sender))
                msg['To'] = formataddr((str(Header(group['owner_name'], 'utf-8')), group['email']))
                if cc:
                    msg['Cc'] = ', '.join(cc)
                msg['Subject'] = Header(message['subject'], 'utf-8')
                msg['Date'] = formatdate(localtime=True)
                msg['Message-ID'] = f'<cr-reminder-{uuid.uuid4().hex}@potential-tools>'
                msg.attach(MIMEText(message['text'], 'plain', 'utf-8'))
                msg.attach(MIMEText(message['html'], 'html', 'utf-8'))
                recipients = [group['email']] + [x for x in cc if x.lower() != group['email'].lower()]
                server.sendmail(sender, recipients, msg.as_string())
                send_results.append({
                    'owner_key': group['owner_key'],
                    'owner_name': group['owner_name'],
                    'email': group['email'],
                    'count': group['count'],
                    'status': 'sent',
                })
            except Exception as exc:
                send_results.append({
                    'owner_key': group['owner_key'],
                    'owner_name': group['owner_name'],
                    'email': group['email'],
                    'count': group['count'],
                    'status': 'failed',
                    'error': str(exc)[:300],
                })
    except Exception as exc:
        for group in groups:
            send_results.append({
                'owner_key': group['owner_key'],
                'owner_name': group['owner_name'],
                'email': group.get('email') or '',
                'count': group['count'],
                'status': 'failed',
                'error': f'SMTP 连接失败：{str(exc)[:260]}',
            })
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                logger.warning("[silent] send_reminders 忽略异常", exc_info=True)
        _SEND_LOCK.release()

    sent = sum(1 for r in send_results if r['status'] == 'sent')
    failed = sum(1 for r in send_results if r['status'] == 'failed')
    record = {
        'id': uuid.uuid4().hex[:12],
        'project': result['project']['key'],
        'project_name': result['project']['name'],
        'sent_at': started_at,
        'mode': mode,
        'severities': severities or [],
        'cr_ids': [item['id'] for item in result['items']] if mode == 'custom' else [],
        'selection_label': result['selection_label'],
        'cr_count': result['total'],
        'recipient_count': len(groups),
        'sent': sent,
        'failed': failed,
        'cc': cc,
        'operator': operator,
        'results': send_results,
    }
    store = load_store()
    store.setdefault('history', []).insert(0, record)
    store['history'] = store['history'][:200]
    save_store(store)
    status = 'success' if failed == 0 else ('partial' if sent else 'error')
    return {
        'status': status,
        'record': record,
        'sent': sent,
        'failed': failed,
        'recipient_count': len(groups),
        'total': result['total'],
        'selection_label': result['selection_label'],
    }
