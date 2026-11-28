---
type: decision
status: superseded
authority: informative
criticality: normal
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
  superseded_by: [0008-native-qt-app.md]
---

# ADR-0006: Ship the GUI as the Local Web App in a Standalone App Window

## Context and Problem Statement

The maintainer requires a modern GUI through which every step, present and future, can
be done. Stayset already has a standard-library web UI served on
`127.0.0.1`, opened in a browser tab. The decision covers the GUI technology
and how it is launched. It does not cover visual design, which
[brand guide](../brand/README.md) owns.

## Decision Drivers

- No runtime dependencies and no `.exe`: Stayset installs with
  `uv tool install` (existing project rule).
- The GUI reaches every capability the CLI has, enforced by a test (P7).
- It looks and behaves like an app: its own window, title, and icon, no
  browser address bar or tabs.
- It sends nothing over the network (P5).

## Considered Options

1. **Local web app in a Chromium `--app` window** (Edge, or Chrome as a
   fallback), with a Start-menu shortcut option
2. **Native toolkit** (for example Qt or WinUI through Python bindings)
3. **Local web app in an ordinary browser tab** (the previous behaviour)

## Decision Outcome

Chosen option: "Local web app in a Chromium `--app` window", because it keeps
one HTML/CSS/JS front end that Playwright already tests, needs no new
dependency (Edge ships with Windows 11), and presents as a standalone window
with Stayset's title and icon. A native toolkit was rejected because it adds
a large runtime dependency and a second UI to keep at parity. A browser tab
was rejected because it does not look or behave like an app. The maintainer may still
choose a native toolkit; that would supersede this record.

### Consequences

- **Good**: `stayset ui` opens the app window; `stayset ui --shortcut` creates
  a Start-menu shortcut that does the same. `--browser` keeps the old tab
  behaviour, and `--no-browser` prints the URL only.
- **Good**: The parity test maps every CLI command and option to an API route
  and a control id in the page.
- **Bad**: The window is a Chromium process; closing it does not stop the
  local server, so the app has a Quit button that does.
- **Bad**: Without Edge or Chrome installed, `stayset ui` falls back to the
  default browser.
