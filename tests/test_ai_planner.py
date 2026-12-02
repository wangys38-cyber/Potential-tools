# -*- coding: utf-8 -*-
from types import SimpleNamespace

from services.ai_planner import AIPlanner
from services.agent_tools import _extract_cr_rows


def test_fallback_plan_uses_create_cr_for_table_request():
    planner = AIPlanner()
    plan = planner._fallback_plan(
        "根据表格内容创建CR，注意不要重复\n\n"
        "[用户附带表格，已解析出如下节点数据]\n"
        "节点 | 工期(周) | 日期 | 负责人 | 说明\n"
        "蓝牙断连 | 1 | 2026-11-20 | Wang | 偶发\n"
        "NFC 无响应 | 1 | 2026-11-21 | Wang | 必现"
    )
    assert plan.summary.startswith("根据表格内容创建 CR")
    assert [(s.tool_name, s.tool_input) for s in plan.steps] == [
        ("create_cr", {"project_key": ""})
    ]


def test_extract_cr_rows_from_plain_table_text():
    ctx = SimpleNamespace(data={
        "sheet_text": "节点 | 工期(周) | 日期 | 负责人 | 说明\n"
                      "蓝牙断连 | 1 | 2026-11-20 | Wang | 偶发\n"
                      "NFC 无响应 | 1 | 2026-11-21 | Wang | 必现"
    })
    assert _extract_cr_rows({}, ctx) == ["蓝牙断连", "NFC 无响应"]


def test_parse_plan_response_accepts_json_fence_and_trailing_text():
    planner = AIPlanner()
    fenced = (
        "```json\n"
        '{"summary":"创建CR","steps":[{"id":"step_1","tool_name":"create_cr",'
        '"tool_input":{"project_key":""}}]}\n'
        "```"
    )
    assert planner._parse_plan_response(fenced)["steps"][0]["tool_name"] == "create_cr"

    trailing = (
        '这里是计划：\n'
        '{"summary":"创建CR","steps":[{"id":"step_1","tool_name":"create_cr",'
        '"tool_input":{"project_key":""}}]}\n'
        "以上。"
    )
    assert planner._parse_plan_response(trailing)["steps"][0]["tool_name"] == "create_cr"
