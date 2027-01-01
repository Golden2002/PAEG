"""Static checks of local imports, calls and Flask registrations reachable from server.

Run from any directory. The scan never imports application code or starts a server.
Reachability is at module granularity. Branch conditions, dynamic provider lookup
and model behavior require separate runtime tests.
"""
from __future__ import annotations

import argparse
import ast
import json
from datetime import datetime, timezone
from importlib.util import resolve_name
from pathlib import Path


IMPL = Path(__file__).resolve().parent
MODULES = (
    "tool_registry", "tool_recovery", "tool_cache", "context_manager", "memory_system",
    "expert_guard", "skill_registry", "problem_solver", "web_search_tool", "meta_router",
    "self_improve", "teaching_memory", "mcp_gateway", "file_generator", "quotes", "agent_engine",
    "blueprints.chat", "blueprints.teaching", "services.teaching_stream", "services.teaching_kernel",
    "workflows_hub", "services.workflow_runtime", "services.course_policy", "manim_templates",
)


def _file(root, module):
    path = root.joinpath(*module.split("."))
    return path / "__init__.py" if path.is_dir() else path.with_suffix(".py")


class Scan(ast.NodeVisitor):
    """Record import aliases, call targets and explicit blueprint registrations."""

    def __init__(self, root, module):
        self.root = root
        self.module = module
        self.package = module if _file(root, module).name == "__init__.py" else module.rpartition(".")[0]
        self.imports = set()
        self.calls = set()
        self.registered = set()
        self.aliases = {}
        self.scope = ""

    def visit_Import(self, node):
        for name in node.names:
            self.imports.add(name.name)
            first = name.name.split(".")[0]
            self.aliases[name.asname or first] = name.name if name.asname else first

    def visit_ImportFrom(self, node):
        base = node.module or ""
        if node.level:
            base = resolve_name("." * node.level + base, self.package)
        self.imports.add(base)
        for name in node.names:
            target = f"{base}.{name.name}"
            if name.name != "*" and _file(self.root, target).is_file():
                self.imports.add(target)
            self.aliases[name.asname or name.name] = target

    def visit_FunctionDef(self, node):
        previous, outer = self.scope, self.aliases
        self.scope, self.aliases = node.name, outer.copy()
        for arg in (*node.args.args, *node.args.kwonlyargs, *node.args.posonlyargs):
            self.aliases.pop(arg.arg, None)
        self.generic_visit(node)
        self.scope, self.aliases = previous, outer

    visit_AsyncFunctionDef = visit_FunctionDef

    def target(self, node):
        if isinstance(node, ast.Name):
            return self.aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            return f"{self.target(node.value)}.{node.attr}"
        if isinstance(node, ast.Call):
            return self.target(node.func) + "()"
        return "?"

    def visit_Assign(self, node):
        self.generic_visit(node)
        for name in node.targets:
            if isinstance(name, ast.Name) and isinstance(node.value, ast.Name):
                self.aliases[name.id] = self.target(node.value)

    def visit_Call(self, node):
        target = self.target(node.func)
        self.calls.add((self.scope, target))
        if target.endswith(".register_blueprint") and node.args:
            self.registered.add(self.target(node.args[0]).rpartition(".")[0])
        self.generic_visit(node)

    def calls_in(self, scope, *names):
        return all((scope, name) in self.calls for name in names)

    def uses(self, target):
        return target in self.imports and (target in self.registered or any(
            name.startswith(target + ".") for _, name in self.calls))


def _reachable(root):
    scanned, errors = {}, {}
    todo = {"server"}
    while todo:
        module = todo.pop()
        if module in scanned or module in errors:
            continue
        file = _file(root, module)
        if not file.is_file():
            continue
        try:
            tree = ast.parse(file.read_text(encoding="utf-8-sig"))
            info = Scan(root, module)
            info.visit(tree)
        except (OSError, SyntaxError, UnicodeError, ImportError) as exc:
            errors[module] = f"{type(exc).__name__} line {getattr(exc, 'lineno', '?')} {getattr(exc, 'msg', '')}".strip()
            continue
        scanned[module] = info
        todo.update(info.imports)
    return scanned, dict(sorted(errors.items()))


def report(root=IMPL):
    root = Path(root)
    scanned, errors = _reachable(root)
    results = []
    for name in MODULES:
        exists = _file(root, name).is_file()
        imported = sorted(m for m, info in scanned.items() if name in info.imports and m != name)
        called = [m for m in imported if scanned[m].uses(name)]
        results.append({
            "module": name, "exists": exists, "called_in_server": "server" in called,
            "called_in_tool_registry": "tool_registry" in called, "imported_by": imported,
            "called_by": called, "connected": bool(name in scanned and called),
        })

    def calls(module, scope, *names):
        return module in scanned and scanned[module].calls_in(scope, *names)

    def used(module, target):
        return module in scanned and target in scanned and scanned[module].uses(target)

    chat = "blueprints.chat"
    sync = "blueprints.teaching"
    stream = "services.teaching_stream"
    kernel = "services.teaching_kernel"
    graph = "services.workflow_runtime"
    chat_wired = used("server", chat)
    kernel_wired = calls(kernel, "lesson", "self.advance", "self.feedback")
    live = "services.live_classroom"
    chains = {
        "公网同步与流式 → 统一课堂 → TeachingKernel": calls(sync, "teach", f"{live}.respond")
            and calls("server", "teach_stream", f"{live}.respond")
            and calls(live, "events", f"{kernel}.TeachingKernel", "_lesson")
            and calls(live, "_lesson", "kernel.lesson") and kernel_wired,
        "真实阶段 → 脱敏记录 → 运行指标": calls(kernel, "__init__", "services.stage_journal.Journal")
            and calls(kernel, "advance", "self._record")
            and calls(kernel, "_record", "self.journal.record")
            and calls("server", "metrics", "services.stage_journal.summary"),
        "chat → run_agent_loop → tools": chat_wired and used(chat, "tool_registry")
            and calls("tool_registry", "run_agent_loop", "execute_tool")
            and any(target == "tool_registry.run_agent_loop" for _, target in scanned[chat].calls),
        "teach → paeg.teach → TeachingKernel": used("server", sync)
            and calls(sync, "teach", "infra.runtime.get_paeg().teach")
            and calls("paeg", "teach", f"{kernel}.TeachingKernel", "kernel.advance", "kernel.lesson")
            and kernel_wired,
        "teach_stream → generate_events → TeachingKernel": calls("server", "teach_stream",
            "services.turn_runtime.teaching_events") and calls("server", "_teach_stream_gen",
            f"{stream}.generate_events") and calls(stream, "generate_events", "_generate_turn")
            and calls(stream, "generate", f"{kernel}.TeachingKernel", "kernel.advance", "kernel.lesson")
            and kernel_wired,
        "workflow → run_teaching_stage → TeachingKernel": calls("workflows_hub", "_run_subagent",
            f"{graph}.run_teaching_stage") and calls(graph, "run_teaching_stage",
            f"{kernel}.TeachingKernel", "kernel.advance") and kernel in scanned,
        "记忆压缩 (memory.compress)": chat_wired and any(
            target.endswith(".compress_if_needed") for _, target in scanned[chat].calls),
        "教学记忆注入 (teaching_memory)": used("agents.presenter", "teaching_memory")
            or chat_wired and used(chat, "teaching_memory"),
        "自我改进记录 (self_improve)": chat_wired and used(chat, "self_improve"),
        "上下文管理 (context_manager)": chat_wired and used(chat, "context_manager"),
        "深度守门 (expert_guard)": chat_wired and used(chat, "expert_guard"),
        "出题/方法/元问题路由 (meta_router)": used(sync, "meta_router") and used(stream, "meta_router"),
    }
    return {
        "modules": results, "connectivity_rate": sum(m["connected"] for m in results) / len(results),
        "key_chains": chains, "scan_errors": errors, "scanned_modules": len(scanned),
        "scope": "从 server.py 可静态导入的本地模块。调用和蓝图注册按语法树识别，未执行分支或模型。",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=IMPL / "arch_report.json")
    args = parser.parse_args()
    data = report()
    for row in data["modules"]:
        reason = "OK" if row["connected"] else "MISS"
        callers = ", ".join(row["called_by"]) or ("仅导入" if row["imported_by"] else "未发现调用")
        if not row["exists"]:
            callers = "文件缺失"
        print(f"[{reason}] {row['module']}  {callers}")
    for name, ok in data["key_chains"].items():
        print(f"[{'OK' if ok else 'MISS'}] {name}")
    for module, reason in data["scan_errors"].items():
        print(f"[ERROR] {module}  {reason}")
    print(f"静态连通率 {data['connectivity_rate']:.1%}")
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
