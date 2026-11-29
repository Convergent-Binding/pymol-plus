# Modern Scenes Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade the docked **Scenes** panel to a modern 2026 desktop standard — layered dark/light surfaces following the OS color scheme, PyMOL lavender accents, elevated rounded scene cards with HiDPI framed thumbnails, progressive hover actions, custom dock header, crisp vector icons, sleek inline rename, and a custom drag-insertion indicator — with zero regressions to scene behavior or the classic GUI.

**Architecture:** Introduce two small, reusable internal modules under `modules/pymol3/`: `_theme.py` (semantic dark/light design tokens, OS `QStyleHints.colorScheme()` detection + live change binding, and scoped QSS builders) and `_icons.py` (crisp `QPainter`/`QPainterPath` vector icon drawers, needing no `QtSvg` dependency because `pymol/Qt/__init__.py` exposes only `QtCore`/`QtGui`/`QtWidgets`/`QtOpenGL`). Refactor `_scenes_panel.py` to consume these tokens and icons strictly within `#pymol3_panel_scenes` and `#scenes_context_menu` so PyMOL's classic GUI and `data/pymol/base.css` remain untouched.

**Architecture Diagram:**

```mermaid
graph TD
    subgraph "Shared PyMOL+ Visual Layer (modules/pymol3/)"
        T["_theme.py<br/>ThemePalette (Dark/Light), Typography, Spacing,<br/>OS colorScheme detection & scoped QSS"]
        I["_icons.py<br/>QPainter vector icons (Plus, Refresh, Close,<br/>Camera, DragGrip, Float, Warning)"]
    end

    subgraph "Scenes Panel (modules/pymol3/_scenes_panel.py)"
        TB["_ScenesDockTitleBar<br/>Title + count pill + Float/Close"]
        W["ScenesPanelWidget<br/>Action bar, notice banner, empty state,<br/>live theme listener"]
        V["_ScenesListView<br/>Hover tracking, custom drop indicator,<br/>drag ghost, themed context menu"]
        D["_SceneItemDelegate<br/>Rounded cards, HiDPI thumbnails,<br/>Active vs Selected states, 26px editor"]
        C["ScenesController<br/>Syncs PyMOL cmd, model & count pill"]
    end

    OS["Qt QStyleHints.colorScheme()<br/>& colorSchemeChanged"] --> T
    T --> TB
    T --> W
    T --> V
    T --> D
    I --> TB
    I --> W
    I --> V
    I --> D
    C --> TB
    C --> W
    C --> V
    V --> D
```

**Tech Stack:** Python 3.13, `pymol.Qt` (PySide6 6.9 in the app), `QPainter`/`QPainterPath`, Bazel (`rules_python`), pytest (`offscreen` platform).

**Spec:** [.opp/plans/features/scenes-panel.md](file:///home/hannah/github_repos/pymol-plus/.opp/plans/features/scenes-panel.md) + visual design aligned with [.opp/plans/features/objects-panel.md](file:///home/hannah/github_repos/pymol-plus/.opp/plans/features/objects-panel.md).

---

## Visual Design Specification

### Design Tokens (`modules/pymol3/_theme.py`)

| Token | Dark Theme | Light Theme | Role |
|---|---|---|---|
| `surface_panel` | `#181A20` | `#F5F6F9` | Dock panel & list viewport background |
| `surface_header` | `#1D2028` | `#FFFFFF` | Custom dock title bar background |
| `surface_card` | `#22252F` | `#FFFFFF` | Default scene card surface |
| `surface_card_hover` | `#292D3A` | `#F8F9FC` | Hovered card surface |
| `surface_well` | `#121419` | `#161922` | Dark matte well behind 16:9 OpenGL thumbnails |
| `surface_placeholder` | `#282C38` | `#E9ECF3` | Missing/unrendered thumbnail well |
| `surface_input` | `#16181F` | `#FFFFFF` | Inline rename `QLineEdit` background |
| `surface_menu` | `#222630` | `#FFFFFF` | Right-click `QMenu` background |
| `border_subtle` | `#2E3342` | `#E2E5EE` | Card resting border, hairline dividers |
| `border_strong` | `#40475C` | `#C7CDDC` | Card hover border, secondary button border |
| `border_thumbnail` | `rgba(255,255,255,0.12)` | `rgba(15,23,42,0.14)` | Crisp `1 px` thumbnail inner frame |
| `accent` | `#9B0034` | `#9B0034` | PyMOL+ crimson primary CTA, active bar, drop line |
| `accent_hover` | `#B8003E` | `#B5003D` | Primary button hover |
| `accent_pressed` | `#7D002A` | `#7D002A` | Primary button pressed |
| `accent_text` | `#FF6B93` | `#9B0034` | Accessible accent text and badge icons on card/header |
| `accent_subtle` | `rgba(155,0,52,0.22)` | `rgba(155,0,52,0.10)` | Active scene card fill tint & count pill |
| `accent_border` | `rgba(214,40,96,0.68)` | `rgba(155,0,52,0.48)` | Active scene card `1.5 px` border |
| `focus_ring` | `#7A7F8E` | `#848A99` | Keyboard selection ring |
| `text_primary` | `#ECEFF6` | `#171A23` | Scene names, header title, menu items |
| `text_secondary` | `#969FB4` | `#5D657A` | `#n` index, message snippet, empty hint |
| `text_muted` | `#666F85` | `#8B93A7` | Drag grip dots, disabled labels, shortcut hint |
| `text_on_accent` | `#FFFFFF` | `#FFFFFF` | Label & icon on primary lavender button |
| `danger` | `#F87171` | `#DC2626` | Delete hover icon, error banner text/icon |
| `danger_subtle` | `rgba(248,113,113,0.16)` | `rgba(220,38,38,0.10)` | Delete button hover pill, error banner fill |
| `danger_border` | `rgba(248,113,113,0.40)` | `rgba(220,38,38,0.28)` | Error banner `1 px` border |
| `scrollbar_thumb` | `rgba(255,255,255,0.18)` | `rgba(15,23,42,0.18)` | 6 px slim scrollbar handle |
| `scrollbar_hover` | `rgba(255,255,255,0.32)` | `rgba(15,23,42,0.34)` | Scrollbar handle on hover |

---

## Global Constraints

- App: PySide6 stays at 6.9; Python 3.13 (no `QtSvg` dependency — use `QPainter`/`QPainterPath` only).
- No edits under `modules/pymol/`, `modules/pmg_qt/`, `modules/pmg_tk/`, `modules/chempy/`, `modules/pymol2/`, or `data/pymol/base.css`.
- Importing `pymol3.scenes` and `pymol3._theme` must import zero Qt bindings when unused.
- Preserve every existing functional contract from [.opp/plans/features/scenes-panel.md](file:///home/hannah/github_repos/pymol-plus/.opp/plans/features/scenes-panel.md) and public widget/delegate hooks (`add_button`, `update_button`, `notice_label`, `empty_label`, `list_view`, `delete_button_rect`, `PIXMAP_ROLE`, `IS_CURRENT_ROLE`).
- Python follows `opp-workflow:python-style`; `python3 .opp/style/check.py --base origin/production --committed` passes with 0 findings.
- Always pass `--lockfile_mode=off` to `bazel` commands.
- New files carry `# SPDX-License-Identifier: BSD-3-Clause`.

---

## Review Focus

1. **Classic GUI & `base.css` isolation:** Scoped QSS on `#pymol3_panel_scenes` and `#scenes_context_menu` must override `base.css`'s fixed light `QMenu` inside the Scenes panel without altering PyMOL's menu bar or any classic widget.
2. **HiDPI / fractional DPR thumbnail scaling & caching:** Thumbnails must scale cleanly at DPR `1.0`, `1.5`, and `2.0` with bounded caching and null safety.
3. **Inline editor vs. delegate repaint & height:** `F2` / double-click rename spawns a compact `26 px` `#scenes_inline_editor` centered on Line 1, undisturbed by background ticks or hover moves.
4. **Hover action hit-testing vs. click-to-recall & drag:** Clicking per-row `Update` or `Delete` must never trigger `recall_requested`; dragging must never fire click actions.
5. **PyQt5 / older Qt & headless offscreen compatibility:** `QStyleHints.colorScheme()` falls back cleanly to `LIGHT` when absent or `Unknown`.

---

## Interfaces

- `pymol3._theme`: `DARK`, `LIGHT`, `ThemePalette`, `DARK_PALETTE`, `LIGHT_PALETTE`, `palette_for(scheme)`, `detect_color_scheme(application=None)`, `connect_scheme_changed(callback, application=None)`, `build_scenes_panel_stylesheet(palette)`, `build_context_menu_stylesheet(palette)`
- `pymol3._icons`: `draw_plus`, `draw_refresh`, `draw_close`, `draw_trash`, `draw_camera`, `draw_drag_grip`, `draw_float`, `draw_warning`, `draw_play`, `draw_rename`, `make_icon`
- `pymol3._scenes_panel`: `_ScenesDockTitleBar`, `_EmptyBadgeWidget`, `_SceneItemDelegate`, `_ScenesListView`, `ScenesPanelWidget`, `ScenesController`, `install`

---

### Task 1: Shared Dark/Light Theme Foundation (`modules/pymol3/_theme.py`)
- **Files:** Create `modules/pymol3/_theme.py`, Create `tests/pymol3_scenes/test_theme_and_visuals.py`
- [ ] Write failing theme tests -> verify fail -> implement `_theme.py` -> verify pass & style check -> commit `"feat: add shared dark/light theme tokens for pymol3 panels"`

### Task 2: Crisp Vector Icon Primitives (`modules/pymol3/_icons.py`)
- **Files:** Create `modules/pymol3/_icons.py`, Modify `tests/pymol3_scenes/test_theme_and_visuals.py`
- [ ] Write failing icon tests -> verify fail -> implement `_icons.py` -> verify pass & style check -> commit `"feat: add QPainter vector icons for pymol3 panels"`

### Task 3: Modern Card Delegate & Compact Inline Rename Editor (`_SceneItemDelegate`)
- **Files:** Modify `modules/pymol3/_scenes_panel.py`, Modify `tests/pymol3_scenes/test_theme_and_visuals.py`
- [ ] Write failing delegate/editor tests -> verify fail -> implement card delegate -> verify pass & style check -> commit `"feat: redesign scenes list items as modern rounded cards"`

### Task 4: Interactive List View — Hover Tracking, Inline Update, Custom Drop Indicator & Themed Context Menu
- **Files:** Modify `modules/pymol3/_scenes_panel.py`, Modify `tests/pymol3_scenes/test_theme_and_visuals.py`
- [ ] Write failing interaction/menu/drop tests -> verify fail -> implement list view upgrades -> verify pass & style check -> commit `"feat: add hover actions, drop indicator and themed menu to scenes view"`

### Task 5: Custom Dock Header, Action Bar, Notice Banner, Illustrated Empty State & Live OS Theme Sync
- **Files:** Modify `modules/pymol3/_scenes_panel.py`, Modify `tests/pymol3_scenes/test_theme_and_visuals.py`
- [ ] Write failing chrome/empty-state/banner/live-theme tests -> verify fail -> implement header, chrome, controller wiring -> run full tests & checks -> commit `"feat: modernize scenes panel chrome, empty state and OS theming"`

### Task 6: Whole-Branch Review, Bundle Rebuild, Push & Launch GUI
- [ ] Whole-branch `final-reviewer` review -> fix any findings -> full verification gate -> push `origin/scenes-panel` -> `bazel build --lockfile_mode=off //distribution/bundle` -> launch rebuilt GUI with `--new-gui`
