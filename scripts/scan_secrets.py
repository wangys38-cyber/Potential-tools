# -*- coding: utf-8 -*-
"""提交前 / CI 密钥与内部域名扫描（V10.0 P4）。

用法：
    python scripts/scan_secrets.py            # 只扫本次暂存的文件（git 钩子用）
    python scripts/scan_secrets.py --all      # 扫全部已跟踪文件（CI 用）
    python scripts/scan_secrets.py path1 path2

命中即 exit 1，阻止提交 / 合并。规则本身写在本文件里，扫描时跳过本文件。
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SELF = os.path.relpath(os.path.abspath(__file__), ROOT).replace('\\', '/')

SKIP_DIRS = ('.venv', 'node_modules', 'data', 'logs', '.git', '__pycache__')
SKIP_SUFFIX = ('.png', '.jpg', '.jpeg', '.gif', '.ico', '.pdf', '.docx', '.xlsx',
               '.zip', '.pyc', '.woff', '.woff2', '.ttf', '.db', '.sqlite')

RULES = [
    ('私钥', re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----')),
    ('AWS Access Key', re.compile(r'AKIA[0-9A-Z]{16}')),
    ('Slack Token', re.compile(r'xox[baprs]-[0-9A-Za-z-]{10,}')),
    ('飞书/企业微信 Webhook', re.compile(r'https://(?:open\.feishu\.cn|oapi\.dingtalk\.com)/open-apis/bot/v2/hook/[0-9a-fA-F-]{16,}')),
    ('GitHub Token', re.compile(r'gh[pousr]_[A-Za-z0-9]{30,}')),
    ('通用密钥赋值', re.compile(
        r'(?i)(?:api[_-]?key|secret[_-]?key|access[_-]?token|password|passwd)\s*[=:]\s*'
        r'["\'][A-Za-z0-9_\-/+]{16,}["\']')),
    ('内网地址', re.compile(r'\b(?:10|172)\.\d{1,3}\.\d{1,3}\.\d{1,3}\b')),
]


def _org_rules():
    """内部域名规则按部署环境加载，不写死在仓库里。

    配置来自 config/org_profile.json（gitignore 排除）的 email_domains，
    仓库默认没有任何域名，别人克隆后扫描器仍然可用，只是这条规则为空。
    """
    try:
        sys.path.insert(0, ROOT)
        from services import org_profile
        pattern = org_profile.internal_domain_patterns()
    except Exception:
        pattern = None
    return [('内部域名', pattern)] if pattern else []


RULES = RULES + _org_rules()

# 放置示例/占位值不算命中
PLACEHOLDER = re.compile(r'(?i)(your|example|dummy|placeholder|xxx+|<|\$\{|changeme|test_?token)')


GIT_CANDIDATES = [
    os.environ.get('GIT_EXE', ''),
    'git',
    r'C:\Program Files\Git\cmd\git.exe',
    r'C:\Program Files (x86)\Git\cmd\git.exe',
]


def _git_exe():
    for cand in GIT_CANDIDATES:
        if not cand:
            continue
        if cand == 'git' or os.path.isfile(cand):
            try:
                subprocess.check_output([cand, '--version'], stderr=subprocess.DEVNULL)
                return cand
            except Exception:
                continue
    return 'git'


def _git(*args):
    out = subprocess.check_output([_git_exe(), '-C', ROOT] + list(args), text=True,
                                  stderr=subprocess.DEVNULL)
    return [l.strip() for l in out.splitlines() if l.strip()]


def staged_files():
    return _git('diff', '--cached', '--name-only', '--diff-filter=ACMR')


def tracked_files():
    return _git('ls-files')


def _is_skipped(rel):
    if rel.replace('\\', '/') == SELF:
        return True
    parts = rel.replace('\\', '/').split('/')
    if any(p in SKIP_DIRS for p in parts[:-1]):
        return True
    return rel.lower().endswith(SKIP_SUFFIX)


def scan_file(rel):
    path = os.path.join(ROOT, rel)
    if not os.path.isfile(path):
        return []
    hits = []
    try:
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            for no, line in enumerate(f, 1):
                if len(line) > 500:
                    continue
                for name, pat in RULES:
                    m = pat.search(line)
                    if not m:
                        continue
                    if PLACEHOLDER.search(m.group(0)):
                        continue
                    hits.append('%s:%d [%s] %s' % (rel, no, name, m.group(0)[:60]))
    except Exception as e:
        hits.append('%s [读取失败] %s' % (rel, e))
    return hits


def main(argv):
    targets = [a for a in argv if not a.startswith('-')]
    if '--all' in argv:
        targets = tracked_files()
    elif not targets:
        targets = staged_files()

    all_hits = []
    for rel in targets:
        if _is_skipped(rel):
            continue
        all_hits.extend(scan_file(rel))

    if all_hits:
        print('发现 %d 处疑似密钥/内部域名，提交被阻断：' % len(all_hits))
        for h in all_hits:
            print('  ' + h)
        return 1
    print('扫描通过：%d 个文件，未发现密钥或内部域名。' % len(targets))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
