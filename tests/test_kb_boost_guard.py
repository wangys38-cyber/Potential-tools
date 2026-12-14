"""守护：语义触发不得挤占全部检索名额（P1-3 评测集暴露的两个 bug）。

背景：排期/指标触发原本把全库命中 chunk 全量塞进 boosted（95 条 / 1963 条），
`top_k - len(boosted)` 直接算成 0，精排被旁路，排期类提问返回的是"库里前几份
含甘特图字样的文档"。这里锁住三件事：空表不参与 boost、同文档只留一份、
boosted 名额有上限且落选者回到 normal 参赛。
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.ai.knowledge_base import (  # noqa: E402
    BOOST_MIN_TEXT,
    _boost_text,
    _cap_boosted,
)


EMPTY_SCHEDULE_CHUNK = (
    "【文档：Watch ODM project schedule】【分类：项目计划】 【Excel 表格数据】 "
    "文件包含 1 个工作表: Sheet1  === 工作表: Sheet1 === "
    "【Watch ODM project schedule.xlsx - Sheet1工作表 - 项目计划/排期/Schedule】 "
    "（识别为甘特图/排计划格式）  "
)

REAL_SCHEDULE_CHUNK = (
    "【文档：Schedule Simulation】【分类：项目计划】 【Excel 表格数据】 文件包含 2 个工作表: Project, Key_parts "
    "=== 工作表: Project === 【Female - POR】 POR exit: 2026-12-04、TR: 2026-12-04、"
    "DVT1 Start: 2027-04-08、DVT1 Exit: 2027-05-25、PVT Start: 2027-05-14、"
    "PVT Exit: 2027-06-16、TR-OK2S: 31.857142857142858"
)


def _cand(doc_id, title="", content="", score=2.0, **meta):
    return {
        "content": content,
        "metadata": {"doc_id": doc_id, "title": title, **meta},
        "score": score,
        "source": "boosted",
        "_did": doc_id,
    }


def test_boost_text_strips_doc_and_sheet_header():
    stripped = _boost_text(EMPTY_SCHEDULE_CHUNK)
    assert "【文档：" not in stripped
    assert "【分类：" not in stripped
    assert "文件包含 1 个工作表" not in stripped


def test_empty_schedule_chunk_is_under_threshold():
    """只剩表头的工作表不算有效内容——它曾是排期类提问里永远的第一名。"""
    assert len(_boost_text(EMPTY_SCHEDULE_CHUNK)) < BOOST_MIN_TEXT


def test_real_schedule_chunk_passes_threshold():
    assert len(_boost_text(REAL_SCHEDULE_CHUNK)) > BOOST_MIN_TEXT
    assert "DVT1" in _boost_text(REAL_SCHEDULE_CHUNK)


def test_cap_boosted_limits_docs_and_demotes_rest():
    boosted = [_cand(f"doc_{i:02d}", title=f"文档{i}", content="x" * 400) for i in range(10)]
    normal = [_cand("doc_plain", title="普通", content="y" * 100, score=0.02)]

    kept, rest = _cap_boosted(boosted, normal, "Arceau Lite 27 的排期", top_k=5)

    kept_docs = {c["metadata"]["doc_id"] for c in kept}
    assert len(kept_docs) == 3, "boosted 最多占 min(3, top_k-1) 个名额"
    assert len({c["metadata"]["doc_id"] for c in rest}) == 8, "落选者必须回到 normal 参赛"
    assert all(c["score"] == 1.98 for c in rest if c["source"].endswith("+demoted"))
    assert any(c["metadata"]["doc_id"] == "doc_plain" for c in rest)


def test_cap_boosted_keeps_asked_project_first():
    """问题点名 Santos 时，别拔掉 Santos 的文档去留一份无关长文档。"""
    boosted = [
        _cand("doc_other", title="Arceau_27_SWPD_Workbook", content="排期" * 300),
        _cand("doc_santos", title="Santos_26_SWPD_Workbook", content="排期" * 10),
        _cand("doc_x1", title="Harmony_27_SWPD_Workbook", content="排期" * 100),
        _cand("doc_x2", title="Andes_27_SWPD_Workbook", content="排期" * 100),
        _cand("doc_x3", title="Madison_27_SWPD_Workbook", content="排期" * 100),
    ]
    kept, _ = _cap_boosted(boosted, [], "Santos 26 的下一版软件什么时候发布", top_k=5)
    assert "doc_santos" in {c["metadata"]["doc_id"] for c in kept}


def test_cap_boosted_prefers_token_hits():
    """问题里的 DVT1/PVT 应该把真正写着这两个词的文档顶上来。"""
    boosted = [
        _cand("doc_long", title="Santos 执行摘要 W38", content="进度与风险" * 200),
        _cand("doc_sim", title="Schedule Simulation", content="DVT1 Start / PVT Exit / DVT1 与 PVT 间隔" * 5),
        _cand("doc_a", title="A", content="z" * 100),
        _cand("doc_b", title="B", content="z" * 100),
    ]
    kept, _ = _cap_boosted(boosted, [], "排期模拟里 DVT1 到 PVT 之间留了多少周", top_k=5)
    assert "doc_sim" in {c["metadata"]["doc_id"] for c in kept}


def test_cap_boosted_merges_same_doc_chunks():
    boosted = [
        _cand("doc_same", content="a" * 50),
        _cand("doc_same", content="b" * 50),
        _cand("doc_2", content="c" * 50),
    ]
    kept, rest = _cap_boosted(boosted, [], "随便问问", top_k=5)
    assert len(kept) == 3, "名额没超时不动候选，同文档的 chunk 由后续聚合合并"
    assert not rest


def test_cap_boosted_noop_when_empty():
    kept, rest = _cap_boosted([], [_cand("doc", score=0.1)], "q", top_k=5)
    assert kept == []
    assert len(rest) == 1