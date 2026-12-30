import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { classNames, errorText, fmtRelative } from "../lib/format";
import type { DiscoveryState, ModelInfo } from "../types";
import { Picker, type PickerGroup, type PickerItem } from "./Picker";

export const PROVIDER_LABEL: Record<ModelInfo["provider"], string> = {
  "agent-platform": "Claude on Google Cloud",
  anthropic: "Anthropic API",
  gemini: "Gemini",
  antigravity: "Antigravity (local Language Server)",
  local: "Open models on your hardware",
};

const CUSTOM = "__custom__";

/**
 * Keeps the model list live: starts from what the page already has, polls `/api/models`
 * while discovery is running, and exposes a forced refresh.
 */
export function useModels(initial: { models: ModelInfo[]; discovery: DiscoveryState; defaultModel: string | null }) {
  const [models, setModels] = useState(initial.models);
  const [discovery, setDiscovery] = useState(initial.discovery);
  const [defaultModel, setDefaultModel] = useState(initial.defaultModel);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const apply = useCallback((r: { models: ModelInfo[]; discovery: DiscoveryState; default: string | null }) => {
    if (!alive.current) return;
    setModels(r.models);
    setDiscovery(r.discovery);
    setDefaultModel(r.default);
  }, []);

  // Poll while a discovery run is in flight (startup or someone else's refresh).
  useEffect(() => {
    if (discovery.status !== "running") return;
    const id = window.setInterval(() => void api.models().then(apply).catch(() => undefined), 1500);
    return () => window.clearInterval(id);
  }, [discovery.status, apply]);

  const refresh = useCallback(async () => {
    setRefreshing(true);
    setError(null);
    try {
      apply(await api.refreshModels());
    } catch (e) {
      if (alive.current) setError(errorText(e));
    } finally {
      if (alive.current) setRefreshing(false);
    }
  }, [apply]);

  return { models, discovery, defaultModel, refresh, refreshing: refreshing || discovery.status === "running", error };
}

export function discoverySummary(d: DiscoveryState): string {
  if (d.status === "off") return "discovery off — showing suggested ids";
  if (d.status === "running") return "verifying model access…";
  if (d.status === "error") return `discovery failed: ${Object.values(d.errors).join("; ")}`;
  if (d.status === "idle") return "not verified yet";
  const what = d.probed ? `${d.verified} verified by a live request` : `${d.count} listed (not verified)`;
  const where = d.projects.length ? ` · projects ${d.projects.join(", ")}` : "";
  const errs = Object.keys(d.errors).length ? ` · ${Object.entries(d.errors).map(([p, e]) => `${p}: ${e}`).join("; ")}` : "";
  return `${what}${where} · ${fmtRelative(d.refreshed_at)}${errs}`;
}

/** "agent-platform is unavailable for 'x': no Application Default Credentials (Your default…" → "No Application Default Credentials" */
function shortReason(reason: string): string {
  const text = reason.replace(/^[^:]*unavailable for [^:]*: /, "").split(" (")[0];
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** What to do without any model. "Look again" finds LM Studio when it was started after this server. */
export function NoModel({ demo = false }: { demo?: boolean }) {
  const [state, setState] = useState<"idle" | "looking" | "none" | "failed">("idle");
  const look = async () => {
    if (state === "looking") return;
    setState("looking");
    try {
      const { models } = await api.refreshModels();
      if (models.some((m) => m.available)) window.location.reload();
      else setState("none");
    } catch {
      setState("failed");
    }
  };
  return (
    <div className="notice">
      <p>
        No model is available. Set <code>GEMINI_API_KEY</code> (or another provider's key) in <code>.env</code> and restart the server, or start the server in LM Studio to use
        an open model{demo ? ". A scripted demo needs no model" : ""}.
      </p>
      <div className="row">
        <button type="button" className="craft-btn-compact btn sm" onClick={() => void look()} aria-disabled={state === "looking"}>
          {state === "looking" ? "Looking…" : "Look again"}
        </button>
        <span className="small" role="status">
          {state === "none" && "Still none. If LM Studio runs on another computer, set COMPUTERUSE_LOCAL_MODEL_URL."}
          {state === "failed" && "Could not reach the computeruse server."}
        </span>
      </div>
    </div>
  );
}

export function ModelSelect({
  value,
  onChange,
  models,
  discovery,
  onRefresh,
  refreshing,
  error,
  allowCustom = true,
  extraOptions,
  compact = false,
  id = "model",
}: {
  value: string;
  onChange: (id: string) => void;
  models: ModelInfo[];
  discovery: DiscoveryState;
  onRefresh?: () => void;
  refreshing?: boolean;
  error?: string | null;
  allowCustom?: boolean;
  /** Rendered before the provider groups (e.g. "scripted"). */
  extraOptions?: { value: string; label: string }[];
  compact?: boolean;
  id?: string;
}) {
  const [custom, setCustom] = useState("");
  const groups = useMemo<PickerGroup[]>(() => {
    const m = new Map<ModelInfo["provider"], ModelInfo[]>();
    for (const info of models) if (info.available) m.set(info.provider, [...(m.get(info.provider) ?? []), info]);
    const several = new Set(models.map((x) => x.project).filter(Boolean)).size > 1;
    const item = (x: ModelInfo): PickerItem => ({
      value: x.id,
      label: x.label,
      detail: x.available ? [x.id, several && x.project, x.provider === "local" && x.reason, !x.verified && x.provider !== "local" && "not checked yet"].filter(Boolean).join(" · ") : shortReason(x.reason),
      title: x.available ? undefined : x.reason,
      disabled: !x.available,
    });
    return [
      { items: extraOptions ?? [] },
      ...[...m.entries()].map(([provider, list]) => ({ label: PROVIDER_LABEL[provider] ?? provider, items: list.map(item) })),
      { items: allowCustom ? [{ value: CUSTOM, label: "Another model…", detail: "Type its id" }] : [] },
      { label: "Not available", items: models.filter((x) => !x.available).map(item) },
    ];
  }, [models, extraOptions, allowCustom]);
  const known = models.some((m) => m.id === value) || (extraOptions ?? []).some((o) => o.value === value);
  const selectValue = known ? value : allowCustom && value ? CUSTOM : value;
  const selected = models.find((m) => m.id === value);

  const pick = (v: string) => {
    if (v === CUSTOM) {
      onChange(custom.trim());
      return;
    }
    onChange(v);
  };

  const select = <Picker id={id} className={compact ? "sm-select" : undefined} value={selectValue} onChange={pick} groups={groups} label="Model" title={compact ? selected?.label : undefined} />;

  const refreshButton = onRefresh && (
    <button
      type="button"
      className="craft-icon-btn craft-icon-btn-sm btn sm ghost"
      onClick={onRefresh}
      disabled={refreshing || discovery.status === "off"}
      title={
        discovery.status === "off"
          ? "Looking for models is turned off on the server"
          : "Refresh the model list"
      }
      aria-label="Refresh the model list"
    >
      {refreshing ? (
        <span className="spinner" aria-hidden />
      ) : (
        <span className="craft-icon craft-icon-sm" data-craft-icon="rotate-cw" aria-hidden="true" />
      )}
    </button>
  );

  if (compact) {
    return (
      <span className="row" style={{ gap: 6 }}>
        {select}
        {refreshButton}
      </span>
    );
  }

  return (
    <div className="field">
      <label htmlFor={id} className="craft-pro-colon">
        Model
      </label>
      <div className="row" style={{ gap: 8 }}>
        {select}
        {refreshButton}
      </div>
      {selectValue === CUSTOM && (
        <input
          className="input mono"
          placeholder="e.g. agent-platform:claude-sonnet-4-5@20250929, gemini-4-neon or local:qwen/qwen4-35b-a3b"
          value={custom || (known ? "" : value)}
          onChange={(e) => {
            setCustom(e.target.value);
            onChange(e.target.value.trim());
          }}
          aria-label="Custom model id"
        />
      )}
      {(error || discovery.status === "error" || discovery.status === "running") && (
        <span className={classNames("small", error || discovery.status === "error" ? "bad" : "muted")}>{error ?? discoverySummary(discovery)}</span>
      )}
    </div>
  );
}
