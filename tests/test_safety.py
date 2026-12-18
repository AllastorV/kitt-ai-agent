import asyncio

import pytest

from kitt.core.safety import (
    ApprovalGate,
    SafetyAction,
    classify_action,
    ensure_safety_shims,
    move_to_quarantine,
)


def test_classify_action_rules():
    assert classify_action("pytest -q").action == SafetyAction.ALLOW
    assert classify_action("git status").action == SafetyAction.ALLOW
    assert classify_action("Remove-Item foo.txt -Force").action == SafetyAction.QUARANTINE_DELETE
    assert classify_action("rm -rf build/").action == SafetyAction.QUARANTINE_DELETE
    assert classify_action("del /f /q temp.log").action == SafetyAction.QUARANTINE_DELETE
    assert classify_action("rmdir /s /q dist").action == SafetyAction.QUARANTINE_DELETE
    assert classify_action("git push origin main").action == SafetyAction.REQUIRE_APPROVAL
    assert classify_action("wrangler deploy").action == SafetyAction.REQUIRE_APPROVAL
    assert classify_action("gh release create v1.0").action == SafetyAction.REQUIRE_APPROVAL
    assert classify_action("npm publish").action == SafetyAction.REQUIRE_APPROVAL


def test_move_to_quarantine_collision_safe(tmp_path):
    q_base = tmp_path / "_silinecekler"
    src1 = tmp_path / "sample.txt"
    src1.write_text("first", encoding="utf-8")
    moved1 = move_to_quarantine(src1, quarantine_base=q_base, today="2026-12-16")
    assert not src1.exists()
    assert moved1 == q_base / "2026-12-16" / "sample.txt"
    assert moved1.read_text(encoding="utf-8") == "first"

    src2 = tmp_path / "sample.txt"
    src2.write_text("second", encoding="utf-8")
    moved2 = move_to_quarantine(src2, quarantine_base=q_base, today="2026-12-16")
    assert not src2.exists()
    assert moved2 != moved1
    assert moved1.read_text(encoding="utf-8") == "first"
    assert moved2.read_text(encoding="utf-8") == "second"


@pytest.mark.asyncio
async def test_approval_gate_approve_deny_and_timeout():
    gate = ApprovalGate()
    t1 = asyncio.create_task(gate.request_approval("r1", "git push", timeout_s=2.0))
    await asyncio.sleep(0.02)
    assert "r1" in gate.pending_ids()
    assert gate.resolve("r1", True) is True
    assert await t1 is True
    assert "r1" not in gate.pending_ids()

    t2 = asyncio.create_task(gate.request_approval("r2", "deploy", timeout_s=2.0))
    await asyncio.sleep(0.02)
    assert gate.resolve("r2", False) is True
    assert await t2 is False

    assert await gate.request_approval("r3", "publish", timeout_s=0.05) is False
    assert gate.resolve("r3", True) is False


def test_ensure_safety_shims_creates_cmd_guards(tmp_path):
    shim_dir = ensure_safety_shims(tmp_path / "shims")
    rm_cmd = shim_dir / "rm.cmd"
    git_cmd = shim_dir / "git.cmd"
    assert rm_cmd.exists()
    assert git_cmd.exists()
    assert "_silinecekler" in rm_cmd.read_text(encoding="utf-8")
    assert "KITT_ALLOW_PUSH" in git_cmd.read_text(encoding="utf-8")
