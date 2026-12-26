import { Pill, Spinner } from "../components/ui";
import { Link } from "../hooks/useRoute";
import { classNames, fmtRelative } from "../lib/format";
import type { Schedule } from "../types";
import { badgeTone, targetLabel } from "./schedule";

export function ScheduleSection({
  title,
  items,
  runningIds,
  selectedId,
  onRunNow,
  onTogglePause,
  onDelete,
}: {
  title: string;
  items: Schedule[];
  runningIds: Record<string, boolean>;
  selectedId?: string;
  onRunNow: (s: Schedule) => void;
  onTogglePause: (s: Schedule) => void;
  onDelete: (s: Schedule) => void;
}) {
  return (
    <section className="schedule-section">
      <div className="schedule-section-head">
        <h2>{title}</h2>
        <span className="small dim">{items.length}</span>
      </div>
      <div className="schedule-list">
        {items.map((s) => {
          const running = Boolean(runningIds[s.id]);
          const lastRunStatus = s.last_run_at ? `Last run ${fmtRelative(s.last_run_at)}` : "Waiting to run";
          const subtitle = `${s.trigger_summary} · ${lastRunStatus}`;
          return (
            <div
              key={s.id}
              className={classNames("craft-panel card schedule-row-card", selectedId === s.id && "selected")}
            >
              <div className="schedule-row-main">
                <div className="row wrap">
                  {s.unread && (
                    <span
                      className="schedule-unread-dot"
                      title="New run completed since you last viewed this schedule"
                    />
                  )}
                  <Link to={`/schedules/${s.id}`} className="schedule-card-title">
                    {s.title}
                  </Link>
                  <span className="tag">{targetLabel(s.target_kind)}</span>
                  <Pill tone={badgeTone(s.badge)}>{s.badge}</Pill>
                </div>

                <div className="schedule-subtitle" title={subtitle}>
                  {subtitle}
                </div>

                {s.pause_reason === "execution_failed" && s.status === "paused" && (
                  <div className="small text-warn">
                    Paused after a failed run — review the plan and resume when ready.
                  </div>
                )}

                {s.last_run && (
                  <div className="schedule-last-run">
                    <span
                      className={`schedule-run-dot ${s.last_run.status}`}
                      aria-hidden
                    />
                    <span className="small dim">{s.last_run.summary}</span>
                    {s.last_run.session_id && (
                      <Link to={`/sessions/${s.last_run.session_id}`} className="schedule-jump-link">
                        Session {s.last_run.session_id.slice(0, 8)} ↗
                      </Link>
                    )}
                    {s.last_run.flow_id && (
                      <Link to={`/agents/${s.last_run.flow_id}`} className="schedule-jump-link">
                        Flow ↗
                      </Link>
                    )}
                  </div>
                )}
              </div>

              <div className="schedule-row-actions">
                <button
                  type="button"
                  className="craft-btn craft-btn-secondary btn sm"
                  onClick={() => onRunNow(s)}
                  disabled={running}
                  title="Execute this schedule immediately"
                >
                  {running ? (
                    <Spinner />
                  ) : (
                    <>
                      <span className="craft-icon craft-icon-sm" data-craft-icon="play" aria-hidden="true" />
                      Run now
                    </>
                  )}
                </button>
                {s.status !== "completed" && (
                  <button
                    type="button"
                    className="craft-btn-compact btn sm ghost"
                    onClick={() => onTogglePause(s)}
                    title={s.status === "active" ? "Pause schedule" : "Resume schedule"}
                  >
                    {s.status === "active" ? "Pause" : "Resume"}
                  </button>
                )}
                <Link to={`/schedules/${s.id}`} className="craft-btn-compact btn sm ghost">
                  Edit
                </Link>
                <button
                  type="button"
                  className="craft-icon-btn craft-icon-btn-sm btn sm ghost icon"
                  onClick={() => onDelete(s)}
                  aria-label={`Delete ${s.title}`}
                  title="Delete schedule"
                >
                  <span className="craft-icon craft-icon-sm" data-craft-icon="trash" aria-hidden="true" />
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
