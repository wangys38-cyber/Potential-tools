#!/usr/bin/env python
"""知识库检索评测：recall@k / MRR / top1 命中率，按主题拆分，支持基线对比。

用法：
    .\\venv\\Scripts\\python.exe scripts\\kb_eval.py
    .\\venv\\Scripts\\python.exe scripts\\kb_eval.py --limit 5
    .\\venv\\Scripts\\python.exe scripts\\kb_eval.py --json docs/kb_eval_baseline.json
    .\\venv\\Scripts\\python.exe scripts\\kb_eval.py --compare docs/kb_eval_baseline.json

设计约束：
- 不调用 LLM：只走 KnowledgeBase.query()（向量 + BM25 + RRF + 先验/标题加权 + rerank），
  不触发 query 改写与 HyDE，保证同一批问题可重复、可对比。
- 匹配优先用 doc_id，其次按标题包含匹配，便于换机器（doc_id 由内容决定）后仍可复跑。
"""

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

DEFAULT_FIXTURE = os.path.join(ROOT, "tests", "fixtures", "kb_eval.jsonl")
RECALL_GATE_POINTS = 3.0  # recall@5 下降超过 3 个百分点即判定回归


def load_fixture(path):
    items = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


class CachedCollection:
    """query() 每次都把全库 2 万 chunk 拉一遍，评测里缓存一次即可省掉几十秒。"""

    def __init__(self, inner):
        self._inner = inner
        self._cache = {}

    def get(self, **kwargs):
        key = tuple(
            sorted((k, tuple(v) if isinstance(v, (list, tuple)) else v) for k, v in kwargs.items())
        )
        if key not in self._cache:
            self._cache[key] = self._inner.get(**kwargs)
        return self._cache[key]

    def __getattr__(self, name):
        return getattr(self._inner, name)


def title_match(actual, expected):
    a = (actual or "").strip().lower()
    e = (expected or "").strip().lower()
    if not a or not e:
        return False
    return a == e or e in a or a in e


def hit_rank(results, item):
    """返回第一条命中结果的排名（从 1 开始），未命中返回 None。"""
    exp_ids = set(item.get("expected") or [])
    exp_titles = item.get("expected_titles") or []
    for idx, res in enumerate(results, 1):
        meta = res.get("metadata") or {}
        if exp_ids and (meta.get("doc_id") or "") in exp_ids:
            return idx
        for title in exp_titles:
            if title_match(meta.get("title"), title):
                return idx
    return None


def summarize(cases):
    total = len(cases)
    if not total:
        return {"samples": 0, "recall": 0.0, "mrr": 0.0, "top1": 0.0, "avg_ms": 0.0, "misses": []}
    hits = [c for c in cases if c["rank"]]
    return {
        "samples": total,
        "recall": round(len(hits) / total, 4),
        "mrr": round(sum(1.0 / c["rank"] for c in hits) / total, 4),
        "top1": round(sum(1 for c in hits if c["rank"] == 1) / total, 4),
        "avg_ms": round(sum(c["ms"] for c in cases) / total, 1),
        "misses": [c["id"] for c in cases if not c["rank"]],
    }


def evaluate(kb, items, top_k, quiet=False):
    cases = []
    for i, item in enumerate(items, 1):
        t0 = time.time()
        results = kb.query(item["query"], top_k=top_k)
        ms = (time.time() - t0) * 1000
        rank = hit_rank(results, item)
        cases.append({
            "id": item["id"],
            "topic": item.get("topic", ""),
            "query": item["query"],
            "rank": rank,
            "ms": round(ms, 1),
            "top_titles": [(r.get("metadata") or {}).get("title", "") for r in results][:top_k],
        })
        if not quiet:
            mark = f"#{rank}" if rank else "MISS"
            print(f"[{i:2d}/{len(items)}] {mark:>5}  {item['id']:<9} {ms:6.0f}ms  {item['query'][:34]}")
    return cases


def print_report(cases, top_k):
    overall = summarize(cases)
    print()
    print(f"样本 {overall['samples']} 条 · top_k={top_k} · 平均 {overall['avg_ms']:.0f} ms/query")
    print(f"recall@{top_k} = {overall['recall']:.3f}   MRR = {overall['mrr']:.3f}   top1 = {overall['top1']:.3f}")

    topics = {}
    for c in cases:
        topics.setdefault(c["topic"], []).append(c)
    print()
    print(f"| 主题 | 样本 | recall@{top_k} | MRR | 平均耗时 |")
    print("|---|---|---|---|---|")
    for topic, group in topics.items():
        s = summarize(group)
        print(f"| {topic} | {s['samples']} | {s['recall']:.3f} | {s['mrr']:.3f} | {s['avg_ms']:.0f}ms |")
    if overall["misses"]:
        print()
        print("未命中：" + ", ".join(overall["misses"]))
        print()
        print("未命中样本的 top3 命中文档（用于判断是检索错位还是期望文档选错）：")
        for c in cases:
            if c["rank"]:
                continue
            tops = " | ".join(t or "<无标题>" for t in c["top_titles"][:3])
            print(f"  {c['id']:<9} {c['query'][:26]:<28} -> {tops}")
    return overall, topics


def print_compare(baseline, current, top_k):
    base = baseline.get("summary") or {}
    if not base:
        print("对比失败：基线文件缺少 summary 字段")
        return
    print()
    print(f"| 指标 | 基线 | 本次 | Δ |")
    print("|---|---|---|---|")
    for key, label in (("recall", f"recall@{top_k}"), ("mrr", "MRR"), ("top1", "top1")):
        b, c = float(base.get(key, 0)), float(current.get(key, 0))
        delta = (c - b) * 100
        flag = ""
        if key == "recall" and delta < -RECALL_GATE_POINTS:
            flag = "  ⚠ 回归"
        elif delta > 0:
            flag = "  ↑"
        print(f"| {label} | {b:.3f} | {c:.3f} | {delta:+.1f}pt{flag} |")
    b, c = float(base.get("avg_ms", 0)), float(current.get("avg_ms", 0))
    print(f"| 平均耗时 | {b:.0f}ms | {c:.0f}ms | {c - b:+.0f}ms |")

    recall_delta = (float(current.get("recall", 0)) - float(base.get("recall", 0))) * 100
    print()
    if recall_delta < -RECALL_GATE_POINTS:
        print(f"GATE: FAIL — recall@{top_k} 下降 {abs(recall_delta):.1f}pt，超过 {RECALL_GATE_POINTS:.0f}pt 阈值，拒绝合并")
    else:
        print(f"GATE: PASS — recall@{top_k} 变化 {recall_delta:+.1f}pt，在 {RECALL_GATE_POINTS:.0f}pt 阈值内")


def main():
    parser = argparse.ArgumentParser(description="知识库检索评测")
    parser.add_argument("--fixture", default=DEFAULT_FIXTURE)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条，用于冒烟")
    parser.add_argument("--topic", default="", help="只跑某个主题，如 NFC")
    parser.add_argument("--json", dest="json_out", default="", help="把结果写成 JSON")
    parser.add_argument("--compare", default="", help="与已有 JSON 基线对比")
    parser.add_argument("--no-rerank", action="store_true", help="关闭 rerank，测纯召回")
    parser.add_argument("--db-dir", default="", help="知识库所在 DB_DIR，默认取环境变量或 D:\\app\\data")
    parser.add_argument("--user-id", type=int, default=1)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    if args.db_dir:
        os.environ["DB_DIR"] = args.db_dir

    from services.ai import knowledge_base as KB

    if args.no_rerank:
        KB._RERANK_DISABLED = True
    else:
        # 生产默认不加载 reranker（KB_RERANK_ENABLED=0）；评测要测 rerank 就显式打开。
        KB.KB_RERANK_ENABLED = True

    kb = KB.KnowledgeBase(user_id=args.user_id)
    try:
        count = kb.collection.count()
    except Exception as exc:
        print(f"知识库不可用：{exc}")
        return 2
    if not count:
        print("知识库为空，无法评测")
        return 2
    kb._collection = CachedCollection(kb.collection)

    items = load_fixture(args.fixture)
    if args.topic:
        items = [i for i in items if i.get("topic") == args.topic]
    if args.limit:
        items = items[: args.limit]
    if not items:
        print("筛选后没有样本")
        return 2

    print(f"知识库 chunks={count} · 样本 {len(items)} 条 · rerank={'off' if args.no_rerank else 'on'}")
    t0 = time.time()
    kb.query("预热查询", top_k=1)  # 先把 embedding / BM25 拉起来，不污染单条耗时
    cases = evaluate(kb, items, args.top_k, quiet=args.quiet)
    elapsed = time.time() - t0

    overall, topics = print_report(cases, args.top_k)
    print(f"\n总耗时 {elapsed:.1f}s（含预热）")

    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "top_k": args.top_k,
        "rerank": not args.no_rerank,
        "chunks": count,
        "elapsed_seconds": round(elapsed, 1),
        "summary": overall,
        "topics": {k: summarize(v) for k, v in topics.items()},
        "cases": cases,
    }

    if args.json_out:
        out_path = args.json_out if os.path.isabs(args.json_out) else os.path.join(ROOT, args.json_out)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        print(f"结果已写入 {out_path}")

    if args.compare:
        cmp_path = args.compare if os.path.isabs(args.compare) else os.path.join(ROOT, args.compare)
        with open(cmp_path, "r", encoding="utf-8") as fh:
            baseline = json.load(fh)
        print_compare(baseline, overall, args.top_k)

    return 0


if __name__ == "__main__":
    sys.exit(main())