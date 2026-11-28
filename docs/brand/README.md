# Brand Guide

Stayset's identity implements the [visual design rules](../design/ux-contract.md#visual-design).
Use this guide for the README, the CLI, the app, and any future surface.

## Name

**Stayset**: settings that *stay set*. The name states the product promise
(P1, desired state) in plain words.

| Use | Form |
| --- | --- |
| Product name in prose and titles | Stayset |
| Command, package, and repository | `stayset` |
| Never | StaySet, Stay Set, STAYSET (except environment variables such as `STAYSET_HOME`) |

Availability checked on 2026-11-28: no PyPI project named `stayset`, and no
GitHub repository of that name with a comparable purpose. A rejected
candidate, "Setpoint", collides with Logitech SetPoint, a Windows product.

## Tagline

> Windows settings that stay set.

Use it under the wordmark, in the CLI `--help` description, and in the app
header. Do not shorten or paraphrase it.

## Logo

The icon shows two switches on a teal tile: one outlined, one filled and held
on. Together they read as "settings, held in place". It reads at 16 px and in
one colour. Keep at least 25% of the icon's width as clear space around it.
Do not recolour the tile except to the monochrome forms (all white on dark,
all teal on light).

| Asset | File | Use |
| --- | --- | --- |
| Icon master | [icon.svg](icon.svg) | Source of every other asset; edit only this |
| Wordmarks | [wordmark-light.svg](wordmark-light.svg), [wordmark-dark.svg](wordmark-dark.svg) | README header and documents; text outlined from Cascadia Code (SIL OFL 1.1), so no font ships |
| Raster wordmarks | `wordmark-light.png`, `wordmark-dark.png` | Places that reject SVG (2x) |
| PNG icons | `icon-16.png` to `icon-512.png` | Transparent exports at 16, 24, 32, 48, 64, 128, 256, 512 |
| Windows icon | `stayset.ico` | Window, taskbar, and Start-menu shortcut |
| Social preview | `social-preview.png` | 1280x640 repository image (upload in the repository settings) |

The dark wordmark changes only the text colour. The app loads packaged copies
of `icon.svg` and `stayset.ico` from `src/stayset/gui/assets/`; a test keeps
them identical to the files here.

Regenerate every derived file after editing the master (Windows, with
Cascadia Code installed):

```powershell
uv run poe brand
```

## Palette

Every text pair meets WCAG 2.2 AA (4.5:1) on the surface and background of its
theme. The app builds its Qt style sheet from these in
`src/stayset/gui/theme.py`.

| Token | Light | Dark | Meaning |
| --- | --- | --- | --- |
| `--accent` | `#0F766E` | `#2DD4BF` | Brand teal; primary actions, `fixed` |
| `--accent-text` | `#FFFFFF` | `#04201C` | Text on accent |
| `--text` | `#14191F` | `#E8ECF1` | Body text |
| `--muted` | `#57606F` | `#9BA5B4` | Secondary text |
| `--bg` | `#F5F7F8` | `#0F1317` | Page background |
| `--surface` | `#FFFFFF` | `#161B21` | Cards and bars |
| `--ok` | `#15703F` | `#4ADE80` | `compliant` |
| `--warn` | `#9A5800` | `#FBBF24` | `drifted`, undocumented |
| `--bad` | `#B42318` | `#FF8A7A` | `failed`, `invalid`, irreversible |
| `--admin` | `#7A3E9D` | `#D2A8FF` | `needs-admin` |

The CLI maps the same meanings to ANSI colours: green `compliant`, cyan
`fixed`, yellow `drifted`, red `failed`/`invalid`/`unknown`, magenta
`needs-admin`. Colour is never the only signal: every state also has a symbol
and a word, and `NO_COLOR` and `--no-color` turn colour off.

## Typography

Only fonts that ship with Windows. No downloaded fonts (P5).

| Role | Stack |
| --- | --- |
| Display (headings) | Segoe UI Variable Display, Segoe UI, system-ui |
| Text | Segoe UI Variable Text, Segoe UI, system-ui |
| Code (ids, values, paths) and the wordmark | Cascadia Code, Cascadia Mono, Consolas, monospace |

## Voice

Calm, plain, and exact. Stayset sounds like a careful colleague, not a
cleanup tool.

| Do | Do not |
| --- | --- |
| "3 settings drifted. Run `stayset doctor` to repair them." | "Oops! Something went wrong!" |
| "Removes the Bing Search app. Only the Microsoft Store can reinstall it." | "Debloat Windows!" |
| "Needs administrator rights." | "Access denied." without a next step |
| State facts, then the next step | Exclamation marks, hype, fear, or blame |

Use the [vocabulary](../design/philosophy.md#vocabulary) exactly. Write sentences in
sentence case; write titles and headings in Title Case.
