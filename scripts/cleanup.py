# -*- coding: utf-8 -*-
"""磁盘占用体检 + 安全清理。

只清「可再生、不影响登录态与数据」的东西：
  - __pycache__ / .pytest_cache
  - Playwright profile 里的 Cache / Code Cache / GPUCache / ShaderCache
  - 轮转出来的旧日志（app.log.N）

不动：venv、data 业务文件、backup 快照、浏览器 Cookies/Login Data。

用法：
    python scripts/cleanup.py            # 只体检
    python scripts/cleanup.py --apply    # 执行清理
"""
import argparse
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAFE_DIRS = [
    'data/ebl_browser_profile/Profile 1/Cache',
    'data/ebl_browser_profile/Profile 1/Code Cache',
    'data/ebl_browser_profile/Profile 1/GPUCache',
    'data/ebl_browser_profile/Default/Cache',
    'data/ebl_browser_profile/Default/Code Cache',
    'data/ebl_browser_profile/Default/GPUCache',
    'data/ebl_browser_profile/ShaderCache',
    'data/ebl_browser_profile/GrShaderCache',
    'data/ebl_browser_profile/optimization_guide_model_store',
    'data/ebl_browser_profile/component_crx_cache',
]


def dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
    return total


def human(n: int) -> str:
    n = float(n)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return '%.1f %s' % (n, unit)
        n /= 1024
    return '%.1f GB' % n


def collect_targets():
    """返回 [(描述, 路径, 类型)]，类型 dir/file。"""
    targets = []
    for p in ROOT.rglob('__pycache__'):
        if 'venv' not in p.parts and '.venv' not in p.parts:
            targets.append(('Python 缓存', p, 'dir'))
    cache = ROOT / '.pytest_cache'
    if cache.exists():
        targets.append(('pytest 缓存', cache, 'dir'))
    for rel in SAFE_DIRS:
        p = ROOT / rel
        if p.exists():
            targets.append(('浏览器缓存', p, 'dir'))
    logs = sorted((ROOT / 'logs').glob('app.log.*'))
    for p in logs:
        targets.append(('旧日志', p, 'file'))
    return targets


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--apply', action='store_true')
    args = ap.parse_args()

    print('== 目录体检 ==')
    for label, rel in [('venv', 'venv'), ('data', 'data'), ('backup', 'backup'),
                       ('logs', 'logs'), ('浏览器 profile', 'data/ebl_browser_profile')]:
        p = ROOT / rel
        print('%-14s %10s  %s' % (label, human(dir_size(p)), p))

    targets = collect_targets()
    total = sum(dir_size(p) if kind == 'dir' else p.stat().st_size for _, p, kind in targets)
    print('\n== 可安全清理 ==')
    for label, p, _kind in targets:
        size = dir_size(p) if _kind == 'dir' else p.stat().st_size
        print('%-10s %10s  %s' % (label, human(size), p.relative_to(ROOT)))
    print('合计可释放: %s' % human(total))

    if not args.apply:
        print('\n未执行清理（加 --apply 生效）')
        return

    freed = 0
    for _label, p, kind in targets:
        try:
            if kind == 'dir':
                freed += dir_size(p)
                shutil.rmtree(p)
            else:
                freed += p.stat().st_size
                p.unlink()
        except OSError as e:
            print('跳过 %s: %s' % (p, e))
    print('\n已释放: %s' % human(freed))


if __name__ == '__main__':
    main()
