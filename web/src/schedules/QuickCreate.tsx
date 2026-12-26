import { useState, type FormEvent } from "react";
import { Spinner } from "../components/ui";
import type { ScheduleFrequency, ScheduleTargetKind } from "../types";
import { quickBody } from "./schedule";

/** One line to schedule something. `onCreate` says whether it worked, so the text stays when it did not. */
export function QuickCreate({ onCreate }: { onCreate: (body: ReturnType<typeof quickBody>) => Promise<boolean> }) {
  const [plan, setPlan] = useState("");
  const [target, setTarget] = useState<ScheduleTargetKind>("antigravity_chat");
  const [frequency, setFrequency] = useState<ScheduleFrequency>("daily");
  const [time, setTime] = useState("09:00");
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!plan.trim() || busy) return;
    setBusy(true);
    if (await onCreate(quickBody(plan.trim(), target, { frequency, time_of_day: time }))) setPlan("");
    setBusy(false);
  };

  return (
    <form className="craft-panel card schedule-quick-bar" onSubmit={submit}>
      <div className="schedule-quick-row">
        <input
          className="input schedule-quick-input"
          type="text"
          placeholder="Schedule a prompt or task (e.g. Call Antigravity every morning at 09:00 to review session outcomes)…"
          value={plan}
          onChange={(e) => setPlan(e.target.value)}
          aria-label="Quick schedule plan"
        />
        <select
          className="select schedule-quick-select"
          value={target}
          onChange={(e) => setTarget(e.target.value as ScheduleTargetKind)}
          aria-label="Schedule target"
        >
          <option value="antigravity_chat">Antigravity chat</option>
          <option value="session">Computer session</option>
          <option value="flow">Agent flow</option>
        </select>
        <select
          className="select schedule-quick-freq"
          value={frequency}
          onChange={(e) => setFrequency(e.target.value as ScheduleFrequency)}
          aria-label="Schedule cadence"
        >
          <option value="hourly">Hourly</option>
          <option value="daily">Daily</option>
          <option value="weekly">Weekdays</option>
          <option value="monthly">Monthly</option>
          <option value="once">Once</option>
        </select>
        {frequency !== "hourly" && (
          <input
            className="input schedule-quick-time"
            type="time"
            value={time}
            onChange={(e) => setTime(e.target.value || "09:00")}
            aria-label="Schedule time"
          />
        )}
        <button className="craft-btn craft-btn-secondary btn" type="submit" disabled={!plan.trim() || busy}>
          {busy ? <Spinner /> : "Schedule"}
        </button>
      </div>
    </form>
  );
}
