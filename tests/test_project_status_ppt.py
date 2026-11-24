# -*- coding: utf-8 -*-
"""所有项目状态 PPT 生成器测试。"""
import json

from pptx import Presentation

from services import pa_snapshot
from services.project_status_ppt import build_all_projects_pptx


def _snap(key, name, total, unresolved, bc, fail, pass_n):
    return {
        'project_key': key, 'project_name': name,
        'generated_at': '2026-11-20 18:00',
        'stats': {'total': total, 'unresolved': unresolved,
                  'bc_unresolved': bc, 'fail': fail, 'pass': pass_n},
        'modules': [{'module': 'OTA', 'fail': True, 'bc': bc, 'unresolved': unresolved}],
        'unresolved_bc': [
            {'id': f'{key}-1', 'title': 'Camera freeze on resume', 'module': 'OTA',
             'sev': 'blocker', 'status': 'New', 'num': 1},
        ] if bc else [],
        'unresolved_severity_counts': {'blocker': bc and 1 or 0,
                                      'critical': max(bc - 1, 0), 'major': 3},
    }


def test_build_all_projects_pptx(tmp_path, monkeypatch):
    cache = tmp_path / 'project_cache'
    cache.mkdir()
    monkeypatch.setattr(pa_snapshot, 'CACHE_DIR', str(cache))
    (cache / 'EKSANTOS.json').write_text(
        json.dumps(_snap('EKSANTOS', 'Santos', 100, 10, 2, 1, 4)), encoding='utf-8')
    (cache / 'EKATLAS.json').write_text(
        json.dumps(_snap('EKATLAS', 'Atlas', 200, 40, 6, 3, 2)), encoding='utf-8')
    (cache / '_projects.json').write_text('{}', encoding='utf-8')

    out = tmp_path / 'out'
    path, filename, count = build_all_projects_pptx(str(out))

    assert count == 2
    assert filename.endswith('.pptx')
    prs = Presentation(path)
    # 封面 + 风险 + 2 个项目 + 口径页
    assert len(prs.slides) == 5
    text = '\n'.join(shape.text_frame.text for slide in prs.slides
                     for shape in slide.shapes if shape.has_text_frame)
    assert 'Atlas' in text and 'Santos' in text
    assert '39,202' not in text  # 只使用测试快照，不串真实数据
