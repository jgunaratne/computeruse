import type { ScheduleFrequency, ScheduleTrigger } from "../types";
import { DAY_LABELS, MINUTE_MARKS, ordinal, type ScheduleDraft } from "./schedule";

/** When a schedule runs: how often, at what time, under which condition and until when. */
export function TriggerFields({ draft, setDraft }: { draft: ScheduleDraft; setDraft: (d: ScheduleDraft) => void }) {
  const { trigger } = draft;
  const set = (change: Partial<ScheduleTrigger>) => setDraft({ ...draft, trigger: { ...trigger, ...change } });
  /** One day stays chosen: a weekly schedule without a day never runs. */
  const toggleDay = (day: number) => {
    const days = trigger.days_of_week;
    if (!days.includes(day)) set({ days_of_week: [...days, day].sort((a, b) => a - b) });
    else if (days.length > 1) set({ days_of_week: days.filter((d) => d !== day) });
  };

  return (
    <div className="schedule-freq-card">
      <div className="schedule-freq-title">Frequency & Trigger</div>

      <div className="grid-2">
        <label className="field">
          <span className="label craft-pro-colon">Repeat</span>
          <select
            className="select"
            value={trigger.frequency}
            onChange={(e) => set({ frequency: e.target.value as ScheduleFrequency })}
          >
            <option value="hourly">Hourly</option>
            <option value="daily">Daily</option>
            <option value="weekly">Weekly</option>
            <option value="monthly">Monthly</option>
            <option value="once">Once</option>
          </select>
        </label>

        {trigger.frequency === "hourly" ? (
          <label className="field">
            <span className="label craft-pro-colon">Minute</span>
            <select
              className="select"
              value={trigger.minute_of_hour}
              onChange={(e) => set({ minute_of_hour: Number(e.target.value) })}
            >
              {MINUTE_MARKS.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <label className="field">
            <span className="label craft-pro-colon">Time of day</span>
            <input
              className="input"
              type="time"
              value={trigger.time_of_day}
              onChange={(e) => set({ time_of_day: e.target.value || "09:00" })}
            />
          </label>
        )}
      </div>

      {trigger.frequency === "weekly" && (
        <div className="field">
          <div className="row">
            <span className="label craft-pro-colon">Days of week</span>
            <span className="grow" />
            <button
              type="button"
              className="craft-btn-compact btn sm ghost"
              onClick={() => set({ days_of_week: [1, 2, 3, 4, 5] })}
            >
              Weekdays
            </button>
            <button
              type="button"
              className="craft-btn-compact btn sm ghost"
              onClick={() => set({ days_of_week: [0, 6] })}
            >
              Weekends
            </button>
          </div>
          <div className="schedule-day-pills">
            {DAY_LABELS.map((d) => {
              const active = trigger.days_of_week.includes(d.day);
              return (
                <button
                  key={d.day}
                  type="button"
                  className={`schedule-day-pill ${active ? "active" : ""}`}
                  title={d.name}
                  aria-pressed={active}
                  onClick={() => toggleDay(d.day)}
                >
                  {d.short}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {trigger.frequency === "monthly" && (
        <label className="field">
          <span className="label craft-pro-colon">Day of month</span>
          <select
            className="select"
            value={trigger.day_of_month}
            onChange={(e) => set({ day_of_month: Number(e.target.value) })}
          >
            {Array.from({ length: 31 }, (_, i) => i + 1).map((day) => (
              <option key={day} value={day}>
                {ordinal(day)} of each month
              </option>
            ))}
          </select>
        </label>
      )}

      {trigger.frequency === "once" && (
        <label className="field">
          <span className="label craft-pro-colon">Date</span>
          <input
            className="input"
            type="date"
            value={trigger.run_date ?? ""}
            onChange={(e) => set({ run_date: e.target.value || null })}
          />
        </label>
      )}

      <div className="field">
        <label className="label craft-pro-colon" htmlFor="schedule-condition">
          Only if (optional)
        </label>
        <input
          id="schedule-condition"
          aria-describedby="schedule-condition-hint"
          className="input"
          type="text"
          placeholder="e.g. the status page shows an outage"
          value={trigger.condition}
          onChange={(e) => set({ condition: e.target.value })}
        />
        <span id="schedule-condition-hint" className="small dim">
          The agent checks this first at each run, and stops if it is not true.
        </span>
      </div>

      {trigger.frequency !== "once" && (
        <div className="field">
          <span className="label craft-pro-colon">Ends</span>
          <div className="row">
            <select
              className="select"
              value={draft.hasEndDate ? "date" : "never"}
              onChange={(e) => {
                const has = e.target.value === "date";
                setDraft({
                  ...draft,
                  hasEndDate: has,
                  trigger: { ...trigger, end_date: has ? trigger.end_date : null },
                });
              }}
            >
              <option value="never">Never</option>
              <option value="date">On date</option>
            </select>
            {draft.hasEndDate && (
              <input
                className="input"
                type="date"
                value={trigger.end_date ?? ""}
                onChange={(e) => set({ end_date: e.target.value || null })}
              />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
