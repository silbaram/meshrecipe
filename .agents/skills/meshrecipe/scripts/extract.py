"""Suggest reusable functions without importing or executing a Blender model script."""
import argparse
import ast
import builtins
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import symtable


NOTICE = ("검증 전 초안입니다. 원본 코드와 누락된 전역 상태를 검토한 뒤 매개변수와 기본값을 명시한 build 함수로 "
          "정리하고 manifest.json을 작성하세요. 직접 실행하거나 검증된 부품으로 등록하지 마세요.")
LIMITS = ("호출 수는 직접 이름으로 부른 코드 위치의 수입니다. 동적 호출, 실행 순서, 전역 변수의 "
          "변경과 간접 의존성은 확인하지 않습니다. 가져온 모듈의 안전성도 별도 검토하세요.")


def global_names(node):
    """Use Python's static scope analysis for nested helpers, closures and comprehensions."""
    scopes = [symtable.symtable(ast.unparse(node), "<function>", "exec")]
    references = set()
    while scopes:
        scope = scopes.pop()
        references.update(s.get_name() for s in scope.get_symbols() if s.is_global() and s.is_referenced())
        scopes.extend(scope.get_children())
    return references


def literal(node):
    # Exclude calls, lookups, comprehensions and dynamic initializers (e.g. material factories).
    return all(isinstance(n, (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Load,
                              ast.UnaryOp, ast.USub, ast.UAdd)) for n in ast.walk(node))


def check_definition(node):
    defaults = node.args.defaults + [v for v in node.args.kw_defaults if v is not None]
    if node.decorator_list or any(not isinstance(v, ast.Name) and not literal(v) for v in defaults):
        raise ValueError(f"{node.name} 정의에 데코레이터 또는 동적 기본값이 있습니다. 직접 검토하세요.")


class Analysis:
    def __init__(self, path):
        raw = path.read_bytes()
        self.digest = sha256(raw).hexdigest()
        tree = ast.parse(raw.decode("utf-8-sig"), filename=str(path))
        self.calls = Counter(n.func.id for n in ast.walk(tree)
                             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name))
        self.symbols = {}
        self.ambiguous = set()

        def record(name, node):
            if name in self.symbols:
                self.ambiguous.add(name)
            self.symbols[name] = node

        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                record(node.name, node)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    name = alias.asname or alias.name.split(".")[0]
                    piece = (ast.Import([alias]) if isinstance(node, ast.Import) else
                             ast.ImportFrom(node.module, [alias], node.level))
                    record(name, ast.copy_location(piece, node))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        value = node.value
                        if value is not None and literal(value) and len(targets) == 1:
                            record(target.id, ast.copy_location(ast.Assign([target], value), node))
                        else:
                            record(target.id, None)
        self.functions = {k: v for k, v in self.symbols.items()
                          if isinstance(v, ast.FunctionDef) and k not in self.ambiguous}
        self.refs = {name: global_names(node) for name, node in self.functions.items()}

    def closure(self, names):
        pending, included, missing = set(names), set(), set()
        while pending:
            name = pending.pop()
            if name in included:
                continue
            if name in self.ambiguous or self.symbols.get(name) is None:
                if name in self.symbols or not hasattr(builtins, name):
                    missing.add(name)
                continue
            included.add(name)
            pending.update(self.refs.get(name, ()))
        return included, sorted(missing)

    def suggestions(self):
        candidates = []
        for name, node in self.functions.items():
            if name in {"main", "parse_args", "check_dependencies", "adapt"}:
                continue
            try:
                check_definition(node)
            except ValueError:
                continue
            group, missing = self.closure([name])
            deps = sorted((group & self.functions.keys()) - {name})
            candidates.append(dict(name=name, line=node.lineno, calls=self.calls[name],
                                   dependencies=deps, unresolved=missing))
        # Prefer component assemblies with helper functions over low-level utilities.
        candidates.sort(key=lambda row: (-len(row["dependencies"]), -row["calls"], row["line"]))
        return candidates[:12]

    def draft(self, names, out):
        unknown = set(names) - self.functions.keys()
        if not names or unknown:
            raise ValueError(f"최상위 함수가 없거나 중복됐습니다. {sorted(unknown)}")
        included, missing = self.closure(names)
        source = [f'"""{NOTICE}"""', "from __future__ import annotations"]
        for name in sorted(included, key=lambda key: (self.symbols[key].lineno, key)):
            node = self.symbols[name]
            if isinstance(node, ast.FunctionDef):
                check_definition(node)
            source.append(ast.unparse(node))
        code = "\n\n".join(source) + "\n"
        ast.parse(code)
        data = dict(verified=False, notice=NOTICE, limits=LIMITS, source_sha256=self.digest,
                    selected=names, included=sorted(included), unresolved=missing)
        out.mkdir(parents=True, exist_ok=False)
        with (out / "part.py").open("x", encoding="utf-8") as file:
            file.write(code)
        with (out / "draft.json").open("x", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
            file.write("\n")
        return data


def suggest(path: Path) -> list[dict]:
    return Analysis(path).suggestions()


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog=NOTICE)
    parser.add_argument("source", type=Path)
    parser.add_argument("--function", action="append", help="선택한 함수 이름. 여러 번 지정할 수 있습니다.")
    parser.add_argument("--out", type=Path, help="새 초안 폴더")
    args = parser.parse_args()
    if bool(args.function) != bool(args.out):
        parser.error("--function과 --out을 함께 지정하세요.")
    try:
        model = Analysis(args.source)
        data = (model.draft(args.function, args.out) if args.function else
                dict(verified=False, notice=NOTICE, limits=LIMITS, suggestions=model.suggestions()))
    except (OSError, SyntaxError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
