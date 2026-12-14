"""判断层回放：拿历史快照跑同一套取数 + 规则，检查结论是否与当天实际相符。

用法：
    .\\venv\\Scripts\\python.exe scripts\\replay_judgement.py            # 最近 7 天
    .\\venv\\Scripts\\python.exe scripts\\replay_judgement.py 12        # 最近 12 天
    .\\venv\\Scripts\\python.exe scripts\\replay_judgement.py 12 EKARCEAULT

它不生成整份日报，只跑 _daily_prepare（判断层的唯一取数点）并打印结论，
所以改了阈值后可以快速看「同一天会不会翻判断」。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import snapshot_history  # noqa: E402
from services.pa_report import _daily_prepare  # noqa: E402


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    key = sys.argv[2] if len(sys.argv) > 2 else "EKARCEAULT"
    hist = snapshot_history.list_history(key)[:days]
    if not hist:
        print(f"{key} 没有历史快照，回放不了")
        return 1
    print(f"回放 {key} 最近 {len(hist)} 份快照\n" + "=" * 72)
    for item in sorted(hist, key=lambda x: x["day"]):
        snap = snapshot_history.load_day(key, item["day"])
        if not snap:
            print(f"{item['day']}  快照读取失败")
            continue
        try:
            ctx, err = _daily_prepare(key, snap=snap)
        except Exception as e:  # 回放要扛住单日异常，否则看不到其它日期
            print(f"{item['day']}  _daily_prepare 异常：{e}")
            continue
        j = (ctx or {}).get("_judgement")
        if not j:
            print(f"{item['day']}  无判断（err={err}）")
            continue
        print(f"\n{item['day']}  {j['verdict']}（{j.get('confidence_cn')}）  "
              f"有效样本 {ctx.get('_valid_total')} 条 / Blocker {ctx.get('blocker_count')}")
        print(f"  {j['headline']}")
        for r in j["risks"]:
            print(f"  - [{r['severity']}] {r['title']} | 证据：{r['evidence']}")
        for a in j["actions"]:
            print(f"  > {a['text']}（{a['owner']}，{a['due'] or '无截止'}）")
    print("\n" + "=" * 72)
    return 0


if __name__ == "__main__":
    sys.exit(main())