import { Pill } from "../components/ui";
import type { SuggestedSchedule } from "../types";
import { badgeTone, targetLabel } from "./schedule";

export function SuggestedSchedules({
  suggested,
  onAdd,
  onCustomize,
}: {
  suggested: SuggestedSchedule[];
  onAdd: (s: SuggestedSchedule) => void;
  onCustomize: (s: SuggestedSchedule) => void;
}) {
  return (
    <section className="schedule-section">
      <div className="schedule-section-head">
        <h2>Suggested</h2>
        <span className="small dim">One-click routines for Antigravity, simulated desktop checks, and agent flows</span>
      </div>
      <div className="schedule-suggested-grid">
        {suggested.map((s) => (
          <div key={s.id} className="craft-panel card schedule-suggested-card">
            <div className="row">
              <span className="schedule-card-title">{s.title}</span>
              <span className="grow" />
              <Pill tone={badgeTone(s.badge)}>{s.badge}</Pill>
            </div>
            <div className="small muted">{s.description}</div>
            <div className="schedule-meta-line">
              <span className="tag">{targetLabel(s.target_kind)}</span>
              <span className="small dim">{s.trigger_summary}</span>
            </div>
            <div className="row" style={{ marginTop: "auto", paddingTop: 6 }}>
              <button type="button" className="craft-btn-compact btn sm" onClick={() => onAdd(s)}>
                <span className="craft-icon craft-icon-sm" data-craft-icon="plus" aria-hidden="true" />
                Add schedule
              </button>
              <button
                type="button"
                className="craft-btn-compact btn sm ghost"
                onClick={() => onCustomize(s)}
              >
                Customize…
              </button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
