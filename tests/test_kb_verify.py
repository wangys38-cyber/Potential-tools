"""数字核验模块的自测：不依赖模型。"""
import sys

sys.path.insert(0, r"D:\Potential-tools")
from services.kb_verify import annotate, unverified, verify_note  # noqa: E402

ev = [
    "【实时数据】Santos（EKSANTOS）· 数据时间 2026-11-24 00:15\n- Bug 总数 10,045；未解决 345；解决率 96.6%\n"
    "- 未解决严重度：Blocker 7、Critical 58、Major 277；近 7 天（2026-11-17 ~ 2026-11-23）：新增 210、解决 180\n"
    "- 近 7 天逐日：11/18 +56/-43；11/19 +0/-29\n- 1. FW_蓝牙电话_Call：未解决 33，Blocker 2，Critical 19；[EKSANTOS-9836]",
    "[来源1: Santos Executive Summary W47 | 项目计划 | 数据时间 2026-11-20]\nPVT Exit 11/19 完成，OK2Ship 11/30，Launch 12/10。"
    "用户：中国 27、EMEA 8、印度 9。版本 V1.101.17.1，E62 亮屏时延 623.33ms，标准：300ms，竞品 444.17ms；待机电流 18mA。",
]

cases = {
    "全部有出处": ("Bug 总数 10,045，未解决 345，解决率 96.6% [实时数据]。PVT Exit 11/19 完成，OK2Ship 11/30 [来源1]。E62 时延 623.33ms，版本 V1.101.17.1，单号 EKSANTOS-9836。", []),
    "推算已标注": ("共约 62（推算）名 DF 用户；Top 风险 4 条，近 7 天新增 210。", []),
    "2026年 不误报": ("截至 2026-11-24，项目处于 OK2Ship 阶段（2026 年）。", []),
    "带单位的实测值不误报": ("亮屏时延 623.33ms（标准 300ms），竞品 444.17ms，待机电流 18mA。", []),
    "编造的数字": ("未解决 Blocker 12 个，解决率 98.2%，DF Fix Rate 95%，Launch 定在 12/15。", ["12/15", "12", "98.2", "95"]),
}
ok = True
for name, (ans, want) in cases.items():
    got = unverified(ans, ev)
    flag = got == want
    ok &= flag
    print(("PASS" if flag else "FAIL"), name, "→", got)
print(verify_note(cases["编造的数字"][0], ev))

# 数字级引用
ann_cases = {
    "唯一出处才插角标": (
        "Bug 总数 10,049，未解决 349，Blocker 7；PVT Exit 11/19 完成。",
        [("实时数据", "总 Bug 10049；未解决 349；Blocker 7；解决率 96.5%"),
         ("来源1", "PVT Exit 11/19 完成，OK2Ship 11/30")],
        ["10,049[实时数据]"],
    ),
    "已标过不重复": (
        "未解决 349[实时数据]，Blocker 7。",
        [("实时数据", "未解决 349；Blocker 7")],
        ["349[实时数据]，"],
    ),
    "多来源不插": (
        "共 5 个模块。",
        [("来源1", "共 5 个模块"), ("来源2", "5 个模块 FAIL")],
        ["共 5 个模块。"],
    ),
}
for name, (ans, blocks, want) in ann_cases.items():
    got = annotate(ans, blocks)
    bad = [w for w in want if w not in got]
    if name == "多来源不插":
        bad = [] if got == ans else [got]
    if name == "已标过不重复":
        bad += ["重复"] if got.count("349[实时数据]") > 1 or "[实时数据][实时数据]" in got else []
    print(("PASS" if not bad else "FAIL"), name, "→", got)
    ok &= not bad
print("ALL OK" if ok else "HAS FAIL")
