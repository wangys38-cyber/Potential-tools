# -*- coding: utf-8 -*-
"""按原始四轨矩阵恢复 Feature Dev Plan 的「计划集成（IR Plan）」日期，签收状态保持现状。"""
import sys
from datetime import date

sys.path.insert(0, r"D:\Potential-tools")

# (phase, feature_id, IR_plan)  —— 取自原始 Feature Dev Plan 表截图
IR_PLAN = [
    ("CP0", "ARL-FR-OOBE-001", "12/3"),
    ("CP0", "ARL-FR-SYS-001", "12/7"),
    ("CP0", "ARL-FR-SYS-002", "12/7"),
    ("CP0", "ARL-FR-SYS-003", "12/7"),
    ("CP0", "ARL-FR-SYS-005", "12/7"),
    ("CP0", "ARL-FR-SYS-006", "12/8"),
    ("CP0", "ARL-FR-SYS-008", "12/8"),
    ("CP0", "ARL-FR-SYS-004", "12/8"),
    ("CP0", "ARL-FR-CONN-001", "12/8"),
    ("CP1", "ARL-FR-PWR-001", "12/19"),
    ("CP1", "ARL-FR-SYS-007", "12/11"),
    ("CP1", "ARL-FR-CONN-002", "12/19"),
    ("CP1", "ARL-FR-SYS-009", "12/19"),
    ("CP1", "ARL-FR-SYS-010", "12/19"),
    ("CP1", "ARL-FR-HF-001", "12/19"),
    ("CP1", "ARL-FR-SAFE-001", "12/19"),
    ("CP1", "ARL-FR-SAFE-002", "12/19"),
    ("CP1", "ARL-FR-SEC-001", "12/19"),
    ("CP2", "ARL-FR-PAY-001", "1/2"),
    ("CP2", "ARL-FR-AI-001", "1/2"),
    ("CP2", "ARL-FR-AI-002", "1/2"),
    ("CP2", "ARL-EFR-SYS-001", "1/2"),
    ("CP2", "ARL-FR-HF-002", "1/2"),
]


def parse(mmdd):
    m, d = (int(x) for x in mmdd.split("/"))
    return date(2026 if m >= 3 else 2027, m, d)


from routes.plans import get_plan, save_plan  # noqa: E402

plan = get_plan(1, "pl_eab3e34b81")
nodes = plan["nodes"]
want = {fid: parse(v).isoformat() for _, fid, v in IR_PLAN}

changed = 0
for n in nodes:
    fid = (n.get("name") or "").split(" ")[0]
    if fid in want:
        new_date = want[fid]
        if n.get("planDate") != new_date:
            old = n.get("planDate")
            n["planDate"] = new_date
            n["date"] = new_date
            changed += 1
            print(f"{fid:<18} planDate {old} -> {new_date}  (cwv {n.get('cwvDate') or '-'}, {n.get('status')})")

print("changed nodes:", changed)

payload = {
    "projectName": plan["projectName"],
    "projectType": plan["projectType"],
    "startDate": plan["startDate"],
    "source": plan.get("source") or "image",
    "meta": plan.get("meta") or {},
    "nodes": nodes,
}
saved = save_plan(1, payload, plan_id="pl_eab3e34b81")
print("saved:", saved["id"], len(saved["nodes"]), "updated_at", saved.get("updatedAt") or saved.get("updated_at"))

back = get_plan(1, "pl_eab3e34b81")
for n in back["nodes"]:
    print(f'{n["index"]:>2} {n["category"]:<4} {n["name"][:44]:<44} plan={n["planDate"]} cwv={n["cwvDate"] or "-":<10} {n["status"]}')