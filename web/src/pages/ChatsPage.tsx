import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api";
import { ModelSelect, useModels } from "../components/ModelSelect";
import { ScreenView } from "../components/ScreenView";
import { Pill, Spinner, StatusPill, useAsync, useToast } from "../components/ui";
import { Link, navigate } from "../hooks/useRoute";
import { useSessionStream, type SessionStream } from "../hooks/useSessionStream";
import { classNames, fmtCost, fmtDuration, fmtRelative, outcomeLabel, plural } from "../lib/format";
import { Markdown } from "../lib/markdown";
import { buildTimeline, type Step, type Timeline } from "../lib/timeline";
import type { Backend, Config, Event, InputAction, Session, Thread, ThreadDetail } from "../types";

const LAST_COMPUTER = "cu:chats:computer";
const LAST_MODEL = "cu:chats:model";
const stored = (key: string) => {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
};
const store = (key: string, value: string) => {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* private mode */
  }
};
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Chats with the agent: the list, the conversation, and the computer it is working on. */
export function ChatsPage({ id }: { id?: string }) {
  const threads = useAsync(() => api.threads(), [], { pollMs: 5000 });
  const setup = useAsync(async () => {
    const [config, backends] = await Promise.all([api.config(), api.backends()]);
    return { config, backends };
  }, []);
  const toast = useToast();

  const remove = async (t: Thread) => {
    const working = t.status === "running" || t.status === "paused" || t.status === "awaiting_approval";
    if (!confirm(`Delete “${t.title}”? Its history and memory go with it.${working ? " The task it is working on stops." : ""}`)) return;
    try {
      await api.deleteThread(t.id);
      if (t.id === id) navigate("/chats");
      void threads.reload();
    } catch (e) {
      toast(message(e), "bad");
    }
  };

  return (
    <div className={classNames("chats", id && "is-open")}>
      <aside className="chats-list" aria-label="Your chats">
        <header className="chats-bar">
          <span className="chats-heading">Chats</span>
          <button type="button" className="craft-btn-compact btn sm" onClick={() => navigate("/chats")} id="btn-new-chat">
            <span className="craft-icon craft-icon-sm" data-craft-icon="plus" aria-hidden="true" />
            New chat
          </button>
        </header>
        <div className="chats-rows">
          {(threads.data ?? []).map((t) => (
            <div key={t.id} className={classNames("chat-recent-row", t.id === id && "current")}>
              <Link to={`/chats/${t.id}`} className="chat-recent-open" aria-current={t.id === id ? "page" : undefined}>
                <span className="chat-recent-title">{t.title}</span>
                <span className="dim">{rowState(t, setup.data?.backends.find((b) => b.id === t.backend)?.label ?? t.backend)}</span>
              </Link>
              <button
                type="button"
                className="craft-icon-btn craft-icon-btn-sm btn sm ghost icon"
                onClick={() => void remove(t)}
                aria-label={`Delete ${t.title}`}
                title="Delete chat"
              >
                <span className="craft-icon craft-icon-sm" data-craft-icon="trash" aria-hidden="true" />
              </button>
            </div>
          ))}
          {threads.data?.length === 0 && <p className="small dim">Your chats appear here.</p>}
        </div>
      </aside>
      {!setup.data ? (
        <div className="chats-start">{setup.error ? <div className="notice bad">Can't reach the server: {setup.error}</div> : <Spinner />}</div>
      ) : id ? (
        <ChatView key={id} id={id} {...setup.data} onChanged={() => void threads.reload()} />
      ) : (
        <NewChat {...setup.data} onCreated={() => void threads.reload()} />
      )}
    </div>
  );
}

function rowState(t: Thread, computer: string): string {
  switch (t.status) {
    case "created":
    case "starting":
    case "running":
      return `Working on ${computer}…`;
    case "awaiting_approval":
      return "Needs your OK";
    case "paused":
      return "Paused";
    default:
      return `${computer} · ${fmtRelative(t.updated_at)}`;
  }
}

function ComputerSelect({ value, onChange, backends, disabled }: { value: string; onChange: (id: string) => void; backends: Backend[]; disabled?: boolean }) {
  return (
    <select
      className="select sm-select"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled}
      aria-label="Computer"
      title={disabled ? "You can change the computer when the agent has finished" : "The computer the agent uses"}
      id="chat-computer"
    >
      {!backends.some((b) => b.id === value) && <option value={value}>{value} (not set up)</option>}
      {backends.map((b) => (
        <option key={b.id} value={b.id} disabled={!b.available}>
          {b.label}
          {b.available ? "" : ` — ${b.reason ?? "not available"}`}
        </option>
      ))}
    </select>
  );
}

function Composer({ onSend, placeholder, disabled, children, autoFocus }: { onSend: (text: string) => Promise<boolean>; placeholder: string; disabled?: boolean; children?: ReactNode; autoFocus?: boolean }) {
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async () => {
    const text = draft.trim();
    if (!text || busy || disabled) return;
    setBusy(true);
    if (await onSend(text)) setDraft("");
    setBusy(false);
  };
  return (
    <div className="chat-composer">
      <textarea
        className="textarea chat-input"
        rows={Math.min(6, Math.max(2, draft.split("\n").length))}
        placeholder={placeholder}
        aria-label="Message"
        value={draft}
        disabled={disabled}
        autoFocus={autoFocus}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            void send();
          }
        }}
        id="chat-message"
      />
      <div className="row wrap">
        {children}
        <span className="grow" />
        <button type="button" className="craft-btn craft-btn-primary btn primary" onClick={() => void send()} disabled={!draft.trim() || busy || disabled} id="btn-send">
          {busy ? "Sending…" : "Send"}
        </button>
      </div>
    </div>
  );
}

const NoModel = () => (
  <div className="notice bad">
    No AI model is connected, so the agent can't work yet. Set <code>GEMINI_API_KEY</code> (or another provider's key) on the server and restart it.
  </div>
);

function NewChat({ config, backends, onCreated }: { config: Config; backends: Backend[]; onCreated: () => void }) {
  const toast = useToast();
  const live = useModels({ models: config.models, discovery: config.models_discovery, defaultModel: config.model });
  const last = backends.find((b) => b.id === stored(LAST_COMPUTER) && b.available);
  const [computer, setComputer] = useState((last ?? backends.find((b) => b.available))?.id ?? "browser");
  const [model, setModel] = useState(() => {
    const m = stored(LAST_MODEL);
    return m && config.models.some((x) => x.id === m && x.available) ? m : config.model;
  });
  const start = async (text: string) => {
    try {
      const t = await api.createThread(computer, model);
      store(LAST_COMPUTER, computer);
      store(LAST_MODEL, model);
      try {
        await api.sendToThread(t.id, text);
      } catch (e) {
        await api.deleteThread(t.id); // an empty chat is only clutter; the message stays in the box
        throw e;
      }
      onCreated();
      navigate(`/chats/${t.id}`);
      return true;
    } catch (e) {
      toast(message(e), "bad");
      return false;
    }
  };
  return (
    <div className="chats-start">
      <div className="chats-start-box">
        <h1>What should the agent do?</h1>
        <p className="muted">Pick a computer and describe the task. You can watch the screen, send more messages while it works, and take over at any time.</p>
        {!config.models_available && <NoModel />}
        <Composer onSend={start} placeholder="For example: check which updates are waiting and tell me what they change" disabled={!config.models_available} autoFocus>
          <ComputerSelect value={computer} onChange={setComputer} backends={backends} />
          <ModelSelect compact allowCustom={false} value={model} onChange={setModel} models={live.models} discovery={live.discovery} id="chat-model" />
        </Composer>
      </div>
    </div>
  );
}

function ChatView({ id, config, backends, onChanged }: { id: string; config: Config; backends: Backend[]; onChanged: () => void }) {
  const toast = useToast();
  const detail = useAsync(() => api.thread(id), [id]);
  const { data: thread, reload, setData } = detail;
  const live = useModels({ models: config.models, discovery: config.models_discovery, defaultModel: config.model });
  const current = thread?.sessions[thread.sessions.length - 1] ?? null;
  const stream = useSessionStream(current?.id ?? null);
  const timeline = useMemo(() => buildTimeline(stream.events), [stream.events]);
  const session = stream.session ?? current;
  const working = !!session && !session.terminal;
  const [showMemory, setShowMemory] = useState(false);

  // The agent saves notes while it works, and a message that arrives just as it finishes starts a new task.
  const saved = stream.events.filter((e) => e.type === "memory.saved").length;
  useEffect(() => {
    void reload();
    onChanged();
    if (working) return;
    const timer = window.setTimeout(() => void reload(), 1500);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saved, working]);
  const status = session?.status;
  useEffect(() => {
    if (status) onChanged(); // the list shows who needs an answer
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status]);

  // Stay at the newest message unless the reader scrolled up.
  const list = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  useEffect(() => {
    if (pinned.current && list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [stream.events.length, thread?.sessions.length, working]);

  const patch = async (body: { title?: string; backend?: string; model?: string }) => {
    try {
      const t = await api.updateThread(id, body);
      setData((d) => (d ? { ...d, ...t } : d));
      if (body.backend) store(LAST_COMPUTER, body.backend);
      if (body.model) store(LAST_MODEL, body.model);
      onChanged();
    } catch (e) {
      toast(message(e), "bad");
    }
  };
  const send = async (text: string) => {
    try {
      const r = await api.sendToThread(id, text);
      pinned.current = true;
      setData(r.thread);
      onChanged();
      return true;
    } catch (e) {
      toast(message(e), "bad");
      return false;
    }
  };

  if (!thread)
    return <div className="chats-start">{detail.error ? <div className="notice bad">Can't open this chat: {detail.error}</div> : <Spinner />}</div>;
  const computer = backends.find((b) => b.id === thread.backend)?.label ?? thread.backend;

  return (
    <>
      <section className="chats-talk" aria-label={thread.title}>
        <header className="chats-bar">
          <Link to="/chats" className="craft-btn-compact btn ghost sm chats-back">
            ← Chats
          </Link>
          <Title value={thread.title} onChange={(title) => void patch({ title })} />
          <button
            type="button"
            className={classNames("craft-btn-compact btn sm ghost", showMemory && "is-active toggled")}
            onClick={() => setShowMemory((v) => !v)}
            aria-expanded={showMemory}
            title="What the agent keeps in mind in this chat"
            id="btn-memory"
          >
            Memory{thread.memory.length ? ` · ${thread.memory.length}` : ""}
          </button>
        </header>
        {showMemory && <Memory thread={thread} onChange={(t) => setData((d) => (d ? { ...d, ...t } : d))} />}
        <div
          className="chat-messages"
          ref={list}
          onScroll={(e) => {
            const el = e.currentTarget;
            pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
          }}
        >
          {thread.sessions.slice(0, -1).map((s) => (
            <PastExchange key={s.id} session={s} />
          ))}
          {session && <Exchange key={session.id} session={session} timeline={timeline} loading={!stream.session} />}
        </div>
        {working && timeline.pendingApproval && <Approval sessionId={session.id} approval={timeline.pendingApproval} />}
        {!config.models_available && <NoModel />}
        <Composer
          onSend={send}
          placeholder={working ? "Add something while it works…" : `Ask for the next thing on ${computer}…`}
          disabled={!config.models_available && !working}
        >
          <ComputerSelect value={thread.backend} onChange={(backend) => void patch({ backend })} backends={backends} disabled={working} />
          <ModelSelect
            compact
            allowCustom={false}
            extraOptions={live.models.some((m) => m.id === thread.model) ? undefined : [{ value: thread.model, label: thread.model }]}
            value={thread.model}
            onChange={(model) => void patch({ model })}
            models={live.models}
            discovery={live.discovery}
            id="chat-model"
          />
        </Composer>
      </section>
      <ChatScreen session={session} stream={stream} timeline={timeline} computer={computer} model={thread.model} />
    </>
  );
}

function Title({ value, onChange }: { value: string; onChange: (title: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const save = () => (text.trim() && text.trim() !== value ? onChange(text.trim()) : setText(value));
  return (
    <input
      className="chats-title"
      value={text}
      maxLength={120}
      onChange={(e) => setText(e.target.value)}
      onBlur={save}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
      }}
      aria-label="Chat name"
      title="Click to rename this chat"
    />
  );
}

function Memory({ thread, onChange }: { thread: ThreadDetail; onChange: (t: Thread) => void }) {
  const toast = useToast();
  const [text, setText] = useState("");
  const run = (p: Promise<Thread>) => p.then(onChange).catch((e) => toast(message(e), "bad"));
  return (
    <div className="chats-memory">
      <p className="small muted">The agent keeps these in mind for every message in this chat. Other chats can't see them.</p>
      {thread.memory.map((n) => (
        <div key={n.id} className="chats-note">
          <span>{n.text}</span>
          {n.by === "agent" && <span className="small dim">added by the agent</span>}
          <button type="button" className="craft-icon-btn craft-icon-btn-sm btn sm ghost icon" onClick={() => void run(api.deleteNote(thread.id, n.id))} aria-label={`Forget: ${n.text}`} title="Forget this">
            <span className="craft-icon craft-icon-sm" data-craft-icon="x" aria-hidden="true" />
          </button>
        </div>
      ))}
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) void run(api.addNote(thread.id, text.trim())).then(() => setText(""));
        }}
      >
        <input className="input" value={text} onChange={(e) => setText(e.target.value)} maxLength={300} placeholder="Something to remember, e.g. backups are on the NAS" aria-label="New memory" id="input-note" />
        <button type="submit" className="craft-btn craft-btn-secondary btn" disabled={!text.trim()}>
          Remember
        </button>
      </form>
    </div>
  );
}

function Approval({ sessionId, approval }: { sessionId: string; approval: NonNullable<Timeline["pendingApproval"]> }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const answer = (command: "approve" | "reject") => {
    setBusy(true);
    api
      .control(sessionId, command, { approval_id: approval.approval_id })
      .catch((e) => toast(message(e), "bad"))
      .finally(() => setBusy(false));
  };
  return (
    <div className="approval" role="alert">
      <div className="title">The agent needs your OK</div>
      <div className="chats-ask">{approval.reason}</div>
      <div className="small muted">Next step: {approval.description}</div>
      <div className="row">
        <button type="button" className="craft-btn craft-btn-primary btn primary" disabled={busy} onClick={() => answer("approve")}>
          Allow once
        </button>
        <button type="button" className="craft-btn craft-btn-secondary btn" disabled={busy} onClick={() => answer("reject")}>
          Don't allow
        </button>
      </div>
    </div>
  );
}

/** An earlier message: its steps are fetched only when someone opens them. */
function PastExchange({ session }: { session: Session }) {
  const [events, setEvents] = useState<Event[] | null>(null);
  const timeline = useMemo(() => (events ? buildTimeline(events) : null), [events]);
  return (
    <Exchange
      session={session}
      timeline={timeline}
      onOpen={() => {
        if (!events) api.events(session.id).then(setEvents, () => setEvents([]));
      }}
    />
  );
}

function Exchange({ session, timeline, loading, onOpen }: { session: Session; timeline: Timeline | null; loading?: boolean; onOpen?: () => void }) {
  const finalText = session.metadata.final_text;
  const added = timeline?.items.filter((i) => i.kind === "note" && i.title === "Operator instruction") ?? [];
  return (
    <>
      <div className="msg user">
        <div className="msg-body">{session.task}</div>
      </div>
      {session.terminal ? (
        <>
          {added.map((i) => i.kind === "note" && <UserBubble key={i.seq} text={i.body ?? ""} />)}
          <div className="msg assistant">
            <details className="chats-work" onToggle={(e) => e.currentTarget.open && onOpen?.()}>
              <summary>
                Worked for {fmtDuration(session.duration_ms)} · {plural(session.steps, "step")}
              </summary>
              {timeline ? <Activity timeline={timeline} skip={finalText} /> : <Spinner />}
              <Link to={`/sessions/${session.id}`} className="small">
                Open the full recording
              </Link>
            </details>
            {finalText && <Markdown text={finalText} className="msg-body" />}
            {session.outcome !== "completed" && (
              <div className="chat-notice">
                {session.outcome === "cancelled" ? "You stopped this task." : `Stopped before finishing: ${session.outcome_reason ?? (session.outcome ? outcomeLabel[session.outcome] : "unknown reason")}`}
              </div>
            )}
          </div>
        </>
      ) : (
        <div className="msg assistant">
          {timeline && <Activity timeline={timeline} live />}
          {(loading || session.status === "starting" || session.status === "created") && (
            <div className="small muted">
              <Spinner /> Connecting to the computer…
            </div>
          )}
        </div>
      )}
    </>
  );
}

const UserBubble = ({ text }: { text: string }) => (
  <div className="msg user">
    <div className="msg-body">{text}</div>
  </div>
);

/** What the agent thought, said and did, in order. */
function Activity({ timeline, live, skip }: { timeline: Timeline; live?: boolean; skip?: string }) {
  const lastTurn = [...timeline.items].reverse().find((i) => i.kind === "turn");
  return (
    <div className="chats-activity">
      {timeline.items.map((item) => {
        if (item.kind === "note") {
          if (item.title === "Operator instruction") return live ? <UserBubble key={`n${item.seq}`} text={item.body ?? ""} /> : null;
          return (
            <div key={`n${item.seq}`} className={classNames("note", item.tone)}>
              <div className="t">{item.title}</div>
              {item.body && <div className="b">{item.body}</div>}
            </div>
          );
        }
        const { turn } = item;
        const newest = live && item === lastTurn;
        return (
          <div key={`t${turn.index}`} className="chats-turn">
            {turn.thoughts.map((t, i) => (
              <Thought key={i} text={t} open={live} />
            ))}
            {turn.texts
              .filter((t) => t !== skip)
              .map((t, i) => (
                <Markdown key={`x${i}`} text={t} />
              ))}
            {turn.steps.map((s) => (
              <StepLine key={s.step} step={s} />
            ))}
            {newest && turn.latency_ms == null && (
              <div className="small muted">
                <Spinner /> Looking at the screen…
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** Gemini starts each thought with a bold headline; that becomes the line you can open. */
function Thought({ text, open }: { text: string; open?: boolean }) {
  const m = /^\s*\*\*(.+?)\*\*\s*/.exec(text);
  return (
    <details className="msg-thinking" open={open}>
      <summary>{m ? `Thinking: ${m[1]}` : "Thinking"}</summary>
      <Markdown text={m ? text.slice(m[0].length) || m[1] : text} className="chats-thought" />
    </details>
  );
}

function StepLine({ step }: { step: Step }) {
  const ex = step.executed;
  const denied = ex?.blocked || ex?.rejected;
  return (
    <div className={classNames("chats-step", ex && !ex.ok && "failed")}>
      <span className="craft-icon craft-icon-sm chats-mark" data-craft-icon={!ex ? "clock" : ex.ok ? "check" : "x"} aria-hidden="true" />
      <span>
        {step.description}
        {denied ? <span className="dim"> · not allowed</span> : ex && !ex.ok && <span className="bad"> · {ex.error ?? "failed"}</span>}
      </span>
    </div>
  );
}

/** Frames received in the last second, while the picture is moving. */
function useFrameRate(previewAt: number): number {
  const times = useRef<number[]>([]);
  const [fps, setFps] = useState(0);
  useEffect(() => {
    if (previewAt) times.current.push(performance.now());
  }, [previewAt]);
  useEffect(() => {
    const id = window.setInterval(() => {
      const since = performance.now() - 1000;
      times.current = times.current.filter((t) => t > since);
      setFps(times.current.length);
    }, 500);
    return () => window.clearInterval(id);
  }, []);
  return fps;
}

function ChatScreen({ session, stream, timeline, computer, model }: { session: Session | null; stream: SessionStream; timeline: Timeline; computer: string; model: string }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const fps = useFrameRate(stream.previewAt);
  const active = !!session && !session.terminal;
  const status = session?.status;
  const paused = status === "paused" || status === "awaiting_approval";
  const held = active && !!session.metadata.operator_control?.active;
  const control = held && paused;
  const run = useCallback(
    (command: "pause" | "resume" | "cancel" | "take_control" | "release_control", resume?: boolean) => {
      if (!session) return;
      setBusy(true);
      api
        .control(session.id, command, resume == null ? {} : { resume })
        .catch((e) => toast(message(e), "bad"))
        .finally(() => setBusy(false));
    },
    [session?.id, toast], // eslint-disable-line react-hooks/exhaustive-deps
  );
  const onInput = useCallback(
    (action: InputAction, inputId?: number) => {
      if (!stream.sendInput(action, inputId)) toast("Not connected to the computer", "bad");
    },
    [stream.sendInput, toast], // eslint-disable-line react-hooks/exhaustive-deps
  );
  const failedAt = useRef(0);
  useEffect(() => {
    const err = stream.inputError;
    if (!err || err.at - failedAt.current < 2000) return;
    failedAt.current = err.at;
    toast(err.error ?? "That input didn't go through", "bad");
  }, [stream.inputError, toast]);

  const src = (active && stream.preview) || timeline.frames[timeline.frames.length - 1]?.url || null;
  const display = session?.display_width && session.display_height ? { width: session.display_width, height: session.display_height } : timeline.display;
  const button = (label: string, tone: "primary" | "secondary" | "danger", onClick: () => void, id: string, disabled = false) => (
    <button type="button" className={classNames("craft-btn-compact btn sm", tone === "primary" && "chats-go", tone === "danger" && "chats-stop")} onClick={onClick} disabled={busy || disabled} id={id}>
      {label}
    </button>
  );
  return (
    <section className="chats-screen" aria-label={`Screen of ${computer}`}>
      <div className="chats-bar">
        <b className="chats-computer">{computer}</b>
        {active && !stream.connected ? (
          <Pill tone="warn">Reconnecting…</Pill>
        ) : active && !paused ? (
          <span className="chats-live">Live</span>
        ) : (
          status && status !== "completed" && !control && <StatusPill status={status} />
        )}
        <span className="grow" />
        {active && held && button("Hand back to the agent", "primary", () => run("release_control", true), "btn-hand-back", status === "awaiting_approval")}
        {active && !held && paused && status !== "awaiting_approval" && button("Resume", "primary", () => run("resume"), "btn-resume")}
        {active && !held && button("Take control", "secondary", () => run("take_control"), "btn-take-control", status === "starting" || status === "created")}
        {active && !held && status === "running" && button("Pause", "secondary", () => run("pause"), "btn-pause")}
        {active && button("Stop", "danger", () => run("cancel"), "btn-stop")}
      </div>
      {control && session.backend.startsWith("android:") && (
        <div className="chats-phone-keys">
          {["Back", "Home", "Recents"].map((key) => (
            <button key={key} type="button" className="craft-btn-compact btn sm" onClick={() => onInput({ action: "key", text: key })}>
              {key}
            </button>
          ))}
        </div>
      )}
      <div className="chats-canvas">
        <ScreenView
          display={display}
          src={src}
          live={active}
          step={null}
          showOverlay={false}
          control={control}
          controlPending={held && !paused}
          onInput={onInput}
          onReleaseControl={() => run("release_control", true)}
          placeholder={active ? "Connecting to the computer…" : "The computer's screen appears here when the agent starts."}
        />
      </div>
      <footer className="craft-status-bar chats-status">
        <span>{display ? `${display.width} × ${display.height}` : "No screen yet"}</span>
        <span title="Frames are sent only when the picture changes">{active && !paused ? `${fps} fps` : ""}</span>
        <span className="grow" />
        {session && <span>{plural(session.steps, "step")}</span>}
        {session?.cost_usd != null && <span title="Cost of this task">{fmtCost(session.cost_usd)}</span>}
        <span>{model}</span>
      </footer>
    </section>
  );
}
