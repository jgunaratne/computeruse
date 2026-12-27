"""Tests for scheduled automations, smart trigger formatting, and granular operation permissions."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fake_ls import ENDPOINT, MODELS, FakeLS, planner
from fastapi.testclient import TestClient

import computeruse
from computeruse.agent import providers
from computeruse.agent.antigravity import parse_model_configs
from computeruse.agent.guardrails import Decision, GuardrailContext, OperationPermissionRule
from computeruse.computer.actions import Click, Drag, KeyPress, TypeText
from computeruse.config import Settings
from computeruse.schedules.spec import (
    Schedule,
    ScheduleFrequency,
    ScheduleRun,
    ScheduleStatus,
    ScheduleTrigger,
    compute_next_run,
    describe_trigger,
    schedule_badge,
    supported_levels,
)
from computeruse.schedules.store import ScheduleStore
from computeruse.server.app import create_app


def _client(tmp_path, monkeypatch=None) -> TestClient:
    if monkeypatch is not None:
        monkeypatch.setattr(providers, "detect_antigravity", lambda address, token: (None, "disabled in test", []))
    settings = Settings(
        data_dir=tmp_path,
        model_discovery="off",
        anthropic_api_key=None,
        gemini_api_key=None,
        _env_file=None,  # type: ignore[call-arg]
    )
    return TestClient(create_app(settings))


def test_trigger_formatting_and_badge_precedence() -> None:
    # Hourly top of hour vs quarter mark
    assert describe_trigger(ScheduleTrigger(frequency=ScheduleFrequency.HOURLY, minute_of_hour=0)) == (
        "Hourly around the top of the hour"
    )
    assert describe_trigger(ScheduleTrigger(frequency=ScheduleFrequency.HOURLY, minute_of_hour=15)) == (
        "Hourly around the :15-min mark"
    )

    # Weekly weekday / weekend / custom days
    assert describe_trigger(
        ScheduleTrigger(frequency=ScheduleFrequency.WEEKLY, days_of_week=[1, 2, 3, 4, 5], time_of_day="09:00")
    ) == "Weekly on weekdays around 09:00"
    assert describe_trigger(
        ScheduleTrigger(frequency=ScheduleFrequency.WEEKLY, days_of_week=[0, 6], time_of_day="11:30")
    ) == "Weekly on weekends around 11:30"
    assert describe_trigger(
        ScheduleTrigger(frequency=ScheduleFrequency.WEEKLY, days_of_week=[1, 3, 5], time_of_day="14:00")
    ) == "Weekly on Mon, Wed, Fri around 14:00"

    # Monthly ordinal
    assert describe_trigger(
        ScheduleTrigger(frequency=ScheduleFrequency.MONTHLY, day_of_month=1, time_of_day="08:00")
    ) == "Monthly on 1st around 08:00"
    assert describe_trigger(
        ScheduleTrigger(frequency=ScheduleFrequency.MONTHLY, day_of_month=22, time_of_day="08:00")
    ) == "Monthly on 22nd around 08:00"

    # Conditional trigger -> Tracking badge when active, Paused/Completed take precedence
    sched = Schedule(
        id="s1",
        title="Monitor status",
        plan="Check status page",
        status=ScheduleStatus.ACTIVE,
        trigger=ScheduleTrigger(frequency=ScheduleFrequency.DAILY, condition="Alert banner is visible"),
        created_at=100.0,
        updated_at=100.0,
    )
    assert schedule_badge(sched) == "Tracking"
    assert "when Alert banner is visible" in describe_trigger(sched.trigger)

    sched.status = ScheduleStatus.PAUSED
    assert schedule_badge(sched) == "Paused"
    sched.status = ScheduleStatus.COMPLETED
    assert schedule_badge(sched) == "Completed"


def test_compute_next_run_advances_into_future() -> None:
    now = 1_700_000_000.0
    for freq in (
        ScheduleFrequency.HOURLY,
        ScheduleFrequency.DAILY,
        ScheduleFrequency.WEEKLY,
        ScheduleFrequency.MONTHLY,
    ):
        trig = ScheduleTrigger(frequency=freq, time_of_day="09:00", minute_of_hour=30)
        nxt = compute_next_run(trig, now)
        assert nxt is not None and nxt > now

    expired = ScheduleTrigger(frequency=ScheduleFrequency.DAILY, end_date="2020-01-01")
    assert compute_next_run(expired, now) is None


def test_schedule_crud_and_execution_flow(tmp_path, monkeypatch) -> None:
    with _client(tmp_path, monkeypatch) as c:
        cat = c.get("/api/schedules/catalog").json()
        assert len(cat["suggested"]) >= 4
        assert len(cat["permissions"]["categories"]) == 4

        # Create a simulated session schedule
        res = c.post(
            "/api/schedules",
            json={
                "title": "Hourly calculator check",
                "plan": "Compute 12 * 7 on Calculator",
                "target_kind": "session",
                "backend": "simulated",
                "demo_task": "simulated-basics/calc_multiply",
                "trigger": {"frequency": "hourly", "minute_of_hour": 15},
            },
        )
        assert res.status_code == 201
        sched = res.json()
        sid = sched["id"]
        assert sched["badge"] == "Hourly"
        assert sched["trigger_summary"] == "Hourly around the :15-min mark"
        assert sched["unread"] is False

        # Run now (synchronously wait=true)
        run_res = c.post(f"/api/schedules/{sid}/run?wait=true")
        assert run_res.status_code == 202
        payload = run_res.json()
        assert payload["run"]["status"] == "completed"
        assert payload["run"]["session_id"]
        assert payload["schedule"]["unread"] is True
        assert payload["schedule"]["run_count"] == 1

        # Mark read clears unread dot
        read_res = c.post(f"/api/schedules/{sid}/read")
        assert read_res.status_code == 200
        assert read_res.json()["unread"] is False

        # Pause and resume
        paused = c.post(f"/api/schedules/{sid}/status", json={"status": "paused", "pause_reason": "user_action"}).json()
        assert paused["status"] == "paused"
        assert paused["badge"] == "Paused"
        assert paused["next_run_at"] is None

        resumed = c.post(f"/api/schedules/{sid}/status", json={"status": "active"}).json()
        assert resumed["status"] == "active"
        assert resumed["badge"] == "Hourly"
        assert resumed["next_run_at"] is not None

        # Delete
        assert c.delete(f"/api/schedules/{sid}").status_code == 204
        assert c.get(f"/api/schedules/{sid}").status_code == 404


def test_once_schedule_auto_completes_after_run(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        providers,
        "detect_antigravity",
        lambda address, token: (ENDPOINT, "FakeLS", parse_model_configs(MODELS)),
    )
    ls = FakeLS(replies=[[planner("Here is your scheduled morning briefing: 3 sessions succeeded.")]])
    settings = Settings(
        data_dir=tmp_path,
        model_discovery="off",
        model_provider="antigravity",
        antigravity_address="localhost:5387",
        antigravity_csrf_token="tok-123",
        anthropic_api_key=None,
        gemini_api_key=None,
        _env_file=None,  # type: ignore[call-arg]
    )
    with TestClient(create_app(settings)) as c:
        c.app.state.orch.chat.transport = ls.transport()  # type: ignore[union-attr]
        created = c.post(
            "/api/schedules",
            json={
                "title": "One-off briefing",
                "plan": "Summarize recent sessions",
                "target_kind": "antigravity_chat",
                "trigger": {"frequency": "once", "time_of_day": "09:00", "run_date": "2030-01-01"},
            },
        ).json()
        assert created["badge"] == "Once"

        ran = c.post(f"/api/schedules/{created['id']}/run?wait=true").json()
        assert ran["run"]["status"] == "completed"
        assert "morning briefing" in ran["run"]["summary"]
        assert ran["run"]["chat_id"]
        assert ran["schedule"]["status"] == "completed"
        assert ran["schedule"]["badge"] == "Completed"
        assert ran["schedule"]["next_run_at"] is None


def test_granular_permissions_api_and_guardrail_rule(tmp_path, monkeypatch) -> None:
    with _client(tmp_path, monkeypatch) as c:
        initial = c.get("/api/permissions").json()
        input_cat = next(cat for cat in initial["categories"] if cat["id"] == "input")
        assert input_cat["level"] == "allow"

        # Update one operation -> category becomes "custom"
        updated = c.put("/api/permissions", json={"updates": {"input::pointer_drag": "ask"}}).json()
        input_cat = next(cat for cat in updated["categories"] if cat["id"] == "input")
        assert input_cat["level"] == "custom"

        # Bulk update entire category -> category level becomes "deny"
        bulk = c.put("/api/permissions", json={"category_id": "input", "level": "deny"}).json()
        input_cat = next(cat for cat in bulk["categories"] if cat["id"] == "input")
        assert input_cat["level"] == "deny"
        assert all(op["level"] == "deny" for op in input_cat["operations"])

        # Reset defaults
        reset = c.put("/api/permissions", json={"reset": True}).json()
        input_cat = next(cat for cat in reset["categories"] if cat["id"] == "input")
        assert input_cat["level"] == "allow"

    # Verify OperationPermissionRule directly on actions
    ctx = GuardrailContext(backend="browser", task="test", step=1)
    rule = OperationPermissionRule({
        "input::pointer_click": "allow",
        "input::pointer_drag": "ask",
        "browser::navigate_url": "deny",
        "input::keyboard_shortcuts": "ask",
    })
    assert rule.check(Click(action="left_click", coordinate=(10, 10)), ctx).decision == Decision.ALLOW
    assert rule.check(Drag(start_coordinate=(0, 0), coordinate=(50, 50)), ctx).decision == Decision.REQUIRE_APPROVAL
    assert rule.check(TypeText(text="https://example.com\n"), ctx).decision == Decision.BLOCK
    assert rule.check(KeyPress(text="ctrl+l"), ctx).decision == Decision.REQUIRE_APPROVAL


def _put(c: TestClient, **body):
    return c.put("/api/permissions", json=body)


def test_every_permission_is_enforced_somewhere() -> None:
    """A switch that does nothing is worse than none: each key must appear in the code that checks it."""
    root = Path(computeruse.__file__).parent
    code = "".join((root / f).read_text() for f in (
        "agent/guardrails.py", "schedules/engine.py", "server/runner.py", "server/orchestrator.py"))
    assert [key for key in supported_levels() if key not in code] == []


def test_levels_an_operation_does_not_support_are_refused(tmp_path, monkeypatch) -> None:
    with _client(tmp_path, monkeypatch) as c:
        assert _put(c, updates={"automation::scheduled_flows": "ask"}).status_code == 400
        assert _put(c, category_id="automation", level="ask").status_code == 400
        automation = _put(c, category_id="automation", level="deny").json()["categories"][-1]
        assert automation["level"] == "deny"
        assert automation["operations"][0]["levels"] == ["allow", "deny"]


def test_takeover_can_be_denied(tmp_path, monkeypatch) -> None:
    with _client(tmp_path, monkeypatch) as c:
        _put(c, updates={"automation::operator_takeover": "deny"})
        session = c.post("/api/sessions", json={
            "demo_task": "simulated-basics/calc_multiply", "model": "scripted", "start_paused": True}).json()
        refused = c.post(f"/api/sessions/{session['id']}/control", json={"command": "take_control"})
        assert refused.status_code == 409
        assert "Never allow" in refused.json()["detail"]
        c.post(f"/api/sessions/{session['id']}/control", json={"command": "cancel"})


@pytest.mark.parametrize("saved, now", [
    # What an older version wrote as defaults: shown, but never in effect. It must not start blocking commands.
    ({"system::destructive_actions": "deny", "system::terminal_commands": "ask", "system::sensitive_text": "ask"},
     {"system::destructive_actions": "ask", "system::terminal_commands": "allow", "system::sensitive_text": "ask"}),
    # Loosening that had no effect must not take effect by itself either. A chosen "never" is kept.
    ({"system::sensitive_text": "allow", "system::terminal_commands": "deny", "input::pointer_drag": "ask"},
     {"system::sensitive_text": "ask", "system::terminal_commands": "deny", "input::pointer_drag": "ask"}),
    ({"version": 2, "system::sensitive_text": "allow", "system::destructive_actions": "deny", "browser::download_files": "ask"},
     {"system::sensitive_text": "allow", "system::destructive_actions": "deny"}),
])
def test_saved_permissions_from_older_versions(tmp_path, saved, now) -> None:
    (tmp_path / "permissions.json").write_text(json.dumps(saved))
    store = ScheduleStore(tmp_path)
    loaded = store.load_permissions()
    assert now.items() <= loaded.items()
    assert set(loaded) == set(supported_levels())
    store.save_permissions(loaded)
    assert store.load_permissions() == loaded


def _session_schedule(c: TestClient, **extra) -> str:
    return c.post("/api/schedules", json={
        "title": "Check", "plan": "Look at the page", "target_kind": "session", "backend": "simulated",
        "demo_task": "simulated-basics/calc_multiply", **extra}).json()["id"]


def test_a_long_session_is_waited_for(tmp_path, monkeypatch) -> None:
    with _client(tmp_path, monkeypatch) as c:
        orch, limits = c.app.state.orch, []
        wait = orch.wait

        async def recording(session_id, timeout=None):
            limits.append(timeout)
            return await wait(session_id, timeout)

        orch.wait = recording
        assert c.post(f"/api/schedules/{_session_schedule(c)}/run?wait=true").json()["run"]["status"] == "completed"
        assert limits == [None]


@pytest.mark.parametrize("reply, unread", [("**Condition not met:** the site is up.", False), ("The site is down.", True)])
def test_the_model_is_told_the_condition_and_can_decline(tmp_path, monkeypatch, reply, unread) -> None:
    with _client(tmp_path, monkeypatch) as c:
        orch = c.app.state.orch
        sid = _session_schedule(c, trigger={"frequency": "daily", "condition": "the site is down"})
        wait = orch.wait

        async def with_reply(session_id, timeout=None):
            record = await wait(session_id, timeout)
            record.metadata["final_text"] = reply
            return record

        orch.wait = with_reply
        done = c.post(f"/api/schedules/{sid}/run?wait=true").json()
        runner = orch.runners[done["run"]["session_id"]]
        assert "only if this condition is true: the site is down" in runner.config.system_prompt_extra
        assert runner.record.task == "Look at the page"
        assert done["schedule"]["unread"] is unread
        assert done["run"]["summary"].startswith("Condition not met") is not unread


def test_runs_a_stopped_server_left_open_are_closed_and_not_repeated(tmp_path, monkeypatch) -> None:
    now = time.time()
    store = ScheduleStore(tmp_path)
    for sid, frequency in (("daily", "daily"), ("once", "once")):
        store.save(Schedule(id=sid, title="t", plan="p", target_kind="session", trigger=ScheduleTrigger(frequency=frequency),
                            created_at=now, updated_at=now, next_run_at=now - 60))
        store.save_run(ScheduleRun(id=f"run-{sid}", schedule_id=sid, schedule_title="t", target_kind="session",
                                   started_at=now - 60))
    with _client(tmp_path, monkeypatch) as c:
        daily, once = (c.get(f"/api/schedules/{sid}").json() for sid in ("daily", "once"))
        assert daily["last_run"]["status"] == "failed"
        assert "server stopped" in daily["last_run"]["error"]
        assert daily["next_run_at"] > now
        assert once["status"] == "completed"
