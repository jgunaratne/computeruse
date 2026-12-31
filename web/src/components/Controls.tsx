import { useState } from "react";
import { api } from "../api";
import { navigate } from "../hooks/useRoute";
import { MAX_STEPS_CAP } from "../lib/limits";
import type { Timeline } from "../lib/timeline";
import type { InputAction, Session } from "../types";
import { useToast } from "./ui";
import { errorText } from "../lib/format";

export interface ControlsProps {
  session: Session;
  timeline: Timeline;
  /** Operator holds control (server-side truth, from session metadata). */
  control: boolean;
  /** Control is held but the agent has not parked yet: inputs are not accepted. */
  controlPending: boolean;
  /** Low-latency input channel (websocket); returns false when disconnected. */
  sendInput: (action: InputAction, id?: number) => boolean;
  onChanged?: () => void;
}

export function Controls({ session, timeline, control, controlPending, sendInput }: ControlsProps) {
  const toast = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [typeText, setTypeText] = useState("");
  const [keyText, setKeyText] = useState("");
  const st = session.status;
  const active = !session.terminal;
  const paused = st === "paused" || st === "awaiting_approval";

  const run = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label);
    try {
      await fn();
    } catch (e) {
      toast(errorText(e), "bad");
    } finally {
      setBusy(null);
    }
  };

  // Quick inputs while in control go over the websocket (not persisted per keystroke); when merely
  // paused they use the recorded manual-action path so the timeline shows what was done.
  const quickInput = async (action: InputAction) => {
    if (control) {
      if (!sendInput(action, Date.now())) throw new Error("not connected to the session");
      return;
    }
    await api.manual(session.id, action);
  };

  if (!active) return session.eval_run_id ? null : <FollowUp session={session} />;
  return (
    <div className="controls">
      {control && !controlPending && (
        <div className="control-hint" id="control-hint">
          Click the screen to capture mouse and keyboard. Paste works. <span className="kbd">⌘</span> is sent as <span className="kbd">ctrl</span>. Hold{" "}
          <span className="kbd">esc</span> to hand back. Keystrokes are not logged.
        </div>
      )}
      {(control || paused) && (
        <div className="manual-pad">
          <input
            className="input sm-input"
            placeholder="Type text"
            title="Press Enter to send. The text is not logged"
            value={typeText}
            onChange={(e) => setTypeText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && typeText)
                void run("type", async () => {
                  await quickInput({ action: "type", text: typeText });
                  setTypeText("");
                });
            }}
            id="input-type"
          />
          <input
            className="input sm-input"
            placeholder="Key chord: ctrl+l"
            title="Press Enter to send"
            value={keyText}
            onChange={(e) => setKeyText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && keyText)
                void run("key", async () => {
                  await quickInput({ action: "key", text: keyText });
                  setKeyText("");
                });
            }}
            id="input-key"
          />
        </div>
      )}
      <StepBudget session={session} timeline={timeline} busy={!!busy} run={run} />
      <form
        className="instruct"
        onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim()) return;
          void run("instruct", async () => {
            await api.control(session.id, "instruct", { text: text.trim() });
            setText("");
          });
        }}
      >
        <input
          className="input"
          placeholder="Send an instruction to the agent…"
          value={text}
          onChange={(e) => setText(e.target.value)}
          id="input-instruct"
        />
        <button className="craft-btn craft-btn-secondary btn" type="submit" disabled={!text.trim() || !!busy}>
          Send
        </button>
      </form>
    </div>
  );
}

/** The task is over: ask for the next thing on the same computer. The agent is told what was asked and answered before. */
function FollowUp({ session }: { session: Session }) {
  const toast = useToast();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const thread = session.metadata.thread_id as string | undefined;
  const profile = session.metadata.computer?.profile;
  const send = async () => {
    const task = text.trim();
    if (!task || busy) return;
    setBusy(true);
    try {
      const id = thread
        ? (await api.sendToThread(thread, task)).session_id
        : (
            await api.createSession({
              task,
              continue_from: session.id,
              ...(profile && !profile.persistent && !profile.source ? { backend_options: { profile: "ephemeral" } } : {}),
            })
          ).id;
      navigate(`/sessions/${id}`);
    } catch (e) {
      toast(errorText(e), "bad");
      setBusy(false);
    }
  };
  return (
    <div className="controls">
      <form
        className="instruct"
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        <textarea
          className="textarea"
          rows={2}
          placeholder="Continue, or give it a new task…"
          aria-label="Next task"
          title="Enter sends. Shift+Enter starts a new line"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
            e.preventDefault();
            void send();
          }}
          id="input-follow-up"
        />
        <button className="craft-btn craft-btn-primary btn primary" type="submit" disabled={!text.trim() || busy} id="btn-follow-up">
          {busy ? "Starting…" : "Send"}
        </button>
      </form>
    </div>
  );
}

/** The agent stopped at a step that needs a person's word. */
export function Approval({ sessionId, approval }: { sessionId: string; approval: NonNullable<Timeline["pendingApproval"]> }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const answer = (command: "approve" | "reject") => {
    setBusy(true);
    api
      .control(sessionId, command, { approval_id: approval.approval_id })
      .catch((e) => toast(errorText(e), "bad"))
      .finally(() => setBusy(false));
  };
  return (
    <div className="approval" role="alert">
      <div className="title">Approval required</div>
      <div className="chats-ask">{approval.reason}</div>
      <div className="small muted">Next step: {approval.description}</div>
      <div className="row">
        <button type="button" className="craft-btn craft-btn-primary btn primary" disabled={busy} onClick={() => answer("approve")}>
          Approve once
        </button>
        <button type="button" className="craft-btn craft-btn-secondary btn" disabled={busy} onClick={() => answer("reject")}>
          Deny
        </button>
      </div>
    </div>
  );
}

/**
 * Executed steps against the step budget, with one-click raises. The budget lives in the running
 * loop's config, so a raise takes effect at the next check — before the session would have stopped.
 */
function StepBudget({
  session,
  timeline,
  busy,
  run,
}: {
  session: Session;
  timeline: Timeline;
  busy: boolean;
  run: (label: string, fn: () => Promise<unknown>) => Promise<void>;
}) {
  const [custom, setCustom] = useState("");
  const maxSteps = session.metadata.budget?.max_steps ?? (timeline.config?.max_steps as number | undefined) ?? null;
  if (maxSteps == null) return null;
  const left = maxSteps - session.steps;
  const set = (n: number) =>
    run("budget", async () => {
      await api.control(session.id, "budget", { max_steps: n });
      setCustom("");
    });
  const custom_n = Number(custom);
  const customOk = custom !== "" && Number.isInteger(custom_n) && custom_n > session.steps && custom_n <= MAX_STEPS_CAP;
  return (
    <div className="row wrap" style={{ gap: 8, alignItems: "center" }} id="step-budget">
      <span
        className={`small ${left <= 5 ? "bad" : "muted"}`}
        title="Executed actions / step budget. Raise it any time before the session stops; the default comes from COMPUTERUSE_DEFAULT_MAX_STEPS."
      >
        Step <b>{session.steps}</b> of {maxSteps}
        {left <= 5 ? ` · ${left} left` : ""}
      </span>
      {[20, 100].map((n) => (
        <button
          key={n}
          type="button"
          className="craft-btn-compact btn sm"
          disabled={busy || maxSteps + n > MAX_STEPS_CAP}
          onClick={() => void set(maxSteps + n)}
          title={`Allow ${n} more steps`}
          id={`btn-steps-plus-${n}`}
        >
          +{n}
        </button>
      ))}
      <input
        className="input sm-input"
        type="number"
        style={{ width: 96 }}
        min={session.steps + 1}
        max={MAX_STEPS_CAP}
        placeholder="limit"
        value={custom}
        onChange={(e) => setCustom(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && customOk) void set(custom_n);
        }}
        aria-label="New step budget"
        title={`Type a new budget (more than ${session.steps}, at most ${MAX_STEPS_CAP}) and press Enter`}
        id="input-max-steps"
      />
      {custom !== "" && !customOk && (
        <span className="small bad">
          must be between {session.steps + 1} and {MAX_STEPS_CAP}
        </span>
      )}
    </div>
  );
}
