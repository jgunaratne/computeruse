import { useEffect, useMemo, useState } from "react";
import { api, wsUrl } from "../api";
import { NewSessionForm } from "../components/NewSessionForm";
import { CheckToggle, Spinner, useAsync, useToast } from "../components/ui";
import { Workspace } from "../components/Workspace";
import { Link, navigate } from "../hooks/useRoute";
import { classNames, fmtRelative, outcomeLabel, statusLabel, statusTone } from "../lib/format";
import type { Session } from "../types";
import { SessionPage } from "./SessionPage";

/** Task text for operator-driven browser sessions (sign-in to internal systems, seeding the persistent profile). */
export const MANUAL_TASK =
  "Manual browsing session: the operator is signing in to internal systems and may hand control back with further instructions. " +
  "When resumed, take a screenshot and wait for guidance; do not navigate away or close tabs on your own.";

/** Every task the agent ran: the list, and either the open one or the form for a new one. */
export function SessionsPage({ id }: { id?: string }) {
  const toast = useToast();
  const meta = useAsync(async () => {
    const [backends, config, demos] = await Promise.all([api.backends(), api.config(), api.demoTasks()]);
    return { backends, config, demos };
  }, []);
  const [backend, setBackend] = useState<string>("");
  const [hideEvals, setHideEvals] = useState(false);
  const [manualBusy, setManualBusy] = useState(false);
  const list = useAsync(() => api.sessions({ limit: 200, backend: backend || undefined }), [backend], { pollMs: 30000 });

  // Live updates: the global feed pushes a fresh session snapshot with every event.
  useEffect(() => {
    let ws: WebSocket | null = null;
    let timer: number | undefined;
    let closed = false;
    const connect = () => {
      ws = new WebSocket(wsUrl("/api/events/ws"));
      ws.onmessage = (m) => {
        const msg = JSON.parse(m.data) as { type: string; session?: Session | null };
        if (msg.type !== "event" || !msg.session) return;
        const s = msg.session;
        list.setData((cur) => {
          if (!cur) return cur;
          if (backend && s.backend !== backend) return cur;
          const idx = cur.findIndex((x) => x.id === s.id);
          if (idx === -1) return [s, ...cur];
          const next = cur.slice();
          next[idx] = s;
          return next;
        });
      };
      ws.onclose = () => {
        if (!closed) timer = window.setTimeout(connect, 2000);
      };
    };
    connect();
    return () => {
      closed = true;
      window.clearTimeout(timer);
      ws?.close();
    };
  }, [backend, list.setData]);

  const sessions = (list.data ?? []).filter((s) => !hideEvals || !s.eval_run_id);

  const browser = meta.data?.backends.find((b) => b.id === "browser");
  const canManual = !!browser?.available && !!meta.data?.config.models_available;
  const manualTitle = !browser?.available
    ? `Browser computer unavailable${browser?.reason ? `: ${browser.reason}` : ""}`
    : !meta.data?.config.models_available
      ? "Needs a model provider (the session resumes with the agent once you hand control back)"
      : "Open Chrome on the persistent profile and take control right away — sign in to internal systems once, then every later session is already logged in";
  const startManual = async () => {
    if (!meta.data || manualBusy) return;
    setManualBusy(true);
    try {
      const s = await api.createSession({
        task: MANUAL_TASK,
        backend: "browser",
        model: meta.data.config.model,
        start_paused: true,
        tags: ["manual"],
        backend_options: { profile: "persistent" },
      });
      navigate(`/sessions/${s.id}?control=1`);
    } catch (err) {
      toast(err instanceof Error ? err.message : String(err), "bad");
    } finally {
      setManualBusy(false);
    }
  };

  const computers = useMemo(() => new Map((meta.data?.backends ?? []).map((b) => [b.id, b.label])), [meta.data]);

  return (
    <Workspace name="sessions" open={!!id} defaults={{ list: 232, side: 360 }}>
      <aside className="ws-list" aria-label="Your sessions">
        <header className="ws-bar">
          <span className="ws-heading">Sessions</span>
          <button type="button" className="craft-btn-compact btn sm" onClick={() => navigate("/sessions")} id="btn-new-session">
            <span className="craft-icon craft-icon-sm" data-craft-icon="plus" aria-hidden="true" />
            New task
          </button>
        </header>
        <div className="sessions-filter">
          <select className="select sm-select" value={backend} onChange={(e) => setBackend(e.target.value)} aria-label="Show sessions on">
            <option value="">All computers</option>
            {(meta.data?.backends ?? []).map((b) => (
              <option key={b.id} value={b.id}>
                {b.label}
              </option>
            ))}
          </select>
          <CheckToggle checked={hideEvals} onChange={setHideEvals} className="small" title="Leave out sessions that were part of an eval run">
            No evals
          </CheckToggle>
        </div>
        <div className="ws-rows">
          {sessions.map((s) => (
            <div key={s.id} className={classNames("chat-recent-row", s.id === id && "current")}>
              <Link to={`/sessions/${s.id}`} className="chat-recent-open" aria-current={s.id === id ? "page" : undefined} title={s.task} id={`session-${s.id}`}>
                <span className="chat-recent-title">{s.task}</span>
                <span className="dim">
                  <span className={classNames("status-dot", s.eval_passed === false ? "bad" : statusTone(s.status))} />
                  {rowState(s)} · {fmtRelative(s.created_at)} · {computers.get(s.backend) ?? s.backend}
                </span>
              </Link>
            </div>
          ))}
          {list.data && sessions.length === 0 && <p className="small dim">{backend || hideEvals ? "No sessions match." : "Your sessions appear here."}</p>}
          {list.loading && !list.data && <Spinner />}
        </div>
      </aside>
      {id ? (
        <SessionPage key={id} id={id} computers={computers} />
      ) : (
        <div className="ws-start">
          <div className="ws-start-box">
            {meta.data ? (
              <NewSessionForm
                backends={meta.data.backends}
                config={meta.data.config}
                demos={meta.data.demos}
                aside={
                  <button type="button" className="craft-btn-compact btn sm" id="btn-manual-session" onClick={() => void startManual()} disabled={!canManual || manualBusy} title={manualTitle}>
                    {manualBusy ? "Starting…" : "Sign in to websites yourself"}
                  </button>
                }
              />
            ) : meta.error ? (
              <div className="notice bad">Can't reach the server: {meta.error}</div>
            ) : (
              <Spinner />
            )}
          </div>
        </div>
      )}
    </Workspace>
  );
}

function rowState(s: Session): string {
  if (s.eval_passed === true) return "Verified";
  if (s.eval_passed === false) return "Not verified";
  if (!s.terminal) return s.status === "awaiting_approval" ? "Needs your OK" : statusLabel[s.status];
  return s.outcome === "completed" || !s.outcome ? statusLabel[s.status] : outcomeLabel[s.outcome];
}
