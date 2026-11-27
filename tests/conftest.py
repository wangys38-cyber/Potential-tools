# -*- coding: utf-8 -*-
"""测试夹具：CI 缺少被 .gitignore 排除的业务快照时，从 tests/fixtures 补种。

本地开发目录已有真实数据，因此只在目标文件缺失时复制，绝不覆盖。
"""
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / 'data'
FIXTURE_DIR = Path(__file__).resolve().parent / 'fixtures' / 'data'


def _seed_missing_data():
    if not FIXTURE_DIR.exists():
        return
    for src in FIXTURE_DIR.rglob('*'):
        if src.is_dir():
            continue
        dst = DATA_DIR / src.relative_to(FIXTURE_DIR)
        if dst.exists():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


_seed_missing_data()


@pytest.fixture(scope='session')
def project_cache_dir():
    """真实快照目录；缺失时直接跳过依赖真实数据的用例。"""
    path = DATA_DIR / 'project_cache'
    if not (path / 'EKSANTOS.json').exists():
        pytest.skip('缺少 data/project_cache 真实快照')
    return path
