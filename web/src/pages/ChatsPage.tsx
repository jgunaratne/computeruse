import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "../api";
import { Approval } from "../components/Controls";
import { ModelSelect, useModels } from "../components/ModelSelect";
import { ScreenPane } from "../components/ScreenPane";
import { Thought } from "../components/Timeline";
import { Spinner, useAsync, useToast } from "../components/ui";
import { Workspace } from "../components/Workspace";
import { Link, navigate } from "../hooks/useRoute";
import { useSessionStream } from "../hooks/useSessionStream";
import { classNames, fmtDuration, fmtRelative, outcomeLabel, plural } from "../lib/format";
import { Markdown } from "../lib/markdown";
import { buildTimeline, type Step, type Timeline } from "../lib/timeline";
import type { Backend, Config, Event, Session, Thread, ThreadDetail } from "../types";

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
    <Workspace name="chats" open={!!id} defaults={{ list: 200, side: 340 }}>
      <aside className="ws-list" aria-label="Your chats">
        <header className="ws-bar">
          <span className="ws-heading">Chats</span>
          <button type="button" className="craft-btn-compact btn sm" onClick={() => navigate("/chats")} id="btn-new-chat">
            <span className="craft-icon craft-icon-sm" data-craft-icon="plus" aria-hidden="true" />
            New chat
          </button>
        </header>
        <div className="ws-rows">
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
        <div className="ws-start">{setup.error ? <div className="notice bad">Can't reach the server: {setup.error}</div> : <Spinner />}</div>
      ) : id ? (
        <ChatView key={id} id={id} {...setup.data} onChanged={() => void threads.reload()} />
      ) : (
        <NewChat {...setup.data} onCreated={() => void threads.reload()} />
      )}
    </Workspace>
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
    <div className="ws-start">
      <div className="ws-start-box">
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
    return <div className="ws-start">{detail.error ? <div className="notice bad">Can't open this chat: {detail.error}</div> : <Spinner />}</div>;
  const computer = backends.find((b) => b.id === thread.backend)?.label ?? thread.backend;

  return (
    <>
      <section className="ws-side" aria-label={thread.title}>
        <header className="ws-bar">
          <Link to="/chats" className="craft-btn-compact btn ghost sm ws-back">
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
      <ScreenPane session={session} stream={stream} timeline={timeline} computer={computer} model={thread.model} />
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
  const added = timeline?.items.filter((i) => i.kind === "note" && i.title === "Your message") ?? [];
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
          if (item.title === "Your message") return live ? <UserBubble key={`n${item.seq}`} text={item.body ?? ""} /> : null;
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
