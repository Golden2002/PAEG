"""Read declarations without starting Flask or instantiating providers.

Usage: python capability_inventory.py > inventory.json
This is an inventory of declarations, not a health check.
"""
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load(relative):
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


def inventory():
    registered, classes, routes = [], [], []
    src = (ROOT / "infra/subagent_registry.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "BUILTIN_NAMES":
            registered = list(ast.literal_eval(node.value))
    for file in sorted((ROOT / "agents").glob("*.py")):
        for node in ast.parse(file.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.ClassDef):
                classes.append(node.name)
    for file in [ROOT / "server.py", *sorted((ROOT / "blueprints").glob("*.py"))]:
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if (isinstance(dec, ast.Call) and getattr(dec.func, "attr", "") == "route"
                        and dec.args and isinstance(dec.args[0], ast.Constant)):
                    routes.append({"path": dec.args[0].value, "handler": node.name,
                                   "file": file.relative_to(ROOT).as_posix(), "line": node.lineno})
    grades = load("config/prompts/subject_grades.json")
    styles = sorted(set(load("config/prompts/subject_styles.json")) - {"default"})
    stages = list(load("config/prompts/grade_teaching_modes.json"))
    if set(styles) != set(grades) or any(
        not row or set(row) - set(stages) - {"all_grades"} for row in grades.values()
    ):
        raise ValueError("学科风格与学段许可清单不一致")
    return {
        "scope": "declarations_only",
        "modules": list(load("paeg_modules.json")), "classes": classes,
        "registered_names": registered, "grades": grades, "stages": stages,
        "subject_stage_pairs": sum(len(stages) if "all_grades" in row else len(row)
                                   for row in grades.values()),
        "skill_dirs": sorted(p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md")),
        "mcp_tools": [t["name"] for t in load("config/mcp_tools.json")["tools"]],
        "mcp_server_flags": {k: bool(v.get("enabled")) for k, v in load("mcp_servers.json").items()},
        "workflows": {p.stem: [n["id"] for n in load(p)["steps"]]
                      for p in sorted((ROOT / "config/workflows").glob("*.json"))},
        "route_declarations": routes,
    }


if __name__ == "__main__":
    print(json.dumps(inventory(), ensure_ascii=False, indent=2))
