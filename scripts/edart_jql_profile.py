"""测量一轮数据拉取在 eDart 上的真实 JQL 请求序列（P1-2 验收用）。

用法：
    .\\venv\\Scripts\\python.exe scripts\\edart_jql_profile.py EKARCEAULT
    .\\venv\\Scripts\\python.exe scripts\\edart_jql_profile.py EKARCEAULT --with-spm

输出：
    - 实际 /search 请求次数（含分页）
    - 不同 (JQL, fields) 组合数
    - 若开启缓存，重复组合可直接省掉的请求数
"""

import argparse
import os
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import edart_cache, jira_client  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project", nargs="?", default="EKARCEAULT")
    parser.add_argument("--with-spm", action="store_true", help="同时跑 SPM Checklist 统计")
    args = parser.parse_args()

    calls = []
    original_get = jira_client.JiraClient._get

    def traced(self, path, params=None):
        if "/search" in path and params:
            calls.append((
                edart_cache.normalize_jql(params.get("jql")),
                params.get("fields", ""),
                params.get("startAt", 0),
            ))
        return original_get(self, path, params)

    jira_client.JiraClient._get = traced
    started = time.time()
    try:
        edart_cache.reset()
        from services import pa_snapshot
        snap = pa_snapshot.build_project_snapshot(args.project, force=True)
        print(f"[snapshot] total={snap.get('total')} 耗时={time.time() - started:.1f}s")

        if args.with_spm:
            from services import pa_report
            spm = pa_report._spm_checklist_progress(args.project)
            print(f"[spm] {spm if not isinstance(spm, dict) else {k: spm.get(k) for k in ('total', 'closed', 'in_progress', 'error')}}")
    finally:
        jira_client.JiraClient._get = original_get

    combos = Counter((jql, fields) for jql, fields, _ in calls)
    pages = len(calls)
    unique = len(combos)
    duplicate_pages = sum(count - 1 for count in combos.values())
    print("\n=== eDart /search 请求统计 ===")
    print(f"请求页数：{pages}")
    print(f"不同 (JQL, fields) 组合：{unique}")
    print(f"其中首屏（startAt=0）重复：{sum(1 for c in combos.values() if c > 1)}")
    print(f"可被缓存省掉的请求：{duplicate_pages}")
    if pages:
        print(f"理论上限降幅：{duplicate_pages / pages:.0%}")
    print(f"缓存统计：{edart_cache.stats()}")
    print(f"总耗时：{time.time() - started:.1f}s")


if __name__ == "__main__":
    main()