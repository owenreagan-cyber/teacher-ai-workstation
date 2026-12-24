# Pill spike: does a floating pill survive full-screen apps?

Throwaway test. It is not part of Chief. It is committed in the repo as `spikes/pill-fullscreen/`; on your Mac the same files were placed at `~/chief-prompts/pill-spike`, and every command below uses that folder. It leaves only the files listed under Cleanup.

**The question:** Chief's companion is a small floating pill you can pull and chat with. It has to stay visible over full-screen apps and on every Space, without grabbing focus from what you are doing. Electron can do this on paper, but it is flaky in practice. A native Swift pill is the reliable fallback. This test puts both side by side on your real Mac so the decision rests on what you see.

## Run it (about 15 minutes)

Open Terminal and paste these one at a time.

**Swift pill** (needs Xcode command line tools; if it says `swiftc: command not found`, run `xcode-select --install` first):

```
cd ~/chief-prompts/pill-spike && bash run-swift.sh
```

**Electron pill** (downloads Electron 44.5.1 into this folder only):

```
cd ~/chief-prompts/pill-spike && bash run-electron.sh
```

Run one at a time. Press `Control-C` in the Terminal window to quit it. Both also quit by themselves after 15 minutes. Neither one installs anything permanent, touches LaunchAgents, or starts Chief.

To compare window levels, add one word at the end: `bash run-swift.sh floating`. The default is `status`. The four levels are `floating`, `status`, `popup`, `saver`. Try the default first and the others only if the default fails a check.

## The checklist (do it for each pill)

1. The pill appears in the top-right corner of your screen. The Swift pill also shows `front app: <name>`; the Electron pill cannot, so for both pills watch the bold app name at the top-left of the menu bar (next to the Apple menu). That name is the real answer to "did focus stay".
2. Open Safari. Click the green button to make it full screen.
3. Is the pill visible on top of the full-screen Safari?
4. Click into Safari's address bar and type a few letters. Does the menu bar still say `Safari`?
5. Click the pill's text box and type. Does the text appear? Does the menu bar still say `Safari`?
6. Swipe three fingers left and right between the full-screen Safari and your desktop. Does the pill follow you on both?
7. Press Command-Tab. Is the pill listed as an app? Is there a Dock icon? (Neither should appear.)
8. Drag the pill by its background to the bottom-left, then let go. Does it stay there?
9. If you have Keynote or Zoom, start a slideshow or share your screen. Is the pill visible, hidden or in the way? (Either answer is useful.)
10. If you have a second display, drag the pill onto it and open a full-screen app there.
11. Let the pill run for 2 minutes. Open Activity Monitor, search for `pillspike` (Swift) or `Electron` (Electron), and write down the Memory and % CPU numbers.

## Paste this back to me

```
SWIFT  (level: status)
3 visible over full-screen: yes/no
4 Safari kept focus: yes/no
5 typing in pill works, focus stayed: yes/no
6 follows between Spaces: yes/no
7 not in Command-Tab or Dock: yes/no
8 drag works: yes/no
9 slideshow/screen share: visible/hidden/n.a.
10 second display: works/fails/n.a.
11 memory MB / CPU %:
Compile or run errors:

ELECTRON  (level: status)
(same eleven lines)
```

If something fails at the default level, run it again with `floating` and `popup` and paste those answers too. If the Swift compile fails, paste the error text; that is a bug in my code, not in your Mac.

## Reading the result

- Swift passes 3 to 8 and Electron fails any of 3, 4, 6 or 7: the companion pill is native Swift.
- Both pass: the pill stays on Electron, as you prefer, and the memory numbers decide whether that is worth it.
- Both fail 3: nothing floats over full-screen apps on your setup, and I will tell you what to change in macOS settings before deciding anything.

## Cleanup

Delete the folder `~/chief-prompts/pill-spike` when done; that also removes the Electron download inside it. The Swift run prints the temporary build folder it used; each run makes a new one, so delete them all. The Electron run also leaves a few cache files you can delete: `~/Library/Application Support/pill-fullscreen-spike` and the Electron entries under `~/Library/Caches`. The npm download cache is shared with your other projects and is fine to leave.

The Electron page here is disposable and is not a pattern to carry into the companion.
