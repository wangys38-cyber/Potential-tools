"""审计宽泛静默异常：``except:`` / ``except Exception`` 且函数体只有 pass / continue。

用法：
    python scripts/silent_except_audit.py
    python scripts/silent_except_audit.py --json > tmp/silent.json

口径与守护测试 ``tests/test_silent_except_guard.py`` 保持一致：
- 只看宽泛捕获（裸 except、Exception、BaseException，以及包含它们的元组）；
- 函数体去掉文档字符串后只剩 Pass / Continue 才算命中；
- 收窄到 ValueError / KeyError 之类的写法不算违规。
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import sys

ROOTS = ("services", "routes")
ROOT_FILES = ("app.py", "date_utils.py", "version.py")
BROAD_NAMES = {"Exception", "BaseException"}


def is_broad(handler_type: ast.expr | None) -> bool:
    if handler_type is None:
        return True
    if isinstance(handler_type, ast.Name):
        return handler_type.id in BROAD_NAMES
    if isinstance(handler_type, ast.Tuple):
        return any(is_broad(item) for item in handler_type.elts)
    return False


def _meaningful_body(body: list[ast.stmt]) -> list[ast.stmt]:
    out = []
    for node in body:
        if isinstance(node, ast.Expr) and isinstance(getattr(node, "value", None), ast.Constant):
            if isinstance(node.value.value, str):
                continue
        out.append(node)
    return out


def scan_file(path: pathlib.Path) -> list[int]:
    try:
        source = path.read_text(encoding="utf-8-sig", errors="ignore")
        tree = ast.parse(source)
    except SyntaxError:
        return []
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler) or not is_broad(node.type):
            continue
        body = _meaningful_body(node.body)
        if len(body) == 1 and isinstance(body[0], (ast.Pass, ast.Continue)):
            hits.append(node.lineno)
    return sorted(hits)


def collect(base: pathlib.Path) -> dict[str, list[int]]:
    result: dict[str, list[int]] = {}
    targets: list[pathlib.Path] = []
    for root in ROOTS:
        targets.extend(sorted((base / root).glob("*.py")))
    for name in ROOT_FILES:
        candidate = base / name
        if candidate.exists():
            targets.append(candidate)
    for path in targets:
        hits = scan_file(path)
        if hits:
            result[path.relative_to(base).as_posix()] = hits
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--base", default=None, help="项目根目录")
    args = parser.parse_args()

    base = pathlib.Path(args.base).resolve() if args.base else pathlib.Path(__file__).resolve().parents[1]
    found = collect(base)
    total = sum(len(v) for v in found.values())

    if args.json:
        print(json.dumps({"total": total, "files": {k: len(v) for k, v in found.items()}}, ensure_ascii=False, indent=2))
        return 0

    print(f"宽泛静默异常：{total} 处 / {len(found)} 个文件")
    for name, lines in sorted(found.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        print(f"{len(lines):3d}  {name}  {lines}")
    return 0


if __name__ == "__main__":
    sys.exit(main())