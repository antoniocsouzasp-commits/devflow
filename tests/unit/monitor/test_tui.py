"""Headless Mission Control interactions with synthetic evidence."""

import asyncio
import threading
from pathlib import Path

import pytest

try:
    from textual.pilot import Pilot
    from textual.widgets import DataTable, Static, Tabs

    from devflow.monitor.tui import app as tui
except ModuleNotFoundError as exc:
    if exc.name != "textual":
        raise
    pytest.skip("Optional Textual extra is absent", allow_module_level=True)


def visible(app: tui.MissionControl, selector: str = "#content") -> str:
    return str(app.query_one(selector, Static).content)


async def refreshed(app: tui.MissionControl, pilot: Pilot) -> None:
    async with asyncio.timeout(3):
        while app.pending:
            await asyncio.sleep(0.01)
    await pilot.pause()


def write_attempt(root: Path, name: str) -> None:
    attempt = root / name
    attempt.mkdir()
    (attempt / "prepared.json").write_text(
        '{"prepared_at":"2026-01-02T03:04:05Z"}', encoding="utf-8"
    )


def test_navigation_selection_and_manual_refresh(tmp_path: Path) -> None:
    write_attempt(tmp_path, "DF-SAMPLE")
    write_attempt(tmp_path, "DF-SAMPLE-R2")

    async def scenario() -> None:
        app = tui.MissionControl(tmp_path, refresh_interval=60)
        async with app.run_test(size=(80, 24)) as pilot:
            await refreshed(app, pilot)
            assert "Discovered tasks  2" in visible(app)
            assert "Unknown  2" in visible(app)
            await pilot.press("2")
            table = app.query_one(DataTable)
            assert table.row_count == 2
            assert app.selected_id == "DF-SAMPLE"
            await pilot.click("#tasks", offset=(4, 2))
            assert app.selected_id == "DF-SAMPLE-R2"
            assert "Evidence issue · task  missing" in visible(app)

            write_attempt(tmp_path, "DF-FIRST")
            await pilot.press("r")
            await refreshed(app, pilot)
            assert table.row_count == 3
            assert app.selected_id == "DF-SAMPLE-R2"
            await pilot.press("up")
            assert app.selected_id == "DF-SAMPLE"

            await pilot.press("3")
            assert "Operator activity" in visible(app)
            assert "Not monitored" in visible(app)
            await pilot.press("4")
            assert "Operator approval  Unknown" in visible(app)
            assert "Checkpoint  Unknown" in visible(app)
            assert "Live remote verification  Not monitored" in visible(app)
            await pilot.press("5")
            assert "Quality outcomes unknown" in visible(app)
            await pilot.press("6")
            assert "2026-01-02T03:04:05Z  DF-SAMPLE-R2" in visible(app)
            assert "Approval record" not in visible(app)
            await pilot.press("1")
            assert app.query_one(Tabs).active == "Overview"
            assert "Discovered tasks  3" in visible(app)
            await pilot.press("q")
        assert not app.is_running

    asyncio.run(scenario())


def test_empty_root_initial_failure_stale_snapshot_and_recovery(tmp_path: Path) -> None:
    root = tmp_path / "synthetic"

    async def scenario() -> None:
        app = tui.MissionControl(root, refresh_interval=60)
        async with app.run_test() as pilot:
            await refreshed(app, pilot)
            assert "Read failed" in visible(app, "#status")
            assert "No snapshot available" in visible(app)
            root.mkdir()

            await pilot.press("r", "6")
            await refreshed(app, pilot)
            assert "No recorded timestamps" in visible(app)
            await pilot.press("2")
            assert "No tasks discovered" in visible(app)
            root.rmdir()

            await pilot.press("r")
            await refreshed(app, pilot)
            assert "STALE" in visible(app, "#status")
            assert "No tasks discovered" in visible(app)
            assert "Reading" not in visible(app, "#status")

            root.mkdir()
            write_attempt(root, "DF-RECOVERED")
            await pilot.press("r")
            await refreshed(app, pilot)
            assert "STALE" not in visible(app, "#status")
            assert app.selected_id == "DF-RECOVERED"
        assert not app.is_running

    asyncio.run(scenario())


def test_periodic_refresh_runs_off_loop_without_overlap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    entered = threading.Event()
    calls: list[int] = []
    inspect = tui.inspect_root

    def delayed(root: Path) -> dict[str, object]:
        calls.append(threading.get_ident())
        entered.set()
        if not release.wait(5):
            raise OSError("synthetic read timed out")
        return inspect(root)

    monkeypatch.setattr(tui, "inspect_root", delayed)

    async def scenario() -> None:
        loop_thread = threading.get_ident()
        app = tui.MissionControl(tmp_path, refresh_interval=0.1)
        async with app.run_test() as pilot:
            try:
                assert await asyncio.to_thread(entered.wait, 3)
                await pilot.press("r", "3")
                await asyncio.sleep(0.25)
                assert len(calls) == 1
                assert calls[0] != loop_thread
                assert "Reading" in visible(app, "#status")
                assert "Not monitored" in visible(app)
                write_attempt(tmp_path, "DF-FIRST")
            finally:
                release.set()

            async with asyncio.timeout(3):
                while app.selected_id != "DF-FIRST":
                    await asyncio.sleep(0.01)
            write_attempt(tmp_path, "DF-SECOND")
            async with asyncio.timeout(3):
                while len(app.attempts or []) != 2:
                    await asyncio.sleep(0.01)
            await pilot.press("q")
        assert not app.is_running

    asyncio.run(scenario())


def test_promotion_quality_and_literal_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def snapshot(_root: Path) -> dict[str, object]:
        return {
            "version": 1,
            "attempts": [
                {
                    "task_id": "DF-PROMOTED",
                    "state": "promoted",
                    "evidence": "complete",
                    "issues": {},
                    "baseline": "a" * 40,
                    "candidate_sha256": "c" * 64,
                    "human_approved": True,
                    "timestamps": dict.fromkeys(tui.EVENTS),
                    "promotion": {
                        "checkpoint": 15,
                        "version": 2,
                        "local_commit": "b" * 40,
                        "reported_remote_commit": "b" * 40,
                        "remote_verification": "stored-evidence-only",
                    },
                    "quality_checks": [
                        {
                            "name": "[red]literal[/red]",
                            "outcome": "passed",
                            "returncode": 0,
                            "truncated": True,
                        }
                    ],
                }
            ],
        }

    monkeypatch.setattr(tui, "inspect_root", snapshot)

    async def scenario() -> None:
        app = tui.MissionControl(tmp_path, refresh_interval=60)
        async with app.run_test(size=(120, 40)) as pilot:
            await refreshed(app, pilot)
            await pilot.press("4")
            assert "Operator approval  Recorded" in visible(app)
            assert "Checkpoint  15" in visible(app)
            assert "Promotion schema  2" in visible(app)
            assert "stored-evidence-only" in visible(app)
            assert "Live remote verification  Not monitored" in visible(app)
            await pilot.press("5")
            assert "[red]literal[/red]  passed" in visible(app)
            assert "Recorded output truncated" in visible(app)

    asyncio.run(scenario())
