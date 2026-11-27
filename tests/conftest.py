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


def _seed_plans():
    """CI 的临时库里没有计划库，导入 tests/fixtures/data/plans.json。

    本地已有 EKSANTOS 计划时直接返回，不做任何写入。
    """
    import json

    fixture = FIXTURE_DIR / 'plans.json'
    if not fixture.exists():
        return
    try:
        from db.base import engine, init_db
        from sqlalchemy import text
    except Exception:
        return
    try:
        init_db()  # 临时库里还没有表，先按 schema 建好再插种子
        import routes.plans  # noqa: F401  plans 表在其模块导入时创建
    except Exception as e:
        print('seed plans: init failed: %s' % e)
        return
    rows = json.loads(fixture.read_text(encoding='utf-8'))
    try:
        with engine.begin() as conn:
            existing = conn.execute(text('select meta from plans')).fetchall()
            if any('EKSANTOS' in (r[0] or '') for r in existing):
                return
            for row in rows:
                conn.execute(text(
                    'insert or ignore into plans '
                    '(id, user_id, name, project_type, start_date, source, nodes, meta, created_at, updated_at) '
                    'values (:id, :user_id, :name, :project_type, :start_date, :source, :nodes, :meta, '
                    ':created_at, :updated_at)'
                ), row)
    except Exception as e:  # 表未建好等场景不应阻断测试收集
        print('seed plans skipped: %s' % e)


_seed_plans()


@pytest.fixture(scope='session')
def project_cache_dir():
    """真实快照目录；缺失时直接跳过依赖真实数据的用例。"""
    path = DATA_DIR / 'project_cache'
    if not (path / 'EKSANTOS.json').exists():
        pytest.skip('缺少 data/project_cache 真实快照')
    return path
