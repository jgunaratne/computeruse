import type { FormEvent } from "react";
import { Pill, Spinner } from "../components/ui";
import { Link } from "../hooks/useRoute";
import { classNames, fmtDuration, fmtRelative } from "../lib/format";
import type { Backend, ScheduleCatalog, ScheduleRun } from "../types";
import { previewTriggerSummary, targetLabel, type ScheduleDraft } from "./schedule";
import { TriggerFields } from "./TriggerFields";

/** The side pane where a schedule is written or changed. */
export function ScheduleEditor({
  draft,
  setDraft,
  runs,
  backends,
  catalog,
  saving,
  onSave,
  onClose,
}: {
  draft: ScheduleDraft;
  setDraft: (d: ScheduleDraft) => void;
  runs: ScheduleRun[];
  backends: Backend[];
  catalog: ScheduleCatalog | null;
  saving: boolean;
  onSave: (e: FormEvent) => void;
  onClose: () => void;
}) {
  return (
    <aside className="craft-panel schedule-side-pane" aria-label="Schedule editor">
      <div className="schedule-pane-head">
        <div>
          <strong>{!draft.id ? "New schedule" : "Edit schedule"}</strong>
          <div className="small dim">{previewTriggerSummary(draft.trigger)}</div>
        </div>
        <span className="grow" />
        <button
          type="button"
          className="craft-icon-btn craft-icon-btn-sm btn sm ghost icon"
          onClick={onClose}
          aria-label="Close schedule editor"
        >
          <span className="craft-icon craft-icon-sm" data-craft-icon="x" aria-hidden="true" />
        </button>
      </div>

      <form className="schedule-pane-body" onSubmit={onSave}>
        <label className="field">
          <span className="label craft-pro-colon">Name your schedule</span>
          <input
            className="input"
            type="text"
            placeholder="e.g. Morning Antigravity briefing"
            value={draft.title}
            onChange={(e) => setDraft({ ...draft, title: e.target.value })}
            required
          />
        </label>

        <div className="field">
          <span className="label craft-pro-colon">Target action</span>
          <div className="craft-tab-strip btn-group schedule-target-seg" role="tablist">
            {(["antigravity_chat", "session", "flow"] as const).map((tk) => (
              <button
                key={tk}
                type="button"
                role="tab"
                aria-selected={draft.target_kind === tk}
                className={classNames("craft-tab", draft.target_kind === tk && "is-active toggled")}
                onClick={() => setDraft({ ...draft, target_kind: tk })}
              >
                {targetLabel(tk)}
              </button>
            ))}
          </div>
        </div>

        {draft.target_kind === "session" && (
          <div className="grid-2">
            <label className="field">
              <span className="label craft-pro-colon">Computer backend</span>
              <select
                className="select"
                value={draft.backend}
                onChange={(e) => setDraft({ ...draft, backend: e.target.value })}
              >
                {backends.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.label} {!b.available ? "(offline)" : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span className="label craft-pro-colon">Reference script (optional)</span>
              <select
                className="select"
                value={draft.demo_task}
                onChange={(e) => setDraft({ ...draft, demo_task: e.target.value })}
              >
                <option value="">Live model execution</option>
                <option value="simulated-basics/calc_multiply">SimOS · Calculator (12 × 7)</option>
                <option value="simulated-basics/notes_type_save">SimOS · Notes checklist</option>
              </select>
            </label>
          </div>
        )}

        {draft.target_kind === "flow" && (
          <label className="field">
            <span className="label craft-pro-colon">Multi-agent flow</span>
            <select
              className="select"
              value={draft.flow_id}
              onChange={(e) => setDraft({ ...draft, flow_id: e.target.value })}
            >
              <optgroup label="Starter flow patterns">
                {(catalog?.flow_templates ?? []).map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </optgroup>
              {(catalog?.flows ?? []).length > 0 && (
                <optgroup label="Saved flows">
                  {catalog!.flows.map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.name} ({f.nodes} nodes)
                    </option>
                  ))}
                </optgroup>
              )}
            </select>
          </label>
        )}

        <label className="field">
          <span className="label craft-pro-colon">
            {draft.target_kind === "antigravity_chat"
              ? "Prompt sent to Antigravity"
              : draft.target_kind === "flow"
                ? "Flow goal override"
                : "Task instruction for computer agent"}
          </span>
          <textarea
            className="textarea"
            rows={4}
            placeholder="Describe the plan…"
            value={draft.plan}
            onChange={(e) => setDraft({ ...draft, plan: e.target.value })}
            required
          />
        </label>

        <TriggerFields draft={draft} setDraft={setDraft} />

        <div className="row" style={{ marginTop: 4 }}>
          <button className="craft-btn craft-btn-primary btn primary" type="submit" disabled={saving}>
            {saving ? <Spinner /> : !draft.id ? "Create schedule" : "Save changes"}
          </button>
          <button className="craft-btn craft-btn-secondary btn ghost" type="button" onClick={onClose}>
            Cancel
          </button>
        </div>

        <RecentRuns runs={runs} />
      </form>
    </aside>
  );
}

function RecentRuns({ runs }: { runs: ScheduleRun[] }) {
  if (runs.length === 0) return null;
  return (
    <div className="schedule-runs-box">
      <div className="schedule-freq-title">Recent runs ({runs.length})</div>
      <div className="schedule-runs-list">
        {runs.map((r) => (
          <div key={r.id} className="schedule-run-row">
            <div className="row">
              <Pill tone={r.status === "completed" ? "ok" : r.status === "failed" ? "bad" : "info"}>
                {r.status}
              </Pill>
              <span className="small dim">{fmtRelative(r.started_at)}</span>
              {r.duration_ms != null && <span className="small dim">· {fmtDuration(r.duration_ms)}</span>}
              <span className="grow" />
              {r.session_id && (
                <Link to={`/sessions/${r.session_id}`} className="craft-btn-compact btn sm ghost">
                  Go to session ↗
                </Link>
              )}
              {r.flow_id && (
                <Link to={`/agents/${r.flow_id}`} className="craft-btn-compact btn sm ghost">
                  Go to flow ↗
                </Link>
              )}
            </div>
            <div className="small muted">{r.error ?? r.summary}</div>
          </div>
        ))}
      </div>
    </div>
  );
}
