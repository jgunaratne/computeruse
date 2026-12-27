"""Data models, trigger formatting, starter templates, and permission catalog for schedules.

Schedules automate three kinds of work on a recurring or one-off cadence:
  - ``antigravity_chat``: send a scheduled prompt to an Antigravity model conversation
  - ``session``: launch a computer-use session (simulated, browser, or desktop)
  - ``flow``: run a multi-agent flow from the Agents tab

Each schedule also carries smart human-readable trigger descriptions (weekday/weekend detection,
ordinal day-of-month, quarter-hour marks, and optional natural-language conditions) and tracks
unread completion state plus recent execution history.
"""

from __future__ import annotations

import calendar
import datetime as dt
import re
from collections.abc import Callable
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

DAY_NAMES = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
WEEKDAYS = [1, 2, 3, 4, 5]
WEEKENDS = [0, 6]
ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]


class ScheduleFrequency(str, Enum):
    HOURLY = "hourly"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    ONCE = "once"


class ScheduleStatus(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"


class PauseReason(str, Enum):
    USER_ACTION = "user_action"
    EXECUTION_FAILED = "execution_failed"


class ScheduleTargetKind(str, Enum):
    ANTIGRAVITY_CHAT = "antigravity_chat"
    SESSION = "session"
    FLOW = "flow"


class PermissionLevel(str, Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


def ordinal(n: int) -> str:
    if 10 <= (n % 100) <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


class ScheduleTrigger(BaseModel):
    frequency: ScheduleFrequency = ScheduleFrequency.DAILY
    minute_of_hour: int = Field(default=0, ge=0, le=59)
    time_of_day: str = Field(default="09:00")
    days_of_week: list[int] = Field(default_factory=lambda: list(WEEKDAYS))
    day_of_month: int = Field(default=1, ge=1, le=31)
    run_date: str | None = None
    condition: str = Field(default="", max_length=500)
    end_date: str | None = None

    @field_validator("time_of_day")
    @classmethod
    def _check_time(cls, v: str) -> str:
        v = (v or "09:00").strip()
        if not TIME_RE.match(v):
            raise ValueError("time_of_day must be HH:MM in 24-hour format")
        return v

    @field_validator("days_of_week")
    @classmethod
    def _check_days(cls, v: list[int]) -> list[int]:
        cleaned = sorted({int(d) for d in v if 0 <= int(d) <= 6})
        return cleaned or list(WEEKDAYS)

    @field_validator("run_date", "end_date")
    @classmethod
    def _check_date(cls, v: str | None) -> str | None:
        if v is None or not str(v).strip():
            return None
        s = str(v).strip()
        if not DATE_RE.match(s):
            raise ValueError("date must be YYYY-MM-DD")
        return s


class ScheduleRun(BaseModel):
    id: str
    schedule_id: str
    schedule_title: str
    target_kind: ScheduleTargetKind
    status: Literal["running", "completed", "failed"] = "running"
    started_at: float
    ended_at: float | None = None
    duration_ms: int | None = None
    summary: str = ""
    error: str | None = None
    chat_id: str | None = None
    session_id: str | None = None
    flow_id: str | None = None
    flow_run_id: str | None = None


class Schedule(BaseModel):
    id: str
    title: str = Field(min_length=1, max_length=140)
    plan: str = Field(min_length=1, max_length=10_000)
    target_kind: ScheduleTargetKind = ScheduleTargetKind.ANTIGRAVITY_CHAT
    backend: str = "simulated"
    model: str | None = None
    flow_id: str | None = None
    demo_task: str | None = None
    status: ScheduleStatus = ScheduleStatus.ACTIVE
    pause_reason: PauseReason | None = None
    trigger: ScheduleTrigger = Field(default_factory=ScheduleTrigger)
    unread: bool = False
    created_at: float
    updated_at: float
    last_run_at: float | None = None
    next_run_at: float | None = None
    run_count: int = 0
    last_run: ScheduleRun | None = None

    def to_summary(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["badge"] = schedule_badge(self)
        data["trigger_summary"] = describe_trigger(self.trigger)
        return data


def schedule_badge(schedule: Schedule) -> str:
    """Lifecycle status takes precedence over trigger cadence; conditional active tasks show Tracking."""
    if schedule.status == ScheduleStatus.PAUSED:
        return "Paused"
    if schedule.status == ScheduleStatus.COMPLETED:
        return "Completed"
    if schedule.trigger.condition.strip():
        return "Tracking"
    return {
        ScheduleFrequency.HOURLY: "Hourly",
        ScheduleFrequency.DAILY: "Daily",
        ScheduleFrequency.WEEKLY: "Weekly",
        ScheduleFrequency.MONTHLY: "Monthly",
        ScheduleFrequency.ONCE: "Once",
    }[schedule.trigger.frequency]


def describe_trigger(trigger: ScheduleTrigger) -> str:
    """Human-readable cadence summary with weekday/weekend collapsing and ordinal day formatting."""
    f = trigger.frequency
    if f == ScheduleFrequency.HOURLY:
        if trigger.minute_of_hour == 0:
            base = "Hourly around the top of the hour"
        else:
            base = f"Hourly around the :{trigger.minute_of_hour:02d}-min mark"
    elif f == ScheduleFrequency.DAILY:
        base = f"Daily around {trigger.time_of_day}"
    elif f == ScheduleFrequency.WEEKLY:
        days = sorted({d for d in trigger.days_of_week if 0 <= d <= 6})
        if days == ALL_DAYS:
            base = f"Daily around {trigger.time_of_day}"
        elif days == WEEKDAYS:
            base = f"Weekly on weekdays around {trigger.time_of_day}"
        elif days == WEEKENDS:
            base = f"Weekly on weekends around {trigger.time_of_day}"
        else:
            names = ", ".join(DAY_NAMES[d] for d in days)
            base = f"Weekly on {names} around {trigger.time_of_day}"
    elif f == ScheduleFrequency.MONTHLY:
        base = f"Monthly on {ordinal(trigger.day_of_month)} around {trigger.time_of_day}"
    else:
        when = trigger.run_date or "next slot"
        base = f"Will run once on {when} around {trigger.time_of_day}"

    cond = trigger.condition.strip()
    if cond:
        short = cond if len(cond) <= 56 else cond[:55] + "…"
        return f"{base} · when {short}"
    return base


def _parse_hhmm(time_of_day: str) -> tuple[int, int]:
    m = TIME_RE.match(time_of_day.strip())
    if not m:
        return 9, 0
    return int(m.group(1)), int(m.group(2))


def compute_next_run(trigger: ScheduleTrigger, now_ts: float | None = None) -> float | None:
    """The next time to run (epoch seconds, server's local time), or None when there is none left."""
    now = dt.datetime.fromtimestamp(now_ts) if now_ts is not None else dt.datetime.now()
    end = _parse_date(trigger.end_date)
    if end is not None:
        end = end.replace(hour=23, minute=59, second=59)
        if now >= end:
            return None
    candidate = NEXT_RUN[trigger.frequency](trigger, now)
    return None if end is not None and candidate > end else candidate.timestamp()


def _parse_date(text: str | None) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(text, "%Y-%m-%d") if text else None
    except ValueError:
        return None


def _at_run_time(trigger: ScheduleTrigger, day: dt.datetime) -> dt.datetime:
    hour, minute = _parse_hhmm(trigger.time_of_day)
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def _next_hourly(trigger: ScheduleTrigger, now: dt.datetime) -> dt.datetime:
    candidate = now.replace(minute=trigger.minute_of_hour, second=0, microsecond=0)
    return candidate if candidate > now else candidate + dt.timedelta(hours=1)


def _next_daily(trigger: ScheduleTrigger, now: dt.datetime) -> dt.datetime:
    candidate = _at_run_time(trigger, now)
    return candidate if candidate > now else candidate + dt.timedelta(days=1)


def _next_weekly(trigger: ScheduleTrigger, now: dt.datetime) -> dt.datetime:
    days = set(trigger.days_of_week or WEEKDAYS)  # Sunday = 0
    for offset in range(8):
        candidate = _at_run_time(trigger, now) + dt.timedelta(days=offset)
        if candidate.isoweekday() % 7 in days and candidate > now:
            return candidate
    return now + dt.timedelta(days=1)


def _next_monthly(trigger: ScheduleTrigger, now: dt.datetime) -> dt.datetime:
    def in_month(year: int, month: int) -> dt.datetime:
        last_day = calendar.monthrange(year, month)[1]  # the 31st means the 30th in June
        return _at_run_time(trigger, now.replace(year=year, month=month, day=min(trigger.day_of_month, last_day)))

    candidate = in_month(now.year, now.month)
    if candidate > now:
        return candidate
    return in_month(now.year + 1, 1) if now.month == 12 else in_month(now.year, now.month + 1)


def _next_once(trigger: ScheduleTrigger, now: dt.datetime) -> dt.datetime:
    if not trigger.run_date:
        return _next_daily(trigger, now)
    return _at_run_time(trigger, _parse_date(trigger.run_date) or now)


NEXT_RUN: dict[ScheduleFrequency, Callable[[ScheduleTrigger, dt.datetime], dt.datetime]] = {
    ScheduleFrequency.HOURLY: _next_hourly,
    ScheduleFrequency.DAILY: _next_daily,
    ScheduleFrequency.WEEKLY: _next_weekly,
    ScheduleFrequency.MONTHLY: _next_monthly,
    ScheduleFrequency.ONCE: _next_once,
}


# -- Suggested Starter Schedules -------------------------------------------------------------------

SUGGESTED_SCHEDULES: list[dict[str, Any]] = [
    {
        "id": "morning-antigravity-brief",
        "title": "Morning Antigravity briefing",
        "description": "Ask Antigravity every weekday morning to review recent sessions, failure modes, and next steps.",
        "target_kind": "antigravity_chat",
        "backend": "simulated",
        "plan": (
            "Review our recent computer-use sessions and summarize:\n"
            "1. Which tasks succeeded or failed and why.\n"
            "2. Any guardrail blocks or repeated stuck nudges.\n"
            "3. Three concrete follow-ups for today."
        ),
        "trigger": {
            "frequency": "weekly",
            "time_of_day": "09:00",
            "days_of_week": [1, 2, 3, 4, 5],
            "minute_of_hour": 0,
            "day_of_month": 1,
            "condition": "",
        },
        "badge": "Weekly",
    },
    {
        "id": "hourly-smoke-check",
        "title": "Hourly desktop smoke check",
        "description": "Run the simulated calculator task at the top of every hour to verify agent loop health.",
        "target_kind": "session",
        "backend": "simulated",
        "demo_task": "simulated-basics/calc_multiply",
        "plan": "Open Calculator on the simulated desktop and compute 12 * 7 to verify action execution.",
        "trigger": {
            "frequency": "hourly",
            "minute_of_hour": 0,
            "time_of_day": "09:00",
            "days_of_week": [1, 2, 3, 4, 5],
            "day_of_month": 1,
            "condition": "",
        },
        "badge": "Hourly",
    },
    {
        "id": "conditional-page-watch",
        "title": "Conditional status page tracker",
        "description": "Check a status dashboard daily and flag when any service indicator changes.",
        "target_kind": "session",
        "backend": "simulated",
        "demo_task": "simulated-basics/notes_type_save",
        "plan": "Inspect the workspace notes and verify all checklist items are recorded.",
        "trigger": {
            "frequency": "daily",
            "time_of_day": "10:30",
            "minute_of_hour": 30,
            "days_of_week": [1, 2, 3, 4, 5],
            "day_of_month": 1,
            "condition": "An open checklist item or status alert is present",
        },
        "badge": "Tracking",
    },
    {
        "id": "mwf-agent-flow-audit",
        "title": "Multi-agent verification pipeline",
        "description": "Run a multi-agent flow on Mon, Wed, Fri to cross-check two desktop workers.",
        "target_kind": "flow",
        "backend": "simulated",
        "flow_id": "offline-demo",
        "plan": "Run both simulated desktop workers in parallel and join their verified screens.",
        "trigger": {
            "frequency": "weekly",
            "time_of_day": "14:00",
            "days_of_week": [1, 3, 5],
            "minute_of_hour": 0,
            "day_of_month": 1,
            "condition": "",
        },
        "badge": "Weekly",
    },
]


# -- Granular Per-Operation Tool Permissions & Sample Prompts --------------------------------------

ALLOW_OR_DENY = [PermissionLevel.ALLOW.value, PermissionLevel.DENY.value]  # nobody is there to be asked

# Every operation here is enforced: by the guardrails (agent/guardrails.py), the schedule engine or the session runner.
# Do not add one before the code that checks it.
PERMISSION_CATALOG: list[dict[str, Any]] = [
    {
        "id": "browser",
        "title": "Browser & Navigation",
        "description": "What the agent may type in a browser. It cannot tell a submit button or a download from any other click.",
        "operations": [
            {
                "key": "browser::navigate_url",
                "label": "Type web addresses",
                "description": "Go to an address by typing it. Links on a page are ordinary clicks.",
                "default": PermissionLevel.ALLOW.value,
            },
            {
                "key": "browser::fill_forms",
                "label": "Type into pages",
                "description": "Any typing on the Browser computer, addresses included.",
                "default": PermissionLevel.ALLOW.value,
            },
        ],
        "sample_prompts": [
            {
                "label": "Inspect page & summarize",
                "prompt": "@Computer use start a browser session, take a screenshot of the landing page, and summarize the main sections.",
            },
            {
                "label": "Verify navigation flow",
                "prompt": "@Computer use open the browser and check that navigation and form inputs respond cleanly.",
            },
        ],
    },
    {
        "id": "input",
        "title": "Pointer & Keyboard Actions",
        "description": "Per-operation permissions for clicking, dragging, typing, and keyboard shortcuts.",
        "operations": [
            {
                "key": "input::pointer_click",
                "label": "Click, double-click & move pointer",
                "description": "Left, right, middle, and double clicks inside the display.",
                "default": PermissionLevel.ALLOW.value,
            },
            {
                "key": "input::pointer_drag",
                "label": "Click and drag elements",
                "description": "Drag sliders, windows, or canvas items between coordinates.",
                "default": PermissionLevel.ALLOW.value,
            },
            {
                "key": "input::keyboard_type",
                "label": "Type standard text",
                "description": "Type normal text strings that do not match secret patterns.",
                "default": PermissionLevel.ALLOW.value,
            },
            {
                "key": "input::keyboard_shortcuts",
                "label": "Send key chords & shortcuts",
                "description": "Press modifier combinations such as Ctrl+L, Alt+Tab, or Escape.",
                "default": PermissionLevel.ALLOW.value,
            },
        ],
        "sample_prompts": [
            {
                "label": "Run simulated calculator",
                "prompt": "@Computer use start a simulated session to compute 7 + 5 on the Calculator app.",
            },
            {
                "label": "Step through one action",
                "prompt": "@Computer use pause the current session, take one step forward, and explain what changed on screen.",
            },
        ],
    },
    {
        "id": "system",
        "title": "System & Sensitive Guardrails",
        "description": "Approval rules for credentials, privileged shell commands, and destructive operations.",
        "operations": [
            {
                "key": "system::terminal_commands",
                "label": "Run any command in a terminal",
                "description": "Every command on your terminal computers. approve = \"all\" in machines.toml asks as well.",
                "default": PermissionLevel.ALLOW.value,
            },
            {
                "key": "system::sensitive_text",
                "label": "Type credentials, tokens, or card numbers",
                "description": "Typed text that looks like an API key, a password or a payment card.",
                "default": PermissionLevel.ASK.value,
            },
            {
                "key": "system::destructive_actions",
                "label": "Run risky commands",
                "description": "Recursive deletes, sudo, shutdown, force pushes, destructive SQL, and changes to VMs or disks.",
                "default": PermissionLevel.ASK.value,
            },
        ],
        "sample_prompts": [
            {
                "label": "Audit guardrail interventions",
                "prompt": "Check recent sessions for any guardrail blocks or approval requests and summarize what triggered them.",
            },
            {
                "label": "Tighten session step budget",
                "prompt": "@Computer use update the active session budget to max_steps 8.",
            },
        ],
    },
    {
        "id": "automation",
        "title": "Scheduled Routines & Operator Control",
        "description": "Permissions for background scheduled runs and live human takeover.",
        "operations": [
            {
                "key": "automation::scheduled_chat",
                "levels": ALLOW_OR_DENY,
                "label": "Run scheduled Antigravity prompts",
                "description": "Call Antigravity automatically when a scheduled chat task fires.",
                "default": PermissionLevel.ALLOW.value,
            },
            {
                "key": "automation::scheduled_sessions",
                "levels": ALLOW_OR_DENY,
                "label": "Launch scheduled computer sessions",
                "description": "Start unattended computer-use sessions from active schedules.",
                "default": PermissionLevel.ALLOW.value,
            },
            {
                "key": "automation::scheduled_flows",
                "levels": ALLOW_OR_DENY,
                "label": "Run scheduled multi-agent flows",
                "description": "Execute multi-agent graphs on a recurring schedule.",
                "default": PermissionLevel.ALLOW.value,
            },
            {
                "key": "automation::operator_takeover",
                "levels": ALLOW_OR_DENY,
                "label": "Manual mouse & keyboard takeover",
                "description": "You, or the assistant for you, control the screen while the agent is paused.",
                "default": PermissionLevel.ALLOW.value,
            },
        ],
        "sample_prompts": [
            {
                "label": "Draft a daily morning check",
                "prompt": "Design a daily 09:00 schedule that checks our key web pages and summarizes any layout regressions.",
            },
            {
                "label": "Take over & inspect screen",
                "prompt": "@Computer use pause the active session and take screenshot so I can inspect the current state.",
            },
        ],
    },
]


def supported_levels() -> dict[str, list[str]]:
    """The levels each operation can be set to; all three unless it says otherwise."""
    every = [level.value for level in PermissionLevel]
    return {op["key"]: op.get("levels", every) for cat in PERMISSION_CATALOG for op in cat["operations"]}


def default_permissions() -> dict[str, str]:
    out: dict[str, str] = {}
    for cat in PERMISSION_CATALOG:
        for op in cat["operations"]:
            out[op["key"]] = op["default"]
    return out
