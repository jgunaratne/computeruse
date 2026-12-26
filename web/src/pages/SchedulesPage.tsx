import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { api } from "../api";
import { Spinner, useToast } from "../components/ui";
import { navigate, openChatWithPrompt } from "../hooks/useRoute";
import { classNames, errorText } from "../lib/format";
import { Permissions } from "../schedules/Permissions";
import { QuickCreate } from "../schedules/QuickCreate";
import { draftBody, draftOf, newDraft, suggestedBody, type ScheduleDraft } from "../schedules/schedule";
import { ScheduleEditor } from "../schedules/ScheduleEditor";
import { ScheduleSection } from "../schedules/ScheduleSection";
import { SuggestedSchedules } from "../schedules/SuggestedSchedules";
import type { Backend, PermissionUpdate, Schedule, ScheduleCatalog, ScheduleStatus } from "../types";

const STATUSES = ["active", "paused", "completed"] as const;
const STATUS_LABEL: Record<ScheduleStatus, string> = { active: "Active", paused: "Paused", completed: "Completed" };

export function SchedulesPage({ scheduleId }: { scheduleId?: string }) {
  const toast = useToast();
  const [schedules, setSchedules] = useState<Schedule[]>([]);
  const [catalog, setCatalog] = useState<ScheduleCatalog | null>(null);
  const [backends, setBackends] = useState<Backend[]>([]);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState<"all" | ScheduleStatus>("all");
  const [runningIds, setRunningIds] = useState<Record<string, boolean>>({});
  const [draft, setDraft] = useState<ScheduleDraft | null>(null);
  const [selected, setSelected] = useState<Schedule | null>(null); // the one being edited, with its runs
  const [saving, setSaving] = useState(false);

  const failed = useCallback((e: unknown) => toast(errorText(e), "bad"), [toast]);
  const replace = useCallback(
    (updated: Schedule) => setSchedules((prev) => prev.map((s) => (s.id === updated.id ? updated : s))),
    [],
  );

  useEffect(() => {
    Promise.all([api.schedules(), api.scheduleCatalog(), api.backends()])
      .then(([list, cat, computers]) => {
        setSchedules(list);
        setCatalog(cat);
        setBackends(computers);
      })
      .catch(failed)
      .finally(() => setLoading(false));
  }, [failed]);

  // `/schedules/:id` opens that schedule in the editor.
  useEffect(() => {
    if (!scheduleId) {
      setSelected(null);
      return;
    }
    let alive = true;
    api
      .schedule(scheduleId)
      .then((detail) => {
        if (!alive) return;
        setSelected(detail);
        setDraft(draftOf(detail));
        if (detail.unread) void api.markScheduleRead(detail.id).then(replace);
      })
      .catch((e) => {
        if (!alive) return;
        failed(e);
        navigate("/schedules", true);
      });
    return () => {
      alive = false;
    };
  }, [scheduleId, failed, replace]);

  const openEditor = (d: ScheduleDraft) => {
    setSelected(null);
    setDraft(d);
  };

  const closeEditor = () => {
    setDraft(null);
    setSelected(null);
    if (scheduleId) navigate("/schedules");
  };

  /** Resolves to true when it worked. */
  const create = async (body: Parameters<typeof api.createSchedule>[0]) => {
    try {
      const created = await api.createSchedule(body);
      setSchedules((prev) => [created, ...prev]);
      toast(`Scheduled "${created.title}" (${created.trigger_summary})`);
      return true;
    } catch (e) {
      failed(e);
      return false;
    }
  };

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!draft || saving) return;
    if (!draft.title.trim() || !draft.plan.trim()) {
      toast("Provide both a schedule name and a plan.", "bad");
      return;
    }
    setSaving(true);
    try {
      if (!draft.id) {
        if (await create(draftBody(draft))) closeEditor();
        return;
      }
      const updated = await api.updateSchedule(draft.id, draftBody(draft));
      replace(updated);
      toast(`Saved "${updated.title}"`);
      closeEditor();
    } catch (err) {
      failed(err);
    } finally {
      setSaving(false);
    }
  };

  const togglePause = async (s: Schedule) => {
    const pausing = s.status === "active";
    try {
      const updated = await api.setScheduleStatus(s.id, pausing ? "paused" : "active", pausing ? "user_action" : undefined);
      replace(updated);
      setSelected((d) => (d?.id === updated.id ? { ...d, ...updated } : d));
      toast(pausing ? `Paused "${s.title}"` : `Resumed "${s.title}"`);
    } catch (e) {
      failed(e);
    }
  };

  const runNow = async (s: Schedule) => {
    if (runningIds[s.id]) return;
    setRunningIds((prev) => ({ ...prev, [s.id]: true }));
    try {
      const { run, schedule } = await api.runScheduleNow(s.id, true);
      replace(schedule);
      if (selected?.id === s.id) setSelected(await api.schedule(s.id));
      if (run.status === "completed") toast(`Completed "${s.title}": ${run.summary}`);
      else toast(`Run finished with status ${run.status}: ${run.error ?? run.summary}`, "bad");
    } catch (e) {
      failed(e);
    } finally {
      setRunningIds((prev) => ({ ...prev, [s.id]: false }));
    }
  };

  const remove = async (s: Schedule) => {
    try {
      await api.deleteSchedule(s.id);
      setSchedules((prev) => prev.filter((item) => item.id !== s.id));
      if (draft?.id === s.id) closeEditor();
      toast(`Deleted "${s.title}"`);
    } catch (e) {
      failed(e);
    }
  };

  const updatePermissions = async (update: PermissionUpdate, done: string) => {
    try {
      const permissions = await api.updatePermissions(update);
      setCatalog((prev) => prev && { ...prev, permissions });
      toast(done);
    } catch (e) {
      failed(e);
    }
  };

  const counts = useMemo(() => {
    const c = { all: schedules.length, active: 0, paused: 0, completed: 0 };
    for (const s of schedules) c[s.status] += 1;
    return c;
  }, [schedules]);
  const filtered = statusFilter === "all" ? schedules : schedules.filter((s) => s.status === statusFilter);

  return (
    <div className={`page wide fade-in schedule-page-wrap ${draft ? "with-editor" : ""}`}>
      <div className="schedule-main-col">
        <div className="page-head">
          <div>
            <h1>Schedules</h1>
            <p className="sub">
              Automate Antigravity prompts, recurring computer-use checks, and multi-agent flows on a schedule.
            </p>
          </div>
          <div className="row wrap">
            <button
              type="button"
              className="craft-btn craft-btn-secondary btn"
              onClick={() =>
                openChatWithPrompt(
                  "Help me design a recurring schedule for computer-use checks or daily Antigravity briefings.",
                )
              }
              title="Describe a schedule and let the assistant set it up"
            >
              Ask the assistant
            </button>
            <button type="button" className="craft-btn craft-btn-primary btn primary" onClick={() => openEditor(newDraft())}>
              <span className="craft-icon craft-icon-sm" data-craft-icon="plus" aria-hidden="true" />
              New schedule
            </button>
          </div>
        </div>

        <QuickCreate onCreate={create} />

        <div className="schedule-toolbar">
          <div className="craft-tab-strip btn-group" role="tablist" aria-label="Schedule status filter">
            {(["all", ...STATUSES] as const).map((st) => (
              <button
                key={st}
                type="button"
                role="tab"
                aria-selected={statusFilter === st}
                className={classNames("craft-tab", statusFilter === st && "is-active toggled")}
                onClick={() => setStatusFilter(st)}
              >
                {st === "all" ? "All" : STATUS_LABEL[st]}
                <span className="schedule-filter-count">{counts[st]}</span>
              </button>
            ))}
          </div>
          <span className="grow" />
          <span className="small dim">
            Background scheduler active · {counts.active} {counts.active === 1 ? "routine" : "routines"} armed
          </span>
        </div>

        {loading ? (
          <div className="craft-panel card pad">
            <div className="row">
              <Spinner /> <span className="muted">Loading schedules…</span>
            </div>
          </div>
        ) : filtered.length === 0 ? (
          <div className="craft-panel card schedule-empty">
            <strong>
              {statusFilter === "all"
                ? "No scheduled automations yet"
                : `No ${statusFilter} schedules`}
            </strong>
            <p className="muted small">
              Create a recurring Antigravity prompt, browser smoke test, or multi-agent verification flow using the bar above or a starter template below.
            </p>
            <div>
              <button type="button" className="craft-btn-compact btn sm" onClick={() => openEditor(newDraft())}>
                <span className="craft-icon craft-icon-sm" data-craft-icon="plus" aria-hidden="true" />
                Create first schedule
              </button>
            </div>
          </div>
        ) : (
          <div className="schedule-sections">
            {STATUSES.map((status) => {
              const items = filtered.filter((s) => s.status === status);
              return (
                items.length > 0 && (
                  <ScheduleSection
                    key={status}
                    title={STATUS_LABEL[status]}
                    items={items}
                    runningIds={runningIds}
                    selectedId={draft?.id}
                    onRunNow={runNow}
                    onTogglePause={togglePause}
                    onDelete={remove}
                  />
                )
              );
            })}
          </div>
        )}

        {statusFilter === "all" && catalog && catalog.suggested.length > 0 && (
          <SuggestedSchedules
            suggested={catalog.suggested}
            onAdd={(s) => void create(suggestedBody(s))}
            onCustomize={(s) => openEditor(newDraft(s))}
          />
        )}

        {catalog && <Permissions settings={catalog.permissions} onUpdate={updatePermissions} />}
      </div>

      {draft && (
        <ScheduleEditor
          draft={draft}
          setDraft={setDraft}
          runs={selected?.runs ?? []}
          backends={backends}
          catalog={catalog}
          saving={saving}
          onSave={save}
          onClose={closeEditor}
        />
      )}
    </div>
  );
}
