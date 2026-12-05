"""Textual presentation of the version 1 inspection summary."""

import asyncio
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import ClassVar, cast

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import BindingType
from textual.containers import VerticalScroll
from textual.widgets import DataTable, Static, Tab, Tabs

from devflow.monitor import inspect_root
from devflow.monitor.artifacts import InvalidArtifact
from devflow.monitor.state import FAILED, PASSED, VALIDATION

VIEWS = ("Overview", "Tasks", "Operators", "Pipeline", "Quality", "Events")
STAGES = ("prepared", "collected", VALIDATION, FAILED, PASSED, "promoted")
COLORS = {
    "passed": "#81d99a",
    PASSED: "#81d99a",
    "promoted": "#81d99a",
    "failed": "#ff8589",
    FAILED: "#ff8589",
    "invalid": "#ff8589",
    "missing": "#ffc774",
    "incomplete": "#ffc774",
    VALIDATION: "#ffc774",
}
EVENTS = {
    "prepared_at": "Preparation record",
    "collected_at": "Collection record",
    "validated_at": "Quality record",
    "approved_at": "Approval record",
    "completed_at": "Promotion result record",
}


def value(item: object) -> str:
    return "Unknown" if item is None else str(item)


def field(output: Text, label: str, item: object) -> None:
    displayed = value(item)
    output.append(f"{label}  ", style="#b5c3ce")
    output.append(displayed, style=COLORS.get(displayed, "#d3dce3"))
    output.append("\n")


def recorded_events(attempts: list[dict[str, object]]) -> Text:
    entries = []
    for attempt in attempts:
        timestamps = cast(dict[str, str | None], attempt["timestamps"])
        for key, label in EVENTS.items():
            stamp = timestamps[key]
            if stamp is not None:
                entries.append((datetime.fromisoformat(stamp), stamp, label, attempt))
    if not entries:
        return Text("No recorded timestamps in this snapshot.")
    output = Text()
    for _, stamp, label, attempt in sorted(
        entries, key=lambda entry: entry[0], reverse=True
    ):
        field(output, stamp, f"{attempt['task_id']}  {label}")
    return output


class MissionControl(App[None]):
    """Browse local supervised evidence without mutating it."""

    TITLE = "DEVFLOW Mission Control"
    BINDINGS: ClassVar[list[BindingType]] = [
        ("1", "view('Overview')", "Overview"),
        ("2", "view('Tasks')", "Tasks"),
        ("3", "view('Operators')", "Operators"),
        ("4", "view('Pipeline')", "Pipeline"),
        ("5", "view('Quality')", "Quality"),
        ("6", "view('Events')", "Events"),
        ("r", "refresh_snapshot", "Refresh"),
        ("q", "quit", "Quit"),
    ]
    CSS = """
    Screen { background: #10171e; color: #d3dce3; }
    #title {
        background: #182631;
        color: #68dce8;
        text-style: bold;
        padding: 0 1;
        height: 1;
    }
    Tabs { background: #182631; }
    Tab { color: #b5c3ce; padding: 0 1; }
    Tab.-active { color: #68dce8; text-style: bold; }
    #status, #keys { dock: bottom; height: 1; padding: 0 1; }
    #status { background: #182631; }
    #keys { background: #10171e; color: #b5c3ce; }
    #tasks { height: 7; background: #182631; }
    #details { height: 1fr; padding: 0 1; }
    #content { height: auto; }
    """

    def __init__(self, root: Path, *, refresh_interval: float = 5.0) -> None:
        super().__init__()
        self.root = root
        self.refresh_interval = refresh_interval
        self.attempts: list[dict[str, object]] | None = None
        self.selected_id: str | None = None
        self.pending = False
        self.failed = False

    def compose(self) -> ComposeResult:
        yield Static("DEVFLOW  /  MISSION CONTROL", id="title")
        yield Tabs(*(Tab(name, id=name) for name in VIEWS), active="Overview")
        yield DataTable[Text](id="tasks", cursor_type="row")
        with VerticalScroll(id="details"):
            yield Static(id="content", markup=False)
        yield Static(id="status", markup=False)
        yield Static(
            "1–6 Views   Tab Focus   ↑↓ Select   R Refresh   Q Quit", id="keys"
        )

    def on_mount(self) -> None:
        table = self.query_one("#tasks", DataTable)
        table.add_column("Task ID", width=27)
        table.add_columns("Lifecycle state", "Evidence")
        self.show_view("Overview")
        self.action_refresh_snapshot()
        self.set_interval(self.refresh_interval, self.action_refresh_snapshot)

    def action_view(self, name: str) -> None:
        self.query_one(Tabs).active = name

    def on_tabs_tab_activated(self, event: Tabs.TabActivated) -> None:
        if event.tab.id is not None:
            self.show_view(event.tab.id)

    def show_view(self, name: str) -> None:
        table = self.query_one("#tasks", DataTable)
        table.display = name == "Tasks"
        details = self.query_one("#details", VerticalScroll)
        if table.display:
            table.focus()
        else:
            details.focus()
        details.scroll_home(animate=False)
        self.render_view(name)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if (
            event.cursor_row == event.data_table.cursor_row
            and event.row_key.value != self.selected_id
        ):
            self.selected_id = event.row_key.value
            if self.query_one(Tabs).active == "Tasks":
                self.query_one("#details", VerticalScroll).scroll_home(animate=False)
                self.render_view("Tasks")

    def action_refresh_snapshot(self) -> None:
        if self.pending:
            return
        self.pending = True
        self.render_status()
        self.run_worker(self.read_snapshot())

    async def read_snapshot(self) -> None:
        try:
            summary = await asyncio.to_thread(inspect_root, self.root)
        except (OSError, InvalidArtifact):
            self.failed = True
        else:
            self.failed = False
            attempts = cast(list[dict[str, object]], summary["attempts"])
            if attempts != self.attempts:
                self.attempts = attempts
                self.update_rows(attempts)
        finally:
            self.pending = False
        self.render_status()
        self.render_view(self.query_one(Tabs).active)

    def update_rows(self, attempts: list[dict[str, object]]) -> None:
        table = self.query_one("#tasks", DataTable)
        table.clear()
        ids = []
        for attempt in attempts:
            task_id = cast(str, attempt["task_id"])
            ids.append(task_id)
            state, evidence = value(attempt["state"]), value(attempt["evidence"])
            table.add_row(
                Text(task_id),
                Text(state, style=COLORS.get(state, "")),
                Text(evidence, style=COLORS.get(evidence, "")),
                key=task_id,
            )
        if ids:
            selected = self.selected_id
            index = (
                ids.index(selected) if selected is not None and selected in ids else 0
            )
            self.selected_id = ids[index]
            table.move_cursor(row=index, scroll=True)
        else:
            self.selected_id = None

    def render_status(self) -> None:
        if self.failed:
            message = (
                "STALE · Refresh failed · Showing last snapshot"
                if self.attempts is not None
                else "Read failed · Check the artifact root and its permissions"
            )
            color = "#ffc774" if self.attempts is not None else "#ff8589"
        elif self.attempts is None:
            message, color = "Waiting for first snapshot", "#b5c3ce"
        else:
            message = f"Read-only snapshot · {len(self.attempts)} discovered tasks"
            color = "#b5c3ce"
        if self.pending:
            message += " · Reading…"
        self.query_one("#status", Static).update(Text(message, style=color))

    def render_view(self, name: str) -> None:
        output = Text()
        output.append(f"{name.upper()}\n\n", style="#68dce8")
        attempts = self.attempts
        if name == "Operators":
            output.append(
                "Operator activity, progress, elapsed time, cost and quota\n"
                "Not monitored\n\n"
                "Live remote verification  Not monitored",
                style="#b5c3ce",
            )
        elif attempts is None:
            output.append("No snapshot available.")
        elif name == "Overview":
            field(output, "Discovered tasks", len(attempts))
            counts = Counter(value(attempt["state"]) for attempt in attempts)
            field(
                output,
                "Tasks with evidence issues",
                sum(bool(attempt["issues"]) for attempt in attempts),
            )
            output.append("\nLifecycle states\n")
            for state in (*STAGES, "Unknown"):
                field(output, state, counts[state])
        elif name == "Events":
            output.append_text(recorded_events(attempts))
        else:
            selected = next(
                (
                    attempt
                    for attempt in attempts
                    if attempt["task_id"] == self.selected_id
                ),
                None,
            )
            if selected is None:
                output.append("No tasks discovered.")
            else:
                self.render_task(output, name, selected)
        self.query_one("#content", Static).update(output)

    def render_task(self, output: Text, name: str, attempt: dict[str, object]) -> None:
        field(output, "Task", attempt["task_id"])
        field(output, "Lifecycle", attempt["state"])
        field(output, "Evidence", attempt["evidence"])
        if name == "Tasks":
            issues = cast(dict[str, str], attempt["issues"])
            for record, issue in issues.items():
                field(output, f"Evidence issue · {record}", issue)
            field(output, "Baseline", attempt["baseline"])
            field(output, "Candidate", attempt["candidate_sha256"])
        elif name == "Pipeline":
            approval = "Recorded" if attempt["human_approved"] is True else None
            field(output, "Operator approval", approval)
            promotion = cast(dict[str, object] | None, attempt["promotion"])
            if promotion is None:
                promotion = {}
            field(output, "Checkpoint", promotion.get("checkpoint"))
            field(output, "Promotion schema", promotion.get("version"))
            field(output, "Local commit", promotion.get("local_commit"))
            field(
                output,
                "Reported remote commit",
                promotion.get("reported_remote_commit"),
            )
            field(output, "Remote evidence", promotion.get("remote_verification"))
            field(output, "Live remote verification", "Not monitored")
        elif name == "Quality":
            checks = cast(list[dict[str, object]], attempt["quality_checks"])
            if not checks:
                output.append("Quality outcomes unknown.")
            for check in checks:
                field(output, value(check["name"]), check["outcome"])
                field(output, "  Return code", check["returncode"])
                if check["truncated"]:
                    output.append("  Recorded output truncated\n", style="#ffc774")
