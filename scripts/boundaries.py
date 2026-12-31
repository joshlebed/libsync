"""Map direct Python imports, including deferred ones, without importing the app."""

import ast
import os
from pathlib import Path


def dependencies(package):
    modules = {file.stem: file for file in package.glob("*.py") if file.stem != "__init__"}
    result = {}
    for name, path in modules.items():
        edges = {}
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, ast.ImportFrom):
                if node.level > 1:
                    continue
                parent = ("libsync." if node.level else "") + (node.module or "")
                names = [parent.rstrip(".") + "." + part.name for part in node.names]
            elif isinstance(node, ast.Import):
                names = [part.name for part in node.names]
            else:
                continue
            for ref in names:
                top, _, rest = ref.partition(".")
                target = rest.partition(".")[0]
                if top == "libsync" and target in modules and target != name:
                    edges.setdefault(target, set()).add(node.lineno)
        result[name] = edges
    return result


def cycles(graph):
    reachable = {name: set(edges) for name, edges in graph.items()}
    for via in sorted(graph):
        for edges in reachable.values():
            if via in edges:
                edges.update(reachable[via])
    return sorted(
        {
            tuple(sorted(other for other in edges if name in reachable[other]))
            for name, edges in reachable.items()
            if name in edges
        }
    )


def describe(graph, name):
    if name not in graph:
        raise ValueError("Use a module name without .py, for example MODULE=staging")
    imports = ", ".join(sorted(graph[name])) or "none"
    callers = [
        f"{other}.py:{line}"
        for other in sorted(graph)
        for line in sorted(graph[other].get(name, []))
    ]
    return f"{name}.py imports {imports}\nImported by {', '.join(callers) or 'none'}"


if __name__ == "__main__":
    graph = dependencies(Path(__file__).resolve().parents[1] / "src/libsync")
    if name := os.getenv("MODULE"):
        try:
            print(describe(graph, name))
        except ValueError as error:
            raise SystemExit(str(error)) from None
    else:
        print("Mutually dependent modules under src/libsync, including deferred imports")
        for group in cycles(graph):
            print("  " + ", ".join(group))
        print("Use make boundaries MODULE=staging for imports and callers.")
