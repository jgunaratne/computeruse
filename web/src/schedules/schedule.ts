// A schedule being written or edited, and the words the page uses for it.
import type { Schedule, ScheduleStatus, ScheduleTargetKind, ScheduleTrigger, SuggestedSchedule } from "../types";

export const DAY_LABELS = [
  { day: 0, short: "S", name: "Sun" },
  { day: 1, short: "M", name: "Mon" },
  { day: 2, short: "T", name: "Tue" },
  { day: 3, short: "W", name: "Wed" },
  { day: 4, short: "T", name: "Thu" },
  { day: 5, short: "F", name: "Fri" },
  { day: 6, short: "S", name: "Sat" },
];

export const MINUTE_MARKS = [
  { value: 0, label: ":00 (top of the hour)" },
  { value: 15, label: ":15 past the hour" },
  { value: 30, label: ":30 past the hour" },
  { value: 45, label: ":45 past the hour" },
];

export function ordinal(n: number): string {
  const mod100 = n % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${n}th`;
  switch (n % 10) {
    case 1:
      return `${n}st`;
    case 2:
      return `${n}nd`;
    case 3:
      return `${n}rd`;
    default:
      return `${n}th`;
  }
}

export function defaultTrigger(): ScheduleTrigger {
  return {
    frequency: "daily",
    minute_of_hour: 0,
    time_of_day: "09:00",
    days_of_week: [1, 2, 3, 4, 5],
    day_of_month: 1,
    run_date: null,
    condition: "",
    end_date: null,
  };
}

export function previewTriggerSummary(t: ScheduleTrigger): string {
  let base = "";
  if (t.frequency === "hourly") {
    base = t.minute_of_hour === 0 ? "Hourly around the top of the hour" : `Hourly around the :${String(t.minute_of_hour).padStart(2, "0")}-min mark`;
  } else if (t.frequency === "daily") {
    base = `Daily around ${t.time_of_day}`;
  } else if (t.frequency === "weekly") {
    const days = [...new Set(t.days_of_week)].sort((a, b) => a - b);
    const key = days.join(",");
    if (key === "0,1,2,3,4,5,6") base = `Daily around ${t.time_of_day}`;
    else if (key === "1,2,3,4,5") base = `Weekly on weekdays around ${t.time_of_day}`;
    else if (key === "0,6") base = `Weekly on weekends around ${t.time_of_day}`;
    else {
      const names = days.map((d) => DAY_LABELS.find((x) => x.day === d)?.name ?? "").filter(Boolean);
      base = `Weekly on ${names.join(", ")} around ${t.time_of_day}`;
    }
  } else if (t.frequency === "monthly") {
    base = `Monthly on ${ordinal(t.day_of_month)} around ${t.time_of_day}`;
  } else {
    base = `Will run once on ${t.run_date || "next slot"} around ${t.time_of_day}`;
  }
  const cond = t.condition.trim();
  return cond ? `${base} · when ${cond}` : base;
}

export function targetLabel(kind: ScheduleTargetKind): string {
  if (kind === "antigravity_chat") return "Antigravity chat";
  if (kind === "flow") return "Agent flow";
  return "Computer session";
}

export function badgeTone(badge: string): "muted" | "ok" | "warn" | "bad" | "info" {
  if (badge === "Paused") return "warn";
  if (badge === "Completed") return "muted";
  if (badge === "Tracking") return "info";
  return "ok";
}

/** The editor's form. `id` is there when it edits a schedule that exists. */
export interface ScheduleDraft {
  id?: string;
  title: string;
  plan: string;
  target_kind: ScheduleTargetKind;
  backend: string;
  flow_id: string;
  demo_task: string;
  status: ScheduleStatus;
  trigger: ScheduleTrigger;
  hasEndDate: boolean;
}

const DEFAULT_FLOW = "offline-demo";
const DEFAULT_DEMO_TASK = "simulated-basics/calc_multiply";

export function newDraft(from?: Schedule | SuggestedSchedule): ScheduleDraft {
  const trigger = { ...defaultTrigger(), ...from?.trigger };
  return {
    title: from?.title ?? "",
    plan: from?.plan ?? "",
    target_kind: from?.target_kind ?? "antigravity_chat",
    backend: from?.backend || "simulated",
    flow_id: from?.flow_id || DEFAULT_FLOW,
    demo_task: from?.demo_task || DEFAULT_DEMO_TASK,
    status: "active",
    trigger,
    hasEndDate: Boolean(trigger.end_date),
  };
}

export const draftOf = (s: Schedule): ScheduleDraft => ({
  ...newDraft(s),
  id: s.id,
  status: s.status,
  // Without a script, a computer session runs on the live model. Don't offer a demo in its place.
  demo_task: s.demo_task ?? (s.target_kind === "session" ? "" : DEFAULT_DEMO_TASK),
});

/** What the API takes, for creating and for saving. */
export const draftBody = (d: ScheduleDraft) => ({
  title: d.title.trim(),
  plan: d.plan.trim(),
  target_kind: d.target_kind,
  backend: d.backend,
  flow_id: d.target_kind === "flow" ? d.flow_id : null,
  demo_task: d.target_kind === "session" ? d.demo_task || null : null,
  trigger: { ...d.trigger, end_date: d.hasEndDate ? d.trigger.end_date : null },
  status: d.status,
});

export const suggestedBody = (s: SuggestedSchedule) => ({
  title: s.title,
  plan: s.plan,
  target_kind: s.target_kind,
  backend: s.backend,
  demo_task: s.demo_task ?? null,
  flow_id: s.flow_id ?? null,
  trigger: s.trigger,
});

/** A schedule from one line of text: the first line is its name. */
export function quickBody(plan: string, target: ScheduleTargetKind, trigger: Partial<ScheduleTrigger>) {
  const firstLine = plan.split("\n")[0].trim();
  return {
    title: firstLine.length > 64 ? `${firstLine.slice(0, 61)}…` : firstLine,
    plan,
    target_kind: target,
    backend: "simulated",
    demo_task: target === "session" ? DEFAULT_DEMO_TASK : null,
    flow_id: target === "flow" ? DEFAULT_FLOW : null,
    trigger: { ...defaultTrigger(), ...trigger },
  };
}
