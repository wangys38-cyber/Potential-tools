# -*- coding: utf-8 -*-
"""应用版本的唯一来源（V10.0 P4）。

所有位置（页面、邮件页脚、日志、API）都必须从这里取版本号：
    from version import APP_VERSION
发布时只改这里，并同步 CHANGELOG.md / ROADMAP_12.0.md。
"""
APP_VERSION = '13.12.10'


def version_label(prefix='v'):
    """展示用短标签，例如 v10.0（去掉补零位）。"""
    parts = APP_VERSION.split('.')
    short = '.'.join(parts[:2]) if len(parts) >= 2 else APP_VERSION
    return f'{prefix}{short}'

