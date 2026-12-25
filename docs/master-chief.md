# Master Chief: name and icon

The assistant is called **Master Chief** where Owen sees or hears it: the app name (`Master Chief.app`), window and
notification titles, the menu bar menu, fixed answers from `cos`, and how the model introduces itself
(`cos/personality.md`). Owen can still say just "Chief": greetings and commands accept both ("hey chief",
"hey master chief", "what can master chief do").

What keeps its old name on purpose: the `cos` and `cosd` commands, folder and module names (`apps/chief-desktop`,
`ChiefOfStaff` state folder), IPC channel names, and the phrase "Chief of Staff". Renaming those would break scripts,
saved state and notes for no visible gain.

## Icon

An original mark: a frosted-glass shield with a four-point star on a purple-teal tile, matching the Glass theme.
It copies no game, brand or character artwork.

| File (apps/chief-desktop/build/icons) | Use |
|---|---|
| `icon.svg` | The source drawing (edit this) |
| `icon-1024.png`, `icon.icns` | macOS app icon (`mac.icon` in `electron-builder.yml`) |
| `ios/AppIcon-1024.png` | iOS App Store master: full-bleed square, no transparency (iOS rounds the corners itself) |

Rebuild after editing the SVG: `python3 scripts/make-icons.py` (needs `rsvg-convert` and Pillow).
The menu bar icon is the same shield drawn in code (`src/shared/trayShape.ts`), as a template image so macOS tints it.
Master Chief stays a menu-bar-only app (no Dock icon). The icon is meant to show in the menu bar, Finder, Applications,
Launchpad and notifications; that has not been checked on a real Mac yet.

## Before this goes to the App Store

"Master Chief" is also the name of a well-known game character. Using it for a private app on Owen's own Mac is
fine; before any public release (App Store, TestFlight to others) check the name and consider a distinct one.

## Saved settings keep their old folder

If "Start at login" was already on, the login item points at the old `Chief.app` path: turn it off and on once after installing `Master Chief.app`.

The app's own small files (window position, theme, preferences, pill position) live in
`~/Library/Application Support/Chief`. Electron would normally move them to a "Master Chief" folder after the rename and
lose them, so the folder is pinned in `src/main/app-paths.ts`. The `cos` state folder stays `ChiefOfStaff`.
