# -*- coding: utf-8 -*-
"""按 SPM Checklist 表格在 eDart 批量创建 Check List CR。

用法：
  python scripts/build_crs_from_checklist.py --start 1 --end 1     # 只建第 1 条（验证字段）
  python scripts/build_crs_from_checklist.py --start 2 --end 30
已建结果落盘 tmp/spm_created.json，重跑会自动跳过已建成功的行号。
"""
import argparse
import io
import json
import os
import sys
import time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from openpyxl import load_workbook
from services.project_assistant import _client

XLSX = r"D:\Potential-tools\tmp\SPM_Checklist.xlsx"
STATE = r"D:\Potential-tools\tmp\spm_created.json"
COMPONENT_ID = "63539"      # SPM-checklist
PRIORITY_ID = "1"           # 该项目 priority 只有 1-5，表格 critical -> 1 Highest
PROJECT = "EKARCEAULT"
ISSUETYPE = "Check List"


def _rows():
    ws = load_workbook(XLSX, data_only=True)["Arceau lite"]
    out = []
    for r in range(2, ws.max_row + 1):
        s = ws.cell(row=r, column=4).value
        if not s or not str(s).strip():
            continue
        due = ws.cell(row=r, column=9).value
        if hasattr(due, "strftime"):
            if due.year == 2026 and due.month <= 5:
                due = due.replace(year=2027)     # 模板年份笔误，按里程碑对齐到 2027
            due_s = due.strftime("%Y-%m-%d")
        else:
            due_s = ""
        summary = " ".join(str(s).split())       # 标题里的换行压成一行
        desc = str(ws.cell(row=r, column=5).value or "").strip()
        out.append({
            "excel_row": r,
            "summary": summary,
            "description": desc,
            "assignee": str(ws.cell(row=r, column=7).value or "").strip(),
            "duedate": due_s,
        })
    return out


def _load_state():
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    return {"created": {}, "failed": {}}


def _save_state(state):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--end", type=int, default=30)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip", default="", help="跳过的行号，逗号分隔，如 5,13")
    ap.add_argument("--assignee", default="", help="覆盖表格里的负责人（账号在 eDart 不存在时用）")
    args = ap.parse_args()
    skip = {x.strip() for x in args.skip.split(",") if x.strip()}

    rows = _rows()
    print("表格有效行:", len(rows))
    state = _load_state()
    client, _cfg = _client()

    for idx in range(args.start, args.end + 1):
        row = rows[idx - 1]
        if str(idx) in skip:
            print(f"[{idx}] 按 --skip 跳过")
            continue
        if str(idx) in state["created"]:
            print(f"[{idx}] 已建过，跳过: {state['created'][str(idx)]['key']}")
            continue
        fields = {
            "project": {"key": PROJECT},
            "issuetype": {"name": ISSUETYPE},
            "summary": row["summary"],
            "description": row["description"],
            "components": [{"id": COMPONENT_ID}],
            "priority": {"id": PRIORITY_ID},
        }
        if row["assignee"] or args.assignee:
            fields["assignee"] = {"name": args.assignee or row["assignee"]}
        if row["duedate"]:
            fields["duedate"] = row["duedate"]

        print(f"\n[{idx}/30] excel_row={row['excel_row']} due={row['duedate'] or '-'} "
              f"assignee={row['assignee']}")
        print("   ", row["summary"][:100])
        if args.dry_run:
            print("    DRY-RUN，不提交")
            continue
        try:
            data = client._post("/rest/api/2/issue", json={"fields": fields})
            key = data.get("key") or ""
            state["created"][str(idx)] = {
                "key": key, "summary": row["summary"],
                "assignee": row["assignee"], "duedate": row["duedate"],
            }
            state["failed"].pop(str(idx), None)
            _save_state(state)
            print("    -> 成功:", key, f"https://edart.motorola.com/browse/{key}")
        except Exception as e:
            state["failed"][str(idx)] = {"summary": row["summary"], "error": str(e)[:400]}
            _save_state(state)
            print("    -> 失败:", type(e).__name__, str(e)[:300])
        time.sleep(1.2)

    print("\n汇总：成功", len(state["created"]), "失败", len(state["failed"]))
    if state["failed"]:
        for k, v in state["failed"].items():
            print("  失败行", k, v["error"][:180])


if __name__ == "__main__":
    main()
