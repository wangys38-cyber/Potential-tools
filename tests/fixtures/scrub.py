# -*- coding: utf-8 -*-
"""一次性脱敏脚本：把 tests/fixtures/data 下的真实业务数据替换为合成内容。

保留结构、ID、模块名与数值分布（测试依赖这些），清空/替换所有真实的
问题标题、负责人邮箱、项目名与内部报表链接。运行后脚本自身删除。
"""
import json
import pathlib
import re

FIX = pathlib.Path(__file__).resolve().parent / 'data'
EMAIL_RE = re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}')


def _title(i):
    return '示例问题 %03d：演示用标题' % i


def scrub_issue(item, i):
    if not isinstance(item, dict):
        return
    if 'title' in item:
        item['title'] = _title(i)
    for key in ('developer', 'assignee', 'reporter', 'owner'):
        if item.get(key):
            item[key] = 'user%03d@example.com' % i
    for key, value in list(item.items()):
        if isinstance(value, str) and EMAIL_RE.search(value):
            item[key] = EMAIL_RE.sub('user%03d@example.com' % i, value)


def scrub_snapshot(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    data['project_name'] = '示例项目'
    if isinstance(data.get('stats'), dict) and 'project' in data['stats']:
        data['stats']['project'] = '示例项目'
    n = 0
    for module in data.get('modules') or []:
        for issue in module.get('top_list') or []:
            n += 1
            scrub_issue(issue, n)
    for issue in data.get('unresolved_bc') or []:
        n += 1
        scrub_issue(issue, n)
    data['source_base_url'] = 'https://jira.example.com'
    if isinstance(data.get('module_md'), str):
        data['module_md'] = '## 示例模块汇总\n\n| 模块 | 未解决BC |\n|---|---|\n| 示例模块 | 0 |\n'
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    return n


def scrub_projects(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    projects = data.get('projects') or []
    for i, p in enumerate(projects, 1):
        if p.get('name'):
            p['name'] = '示例项目 %02d' % i
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


def scrub_ebl(path):
    data = json.loads(path.read_text(encoding='utf-8'))

    def walk(node):
        if isinstance(node, dict):
            for key, value in list(node.items()):
                if key in ('report_url', 'url', 'link'):
                    node[key] = ''
                elif key in ('report', 'chart') and isinstance(value, str):
                    node[key] = '示例报表'
                elif key == 'project_name' and isinstance(value, str):
                    node[key] = '示例项目'
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


def main():
    total = 0
    for path in sorted((FIX / 'project_cache').glob('*.json')):
        if path.name == '_projects.json':
            scrub_projects(path)
        else:
            total += scrub_snapshot(path)
    for path in sorted(FIX.glob('ebl_*.json')):
        scrub_ebl(path)
    print('scrubbed issues:', total)


if __name__ == '__main__':
    main()