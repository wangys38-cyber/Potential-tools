# -*- coding: utf-8 -*-
"""项目助手通用判定（V10.0 P4 拆分自 services/project_assistant.py）。

功能性问题判定、iOS 模块判定、模型输出取文本。纯函数，无副作用。
"""
import re

_PROJECT_KEY_RE = re.compile(r'\b(EK[A-Z0-9_]+)\b(?!-\d)')
_INTERNAL_RESULT_KEYS = {
    'project_key', 'key', 'action_key', 'jql', 'tool_input', 'tool_name',
    'execution_id', 'session_id', 'run_id', 'id',
}


def localize_project_keys(text):
    """只替换最终用户可见文本里的独立项目 Key，保留 EKSANTOS-9047 这类 CR 号。

    反引号内的内容视为内部标识（JQL、Key、代码），不替换。
    """
    if not isinstance(text, str) or not text:
        return text
    try:
        from services.pa_snapshot import list_project_choices
        names = {str(p.get('key') or '').upper(): (p.get('name') or '').strip()
                 for p in list_project_choices()}
    except Exception:
        names = {}
    if not any(v and v != k for k, v in names.items()):
        return text

    def _replace(segment):
        def _one(m):
            key = m.group(1).upper()
            name = names.get(key)
            return name if name and name != key else m.group(0)
        return _PROJECT_KEY_RE.sub(_one, segment)

    parts = re.split(r'(`[^`]*`|```[\s\S]*?```)', text)
    return ''.join(p if i % 2 else _replace(p) for i, p in enumerate(parts))


def localize_result(value):
    """递归处理最终结果里的用户可见字符串，跳过内部字段。"""
    if isinstance(value, str):
        return localize_project_keys(value)
    if isinstance(value, list):
        return [localize_result(v) for v in value]
    if isinstance(value, dict):
        return {k: (v if str(k) in _INTERNAL_RESULT_KEYS or str(k).endswith('_key')
                    else localize_result(v))
                for k, v in value.items()}
    return value
def _chunk_text(chunk):
    if isinstance(chunk, str):
        return chunk
    return getattr(chunk, 'content', None) or str(chunk)


def _is_ios_module(module):
    """判断是否为 iOS APP 模块"""
    m = (module or '').lower()
    return ('ios' in m) or ('ios_app' in m) or ('apps - ios' in m) or ('apps-ios' in m)


# 非功能性问题关键词（本地化/文案/纯UI/文档/测试/流程等）
_NON_FUNCTIONAL_KEYWORDS = (
    '本地化', 'localize', 'localization', '翻译', 'translation', 'translate',
    '文案', 'copy', 'text', 'string', '字串',
    '界面', '颜色', 'color', 'colour', '字体', 'font',
    '布局', 'layout', '样式', 'style', '主题', 'theme', '皮肤', 'skin',
    '文档', 'doc', 'document', '帮助', 'help', 'faq', '指南', 'guide', '教程', 'tutorial',
    '说明', 'manual', 'release note', '更新日志', 'changelog',
    '测试用例', 'case', 'mock', '桩', 'stub', '自动化测试', 'automat',
    '流程', 'process', '规范', 'standard', '标准', '评审', 'review', '审计', 'audit',
    '会议', 'meeting', '培训', 'training', '支持', 'support',
    '版本', 'version', '发布', 'release', '打包', 'build', '编译', 'compile',
    '权限', 'permission', '证书', 'certificate', '签名', 'sign', '密钥', 'key',
)


def _is_functional_issue(title, module=''):
    """判断是否为功能性问题（排除本地化/文案/UI/文档/测试等非功能性问题）"""
    text = ((title or '') + ' ' + (module or '')).lower()
    for kw in _NON_FUNCTIONAL_KEYWORDS:
        if kw in text:
            return False
    return True

