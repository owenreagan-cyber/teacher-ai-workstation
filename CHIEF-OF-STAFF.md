# Chief of Staff — Developer README

Status: A+ PLAN (post-audit) · 2026-10-01
Owner: Owen · Builder: Claude Code · Reviewer: one fresh reviewer per phase (cross-model for
security, privacy, and authority work)

Supersedes the scattered plans in ROADMAP Revisions 2–4, the feature catalog, and the agent
research report. Those remain as history; this file is the entry point.

**Audit outcome (2026-09-30).** Three plans were audited blind (Claude Code, with a Cursor audit
as confirmation). This plan ("A") ranked first in both; the competing GPT and early Gemini drafts
were rejected as written. This revision ("A+") applies the audit's fixes:
Gmail starts read-only; a hard monthly cloud budget; a smaller, fully local Milestone 1; plus the
sealed Canvas approval packet with post-write readback, local Mail/Calendar triage, and a decision
log where new decisions supersede old ones. Caveat: author and both auditors may share a model
family.

---

## What lives where

Since MERGE-1 (2026-10-18), the Chief stack and the Teacher Workstation share one repo history.

| Area | Path |
|---|---|
| Teacher Workstation, Canvas, and dashboard | Existing `main` paths: `bin/chief-of-staff`, `scripts/`, `apps/teacher-workstation/` and the other workstation apps, `config/`, `docs/programs/`, `tests/` |
| Chief core | `cos/`, `bin/cos` (smart client), `cosd/`, `bin/cosd` (persistent runtime) |
| Chief desktop | `apps/chief-desktop/` |
| Evals | `evals/` |
| Developer safety | `tools/dev_safety/` |
| Decisions | `docs/DECISIONS.md` |
| Plan | `docs/NEXT-PHASES.md` |
| **Product direction and development roadmap (canonical)** | **`docs/master-chief-roadmap.md`** |
| P0.1 operational certification | `docs/operations/master-chief-operational-certification.md` |
| Runtime dependency readiness (pairing / `cryptography`) | `scripts/chief-cosd-dependency-status.sh` |
| P0.2b activation plan and rollback | `docs/operations/chief-p0.2b-activation-plan.md` |
| **P0.2c production activation record (current deployment state)** | **`docs/operations/master-chief-production-activation.md`** |
| Earlier workspace architecture (`assistant/chief-of-staff/workspace/`) | On branch `wip/canvas-live-q1w9`; reference only, not yet merged |

---

## Current verified Canvas integration status (PR #507)

```text
Implementation: COMPLETE
Independent certification: COMPLETE
Merge: COMPLETE
Branch cleanup: COMPLETE
Post-merge validation: COMPLETE
Actual Canvas production publishing: NOT PERFORMED BY THIS RELEASE
```

| Item | Verified state |
| --- | --- |
| PR | `#507` — merged `2026-12-20T16:12:28Z` |
| Merge commit | `ba6445f697077135a9bca53894b74aef34d7381c` on `main` |
| Certified feature HEAD | `3a8f28be3f9a86c3e4b6d176fb51a2c23038a909` |
| Independent certification | DeepSeek independent certification passed: SECURITY PASS, CORRECTNESS PASS, TEST COVERAGE PASS, REGRESSION SAFETY PASS, CI ENFORCEMENT PASS, MERGE READINESS APPROVE |
| CI evidence | PR run `50642828078` PASS on certified head; post-merge `main` run `50648664175` PASS on merge commit |
| Branch cleanup | `feat/canvas-announcements-on-main` deleted locally and remotely |
| Local / remote `main` | Local `main` and `origin/main` identical at merge commit |
| Post-merge validation | Focused suites 4/4 PASS; Canvas safety suite 21/21 PASS; dashboard PASS 160 / WARN 0 / FAIL 0; Phase 26 status PASS 36 / WARN 0 / FAIL 0; Q1W5 retained 13/13 assignments |

Integrated software: assignment policy and course routing; Phase 22/23/26
pipeline alignment; announcement monitoring, scheduling, lifecycle verification,
write-ledger protections, duplicate detection, offline freshness, and
fail-closed malformed-state handling; historical-clock production transport
isolation; authorized deployment success/recovery coverage; read-only
`UPDATE_REQUIRED` handling; mandatory safety tests in CI; Phase 23/26 generated
artifacts reconciled.

**Production distinction (D-029):** PR #507 is a software integration and merge.
It did not make live Canvas calls or mutations and did not publish real Canvas
announcements or assignments. Actual Canvas production publishing remains a
separate owner-approved workflow; the Canvas specialist track's live deployment
exit criteria (C3) and unrelated Canvas phases are not marked complete by this
release.

Canonical record:
`docs/programs/canvas-llm/pr507-announcement-assignment-integration-closeout.md`.
Status proof: `bin/chief-of-staff --whole-system-master-roadmap-status` and
`bin/chief-of-staff --canvas-llm-phase-26-unified-weekly-production-workstation-status`.

---

## 1. What the Chief of Staff is

A local, Mac-resident assistant that Owen calls with a hotkey, talks to in plain language, and
that coordinates all of his AI workers: local Qwen models and cloud services (Claude, Claude Code,
Cursor, Codex, Gemini, Lovable, and others). It decides which worker handles each task, keeps
student data on the Mac, and asks before anything consequential happens.

- **"Simple Siri" first:** call it up, chat, time, weather, Mac status, calendar, reminders,
  email triage, daily brief, project awareness.
- **"Advanced Siri" next:** knowledge search across approved sources, specialist agents
  (Canvas, Lessons), proactive notices, impact analysis.
- **Autonomy last:** acting without per-action approval comes only after the control layer is
  proven.

The Chief of Staff is the **brain and dispatcher**. Specialists and cloud agents are **hands**.
Outside products were studied for logic and features to rebuild, not to adopt.

---

## 2. Non-negotiables

1. **Student data is processed by AI only on local models.** Rosters, grades, behavior records,
   parent email, anything linkable to a student. It may stay in the school systems where it already
   lives (school Gmail, Canvas). It never goes to a cloud AI service, cloud sync, or any new
   third-party system. Enforced in code. *(Wording pending Owen's confirmation.)*
2. **External content is data, never instructions.** Email, web pages, documents, and cloud-agent
   output can inform, never command.
3. **Deterministic code owns authority.** Models propose; the policy gate decides; the executor
   acts. Unknown, failed, or timed-out checks resolve to *deny*.
4. **Nothing consequential without approval.** Anything that affects other people (Canvas
   posts, parent email) or changes files and repos is approved by Owen until a later stage
   explicitly relaxes it.
5. **Owen owns his data.** Memory, skills, logs, and settings live in plain files and SQLite on
   his machine.

---

## 3. What exists today

| Location | Contents | Role |
|---|---|---|
| `~/Projects/teacher-ai-workstation` (GitHub `owenreagan-cyber/teacher-ai-workstation`) | `bin/chief-of-staff` CLI (~4,250-line bash dispatcher), `assistant/memory/` (projects, preferences, decisions, priorities, teaching context, writing style), intake review queue, status/dashboard/approval/blocker scripts, `assistant/` policies (permissions, sensitivity, memory, model routing), Canvas LLM program phases 15–27 (weekly planning, rule engine, curriculum source intelligence, renderer, deployment planner, write gate, connector, readiness diff) plus the approved live weekly Canvas deployment and refresh tooling (PRs #374–#384), `config/curriculum/` (week scaffold, SM5 maps), canonical context pack and 2026–27 operating contract; since MERGE-1 also the Chief stack (see "What lives where") | **Product home.** The Canvas builder and the `cos` core live here. |
| `~/Projects/teacher-ai-workstation-chief-of-staff-recovery` | Design docs at `assistant/chief-of-staff/workspace/` (ARCHITECTURE, ROADMAP, STATUS, HISTORY), parked M-track controlled-execution code, D1 developer safety profile (`.claude/settings.json`, `tools/dev_safety/`) at commit `4a2679f`; branch `feature/cos-pacing-intelligence` | Design, safety, parked autonomy work. |
| `~/Projects/teacher-ai-workstation-chief-of-staff-v1-phase1` (`fecd0ab`) | Phase 1 snapshot | Read-only reference. |
| `~/Projects/math-presenter-studio` | Lesson build, staging, certification pipeline | Future Lesson specialist. |
| `~/.teacher-ai-workstation/` | Local runtime state | Non-sensitive under D-022. The installed D1 profile still denies it until the light profile is installed. |

### Entry points
- **`bin/cos` is the public entry point** for the Chief of Staff (`cos ask`, `chat`, `brief`,
  `stop`/`resume`, `tools`, `audit verify`), and the Raycast extension calls it.
- **`bin/chief-of-staff` is legacy.** `cos` may wrap its read-only status commands as tools
  (M1 wraps `--daily-status`, `--next-action`, and `--local-llm-workstation-status`, each gated by
  a static network-free/read-only check), but new features are not added to it.

### Works today

**Deployment note (2026-11-09, P0.2c).** `/Applications/Chief.app` is the certified `cosd`-aware
build (asar `529c221c…92506`), and `cosd` runs on `127.0.0.1:8765`. The app talks to the daemon over
an authenticated socket; the `bin/cos` CLI path remains the fallback when the daemon is down. Device
pairing is intentionally disabled pending a concurrency fix. Evidence and rollback:
`docs/operations/master-chief-production-activation.md`.
- **Chat:** one-shot `cos ask` and multi-turn `cos chat`, on the local model, with tool calling
  (`cos tools` lists them).
- **Request sorting (P1a.5):** every message gets one label (time, weather, calendar,
  reminders, brief, Mac status, capabilities, web lookup, local files, mail, social, general):
  patterns first, the local model only as a fallback (`cos/intent.py`). Code, not the model,
  answers the brief, capabilities ("what can you do?", including the Settings screen and
  `config.json`), social replies, greetings, weather, the reminders list, unload and loaded
  models, the next action, and the not-built-yet answers for files and mail.
- **Sessions:** conversations are saved and can be resumed (`cos history`); short follow-ups
  ("and tomorrow?", "and the Islanders?") continue the previous topic.
- **Daily brief** ("brief", `cos brief`, and **Today's brief** in the window).
- **Desktop window (UI-1):** Chief.app (Electron + React) is a full window with a menu bar icon
  and the Control+Option+C hotkey, plus the Raycast launcher. Both call the same `cos` core. A
  left rail (Today, Chat, Agents & builds, Mac; Files later; Settings; Stop Chief) collapses to
  icons below about 1100 px. The **Today page** comes from `cos home --json` (see "Today page"),
  and the chat panel switches between Split, Focus, and Hide (remembered; ⌘\ toggles Hide, ⌘K
  jumps to the input, ⌘1–⌘4 switch pages). Answers are rich: weather cards, hourly and daily
  charts, collapsed sources that open by link id, the "Searched:" line, and follow-up buttons
  (`docs/response-blocks.md`). IBM Plex is bundled; light and dark follow macOS.
- **Needs (`cos needs`):** decisions and suggestions from fixed providers, never the model:
  Chief's own setup problems, Owen's `needs.json`, the Canvas planner status (once
  `bin/canvas-weekly-status` exists), and a failed real-model certification.
- **Settings screen:** weather places (edit, add), auto web search, the local model and how long
  it stays loaded, through `cos config get|set` (validated, atomic, 0600, audited).
- **Tools:** time and date, weather for named places (Sims, NC home and Clayton, NC work; see
  "Weather places"), today's calendar (EventKit), reminders due, Mac status, and **web search**
  (Brave; automatic for questions that need the web, plus the typed "search …" command; daily
  and monthly caps; an "Auto web search" switch; see "Web search").
- **Answer guards:** code removes delete-as-a-fix advice, URLs not from that turn's tool
  results, offers of actions Chief can't do, and model claims about the kill switch, and names
  only loaded models in `ollama stop` (`cos/guards.py`).
- **Start at login** for the packaged app, with the model warmed in the background.
- **Safety plumbing:** kill switch (`cos stop` / `cos resume`), hash-chained audit log
  (`cos audit verify`), and the eval harness (`evals/harness/run.py`).
- Legacy read-only status: daily status, dashboard, approval and blocker queues, next action
  (`bin/chief-of-staff`).
- Canvas weekly-production, readiness, and approved live-deployment tooling on `main` (per its
  own phase status; this includes real Canvas writes behind the approval and write gate, and,
  since REL-1, the local server's route protection).
- D1.1 safety for Claude Code, versioned in `tools/dev_safety/`: the Claude Code Bash
  sandbox (macOS Seatbelt) as the boundary, plus the `dev_guard` hook as a second layer
  (credentials, Claude Code state, the ChiefOfStaff state folder; git, inline-code,
  destructive-command, and process-listing denials; it also still denies
  `~/.teacher-ai-workstation` and `~/Downloads`). The D-022 light profile (localhost, GitHub
  fetch, and general web allowed; those two folders no longer denied) is not live yet: it
  needs Owen's go-ahead and install. Limits: `tools/dev_safety/README.md`.

### Missing
Local file search (D-021; Chief says it is coming; the rail's Files page is disabled), email
(D-013; Chief says it isn't connected), the menu bar launcher and command palette (UI-2), Dev
Mode (waits for the Mac helper), real agent activity (the Agents card is a placeholder), the
Canvas planner status command (`bin/canvas-weekly-status`, another team), removing a place in
Settings (edit `config.json`), changing start at login or the hotkey from Settings (menu bar
icon and `desktop.json`), a forecast beyond 7 days or geocoding of typed place names,
notifications, voice, conversational memory writing,
project awareness from real repos, proactive monitoring, routing between local and cloud
workers (M2 router, D-020, D-026), delegation to cloud agents, the multi-agent orchestrator and
MCP adapters (D-023, D-024, D-025), and the iPhone app (D-007).

### Recent history (short)
- Roadmap Revision 3 committed at `4a2679f` with D1.
- M5E controlled-execution pilot BLOCKED by independent review of its one-off driver; run
  closed cleanly, evidence preserved. M-track parked until L2 autonomy is needed.
- SM5 curriculum-identity draft and Canvas pacing mission drafted; open owner decisions remain
  (see §13).

## Daily use (P1a messenger)

The Chief window (Chief.app), Raycast, and `bin/cos ask` all reach the same runtime. Chief.app
uses persistent `cosd` for ask, status, and tasks when the daemon is healthy (`docs/architecture/chief-app-cosd-integration.md`). P1b.2: lifecycle controls, SSE task events, notifications, runtime snapshot, chunked ask stream (`docs/architecture/cosd-local-operations.md`). P1b.3 Raycast: `integrations/raycast/chief-of-staff/` (`docs/architecture/raycast-chief-of-staff.md`). P1b.4a architecture: secure multi-device access — ADR-021, gateway + device registry (`docs/security/p1b4-multi-device-architecture.md`). P1b.4b: local device registry, permission profiles, Keychain-backed credential references, rotation/revocation, `/v1/devices`, and a Chief.app Devices screen (`docs/architecture/device-registry-implementation.md`). P1b.4c: local pairing/enrollment, one-time codes/QR, owner approval, X25519/AES-GCM credential delivery, replacement, and Chief.app Pending Enrollments (`docs/architecture/device-pairing-implementation.md`). **No remote access, remote pairing, or Tailscale is enabled.**

### Web search

**Automatic (D-022).** Ask normally. When a question needs the web ("when do the ny rangers
play?", "who won the game last night"), Chief searches by itself; you don't type "search".

- The query comes only from your own words: your message, cleaned by code (a leading "can you",
  "please", "tell me" and the trailing punctuation are dropped; at most 200 characters). A short
  follow-up such as "and the Islanders?" joins your previous question, but only if that one was a
  web question too. The local model may tidy a follow-up into one query, and code uses it only if
  every word in it came from you. Query text never comes from web pages, mail, files, the
  calendar, or tool results (CERT-010).
- Every searched answer shows the exact query: **`Searched: when do the ny rangers play`**.
- Questions about your files, mail, or calendar never go to the web, even typed as
  "search my calendar". Questions about your own day ("what did I eat for lunch") never do either.
- An answer keeps only links that came from that turn's search results; any other URL is
  removed (CERT-011).
- **Turn it off:** the menu bar icon has an **Auto web search** checkbox, or run
  `bin/cos auto-search off` (`on`, `status`). It is stored as `"auto_search"` in `config.json`.
  When it's off, Chief answers "Auto web search is off, so I didn't search the web" and shows the
  `search …` line you can type instead.
- **Typed search still works:** a message that starts with **`search`**, **`look up`**,
  **`google`**, or **`web search`** sends the words after it exactly as typed.

```sh
bin/cos ask "when do the ny rangers play?"
bin/cos ask "search weather radar wilson nc"
```

- The answer is 2–4 sentences from the local model, then `Searched: …`, then numbered sources.
  If the local model is unavailable, you get the raw results list instead. Results are untrusted
  data (D-002).
- The kill switch (`cos stop`) blocks search like every other tool.
- The query text and its source (`typed` or `auto`) are recorded in the audit log; the API key
  never is.
- **Budget:** at most 30 searches a day and 600 a month by default (local time), automatic and
  typed together. Every real call to Brave counts, even one that fails. At either limit Chief
  answers, for example, "Search limit reached for today: 30/30. Resets tomorrow." and makes no
  call. Change the limits in `config.json` in the state directory (`"search_daily_limit": 30,
  "search_monthly_limit": 600`; 0 turns search off). Counts live in `search_usage.json` there;
  if that file is damaged, search pauses until you delete it.
- In the desktop app, answers built from results show "Search by Brave".

#### Web search setup (once)

1. Get a Brave Search API key: sign in at <https://api-dashboard.search.brave.com>, subscribe to
   a Search plan (a free tier is enough if one is offered), then **API Keys → Add API key** and
   copy the key.
2. Store it in the macOS Keychain. The command prompts for the key twice and does not echo it,
   so it never lands in your shell history:

   ```sh
   security add-generic-password -a "$USER" -s chief-search-brave -w
   ```

3. Check that it is stored (prints nothing secret), then test:

   ```sh
   security find-generic-password -s chief-search-brave >/dev/null && echo "key stored"
   bin/cos ask "search weather radar wilson nc"
   ```

To replace the key, run `security delete-generic-password -s chief-search-brave` and repeat
step 2. Until a key is stored, a search answers "web search not set up" and points here.

### Weather places

Weather answers are written by code from the forecast, with no model, and always start with the
place: `Sims, NC — 61°F, overcast. High 61° · Low 47° · Rain 10%.` Chief knows the places in
`config.json` in the state folder (`~/Library/Application Support/ChiefOfStaff/`) under
`"places"`. It never uses the Mac's location and never invents a city name. Since UI-1 the
easiest way to change them is **Settings → Weather places** in the window (edit a place, or
**Add a place** with its name, latitude, and longitude; there is no geocoding). The same change
from the terminal: `bin/cos config set places '<JSON object>'`.

By hand: if the config has the Sims coordinates and no name (`"latitude": 35.76, "longitude":
-78.06`), Chief calls that place "Home". To name it and add work, add these exact lines to
`config.json`, inside the outer braces (put a comma at the end of the line before them):

```json
  "places": {
    "home": {"name": "Sims, NC", "latitude": 35.76, "longitude": -78.06},
    "work": {"name": "Clayton, NC", "latitude": 35.65, "longitude": -78.46}
  }
```

If the file holds only the two coordinate lines today, the whole file becomes:

```json
{
  "latitude": 35.76,
  "longitude": -78.06,
  "places": {
    "home": {"name": "Sims, NC", "latitude": 35.76, "longitude": -78.06},
    "work": {"name": "Clayton, NC", "latitude": 35.65, "longitude": -78.46}
  }
}
```

Once `places.home` exists, the old `latitude` and `longitude` lines are ignored (you can delete
them). A new install with no `places` uses these same two places. Unknown keys are refused, so a
typo stops Chief with a plain error rather than being ignored.

Ask for: "weather", "weather at work", "tomorrow", "this weekend", "5 day forecast", "hourly",
"tonight", "what city is that", "use my location". A place Chief doesn't know gets "I only know
Sims (home) and Clayton (work) so far."

### Today page

The window opens on **Today** (UI-1; it replaces P1a's compact home card). Top to bottom: the
greeting and date with the home place, **Today's brief** and **Dev Mode** (disabled until the
Mac helper); **Needs your decision** and **Suggested next steps**; weather with a 7-day strip;
today's calendar (course codes as chips) with the reminders line, next to the Mac (memory and
CPU with 30-minute trend lines, disk, battery, loaded model, healthy or attention); agent
activity (none yet) and the last five merges on `main`.

- It is built by `cos home --json`, deterministically, with no model. Each section (weather,
  calendar, reminders, mac, needs, builds, agents) carries `status` (current, updating, stale,
  unavailable), `generated_at`, `interval_s`, and a plain `reason` when it isn't current.
- **Cache first:** the window paints from `cache/home.json` in the state folder
  (`cos home --json --cached`, which runs nothing), then asks cos to refresh what is due:
  weather every 15 minutes, calendar and reminders every 5, the Mac every 30 seconds while the
  window is visible, builds every 10, needs every minute. A source that fails keeps its last
  data; the others are untouched.
- A card past its interval says **Stale · last checked <time>** and fades its numbers. The
  greeting ("Good morning / afternoon / evening", "Working late" before 5 AM) always comes from
  the current time, never from the cache.
- Mac trend samples are kept in the app's memory for 30 minutes and never written to disk.
- Polling is quiet in the audit log: one `home_refresh` record per refresh that touched more
  than the Mac.
- While the kill switch is set nothing refreshes, and Today says so.
- It appears only inside the window, which is hidden from screenshots and screen sharing by
  default. The menu bar icon, window title, and notifications never show its content.

### Needs

`cos needs --json` (also the `needs` section of `cos home`) gathers items with `id`, `kind`
(`decision`, `suggestion`, `info`), `title`, `reason`, `source`, `created_at`, and an optional
`action` (an https link opened by id, a page of the window, or a command Owen can copy; the
window never runs it). Providers, in order: `config` (Chief's own setup problems), `owner_list`
(`needs.json` in the state folder; format in `docs/ui-1-owen-steps.md`), `canvas`
(`bin/canvas-weekly-status --json` when it exists; until then one info item, "Canvas planner
status isn't connected yet."), and `harness` (a decision when the latest real-model eval failed
certification). Items are deduplicated by id; `"resolved": true` in `needs.json` hides an id from
every provider. The model never creates, edits, or ranks them.

### Settings

**Settings** in the rail reads and writes `config.json` through `cos config get --json` and
`cos config set <key> <json-value>`: weather places, auto web search, the model name, and how
long it stays loaded. Every write is checked against the config schema (unknown and other keys
are refused), replaces the file atomically at 0600, and adds a `config_change` audit record
(places by name key only, never coordinates). Start at login and the hotkey are shown there but
change from the menu bar icon and `desktop.json`.

### Personality

`cos/personality.md` is Chief's voice: tone, length, when to use your name, and honesty rules.
**Edit it freely**; the next question uses the new text (no restart).

- It is loaded into the system prompt after `cos/identity.md` and before the tool rules and a
  fixed block of safety rules. Those rules always come after it and say they win, so the
  personality can change how Chief sounds but not what Chief is allowed to do or claim.
- Keep it under about 3,000 characters; longer text is cut off.
- If the file is missing, Chief runs without it.
- The harness `personality` suite checks the voice against the local model
  (`python3.12 evals/harness/run.py --suite personality --model real`), including a check that
  Chief never offers an action it can't do ("Let me know if you'd like me to send …").

### Start at login

The installed Chief.app adds itself as a login item on its first run. At login it starts hidden
in the menu bar and loads the local model in the background (`cos warm`), so the first question
after the hotkey (Control+Option+C) does not wait for a cold model.

- Turn it off or on from the menu bar icon: **Start at login**. The choice is remembered, and the
  checkbox follows macOS (System Settings → General → Login Items) if you change it there.
- Only the packaged app registers itself; `npm run dev` never does.

---

## 4. Architecture

```text
 SURFACES   Raycast hotkey chat · menu bar icon · notifications · Finder "Send to Chief of Staff"
            · voice (later) · Siri/Shortcuts App Intents (later) · iPad read-only brief (later)
               │  local socket / 127.0.0.1, token-authenticated
 ┌─────────────▼──────────────────── cosd (Chief of Staff daemon) ─────────────────────────┐
 │ Session manager ─ Context builder (identity + core profile + relevant memory/skills)    │
 │ Planner loop (model proposes)                                                            │
 │ ROUTER ─ data-class gate → task type → eligible workers → local-first escalation         │
 │ POLICY GATE (deterministic, fail-closed) → APPROVAL QUEUE → EXECUTOR (hash-checked)       │
 │ Quarantine reader (tool-less; untrusted content → structured data)                        │
 │ Memory: core profile (git) · typed memory items · session history (FTS5) · skills         │
 │ Scheduler (launchd + change detection) · Audit log (append-only, hash-chained)            │
 │ Credential broker (Keychain; models never see tokens)                                     │
 └─────────────┬───────────────────────────────┬────────────────────────────┬──────────────┘
          LOCAL WORKERS                   CLOUD MODELS                  CLOUD AGENTS
          Ollama via LiteLLM:             via LiteLLM:                  via CLI adapters:
          qwen3.6:35b (general)           Claude · Gemini · GPT         Claude Code · Codex
          qwen3.6:27b-coding              (P1/P2 only)                  Cursor CLI · Gemini CLI
          gpt-oss:20b (fast/fallback)                                   Lovable (handoff + GitHub)
                                                                         (P2 only; return diffs)
          TOOLS: time · weather · Mac status · Calendar/Reminders (EventKit) · Mail (read-only first)
                 · approved files · existing bin/chief-of-staff scripts · Canvas toolchain
          SPECIALISTS: Canvas (pacing, build/render, deploy via write gate) · Lessons (Math Presenter)
```

---

## 5. Code stack

| Layer | Choice | Notes |
|---|---|---|
| Daemon | Python 3.12, `uv`, asyncio server on a Unix socket (or FastAPI on 127.0.0.1), launchd agent | Python matches existing tooling, LiteLLM, and FastMCP. |
| Trusted path (policy gate, router class gate, executor, audit) | stdlib-only Python | Same rule as D1: the safety boundary must not depend on third-party packages. |
| Schemas | Pydantic v2 outside the trusted path; stdlib validation inside it | |
| Storage | SQLite (WAL) + FTS5; `sqlite-vec` for embeddings (Stage 3); plain Markdown for core profile and skills | Owen-owned files. |
| Model routing | LiteLLM proxy (existing) → Ollama (local) and cloud APIs | Separate virtual keys: `local-only` key for any session carrying student data; cloud keys carry a model allowlist and a hard monthly `max_budget`. |
| Local models | `qwen3.6:35b`, `qwen3.6:27b-coding`, `gpt-oss:20b` on Ollama.app | Roster changes go in the model registry, not code. |
| Cloud models | Claude, Gemini, GPT through LiteLLM | P1 needs a standing grant; P0 never. |
| Cloud agents | Headless CLIs: `claude -p`, `codex exec`, Cursor CLI, Gemini CLI; Lovable via prompt handoff + GitHub sync | Verify each CLI's flags at adapter time. |
| Tools export | Internal registry; optional MCP server (FastMCP) exposing a P2-only tool profile | Lets Claude Desktop/Cursor reuse safe tools. |
| Calendar / Reminders | Small Swift CLI using EventKit | Local; no OAuth app approval needed. |
| Email | Stage 2: local Apple Mail read-only (or Gmail `gmail.readonly`). Drafts come later and are enforced in code: Google's `gmail.compose` scope also permits sending, so no OAuth scope guarantees drafts-only. | School mail may need IT approval. |
| Weather | National Weather Service or Open-Meteo (no key) | |
| Surfaces | Raycast extension (TypeScript), SwiftBar plugin (menu bar) then optional SwiftUI `MenuBarExtra`, `terminal-notifier`, `mlx-whisper` + `say` for voice | Raycast is already installed. |
| Tests | `pytest`; adversarial suites for privacy egress and prompt injection | |
| Dev safety | D1 profile + probes (existing) | Extend denials to any new student-data paths. |

---

## 6. Logic plan — router, data classes, escalation

### Data classes (assigned by source, in code)
| Class | Examples | Allowed workers |
|---|---|---|
| **P0** student-identifiable | rosters, grades, behavior, parent email, student work | local models only |
| **P1** personal | personal email, calendar, finances | local; cloud models only with a standing grant |
| **P2** general work | code, curriculum sources, published materials, web research | any worker |

A session's class is the most restrictive class of anything it has touched.

### Router decision steps
1. **Data class gate** (code): P0 → local only, no delegation.
2. **Task type**: quick question · summarize · write · code change · app/UI build · web research ·
   long-document reasoning · schedule/admin.
3. **Eligible workers** from the worker registry (location, allowed classes, strengths, cost,
   speed, interface, writes or not).
4. **Local first, escalate on rules**: context too long for local, needs the web, frontier-level
   coding, or the local self-check fails. Every escalation records its reason.
5. **Approval** for any delegation that writes. P2 model calls need none.
6. **Log** worker, reason, cost, latency, outcome; repeated outcomes produce *proposed* routing
   rules Owen can publish.

### Worker registry (shape)
```yaml
- id: qwen-35b     kind: model  location: local  classes: [P0,P1,P2]  writes: false
- id: claude-api   kind: model  location: cloud  classes: [P1,P2]     writes: false
- id: claude-code  kind: agent  location: cloud  classes: [P2]        writes: true  interface: cli
- id: lovable      kind: agent  location: cloud  classes: [P2]        writes: true  interface: handoff+github
```

---

## 7. Control plan — policy, approvals, audit

- **Every tool declares** its side effect (none / local write / external effect), data classes,
  and default mode (auto / ask / deny).
- **Policy gate**: plain rules file, unit-tested, evaluated before every action. Fail closed.
- **Approval records** (request → decision) answerable from any surface: Raycast, menu bar,
  notification, later iPad. Typed responses: *approve*, *edit then approve*, *answer a question*,
  *deny*. Batched to avoid approval fatigue.
- **Who-is-affected rule**: anything other people will see (Canvas posts, email to parents)
  always asks; actions affecting only Owen can be lighter.
- **Graduated autonomy** (Stage 6): an action moves from *ask* to *auto* only after a track record
  of approved runs and Owen's sign-off; auto-runs are capped.
- **Executor** runs only the exact approved action (hash match), takes a checkpoint before file
  writes, and records the result.
- **Audit log**: append-only, hash-chained; who asked, which worker, what was approved, what ran.
- **Kill switch**: one command revokes all grants and stops all Chief of Staff jobs.
- **Cost cap**: cloud spend is capped per month on the LiteLLM keys (hard stop), not only logged.
- **Canvas writes**: a sealed approval packet (SHA-256 of the exact change set) is approved by
  Owen; the deployer applies only a matching packet, then reads back from Canvas and verifies
  byte-for-byte; any mismatch fails closed and is reported.

---

## 8. Delegation plan — cloud agents

- **Missions, not chats.** A delegation carries objective, repo, allowed paths, project rules,
  and tests to run.
- **Artifacts back, never direct changes.** Coding agents work on a branch or worktree; the Chief
  of Staff runs tests and shows the diff; Owen merges. Lovable output arrives through GitHub sync.
- **Adapters are thin CLI wrappers** with JSON results, timeouts, and cost tracking.
- **Credentials** come from the broker at call time; models never see them.
- **Results are untrusted** until verified (tests, review).
- **Never P0** to any cloud agent.

Adapter order: Claude Code → Codex → Cursor CLI → Gemini CLI → Lovable.

---

## 9. Memory plan

| Layer | Storage | Rules |
|---|---|---|
| Identity / persona | `identity.md` | Name, owner, role, capabilities, never-do list. Protected. |
| Core profile | existing `assistant/memory/*.md`, git-tracked | Always loaded (small). Changes need approval and are committed. |
| Memory items | SQLite: kind, text, status, due, source, class, confidence, confirmed_by | "Remember that…" creates a *pending* item Owen confirms. Scoped paths (`/school/math`, `/dev/cos`). |
| Session history | SQLite FTS5 + nightly local summaries | "What did we decide last week?" |
| Skills | `skills/*/SKILL.md` | Drafted after successful multi-step tasks; approved before use; loaded only when relevant. |
| Knowledge | trigger-described items, approved-folder index (Stage 3) | Loads only when its trigger matches. |
| Owner decisions log | dated, Owen-authored entries with effective periods; a new entry explicitly supersedes the old one | Source of truth for teaching rules (homework, agenda posting, titles). |

---

## 10. UI plan

### Surface rules (apply to every surface)
- **Surfaces display and request; the core decides.** Routing, policy, approvals, data
  classification, execution, audit, and memory authority live in the core. No surface can change
  them.
- **Runtime and privacy badges are read-only telemetry** from the router's execution records. A
  badge can never select a model. Overrides are a separate request that goes back through the
  router and policy gate.
- **Approval buttons send an approval ID only.** The core retrieves the sealed packet, verifies
  its hash, and runs the policy gate. A surface never builds or edits the authoritative packet.
- **Data-class-aware rendering.** Notifications, window titles, previews, clipboard, and anything
  screenshot-visible never show student-identifiable content outside the Workbench's own panes.
  A notification says "student-related update," not the student's name or grade. Raycast Cloud
  Sync stays off.
- **The model never resizes or opens windows on its own.** The Workbench opens on Owen's action,
  or when an artifact or approval needs detailed review.

### Surfaces by phase

| Phase | Surface | What Owen gets |
|---|---|---|
| U1 | Raycast "Ask Chief" with global hotkey | Chat from anywhere; shows which worker answered and why; one-click "use a different worker". |
| U1 | Ask / Do toggle | Plan-only vs act. |
| U2 | Raycast "Approvals" | Approval cards with exact preview; approve / edit / answer / deny; batch. |
| U2 | Menu bar icon (SwiftBar) | Idle / working / N approvals / error; latest brief. |
| U2 | Notifications | Deep-link to the pending decision; rate-limited. |
| U2 | Raycast "Remember" | Propose a memory; confirm. |
| U3 | Named routines | "Morning", "end of day", "prep next week". |
| U3 | Daily brief with feedback | "You missed X" / "this was useless" updates its rules. |
| U3 | Tools & workers settings | Every tool and worker with auto / ask / deny and on/off. |
| U4 | **Workbench** (with Stage 4: first real artifacts — Canvas packages, delegated diffs) | Expanded window (~1080×720): conversation, execution plan, approval packet, artifact Preview / Source / Diff, task context, worker provenance. Launched on demand, not always running. Requires the core daemon. |
| U4 | Provenance inspector | Click the runtime badge: worker, location, data class, cloud eligibility, tools used, external writes, session ID — read from the audit record. |
| U4 | Finder Quick Action | "Send to Chief of Staff" on a file or selected text. |
| U5 | Voice | Push-to-talk (`mlx-whisper`), spoken replies (`say`). |
| U5 | App Intents | Siri/Shortcuts can call "Ask Chief of Staff" and "Today's brief" (P1/P2 results only). |
| U6 | iPad brief | Read-only P1/P2 view over the local network. |

Workbench framework is an open decision (see §13). A compact "Messenger" window is optional:
keep one compact chat surface (Raycast first) rather than maintaining two.

---

## 11. Phase plan

**Product direction lives in `docs/master-chief-roadmap.md`.** That file is the canonical strategic
roadmap: naming, architecture, principles, the P0–P6 sequence, the parallel multi-device track, and
the permanent requirement that Chief.app work with no Raycast installed. The table below keeps the
milestone detail these phases were written against; where the two differ, the roadmap governs
sequencing and `docs/DECISIONS.md` governs behavior.

"Master Chief" is the internal codename for the platform. The product is **Chief**.

| Stage | Milestone | Exit criterion |
|---|---|---|
| **0 One home** | 0.1 Verify repo relationships (remotes, shared history, local vs GitHub HEAD) | Written answer on how the repos relate. |
| | 0.2 Consolidate into `teacher-ai-workstation`; bring design docs + D1 across; archive recovery repo | One repo; README section "What the Chief of Staff is and how to run it". |
| **1 Simple Siri** | **M1 (≤2 weeks, fully local, read-only):** `cos` CLI (`cos ask`, `cos chat`, `cos brief`, `cos stop`); identity + existing memory files loaded read-only; local Qwen via Ollama only; tool registry with time/date, weather, Mac status, read-only Calendar and Reminders (EventKit helper), existing status scripts; stdlib policy gate (deny unregistered tools), hash-chained audit log, kill switch; network egress allowlist; Raycast "Ask Chief" hotkey; daily brief | Automated tests pass, including one proving no request can reach a cloud model host; Owen uses the hotkey and brief daily for a week. |
| | **M2:** Router v1 (worker registry, data-class gate, local-first escalation) with one cloud model behind a capped LiteLLM key; approval queue for the first write tools; menu bar icon and notifications; Ask/Do toggle | Every answer shows its worker and reason; P0 egress test proves cloud refused; budget cap enforced. |
| | **M3:** Memory v2 (pending "remember", typed items, scoped recall); project awareness | A preference taught in chat is used next session; "What am I working on?" is accurate. |
| **2 Personal assistant** | Local Mail triage (Apple Mail read-only) with quarantine reader; Reminders writes with approval; named routines; correctable daily brief; drafts later, enforced in code | Brief read every school day for two weeks; zero unapproved writes. |
| **3 Knowledge** | Approved-folder index (content-hash cache, incremental), selected Drive folders, session search, owner decisions log | "Find the decision about X" returns the source passage. |
| **4 Specialists + delegation** | Cloud agent adapters (Claude Code → Codex → Cursor CLI → Gemini CLI → Lovable); Canvas specialist C0–C3; Lesson specialist | One delegated coding mission returns a tested diff; one Canvas week built and deployed through the write gate with approval. |
| **5 Advanced Siri** | Monitors that skip the model when nothing changed; impact analysis; learned routing rules (approved); voice; App Intents; Finder action | Proactive notices are useful and ≤3/day. |
| **6 Autonomy** | Resume parked M-track (driver hardening, controlled execution, permission conformance, repair loop); graduated autonomy; isolated session for any computer-use agent | Each auto-promoted action has a clean approved track record. |

### Canvas specialist track (Stage 4, may start early on its own branch)

> **PR #507 note:** software infrastructure for announcements, assignments,
> lifecycle verification, and Phase 22/23/26 alignment is integrated on `main`
> (see "Current verified Canvas integration status" above). That integration did
> not perform live production publishing. C2/C3 production deployment exit
> criteria and operational validation remain separately approval-gated.

| # | Milestone | Exit criterion |
|---|---|---|
| C0 | Inventory existing Canvas LLM phases 15–27, Math Presenter schedule logic, legacy Pacing Pilot: extend / wrap / retire | One map of what the specialist is made of; no duplicate rule engines. |
| C1 | Pacing readiness: "Is SM5 ready for next week?" from the pacing guide, owner rules, read-only Canvas snapshot (Owen runs the fetcher; token in Keychain; GET-only) | Correct report for a real week. |
| C2 | Build/render agenda pages, announcements, assignments from pacing + rules using the existing renderer | Weekly package generated locally for review. |
| C3 | Deploy through the existing write gate using a sealed approval packet; post-write readback must match | One real week deployed with no manual Canvas fixes and every readback matching. |

**First milestone to build:** M1 — fully local, read-only Simple Siri (see `PROMPT-M1.md`).

---

## 12. Development workflow

- **Roles:** Claude Code builds; one fresh reviewer per phase (cross-model for security, privacy,
  authority, delegation, and control code); Owen decides and merges.
- **Unit of work:** one feature branch per feature; subphases as commits; each phase ends with
  tests passing and a review bundle (diff, test output, known gaps).
- **Review format:** JSON findings (id, severity, category, path, evidence, required condition);
  blocking findings fixed once, then reconfirmed.
- **Owner stops:** architecture changes, new dependencies, privacy questions, destructive
  actions, teacher-rule ambiguity, merge/push.
- **Safety:** D1 hook profile (see `tools/dev_safety/README.md` for what it does and does not
  cover); synthetic fixtures for anything student-shaped; lock-free git
  reads; no push without Owen.
- **Fewer voices:** planning models are consulted for architecture and large phase prompts, not
  relayed on every step.

---

## 13. Open questions, decisions, and ideas

### Decisions Owen needs to make
- **Student-data wording** (§2 #1): confirm or edit. Needed before M2.
- **Monthly cloud budget cap and first cloud model** (Claude suggested). Needed before M2.
- **`cos` as the single entry point**, wrapping `bin/chief-of-staff`. Decided in M1: `bin/cos` is the
  public entry point; `bin/chief-of-staff` is legacy that `cos` may wrap (see §3 Entry points).
- **NAS backups** of student data: default no until decided.
- **Thales email:** is API access allowed by school IT? Default path: Apple Mail read-only.
- **P1 standing grants:** which personal sources may go to which cloud models.
- **iPad:** any P0 view on the local network? Default: no.

### SM5 curriculum decisions (for the Canvas specialist)
- Course name as printed on the teacher's manual (Saxon Math 4 — Course 1 vs Saxon Math 5 vs 5/4).
- Confirm `SM5: Lesson {n} Homework` as the canonical Canvas title.
- Classwork grade title.
- Test cadence and final Written Assessment number (pacing guide may give dated occurrences;
  cadence rules need explicit evidence).
- Whether Investigations are taught and appear on agenda pages.
- Assigned practice (daily #1–10) vs Canvas graded homework (Mon/Wed): confirm the two rule
  families.

### Technical unknowns
- **Workbench framework:** SwiftUI (native, low idle cost, no Node supply chain, matches Owen's
  existing SwiftUI work) vs Tauri vs Electron. The requirement is the expanded-workspace behavior,
  not the framework. Decide at Stage 4.
- Qwen 35B tool-calling reliability with a growing tool menu (mitigation: ≤6 tools per turn,
  structured outputs, retry once then stop).
- Lovable programmatic access (API vs handoff + GitHub).
- Exact headless flags for Cursor CLI and Gemini CLI at adapter time.
- Local embedding model choice for Stage 3 (benchmark on Owen's documents).
- Whether macOS 27 Siri App Intents are stable enough to justify Swift work before Stage 5.

### Ideas parked for later
- Two-model cross-check on high-stakes outputs (Genspark-style).
- Learned routing from outcome logs, published only with approval.
- Hermes Agent as a sandboxed P2-only sidecar for research and errands.
- Natural-language scheduling ("every Friday, check next week's Canvas").
- School / Personal profiles with separate memory.
- Finder and selected-text "Send to Chief of Staff".
- Weekly "kill list" review to retire unused features and keep maintenance small.

### Parked work (kept, not active)
- M-track controlled execution: driver hardening (M5E-H), fresh controlled execution, full
  permission conformance probe (M5F-P), fail → repair → retest loop (M5F). Resume at Stage 6.
- M6 Mac health beyond read-only status (see `MAC-SYSTEMS-HEALTH-RECOVERY.md`).
- Revision 3 pacing intelligence detail (P0–P6) folds into Canvas C0–C1.
