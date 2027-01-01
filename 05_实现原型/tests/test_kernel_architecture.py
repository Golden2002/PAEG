"""Portable reachability checks should not confuse comments, imports and calls."""
from pathlib import Path

from arch_check import report


def test_imports_and_calls_are_separate_and_no_module_is_executed(tmp_path):
    (tmp_path / "server.py").write_text(
        'from quotes import quote_of_the_day as quote\n'
        'from agent_engine import AgentEngine\n'
        'from expert_guard import ExpertGuard\n'
        '# AgentEngine()\n'
        '"ExpertGuard()"\n'
        'quote()\n', encoding="utf-8")
    (tmp_path / "quotes.py").write_text('raise RuntimeError("must not execute")', encoding="utf-8")
    (tmp_path / "agent_engine.py").write_text("class AgentEngine: pass\n", encoding="utf-8")
    (tmp_path / "expert_guard.py").write_text("class", encoding="utf-8")
    (tmp_path / "unused.py").write_text("from agent_engine import AgentEngine\nAgentEngine()")
    result = report(tmp_path)
    rows = {m["module"]: m for m in result["modules"]}
    assert rows["quotes"]["connected"] and rows["quotes"]["called_by"] == ["server"]
    assert rows["agent_engine"]["imported_by"] == ["server"]
    assert not rows["agent_engine"]["connected"]
    assert not rows["expert_guard"]["connected"] and "expert_guard" in result["scan_errors"]
    assert not any(result["key_chains"].values())


def test_migrated_blueprints_and_four_kernel_paths(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    data = report()
    paths = [v for k, v in data["key_chains"].items() if "TeachingKernel" in k]
    assert len(paths) == 4 and all(paths)
    assert data["key_chains"]["真实阶段 → 脱敏记录 → 运行指标"]
    assert all(row["connected"] for row in data["modules"] if row["module"].startswith("blueprints."))
    assert not Path("arch_report.json").exists()
