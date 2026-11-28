---
type: decision
status: proposed
authority: informative
criticality: normal
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: [0006-app-window-gui.md]
---

# ADR-0008: Replace the Web App With a Native Qt App and an Elevated Helper

## Context and Problem Statement

ADR-0006 shipped the GUI as the local web app in a Chromium `--app` window.
The maintainer prefers a native toolkit, expecting it to let the app gain administrator
rights for actions that need them. Windows grants elevation per process
(UAC), so no window, native or not, can raise its own rights; a separate
elevated process must do the privileged work. The decision covers the
toolkit, how admin-only actions run, and what happens to the web app.

## Decision Drivers

- Every CLI capability is reachable in the GUI, enforced by a test (P7).
- Admin-only actions run without restarting the whole app, and only the
  minimum runs elevated (P3).
- The elevated part accepts only Stayset's own operations, from the app that
  started it, never arbitrary commands.
- The GUI follows Windows light and dark mode and the brand tokens.
- One GUI to keep at parity, not two.

## Considered Options

1. **PySide6 (Qt 6, LGPL)**, with an on-demand elevated helper over an
   authenticated named pipe; remove the web app
2. **PySide6, and keep the web app** as a second GUI
3. **WinUI 3 or WPF** through a .NET front end calling the Python CLI

## Decision Outcome

Chosen option: "PySide6 with an elevated helper, web app removed", because Qt
gives a native Windows window with system theming and accessibility, the
LGPL licence suits an MIT project when Qt is used as a shared library, and a
single GUI keeps the parity gate meaningful. Option 2 was rejected because two
GUIs double the parity work for no extra capability. Option 3 was rejected
because it adds a second language and build chain, which conflicts with the
uv-installed, single-language project.

### How Admin-Only Actions Run

1. The app runs as the signed-in user and marks admin-only actions with the
   UAC shield.
2. On the first such action the app listens on a random named pipe and starts
   `python -m stayset helper --pipe NAME --key HEX` hidden, with the Windows
   `runas` verb. The key is 32 random bytes, new for each session.
3. The helper connects back; both sides prove the key (HMAC challenge). The
   helper then accepts only the operations in its allow-list (doctor, undo,
   apply now, preset add and repair, shell toggles, schedule, restart
   Explorer, clean-up run, uninstall) and exits when the app closes the
   connection or after ten idle minutes.
4. Messages are JSON bytes, never Python pickles, so a peer can only name an
   allowed operation and pass data; it cannot make the elevated process run
   code of its choosing. Clean-up and uninstall still need the typed plan ids
   the person confirmed in the app.
5. "Restart as administrator" remains for people who prefer the whole app
   elevated.

### Consequences

- **Good**: The parity test now walks the Qt widget tree for each mapped
  action, offscreen in CI, with pytest-qt.
- **Good**: Elevation is visible and scoped: one UAC prompt per session, and
  only typed operations cross the pipe.
- **Bad**: PySide6 adds a runtime dependency of roughly 80 MB
  (`pyside6-essentials`), where Stayset previously had none.
- **Bad**: The key is on the helper's command line, where another program
  running as the same user may read it. Such a program could equally drive
  the app window itself, and Microsoft does not treat UAC as a security
  boundary; the key keeps other users out, and the allow-list and JSON
  framing bound what any peer can ask for.
- **Bad**: Anyone who used `stayset ui --browser` or the HTTP API loses it;
  the `--json` CLI output remains for scripting.
