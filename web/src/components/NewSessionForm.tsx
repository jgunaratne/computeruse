import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "../api";
import { navigate } from "../hooks/useRoute";
import { classNames, errorText, fmtRelative, plural } from "../lib/format";
import { MAX_STEPS_CAP } from "../lib/limits";
import type { Backend, Config, CreateSessionBody, DemoTask, ProfileStatus, SecurityKeyForwarding, Session } from "../types";
import { ComputerPicker } from "./ComputerPicker";
import { ModelSelect, useModels } from "./ModelSelect";
import { Picker } from "./Picker";
import { CheckToggle } from "./ui";

type Mode = "model" | "scripted" | "replay";

export function NewSessionForm({ backends, config, demos, aside }: { backends: Backend[]; config: Config; demos: DemoTask[]; aside?: ReactNode }) {
  const live = useModels({ models: config.models, discovery: config.models_discovery, defaultModel: config.model });
  const [mode, setMode] = useState<Mode>(config.models_available ? "model" : "scripted");
  const [task, setTask] = useState("");
  const [picked, setPicked] = useState(backends.find((b) => b.available)?.id ?? "simulated");
  const [model, setModel] = useState(config.model);
  const [demo, setDemo] = useState("");
  const [replayId, setReplayId] = useState("");
  const [earlier, setEarlier] = useState<Session[] | null>(null);
  const [maxSteps, setMaxSteps] = useState("");
  const [maxDuration, setMaxDuration] = useState("");
  const [maxCost, setMaxCost] = useState("");
  const [allowed, setAllowed] = useState("");
  const [startPaused, setStartPaused] = useState(false);
  const [autoApprove, setAutoApprove] = useState(false);
  const [profile, setProfile] = useState<"persistent" | "ephemeral">(config.browser_profile?.mode ?? "persistent");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const demoTask = demos.find((d) => d.id === demo);
  // Demos and replays bring their own task (and demos their computer), and leave what you chose and typed alone.
  const backend = (mode === "scripted" && demoTask?.backend) || picked;
  const instruction = mode === "scripted" ? demoTask?.instruction : mode === "replay" ? earlier?.find((s) => s.id === replayId)?.task : task;
  const selectedBackend = backends.find((b) => b.id === backend);
  const effectiveModel = model.trim();
  // Chrome profile facts come from the backend listing (refreshed per page load), falling back to server config.
  const profileStatus: ProfileStatus | null =
    backend === "browser" ? ((selectedBackend?.options?.profile as ProfileStatus | undefined) ?? config.browser_profile ?? null) : null;
  const securityKey: SecurityKeyForwarding | null =
    backend === "browser" ? ((selectedBackend?.options?.security_key as SecurityKeyForwarding | undefined) ?? null) : null;

  // If discovery later proves the current pick unusable, move to the first verified-available model.
  useEffect(() => {
    const current = live.models.find((m) => m.id === model);
    if (current && !current.available) {
      const next = live.defaultModel ?? live.models.find((m) => m.available)?.id;
      if (next) setModel(next);
    }
  }, [live.models, live.defaultModel, model]);

  useEffect(() => {
    if (mode === "scripted" && !demo && demos.length) setDemo(demos[0].id);
  }, [mode, demo, demos]);

  useEffect(() => {
    if (mode !== "replay") return;
    api.sessions({ limit: 100 }).then(
      (all) => setEarlier(all.filter((s) => s.terminal && s.steps > 0)),
      () => setEarlier([]),
    );
  }, [mode]);

  const demosBySuite = useMemo(() => {
    const m = new Map<string, DemoTask[]>();
    for (const d of demos) m.set(d.suite, [...(m.get(d.suite) ?? []), d]);
    return m;
  }, [demos]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const body: CreateSessionBody = {
      task: (instruction ?? "").trim(),
      backend,
      model: mode === "model" ? effectiveModel : mode === "scripted" ? "scripted" : `replay:${replayId.trim()}`,
      overrides: {},
      start_paused: startPaused,
    };
    if (mode === "scripted") body.demo_task = demo;
    if (maxSteps) body.overrides!.max_steps = Number(maxSteps);
    if (maxDuration) body.overrides!.max_duration_s = Number(maxDuration) * 60;
    if (maxCost) body.overrides!.max_cost_usd = Number(maxCost);
    if (autoApprove) body.overrides!.auto_approve = true;
    if (allowed.trim()) body.guardrails = { allowed_domains: allowed.split(/[,\s]+/).filter(Boolean) };
    if (backend === "browser") body.backend_options = { profile };
    setSubmitting(true);
    try {
      const s = await api.createSession(body);
      navigate(`/sessions/${s.id}`);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSubmitting(false);
    }
  };

  const tab = (m: Mode, label: string, title: string) => (
    <button type="button" role="tab" aria-selected={mode === m} className={classNames("craft-tab", mode === m && "is-active toggled")} onClick={() => setMode(m)} title={title}>
      {label}
    </button>
  );
  const number = (id: string, label: string, value: string, set: (v: string) => void, fallback: number | null, props: React.InputHTMLAttributes<HTMLInputElement>) => (
    <div className="field">
      <label htmlFor={id} className="craft-pro-colon">
        {label}
      </label>
      <input id={id} className="input" type="number" placeholder={fallback == null ? "No limit" : String(fallback)} value={value} onChange={(e) => set(e.target.value)} {...props} />
    </div>
  );
  const ready = mode === "replay" ? !!replayId : !!instruction?.trim() && (mode === "scripted" || !!effectiveModel);
  const start = { model: "Start task", scripted: "Play demo", replay: "Replay" }[mode];

  return (
    <form className="stack task-form" onSubmit={submit} id="new-session-form">
      <div className="row wrap">
        <h1>New task</h1>
        <span className="grow" />
        <div className="craft-tab-strip btn-group" role="tablist" aria-label="What to start">
          {tab("model", "Run a task", "The model works on a task you describe")}
          {tab("scripted", "Scripted demo", "Runs a fixed script of actions. No model, no API cost")}
          {tab("replay", "Replay", "Repeats the recorded actions of an earlier session")}
        </div>
      </div>

      {mode === "model" && !config.models_available && (
        <div className="notice">
          No model provider is configured. Set <code>GEMINI_API_KEY</code> (or another provider's key) in <code>.env</code> and restart the server, or run a scripted demo.
        </div>
      )}

      {mode === "scripted" && (
        <div className="field">
          <label htmlFor="demo-task" className="craft-pro-colon">
            Demo
          </label>
          <Picker
            id="demo-task"
            value={demo}
            onChange={setDemo}
            groups={[...demosBySuite.entries()].map(([suite, items]) => ({ label: words(suite), items: items.map((d) => ({ value: d.id, label: words(d.task_id), detail: d.instruction })) }))}
          />
          {demoTask && <p className="muted">{demoTask.instruction}</p>}
        </div>
      )}

      {mode === "replay" && (
        <div className="field">
          <label htmlFor="replay-id" className="craft-pro-colon">
            Session
          </label>
          <Picker
            id="replay-id"
            value={replayId}
            onChange={(id) => {
              const s = earlier?.find((x) => x.id === id);
              setReplayId(id);
              if (s) setPicked(s.backend);
            }}
            placeholder={!earlier ? "Loading…" : earlier.length ? "Choose a session" : "There are no finished sessions yet"}
            disabled={!earlier?.length}
            groups={[{ items: (earlier ?? []).map((s) => ({ value: s.id, label: s.task, detail: `${plural(s.steps, "step")} · ${fmtRelative(s.created_at)}` })) }]}
          />
          <span className="small dim">Replays the recorded actions as they were. It does not adapt if the screen has changed.</span>
        </div>
      )}

      {mode === "model" && (
        <textarea id="task" className="textarea" aria-label="Task" placeholder="Describe the task and what counts as done. For example: find the latest Debian stable release and its kernel version" value={task} onChange={(e) => setTask(e.target.value)} autoFocus required />
      )}

      <div className="form-grid">
        <div className="field">
          <label htmlFor="backend" className="craft-pro-colon">
            Computer
          </label>
          <ComputerPicker id="backend" value={backend} onChange={setPicked} backends={backends} disabled={mode === "scripted"} title={mode === "scripted" ? "Set by the demo" : undefined} />
        </div>
        {mode === "model" && (
          <ModelSelect value={model} onChange={setModel} models={live.models} discovery={live.discovery} onRefresh={() => void live.refresh()} refreshing={live.refreshing} error={live.error} />
        )}
      </div>

      {selectedBackend && !selectedBackend.isolated && (
        <div className="notice">Not isolated: actions run on the live system, with its files and open sessions. Risky actions need your approval, and you can pause or take control at any time.</div>
      )}
      {profile === "persistent" && profileStatus?.in_use && (
        <div className="notice">Another session has the persistent profile locked. This one runs on a copy: existing logins work, new ones are not saved.</div>
      )}

      <details className="task-options">
        <summary>Options</summary>
        <div className="stack">
          <div className="form-grid">
            {number("max-steps", "Step limit", maxSteps, setMaxSteps, config.defaults.max_steps, { min: 1, max: MAX_STEPS_CAP, title: "One step is one action: a click, key press, scroll or text input. Can be raised while the session runs" })}
            {number("max-duration", "Time limit (minutes)", maxDuration, setMaxDuration, Math.round(config.defaults.max_duration_s / 60), { min: 1 })}
            {number("max-cost", "Cost limit ($)", maxCost, setMaxCost, config.defaults.max_cost_usd, { min: 0, step: "0.1" })}
          </div>
          <div className="field">
            <label htmlFor="allowed" className="craft-pro-colon">
              Allowed domains
            </label>
            <input id="allowed" className="input" placeholder="Any, or a list: example.com, wikipedia.org" value={allowed} onChange={(e) => setAllowed(e.target.value)} />
          </div>
          {backend === "browser" && (
            <div className="field" id="profile-field">
              <label htmlFor="profile-mode" className="craft-pro-colon">
                Browser profile
              </label>
              <select id="profile-mode" className="select" value={profile} onChange={(e) => setProfile(e.target.value as "persistent" | "ephemeral")}>
                <option value="persistent">Persistent: keep cookies and logins</option>
                <option value="ephemeral">Ephemeral: clean profile, deleted afterwards</option>
              </select>
              {securityKey && !securityKey.available && profile === "persistent" && (
                <span className="small dim" id="security-key-hint" title={securityKey.detail}>
                  FIDO2 security keys are not forwarded to this browser. Use a one-time code instead.
                </span>
              )}
            </div>
          )}
          <CheckToggle checked={startPaused} onChange={setStartPaused}>
            Start paused, to step through the actions
          </CheckToggle>
          <CheckToggle checked={autoApprove} onChange={setAutoApprove}>
            Auto-approve risky actions
          </CheckToggle>
        </div>
      </details>

      {error && <div className="form-error">{error}</div>}
      <div className="row wrap">
        <button className="craft-btn craft-btn-primary btn primary" type="submit" disabled={submitting || !ready} id="btn-start">
          {submitting ? "Starting…" : start}
        </button>
        <span className="grow" />
        {aside}
      </div>
    </form>
  );
}

/** "browser-smoke" and "wikipedia_article" as words. */
const words = (id: string) => id.replace(/[-_]/g, " ").replace(/^./, (c) => c.toUpperCase());
