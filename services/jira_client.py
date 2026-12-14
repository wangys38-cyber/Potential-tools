# -*- coding: utf-8 -*-
"""
eDart / Jira REST 数据源客户端
================================

通过 Jira REST API（Data Center 自建实例 与 Atlassian Cloud 均兼容 /rest/api/2）
用 JQL 分页拉取 CR（缺陷），并转换为与「Jira 导出 CSV」完全一致的二维表，
落盘后可直接复用现有 CR 分析流水线（_analyze_issue_sheet / _fast），
从而替代每天手动从 eDart 导出 CSV 再上传的操作。

认证方式：
  - Data Center（内网自建，eDart 多属此类）：Personal Access Token，请求头
        Authorization: Bearer <PAT>
  - Cloud：邮箱 + API Token，HTTP Basic
        Authorization: Basic base64(email:api_token)

设计为不依赖 Flask，可在路由 / 后台线程 / 独立脚本中直接使用。
"""

import os
import io
import json
import time
import base64
import logging
import datetime as _dt
from typing import Callable, Optional

import requests

from services import edart_cache

try:
    from dateutil import parser as _dateparser
except Exception:  # pragma: no cover
    _dateparser = None

logger = logging.getLogger(__name__)

# Jira REST API 版本（DC 与 Cloud 均兼容 api/2）
_API = "/rest/api/2"

# 逻辑字段 -> Jira 系统字段 id（自定义字段在运行时通过 /field 自动探测）
_SYSTEM_FIELDS = {
    "key": "key",
    "summary": "summary",
    "status": "status",
    "assignee": "assignee",
    "components": "components",
    "labels": "labels",
    "created": "created",
    "resolutiondate": "resolutiondate",
    "fixVersions": "fixVersions",
}

# 输出 CSV 的表头（刻意对齐 Jira 官方导出列名，保证 _detect_issue_columns 100% 识别）
CSV_HEADERS = [
    "Issue key",
    "Summary",
    "Issue Type",
    "Status",
    "Assignee",
    "Component/s",
    "Labels",
    "Created",
    "Resolved",
    "Fix Version/s",
    "Priority",
    "Custom field (Severity)",
    "Custom field (Closed Date)",
]


class JiraError(Exception):
    """对外展示的、带中文说明的连接/拉取错误。"""


# eDart 站点全局自定义字段选项的 value->id（首次探测所得；运行时可用现有 CR 刷新补充）
_KNOWN_OPTION_IDS = {
    'customfield_11016': {'Santos': '29778'},          # Product Affected
    'customfield_10198': {'System Validation Team': '16231'},  # Team Found
}

def normalize_base_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        raise JiraError("请填写 eDart/Jira 站点地址")
    if not (u.startswith("http://") or u.startswith("https://")):
        u = "https://" + u
    return u.rstrip("/")


def _fmt_datetime(raw) -> str:
    """把 Jira 的 ISO8601 时间（2025-12-18T13:08:00.000+0800 / ...Z）格式化为
    'YYYY-MM-DD HH:MM:SS'，与现有 CR 分析日期解析兼容；空值返回空串。"""
    if raw is None:
        return ""
    s = str(raw).strip()
    if not s:
        return ""
    try:
        if _dateparser is not None:
            dt = _dateparser.parse(s)
        else:
            t = s.replace("Z", "+00:00")
            dt = _dt.datetime.fromisoformat(t)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        # 解析失败则原样返回（交由下游日期解析兜底）
        return s


def _first_present(*vals):
    for v in vals:
        if v not in (None, "", [], {}):
            return v
    return None


def _extract_option(value) -> str:
    """从 Jira 自定义字段的多种形态里取人类可读值。
    option: {'value':'Blocker'}；级联: {'value':..}；数组: [{'value':..}]；字符串直接返回。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for k in ("value", "name", "displayName", "label"):
            if value.get(k):
                return str(value[k]).strip()
        return ""
    if isinstance(value, (list, tuple)):
        parts = [_extract_option(v) for v in value]
        return ", ".join([p for p in parts if p])
    return str(value).strip()


def _names(value, key="name") -> str:
    """components / fixVersions 这类 [{name:...}, ...] -> 'a, b'。"""
    if not value:
        return ""
    if isinstance(value, dict):
        return str(value.get(key) or value.get("value") or "").strip()
    if isinstance(value, (list, tuple)):
        out = []
        for v in value:
            if isinstance(v, dict):
                n = v.get(key) or v.get("value") or v.get("displayName")
                if n:
                    out.append(str(n).strip())
            elif v:
                out.append(str(v).strip())
        return ", ".join(out)
    return str(value).strip()


class JiraClient:
    def __init__(self, base_url, auth_mode="dc", email="", token="",
                 verify_ssl=True, timeout=30, max_retries=8, min_interval=1.0):
        """
        :param auth_mode: 'dc' -> Bearer PAT；'cloud' -> Basic(email:api_token)
        """
        self.base_url = normalize_base_url(base_url)
        self.auth_mode = (auth_mode or "dc").lower()
        self.email = (email or "").strip()
        self.token = (token or "").strip()
        self.verify_ssl = bool(verify_ssl)
        self.timeout = timeout
        self.max_retries = int(max_retries)
        self.min_interval = float(min_interval)
        self._base_min_interval = float(min_interval)
        self._rate_limited_count = 0  # 连续限流次数，用于自适应降速
        self._session = None
        self._field_map = None
        self._opt_id_cache = {}      # {field_id: {value: option_id}}
        self._priority_list = None   # 站点优先级列表缓存
        self._create_meta_cache = {}  # {project_key.upper(): {fieldId: meta}}
        self._last_request_ts = 0.0

    # ---------- 连接 ----------
    def _make_session(self) -> requests.Session:
        s = requests.Session()
        if self.auth_mode == "cloud":
            if not self.email or not self.token:
                raise JiraError("Jira Cloud 需要同时填写邮箱和 API Token")
            raw = f"{self.email}:{self.token}".encode("utf-8")
            s.headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
        else:
            if not self.token:
                raise JiraError("Data Center/eDart 需要填写 Personal Access Token（PAT）")
            s.headers["Authorization"] = "Bearer " + self.token
        s.headers["Accept"] = "application/json"
        s.headers["Content-Type"] = "application/json"
        s.verify = self.verify_ssl
        if not self.verify_ssl:
            try:
                requests.packages.urllib3.disable_warnings()  # type: ignore[attr-defined]
            except Exception as e:
                logger.debug('忽略异常: %s', e)
        return s

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = self._make_session()
        return self._session

    def _throttle(self):
        """两次请求之间保持最小间隔，降低触发服务端限流(429)的概率。
        连续限流后自动增加间隔（自适应降速），最长5秒。"""
        # 自适应：每连续限流1次，间隔增加0.5秒，最长5秒
        adaptive_interval = min(self._base_min_interval + 0.5 * self._rate_limited_count, 5.0)
        self.min_interval = adaptive_interval
        if self.min_interval and self.min_interval > 0:
            wait = self.min_interval - (time.monotonic() - self._last_request_ts)
            if wait > 0:
                time.sleep(wait)
        self._last_request_ts = time.monotonic()

    @staticmethod
    def _retry_after(resp, attempt):
        ra = resp.headers.get("Retry-After") or resp.headers.get("X-Authentication-Delay")
        if ra:
            try:
                return min(max(float(ra), 0.0), 60.0)
            except (TypeError, ValueError):
                pass
        return min(3.0 * (2 ** attempt), 30.0)  # 3,6,12,24,30...

    def _get(self, path, params=None):
        url = self.base_url + path
        last_snippet = ""
        for attempt in range(self.max_retries + 1):
            self._throttle()
            edart_cache.bump("http")
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except requests.exceptions.SSLError as e:
                raise JiraError(
                    "SSL 证书校验失败（内网自签证书常见）。可在配置中勾选「忽略证书校验」后重试。"
                    f"（{type(e).__name__}）")
            except requests.exceptions.ConnectTimeout:
                raise JiraError(f"连接超时（{self.timeout}s）。若 eDart 是内网系统，请确认已连接公司网络/VPN。")
            except requests.exceptions.ConnectionError:
                raise JiraError(
                    f"无法连接到 {self.base_url}。请检查地址是否正确，以及是否需要连接公司网络/VPN。")
            except requests.RequestException as e:
                raise JiraError(f"请求失败：{type(e).__name__}: {e}")

            code = resp.status_code
            if code in (401, 403):
                raise JiraError(
                    f"认证失败（HTTP {code}）。请检查 Token 是否正确/过期、"
                    "Data Center 用 Personal Access Token（Bearer），Cloud 用邮箱+API Token（Basic），"
                    "并确认账号有该项目的访问权限。")
            if code == 404:
                raise JiraError(
                    f"接口不存在（HTTP 404）：{path}。该站点可能不是 Jira，或 REST API 被 IT 关闭。"
                    "可在浏览器登录后访问 <站点>/rest/api/2/serverInfo 自测。")
            # 限流(429) / 服务端临时错误(5xx)：按 Retry-After 或指数退避重试
            if code == 429 or code >= 500:
                last_snippet = (resp.text or "")[:300]
                if code == 429:
                    self._rate_limited_count += 1
                    edart_cache.bump("throttle")  # 连续限流计数，触发自适应降速
                if attempt < self.max_retries:
                    wait = self._retry_after(resp, attempt)
                    # 429时额外增加等待时间（在指数退避基础上再加限流计数*1秒）
                    if code == 429:
                        wait = min(wait + self._rate_limited_count * 1.0, 60.0)
                    logger.warning("Jira HTTP %s（第%d次/%d次），%.1fs 后重试 %s（连续限流%d次，当前间隔%.1fs）",
                                   code, attempt + 1, self.max_retries, wait, path,
                                   self._rate_limited_count, self.min_interval)
                    time.sleep(wait)
                    self._last_request_ts = time.monotonic()
                    continue
                if code == 429:
                    raise JiraError(
                        "eDart 接口限流（HTTP 429），多次重试后仍被拒绝。\n"
                        "建议：\n"
                        "1. 改用「增量拉取（近 N 天）」减小单次范围（推荐7-14天）\n"
                        "2. 等待5-10分钟后再试（服务端限流窗口通常会自动恢复）\n"
                        "3. 在「高级：自定义 JQL」中添加更精确的筛选条件（如指定模块/状态/负责人）")
                raise JiraError(f"Jira 服务端错误 HTTP {code}（多次重试失败）：{last_snippet}")
            if code >= 400:
                raise JiraError(f"Jira 返回错误 HTTP {code}：{(resp.text or '')[:300]}")
            self._last_request_ts = time.monotonic()
            # 请求成功，逐步恢复限流计数（每次成功减1，最低0）
            if self._rate_limited_count > 0:
                self._rate_limited_count = max(0, self._rate_limited_count - 1)
            try:
                return resp.json()
            except Exception:
                raise JiraError("返回内容不是 JSON，可能被重定向到了 SSO 登录页。请确认 Token 认证可用（而非网页单点登录）。")
        raise JiraError(f"Jira 请求失败（重试耗尽）：{last_snippet}")

    def _post(self, path, json=None):
        """POST 请求（用于写操作），复用认证 / 限流 / 重试。"""
        url = self.base_url + path
        last_snippet = ""
        for attempt in range(self.max_retries + 1):
            self._throttle()
            edart_cache.bump("http")
            try:
                resp = self.session.post(url, json=json, timeout=self.timeout)
            except requests.exceptions.SSLError as e:
                raise JiraError(
                    "SSL 证书校验失败（内网自签证书常见）。可在配置中勾选「忽略证书校验」后重试。"
                    f"（{type(e).__name__}）")
            except requests.exceptions.ConnectTimeout:
                raise JiraError(f"连接超时（{self.timeout}s）。若 eDart 是内网系统，请确认已连接公司网络/VPN。")
            except requests.exceptions.ConnectionError:
                raise JiraError(
                    f"无法连接到 {self.base_url}。请检查地址是否正确，以及是否需要连接公司网络/VPN。")
            except requests.RequestException as e:
                raise JiraError(f"请求失败：{type(e).__name__}: {e}")

            code = resp.status_code
            if code in (401, 403):
                raise JiraError(
                    f"认证失败（HTTP {code}）。当前 Token 可能没有「创建工单」权限，"
                    "请在 eDart/Jira 检查 Token 权限或联系管理员。")
            if code == 404:
                raise JiraError(
                    f"接口不存在（HTTP 404）：{path}。该站点可能不是 Jira，或 REST API 被 IT 关闭。")
            if code == 429 or code >= 500:
                last_snippet = (resp.text or "")[:300]
                if code == 429:
                    self._rate_limited_count += 1
                    edart_cache.bump("throttle")
                if attempt < self.max_retries:
                    wait = self._retry_after(resp, attempt)
                    if code == 429:
                        wait = min(wait + self._rate_limited_count * 1.0, 60.0)
                    time.sleep(wait)
                    self._last_request_ts = time.monotonic()
                    continue
                raise JiraError(f"Jira 服务端错误 HTTP {code}（多次重试失败）：{last_snippet}")
            if code >= 400:
                raise JiraError(f"Jira 返回错误 HTTP {code}：{(resp.text or '')[:500]}")
            self._last_request_ts = time.monotonic()
            if self._rate_limited_count > 0:
                self._rate_limited_count = max(0, self._rate_limited_count - 1)
            cleared = edart_cache.invalidate(self.base_url)
            if cleared:
                logger.debug("eDart 写操作后失效缓存 %s 条：%s", cleared, path)
            try:
                return resp.json()
            except Exception:
                return {}

    def create_issue(self, project_key, summary, description="", severity="",
                     module="", issuetype="Bug", labels=None, priority="", reporter="",
                     extra_fields=None):
        """在 eDart/Jira 创建一张工单（CR）。返回新 issue 的 key / id。

        建单前探测目标项目的 createmeta，按该项目动态解析必填字段与选项 id
        （components/versions/severity/Team Found/Product Affected 等均随项目变化），
        并对必填字段自动兜底；createmeta 探测失败时回退通用逻辑。"""
        fields = {
            "project": {"key": str(project_key).strip()},
            "summary": str(summary).strip(),
        }
        if issuetype:
            if str(issuetype).isdigit():
                fields["issuetype"] = {"id": str(issuetype)}
            else:
                fields["issuetype"] = {"name": str(issuetype)}
        if description:
            fields["description"] = str(description)
        if labels:
            fields["labels"] = [str(x) for x in labels if str(x).strip()]
        if reporter:
            fields["reporter"] = {"name": str(reporter)} if not str(reporter).isdigit() else {"key": str(reporter)}

        meta = None
        try:
            meta = self._get_create_meta(project_key, issuetype)
        except JiraError as e:
            logger.info('createmeta 探测跳过（回退通用建单逻辑）：%s', e)

        # ---- severity：优先按目标项目 createmeta 的选项 value 匹配 ----
        if severity:
            sev_field = self._meta_field(meta, 'severity')
            oid = self._meta_find_option(meta, sev_field, severity) if sev_field else None
            if sev_field and oid:
                fields[sev_field] = {'id': oid}
            elif not oid:
                # 回退：自动探测的 severity 字段（若有）
                try:
                    fmap = self.discover_fields()
                except JiraError:
                    fmap = dict(_SYSTEM_FIELDS)
                if fmap.get('severity'):
                    fields[fmap['severity']] = {'value': str(severity)}

        # ---- components：按目标项目组件 name 匹配（回退 name 直传）----
        if module:
            cid = self._meta_find_option(meta, 'components', module)
            if cid:
                fields['components'] = [{'id': cid}]
            else:
                fields['components'] = [{'name': str(module)}]

        if priority:
            fields['priority'] = self.resolve_priority(priority)

        # ---- extra_fields：选项字段优先按目标项目 createmeta 的 value 匹配 id ----
        if extra_fields:
            for _k, _v in extra_fields.items():
                if not _v:
                    continue
                if isinstance(_v, dict) and _v.get('value') is not None:
                    oid = self._meta_find_option(meta, _k, _v.get('value'))
                    if oid:
                        fields[_k] = {'id': oid}
                        continue
                    # 目标项目已定义该字段：值不在本项目 allowedValues ->
                    # 交由自动兜底，避免复用其他项目的已知 id（会导致 400）
                    if meta and _k in meta:
                        continue
                    # 目标项目未定义该字段：回退全局已知映射
                    oid = self._resolve_option_id(_k, _v.get('value'))
                    if oid:
                        fields[_k] = {'id': oid}
                        continue
                fields[_k] = _v

        # ---- 自动兜底必填字段（未填时从目标项目 createmeta 取）----
        self._auto_fill_required(fields, meta)

        data = self._post(f"{_API}/issue", json={"fields": fields})
        return {
            "key": data.get("key") or "",
            "id": data.get("id") or "",
            "self": data.get("self") or "",
        }

    # ---------- 目标项目 createmeta 探测（字段必填 + 选项 value->id） ----------
    def _resolve_issuetype_id(self, project_key, issuetype):
        """把 issuetype 名称解析为该项目的 issue type id；已是数字则直接返回。"""
        if str(issuetype).isdigit():
            return str(issuetype)
        its = self._get(f"{_API}/issue/createmeta/{project_key}/issuetypes")
        values = its.get('values') or []
        low = str(issuetype or 'Bug').strip().lower()
        for it in values:
            if str(it.get('name', '')).lower() == low:
                return str(it.get('id'))
        return None

    def _get_create_meta(self, project_key, issuetype='Bug'):
        """拉取目标项目指定 issue type 的字段定义（必填 + 选项 allowedValues），缓存。
        返回 {fieldId: {name, required, schema_type, system, options:[{id,value}]}}；
        失败抛 JiraError。"""
        key = (str(project_key) or '').strip().upper()
        cached = self._create_meta_cache.get(key)
        if cached:
            return cached
        itid = self._resolve_issuetype_id(key, issuetype)
        if not itid:
            raise JiraError(f"无法在项目 {key} 解析 issue type {issuetype}")
        data = self._get(f"{_API}/issue/createmeta/{key}/issuetypes/{itid}")
        fields = data.get('values') or []
        meta = {}
        for f in fields:
            fid = f.get('fieldId')
            if not fid:
                continue
            schema = f.get('schema') or {}
            av = f.get('allowedValues')
            opts = []
            if isinstance(av, list):
                for o in av:
                    if isinstance(o, dict) and o.get('id') is not None:
                        disp = str(o.get('value') or o.get('name') or '').strip()
                        opts.append({'id': str(o.get('id')), 'value': disp})
            meta[fid] = {
                'name': f.get('name'), 'required': bool(f.get('required')),
                'schema_type': schema.get('type'), 'system': schema.get('system'),
                'options': opts,
            }
        self._create_meta_cache[key] = meta
        logger.info('已探测项目 %s createmeta：%d 个字段', key, len(meta))
        return meta

    def _meta_field(self, meta, hint):
        """在 createmeta 里按语义定位字段（如 severity），返回 fieldId 或 None。"""
        if not meta:
            return None
        if hint == 'severity':
            for fid, fd in meta.items():
                if fd.get('schema_type') == 'option' and str(fd.get('name') or '').lower() in (
                        'severity', '严重级别', '严重程度', '严重'):
                    return fid
        return None

    def _meta_find_option(self, meta, field_id, display):
        """按显示值在目标项目 createmeta 的该字段选项里匹配 option id；未命中返回 None。"""
        if not meta or not field_id or display is None:
            return None
        opts = (meta.get(field_id) or {}).get('options') or []
        low = str(display).strip().lower()
        for o in opts:
            if o.get('value') and o['value'].strip().lower() == low:
                return o.get('id')
        return None

    def _meta_first_option(self, meta, field_id):
        """返回目标项目该字段第一个可用选项 id，无则 None。"""
        opts = (meta.get(field_id) or {}).get('options') or []
        for o in opts:
            if o.get('id'):
                return o.get('id')
        return None

    def _auto_fill_required(self, fields, meta):
        """对目标项目必填但尚未填写的字段，从 createmeta 自动兜底：
        versions/components 取首个；选项字段：有已知默认值用默认值、选项唯一用唯一、
        severity 取 Major。"""
        if not meta:
            return
        for fid, fd in meta.items():
            if not fd.get('required') or fid in fields or fid in ('summary', 'project', 'issuetype'):
                continue
            opts = fd.get('options') or []
            st = fd.get('schema_type')
            if fid == 'versions':
                oid = self._meta_first_option(meta, fid)
                if oid:
                    fields[fid] = [{'id': oid}]
            elif fid == 'components':
                oid = self._meta_first_option(meta, fid)
                if oid and 'components' not in fields:
                    fields[fid] = [{'id': oid}]
            elif st in ('option', 'option-with-child'):
                picked = None
                known = _KNOWN_OPTION_IDS.get(fid) or {}
                for val, oid in known.items():
                    if self._meta_find_option(meta, fid, val):
                        picked = oid
                        break
                if not picked and len(opts) == 1:
                    picked = opts[0].get('id')
                if not picked and str(fd.get('name') or '').lower() in (
                        'severity', '严重级别', '严重程度', '严重'):
                    picked = self._meta_find_option(meta, fid, 'Major') or self._meta_first_option(meta, fid)
                if picked:
                    fields[fid] = {'id': picked}

    def resolve_priority(self, value):

        """校验并返回优先级字段的 Jira 结构（按 id 传，最可靠）。

        该站点优先级名被改成数字(1-5) 或 标准名(Blocker/Critical/...)，

        传入不存在的值会抛 JiraError 并列出候选。"""

        raw = str(value or '').strip()

        if not raw:

            return None

        try:

            if self._priority_list is None:

                self._priority_list = self._get(f'{_API}/priority') or []

        except JiraError as e:

            logger.info('优先级列表探测跳过：%s', e)

            self._priority_list = self._priority_list or []

        low = raw.lower()

        for p in self._priority_list:

            if str(p.get('id')) == raw or str(p.get('name', '')).lower() == low:

                return {'id': str(p.get('id'))}

        cands = sorted({str(p.get('name')) for p in self._priority_list if p.get('name')})

        raise JiraError(f"无效优先级 '{raw}'，可用值：" + ', '.join(cands))


    def _resolve_option_id(self, field_id, value):

        """解析自定义字段选项的 value->id；eDart 建单要求按 id 传。

        优先查实例缓存，其次内置已知映射，返回 option id 或 None。"""

        v = str(value or '').strip()

        if not v:

            return None

        cache = self._opt_id_cache.get(field_id) or {}

        if v in cache:

            return cache[v]

        oid = (_KNOWN_OPTION_IDS.get(field_id) or {}).get(v)

        if oid:

            cache[v] = oid

            self._opt_id_cache[field_id] = cache

            return oid

        logger.warning('自定义字段 %s 的值 %r 无已知选项 id，将按原结构回传（可能被 Jira 拒绝）', field_id, v)

        return None


    def test_connection(self) -> dict:
        """测试连通性与认证，返回账号/版本/部署形态信息。"""
        myself = self._get(f"{_API}/myself")
        info = {}
        try:
            info = self._get(f"{_API}/serverInfo")
        except JiraError:
            info = {}
        display = _first_present(myself.get("displayName"), myself.get("name"),
                                 myself.get("emailAddress"))
        return {
            "ok": True,
            "user": display or "",
            "account_id": myself.get("key") or myself.get("accountId") or "",
            "version": info.get("version", ""),
            "deployment": info.get("deploymentType", ""),
            "base_url": info.get("baseUrl", self.base_url),
        }

    # ---------- 字段自动探测 ----------
    def _pick_custom_field(self, fields, keywords, value_ok):
        """在 /field 列表里按名称找候选自定义字段，再用真实数据（非空 + 取值校验）
        选出真正在用的那个。实例里常存在多个同名字段（如两个都叫 Severity），
        仅按名称取第一个会选到全库为空的废弃字段，故必须以数据为准。"""
        cands = []
        for f in fields:
            if not isinstance(f, dict):
                continue
            fid = f.get("id", "")
            name = str(f.get("name", "")).strip().lower()
            if fid.startswith("customfield_") and any(k in name for k in keywords):
                if fid not in cands:
                    cands.append(fid)
        fallback = None
        probe = cands[:6]  # 最多探测 6 个候选，控制请求数
        if len(probe) > 1:
            # 批量探测：一条 JQL 覆盖全部候选字段，一次请求代替 N 次（N 次最容易被 429）
            jql = " OR ".join(f"cf[{c.split('_', 1)[-1]}] is not EMPTY" for c in probe)
            try:
                d = self._get(f"{_API}/search", params={
                    "jql": jql,
                    "maxResults": 5,
                    "fields": ",".join(probe),
                })
                if int(d.get("total") or 0) == 0:
                    return None  # 全部候选字段都为空，逐个探测也不会有数据
                for issue in (d.get("issues") or []):
                    values = issue.get("fields") or {}
                    for cid in probe:
                        val = values.get(cid)
                        if val in (None, [], {}, ""):
                            continue
                        if fallback is None:
                            fallback = cid
                        if value_ok(val):
                            return cid
                if fallback:
                    return fallback
            except JiraError as e:
                logger.info("字段批量探测失败，回退逐个探测：%s", e)

        for cid in probe:
            num = cid.split("_", 1)[-1]
            try:
                d = self._get(f"{_API}/search", params={
                    "jql": f"cf[{num}] is not EMPTY",
                    "maxResults": 1,
                    "fields": cid,
                })
                issues = d.get("issues") or []
                if int(d.get("total", 0)) > 0 and issues:
                    val = (issues[0].get("fields") or {}).get(cid)
                    if val in (None, [], {}, ""):
                        continue
                    if fallback is None:
                        fallback = cid  # 第一个“有数据”的候选，作为兜底
                    if value_ok(val):
                        return cid
            except JiraError as e:
                logger.info("字段探测跳过 %s：%s", cid, e)
                continue
        return fallback

    def discover_fields(self, force=False) -> dict:
        """GET /rest/api/2/field，自动定位 Severity / Closed Date 自定义字段 id。
        同名字段不止一个时，以「是否真有数据 + 取值是否合理」挑选，返回 {逻辑字段: id}。"""
        if self._field_map is not None and not force:
            return self._field_map
        if not force:
            cached_map = edart_cache.load_field_map(self.base_url)
            if cached_map:
                fmap = dict(_SYSTEM_FIELDS)
                fmap.update(cached_map)
                self._field_map = fmap
                logger.debug("eDart 字段映射命中本地缓存：%s", cached_map)
                return fmap
        fields = self._get(f"{_API}/field")
        if not isinstance(fields, list):
            raise JiraError("字段接口 /rest/api/2/field 返回异常。")

        fmap = dict(_SYSTEM_FIELDS)
        sev_levels = {"blocker", "critical", "major", "minor", "trivial"}
        sev = self._pick_custom_field(
            fields, ["severity", "严重级别", "严重程度", "严重"],
            lambda v: str(_extract_option(v)).strip().lower() in sev_levels)
        if sev:
            fmap["severity"] = sev
        else:
            logger.warning("未能定位到有数据的 Severity 自定义字段，严重度列将为空")
        closed = self._pick_custom_field(
            fields, ["closed date", "close date", "关闭日期", "关闭时间"],
            lambda v: bool(_fmt_datetime(v)))
        if closed:
            fmap["closed_date"] = closed
        else:
            logger.warning("未能定位到有数据的 Closed Date 自定义字段，关闭日期列将为空")

        self._field_map = fmap
        edart_cache.save_field_map(self.base_url, fmap)
        logger.info("Jira 字段映射: %s", fmap)
        return fmap

    # ---------- JQL 检索（分页） ----------
    def search(self, jql, fields=None, page_size=100,
               on_progress: Optional[Callable[[int, int, int], None]] = None) -> list:
        """按 JQL 分页拉取 issue，返回原始 issue 列表。
        on_progress(fetched, total, page_no)。"""
        if fields is None:
            try:
                fields = list(self.discover_fields().values())
            except JiraError as e:
                logger.warning("字段自动探测失败，回退系统字段（Severity 等自定义字段可能缺失）：%s", e)
                fields = list(_SYSTEM_FIELDS.values())
        # 兼容调用方传入字符串形式的字段（'summary' 或逗号分隔），统一成列表；
        # 否则 for f in fields 会把字符串当成字符序列迭代，导致字段参数全是单字符而取不到字段。
        if isinstance(fields, str):
            fields = [f.strip() for f in fields.split(',') if f.strip()]
        # 去重并保序
        seen = set()
        field_param = []
        for f in fields:
            if not f or f == "key":
                # 'key' 是 issue 顶层元数据、始终返回，放进 fields 参数反而会让
                # 某些 Jira 版本的字段过滤异常（assignee/components 等被丢弃）。
                continue
            if f not in seen:
                seen.add(f)
                field_param.append(f)

        out = []
        cache_key = edart_cache.cache_key(self.base_url, jql, field_param, page_size)
        hit, cached = edart_cache.lookup(cache_key)
        if hit:
            cached_list = list(cached or [])
            logger.debug("eDart 缓存命中：%s 条（page_size=%s）", len(cached_list), page_size)
            if on_progress:
                on_progress(len(cached_list), len(cached_list), 1)
            return cached_list

        start = 0
        page = 0
        total = None
        while True:
            page += 1
            params = {
                "jql": jql,
                "startAt": start,
                "maxResults": page_size,
                "fields": ",".join(field_param),
            }
            data = self._get(f"{_API}/search", params=params)
            batch = data.get("issues", []) or []
            if total is None:
                total = int(data.get("total", len(batch)))
            out.extend(batch)
            if on_progress:
                on_progress(len(out), total if total is not None else len(out), page)
            # 终止条件：拿完 / 本页为空 / 服务端限制导致不足
            if not batch:
                break
            start += len(batch)
            if total is not None and start >= total:
                break
            # 服务端可能把 maxResults 限制为更小的值（如自建实例上限100），
            # 必须以响应里实际声明的 maxResults 判断是否末页，而不是请求的 page_size。
            actual_page = int(data.get('maxResults') or len(batch) or page_size)
            if len(batch) < actual_page:
                break
            if page >= 200:  # 安全上限：200*1000=20万
                logger.warning("Jira 拉取达到 200 页安全上限，停止分页")
                break
        edart_cache.store(cache_key, tuple(out))
        return out

    @staticmethod
    def build_jql(project_key="", jql="", incremental_days=None) -> str:
        if jql and jql.strip():
            return jql.strip()
        conds = []
        if project_key:
            conds.append(f"project = {project_key.strip()}")
        if incremental_days:
            try:
                d = int(incremental_days)
                if d > 0:
                    since = (_dt.date.today() - _dt.timedelta(days=d)).strftime("%Y-%m-%d")
                    conds.append(f'updated >= "{since}"')
            except Exception as e:
                logger.debug('忽略异常: %s', e)
        if not conds:
            # 没有任何过滤条件时给一个安全兜底（按更新时间倒序）
            return "ORDER BY updated DESC"
        return " AND ".join(conds) + " ORDER BY updated DESC"

    # ---------- 单 issue 详情 / 附件下载（CR 根因分析用） ----------
    DEFAULT_ISSUE_FIELDS = (
        'summary,status,components,assignee,reporter,priority,issuetype,created,updated,'
        'resolutiondate,resolution,fixVersions,versions,labels,description,attachment,comment'
    )

    def get_issue(self, issue_key, fields=None, expand=None):
        """获取单个 issue 详情（含 description / comment / attachment）。"""
        params = {}
        if fields:
            params['fields'] = fields if isinstance(fields, str) else ','.join(fields)
        if expand:
            params['expand'] = expand if isinstance(expand, str) else ','.join(expand)
        return self._get(f'{_API}/issue/{issue_key}', params=params or None)

    def download_attachment(self, url, max_bytes=30 * 1024 * 1024):
        """流式下载附件二进制，复用认证 / 限流 / 重试；超过 max_bytes 抛错。"""
        if not url:
            raise JiraError('附件地址为空')
        last = ''
        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                resp = self.session.get(url, timeout=max(self.timeout, 90),
                                        allow_redirects=True, stream=True)
            except requests.RequestException as e:
                raise JiraError(f'附件下载失败：{type(e).__name__}: {e}')
            code = resp.status_code
            if code in (401, 403):
                raise JiraError(f'无权下载附件（HTTP {code}），请确认 Token 对该单有访问权限')
            if code == 404:
                raise JiraError('附件不存在（HTTP 404），可能已被删除')
            if code == 429 or code >= 500:
                last = (resp.text or '')[:200]
                resp.close()
                if attempt < self.max_retries:
                    time.sleep(self._retry_after(resp, attempt))
                    continue
                raise JiraError(f'附件下载失败 HTTP {code}：{last}')
            if code >= 400:
                resp.close()
                raise JiraError(f'附件下载失败 HTTP {code}')
            buf = io.BytesIO()
            total = 0
            for chunk in resp.iter_content(1024 * 256):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    resp.close()
                    raise JiraError(
                        f'附件超过 {max_bytes // 1024 // 1024}MB 上限，已跳过该附件')
                buf.write(chunk)
            resp.close()
            self._last_request_ts = time.monotonic()
            return buf.getvalue()
        raise JiraError(f'附件下载重试耗尽：{last}')

    # ---------- 转 CSV 行 ----------
    def list_projects(self, limit=500):
        """列出当前凭据可访问的全部项目，返回 [{'key','name','projectTypeKey'}]，按 key 排序。"""
        try:
            data = self._get(f'{_API}/project', params={'maxResults': limit})
        except Exception:
            # 部分 Data Center 版本不接受 maxResults 参数，退回无参请求
            data = self._get(f'{_API}/project')
        out = []
        if isinstance(data, list):
            for p in data:
                if not isinstance(p, dict):
                    continue
                key = (p.get('key') or '').strip()
                if not key:
                    continue
                out.append({'key': key,
                            'name': (p.get('name') or key).strip(),
                            'projectTypeKey': p.get('projectTypeKey') or ''})
        out.sort(key=lambda x: x['key'].upper())
        return out

    def resolve_project(self, text, projects=None):
        """把用户输入（Project Key 或项目名称的全部/片段）解析为项目。
        返回 (project_or_None, candidates)：
          唯一命中 -> (project, [])；多个候选 -> (None, [cand...])；无命中 -> (None, [])。
        """
        q = (text or '').strip()
        if not q:
            return None, []
        if projects is None:
            projects = self.list_projects()
        qu = q.upper()
        exact_key = [p for p in projects if p['key'].upper() == qu]
        if exact_key:
            return exact_key[0], []
        exact_name = [p for p in projects if p['name'].upper() == qu]
        if len(exact_name) == 1:
            return exact_name[0], []
        cand = [p for p in projects
                if p['key'].upper().startswith(qu)
                or qu in p['name'].upper()
                or p['name'].upper() in qu]
        seen, uniq = set(), []
        for p in cand:
            if p['key'] not in seen:
                seen.add(p['key'])
                uniq.append(p)
        if len(uniq) == 1:
            return uniq[0], []
        if len(uniq) > 1:
            return None, uniq
        return None, []

    def issues_to_rows(self, issues, field_map=None) -> list:
        """把 Jira issue 列表转成 [表头, 行...] 二维数组，列对齐 CSV_HEADERS。"""
        fmap = field_map or self.discover_fields()
        sev_id = fmap.get("severity")
        closed_id = fmap.get("closed_date")

        def f(issue, fid):
            if not fid:
                return None
            return (issue.get("fields") or {}).get(fid)

        rows = [list(CSV_HEADERS)]
        for issue in issues:
            fields = issue.get("fields") or {}
            key = issue.get("key", "")
            summary = (fields.get("summary") or "").strip()
            status = _names(fields.get("status"))
            a = fields.get("assignee") or {}
            # 与 Jira 导出 CSV 的 Assignee 口径对齐：优先登录账号(name/邮箱)而非显示名，
            # 保证 API 拉取与历史 CSV 的同一经办人能聚合到一起（知识图谱/人均统计）。
            assignee = a.get("name") or a.get("emailAddress") or a.get("displayName") or ""
            components = _names(fields.get("components"))
            labels = " ".join(fields.get("labels") or [])  # Jira labels 空格分隔
            created = _fmt_datetime(fields.get("created"))
            resolved = _fmt_datetime(fields.get("resolutiondate"))
            fix_versions = _names(fields.get("fixVersions"))
            severity = _extract_option(f(issue, sev_id)) if sev_id else ""
            closed = _fmt_datetime(f(issue, closed_id)) if closed_id else ""
            issue_type = _names(fields.get("issuetype"))
            priority = _names(fields.get("priority"))

            rows.append([
                key, summary, issue_type, status, str(assignee).strip(), components, labels,
                created, resolved, fix_versions, priority, severity, closed,
            ])
        return rows


# ==================== 配置持久化 ====================
CONFIG_VERSION = 1
DEFAULT_CONFIG = {
    "base_url": "",
    "auth_mode": "dc",        # dc | cloud
    "email": "",
    "project_key": "",
    "default_jql": "",
    "incremental_days": 7,
    "verify_ssl": True,
    # 全量 1 万条 CR 时单页响应较大，120s 读超时会频繁触发；
    # 8 次重试 × 120s 又会让一次刷新拖到十几分钟，所以放宽单次、收紧次数。
    "timeout": 240,
    "max_retries": 4,
    "min_interval": 1.0,
    # token 单独存，GET 时脱敏
}


def config_path(data_dir) -> str:
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "edart_config.json")


def load_config(data_dir) -> dict:
    p = config_path(data_dir)
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as fp:
                saved = json.load(fp)
            if isinstance(saved, dict):
                cfg.update({k: saved.get(k, cfg[k]) for k in DEFAULT_CONFIG})
                cfg["token"] = saved.get("token", "")
        except Exception as e:
            logger.warning("读取 eDart 配置失败: %s", e)
            cfg["token"] = ""
    else:
        cfg["token"] = ""
    return cfg


def save_config(data_dir, data: dict, keep_token="") -> dict:
    """保存配置；data 中 token 为空（或脱敏掩码）时保留原 token。"""
    old = load_config(data_dir)
    cfg = dict(DEFAULT_CONFIG)
    cfg["base_url"] = (data.get("base_url") or old["base_url"]).strip()
    cfg["auth_mode"] = data.get("auth_mode") or old["auth_mode"]
    cfg["email"] = data.get("email", old["email"]).strip()
    cfg["project_key"] = data.get("project_key", old["project_key"]).strip()
    cfg["default_jql"] = data.get("default_jql", old["default_jql"]).strip()
    try:
        cfg["incremental_days"] = int(data.get("incremental_days", old["incremental_days"]))
    except Exception:
        cfg["incremental_days"] = old["incremental_days"]
    cfg["verify_ssl"] = bool(data.get("verify_ssl", old["verify_ssl"]))

    token = data.get("token", "") or ""
    if not token or set(token) <= {"*"}:  # 空或全是掩码 * -> 保留原值
        token = old.get("token") or keep_token
    cfg["token"] = token

    with open(config_path(data_dir), "w", encoding="utf-8") as fp:
        json.dump(cfg, fp, ensure_ascii=False, indent=2)
    return cfg


def public_config(cfg: dict) -> dict:
    """返回给前端的脱敏配置（不含明文 token）。"""
    out = {k: v for k, v in cfg.items() if k != "token"}
    out["has_token"] = bool(cfg.get("token"))
    out["token_hint"] = ("*" * 8) if cfg.get("token") else ""
    return out


def client_from_config(cfg: dict) -> JiraClient:
    return JiraClient(
        base_url=cfg.get("base_url", ""),
        auth_mode=cfg.get("auth_mode", "dc"),
        email=cfg.get("email", ""),
        token=cfg.get("token", ""),
        verify_ssl=cfg.get("verify_ssl", True),
        timeout=cfg.get("timeout", 120),
        max_retries=cfg.get("max_retries", 8),
        min_interval=cfg.get("min_interval", 1.0),
    )


def write_rows_to_csv(rows, csv_path) -> int:
    """把二维数组以 utf-8-sig、标准 CSV 转义写盘，返回数据行数（不含表头）。"""
    import csv
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp, quoting=csv.QUOTE_MINIMAL)
        for row in rows:
            writer.writerow(["" if c is None else c for c in row])
    return max(0, len(rows) - 1)
