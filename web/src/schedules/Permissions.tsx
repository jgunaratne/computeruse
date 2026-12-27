import { useState } from "react";
import { openChatWithPrompt } from "../hooks/useRoute";
import type { PermissionCategory, PermissionLevel, PermissionsResponse, PermissionUpdate } from "../types";

const LEVELS: Record<PermissionLevel, string> = {
  allow: "Always allow",
  ask: "Ask every time",
  deny: "Never allow",
};

/** Agent permissions by itself, per kind of operation. `onUpdate` saves and says what changed. */
export function Permissions({
  settings,
  onUpdate,
}: {
  settings: PermissionsResponse;
  onUpdate: (update: PermissionUpdate, done: string) => void;
}) {
  const [open, setOpen] = useState<Record<string, boolean>>({ browser: true });
  const setOperation = (key: string, level: PermissionLevel) =>
    onUpdate({ updates: { [key]: level } }, `Updated ${key.split("::")[1]} to "${LEVELS[level]}"`);
  const setCategory = (id: string, level: PermissionLevel) =>
    onUpdate({ category_id: id, level }, `Set category "${id}" permissions to "${LEVELS[level]}"`);

  return (
    <section className="schedule-section" aria-label="Tool permissions and sample prompts">
      <div className="schedule-section-head">
        <div>
          <h2>Agent permissions</h2>
          <p className="small dim" style={{ margin: "2px 0 0" }}>
            What the agent may do by itself. Schedules and takeover follow a change at once, sessions from the next one on.
          </p>
        </div>
        <button type="button" className="craft-btn-compact btn sm ghost" onClick={() => onUpdate({ reset: true }, "Reset all operation permissions to defaults")}>
          Reset defaults
        </button>
      </div>

      <div className="perm-categories">
        {settings.categories.map((cat) => (
          <PermissionCategoryCard
            key={cat.id}
            category={cat}
            open={Boolean(open[cat.id])}
            onToggle={() => setOpen((prev) => ({ ...prev, [cat.id]: !prev[cat.id] }))}
            onUpdateOperation={setOperation}
            onUpdateCategory={setCategory}
          />
        ))}
      </div>
    </section>
  );
}

function LevelOptions({ levels }: { levels: PermissionLevel[] }) {
  return levels.map((level) => (
    <option key={level} value={level}>
      {LEVELS[level]}
    </option>
  ));
}

function PermissionCategoryCard({
  category,
  open,
  onToggle,
  onUpdateOperation,
  onUpdateCategory,
}: {
  category: PermissionCategory;
  open: boolean;
  onToggle: () => void;
  onUpdateOperation: (key: string, level: PermissionLevel) => void;
  onUpdateCategory: (categoryId: string, level: PermissionLevel) => void;
}) {
  const offered = (Object.keys(LEVELS) as PermissionLevel[]).filter((level) => category.operations.some((op) => op.levels.includes(level)));
  return (
    <div className="craft-panel card perm-card">
      <div className="perm-card-head">
        <button
          type="button"
          className="perm-card-toggle"
          onClick={onToggle}
          aria-expanded={open}
        >
          <span
            key={open ? "open" : "closed"}
            className="craft-icon craft-icon-sm perm-chevron"
            data-craft-icon={open ? "chevron-down" : "chevron-right"}
            aria-hidden="true"
          />
          <div>
            <div className="row">
              <strong>{category.title}</strong>
              <span className="schedule-filter-count">{category.count}</span>
            </div>
            <div className="small dim">{category.description}</div>
          </div>
        </button>

        <div className="perm-bulk-wrap">
          <select
            className={`select perm-pill perm-${category.level}`}
            value={category.level}
            aria-label={`${category.title} category permission`}
            onChange={(e) => {
              const val = e.target.value;
              if (val === "allow" || val === "ask" || val === "deny") {
                onUpdateCategory(category.id, val);
              }
            }}
          >
            {category.level === "custom" && (
              <option value="custom" disabled>
                ⋯ Custom
              </option>
            )}
            <LevelOptions levels={offered} />
          </select>
        </div>
      </div>

      {open && (
        <div className="perm-card-body">
          <div className="perm-ops-list">
            {category.operations.map((op) => (
              <div key={op.key} className="perm-op-row">
                <div>
                  <div className="perm-op-label">{op.label}</div>
                  <div className="small dim">{op.description}</div>
                </div>
                <select
                  className={`select perm-pill perm-${op.level}`}
                  value={op.level}
                  aria-label={`${op.label} permission`}
                  onChange={(e) => onUpdateOperation(op.key, e.target.value as PermissionLevel)}
                >
                  <LevelOptions levels={op.levels} />
                </select>
              </div>
            ))}
          </div>

          {category.sample_prompts.length > 0 && (
            <div className="perm-prompts">
              <span className="small dim">Try with the assistant:</span>
              <div className="perm-prompt-chips">
                {category.sample_prompts.map((sp, i) => (
                  <button
                    key={i}
                    type="button"
                    className="perm-prompt-chip"
                    onClick={() => openChatWithPrompt(sp.prompt)}
                    title={sp.prompt}
                  >
                    <span>{sp.label}</span>
                    <span className="perm-prompt-arrow" aria-hidden>
                      ↗
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
