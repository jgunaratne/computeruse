# Decisions (computeruse)

Numbered, append-only. Context / Decision / Consequences. Read before re-deciding anything about the UI; link each "Deliberate deviations" row in `docs/DESIGN.md` to an entry here.

## 1. Build on the Craft Design System

**Context.** `computeruse` needs a dense, themeable desktop-tool UI for supervising live computer-use sessions, multi-agent flows, schedules, metrics, and evals, and should share visual grammar and tokens with PhotoCraft and sibling tools.

**Decision.** Vendor the Craft DS kit (`web/public/vendor/craft-ds/`, v0.16.0) read-only and hash-pinned; serve it from Vite's `public/` directory so both `make dev` and FastAPI's web/dist static mount serve `/vendor/craft-ds/...`; verify `proMedium`, `pro`, `proLight`, `studio`, `studioLight`, and `classic` across `small` and `large` UI font sizes at `1440` and `820` px wide; run `craft-ds check` and `craft-ds probe` alongside `make check` and `make ui-check`.

**Consequences.** Zero raw colour, radius, or font-family literals in `web/index.html` or `web/src/**`; zero `[data-craft-theme=…]` patches, `--craft-*` redefinitions, or `.craft-*` restyling selectors; kit upgrades happen atomically via `craft-ds update .`.

## 2. Responsive console shell with a locked-viewport flow workspace

**Context.** PhotoCraft is a single-canvas image editor (`height: 100vh; overflow: hidden`), whereas `computeruse` combines a full-viewport node-graph workspace (`/agents/<id>`) with scrollable operational tables and dashboards (`Sessions`, `Schedules`, `Metrics`, `Evals`) that must also pass narrow-viewport (`820×900`) checks without horizontal overflow.

**Decision.** Style `.craft-app` in `computeruse` as a token-driven two-pane shell (`--craft-chrome` navigation dock + `--craft-canvas` workspace + optional `--craft-dock` chat/inspector side panes) that scrolls vertically on document pages, locks the viewport on the `/agents/<id>` patch-bay canvas, and collapses the left dock into a `52px` `--craft-chrome` top bar at `<= 900px`.

**Consequences.** Every route renders in authentic Craft DS chrome and canvas tokens while remaining scrollable on long session/eval histories and free of horizontal scrollbars at `820px`.

## 3. Native form controls styled with Craft field tokens and Classic bevels

**Context.** `ModelSelect`, `NewSessionForm`, `SchedulesPage`, and `FlowInspector` rely on native `<select>` (with `<optgroup>` provider sections and disabled-reason tooltips), `<input type="number" | "time" | "date">`, and `<textarea>` form semantics, and `web/package.json` intentionally has zero UI widget dependencies beyond React.

**Decision.** Style `.input`, `.select`, and `.textarea` directly with `--craft-field`, `--craft-field-border`, `--craft-radius-sm`, `--craft-font-sans`, and `--craft-accent` focus rings, and honour `[data-craft-bevel="true"]` with Classic sunken text/number fields and raised select controls, while using `.craft-toggle.is-adaptive` and `.craft-check-row` for boolean toggles/checkboxes and `.craft-menu` / `.craft-menu-item` for custom action menus.

**Consequences.** Native keyboard navigation, `<optgroup>` grouping, date/time pickers, and automated UI checks continue to work identically while visually matching Pro, Studio, and Classic grammars.

## 4. Coordinate-space SVG overlays vs kit UI icons

**Context.** All chrome, navigation, and toolbar buttons need crisp `16×16` Craft DS icons (`[data-craft-icon]`), while `ScreenView` renders live click/drag/scroll overlays in remote display coordinates and `FlowCanvas` renders cubic bezier wires between node ports.

**Decision.** Replace all inline UI `<svg>` icons with `[data-craft-icon]` spans hydrated from `window.CRAFT_ICONS` via `web/src/lib/appearance.ts`, and retain `<svg>` exclusively for the two live data-visualisation layers (`ScreenView` action markers and `FlowCanvas` cubic wires), coloured via `--cu-marker`, `--cu-port-text`, and `--cu-port-screen`.

**Consequences.** Every UI icon comes from the 161-icon kit and passes `icon-names` and `named-controls` probes; data-driven vector overlays stay responsive and theme-aware.

## 5. Fixed node-card port geometry on the zoomed FlowCanvas

**Context.** `web/src/flow/graph.ts` computes port coordinates from fixed constants (`NODE_W = 224`, `HEADER_H = 40`, `PORT_TOP = 10`, `PORT_ROW = 24`) rather than reading `getBoundingClientRect()` on every pointer move, keeping panning and wiring deterministic at any canvas zoom.

**Decision.** Keep `.flow-node` header and port-row pixel heights synchronized with `web/src/flow/graph.ts` across all `--craft-font-scale` settings while styling node cards, headers, ports, and selection outlines with `--craft-card`, `--craft-tab-strip`, `--craft-separator`, `--craft-accent`, and `[data-craft-bevel="true"]`.

**Consequences.** Wires always terminate on exact port centres even under `large` UI font scaling (`1.333×`), while the surrounding toolbar, palette, and inspector scale with `--craft-font-scale`.

## 6. Native iOS controls in the iPhone app

**Context.** `ios/` is a SwiftUI client for the same API. The Craft DS kit is HTML and CSS, with dense desktop panels and 13 px controls that are too small to touch.

**Decision.** Use system controls, type and colours in the app, and take only the default Craft accent (`#378ef0`) for the dark-mode tint. The Craft rules and probes keep covering `web/` only.

**Consequences.** Dynamic Type, VoiceOver and dark mode come from iOS. The app does not follow the console's theme.

## 7. A picker for rich choices, native selects for the rest

**Context.** Decision #3 kept native `<select>` for its keyboard behaviour. Choosing a computer or a model needs more than a line of text: what it is, whether it can be used, and why not. Native options cut that off.

**Decision.** `Picker` (`web/src/components/Picker.tsx`) composes the kit's `.craft-menu` for computers, models, demos and sessions. It follows the ARIA select-only combobox pattern: focus stays on the button, with arrows, Home/End, type-ahead, Enter and Esc. The menu uses the Popover API, so no scrolling panel clips it. Short, plain lists stay native.

**Consequences.** No new dependency. `make ui-check` covers opening, reasons and the keyboard.

## 8. Subtle gradients, from tokens only

**Context.** The console read as large flat areas of near-identical grey. The kit's surfaces are flat, and its colours may not be changed.

**Decision.** `styles/base.css` defines a few background tokens (`--cu-bar-bg`, `--cu-panel-bg`, `--cu-card-bg`, `--cu-canvas-bg`, `--cu-primary-bg`, `--cu-selected-bg`), each a gradient from a theme colour mixed with 3 to 20% of its text or accent colour to that plain theme colour. Project classes use them; kit classes are not restyled. Classic sets them to the plain colours.

**Consequences.** No colour literals. A new surface picks one of these tokens instead of writing a gradient of its own. Text contrast is checked by the kit's probes.

## 9. Wording for people who run their own machines

**Context.** The console had been written for someone who knows no technical terms, which hid useful facts from the people who use it: they know operating systems, basic Linux, SSH and VMs.

**Decision.** Use the ordinary technical word when there is one (host, VM, SSH shell, persistent profile, cookies, step limit), name the setting or file to change (`.env`, `machines.toml`), and say plainly when something is not isolated. Keep internal terms (harness, backend, operator) out, and keep sentences short.

**Consequences.** Error messages say which variable or program is missing. The iPhone app follows the same rule.

## 10. Status colours and two-line menu rows come from the kit (v0.17.0)

**Context.** The console mapped its own status colours onto the kit's label swatches and restyled a menu row for `Picker` (#7). Some of those colours were below 4.5:1 as text. Craft DS 0.17.0 has both.

**Decision.** `--cu-ok/warn/bad/info` and their `-soft` tints are `--craft-status-*`. `Picker` uses `.craft-menu-item.has-detail`, `.craft-menu-group` and `.is-disabled`; it keeps its behaviour and the check column. Dots, bars and borders use `--cu-*-dot`: in the mid-grey theme the text tones are so pale that a "failed" dot looked white.

**Consequences.** Status text is readable in all 14 themes. Every status that is shown as a dot has a word beside it.

## 11. No permission without the code that enforces it

**Context.** Six of the 15 permissions on the Schedules page did nothing. One showed *Never allow* for destructive commands, which in fact asked.

**Decision.** Enforce four of them and remove two, submitting forms and downloads, which cannot be told from other clicks. The defaults say what already happened: ask before risky commands and credentials, allow other terminal commands.

**Consequences.** `test_every_permission_is_enforced_somewhere` fails for a switch without code behind it. An operation names the levels it supports, so *Ask every time* is not offered where nobody can be asked.
