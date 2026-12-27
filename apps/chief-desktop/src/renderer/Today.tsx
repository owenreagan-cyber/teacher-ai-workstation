// The Today page and the cards it shares with the Mac and Agents pages. Display only: every value
// comes from `cos home --json` (validated in src/shared/home.ts); the greeting and date come from the
// current time. A card past its interval says "Stale · last checked …" and fades its numbers.
import { useEffect, useState } from "react";

import {
  type BuildsData,
  type CalendarData,
  dateLine,
  freshness,
  greetingFor,
  type HomeSnapshot,
  type MacData,
  type MacSample,
  type NeedAction,
  type NeedItem,
  type RemindersData,
  type Section,
  splitNeeds,
  type WeatherData,
  type CommuteData,
  type MailData,
} from "../shared/home";
import type { GuardianView } from "../shared/guardian";
import { GuardianDigest } from "./Guardian";
import { toDevWork, type DevWork, type DevWorkRepo } from "../shared/devwork";
import { WeatherIcon } from "./Blocks";
import { TaskCenter } from "./Tasks";

export type HomeState =
  | { state: "loading" }
  | { state: "ready"; snap: HomeSnapshot }
  | { state: "error"; text: string };

export type OnAction = (action: NeedAction) => void;

const deg = (v: number | null) => (v === null ? "–" : `${v}°`);
const num = (v: number | null, unit = "") => (v === null ? "–" : `${v}${unit}`);

export function Card(props: { title: string; extra?: React.ReactNode; children: React.ReactNode; className?: string; labelledBy?: string }) {
  const id = props.labelledBy ?? `card-${props.title.toLowerCase().replace(/\W+/g, "-")}`;
  return (
    <section aria-labelledby={id} className={`glass-card h-full p-4 ${props.className ?? ""}`}>
      <div className="mb-3 flex items-baseline gap-2">
        <h2 id={id} className="text-[13px] font-semibold">{props.title}</h2>
        <div className="flex-1" />
        {props.extra}
      </div>
      {props.children}
    </section>
  );
}

export function FreshnessLabel({ section, now }: { section: Section<unknown>; now: Date }) {
  const f = freshness(section, now);
  const tone = f.tone === "warn" ? "text-warn" : "text-muted";
  return <span className={`text-[12px] ${tone}`} data-stale={f.stale ? "true" : "false"}>{f.label}</span>;
}

/** Children shown faded when the section is past its interval (numbers stay visible). */
function Fresh({ section, now, children }: { section: Section<unknown>; now: Date; children: React.ReactNode }) {
  return <div className={freshness(section, now).fade ? "chief-faded" : ""}>{children}</div>;
}

function Unavailable({ section }: { section: Section<unknown> }) {
  const text = section.status === "updating" ? "Checking…" : (section.reason ?? "Unavailable");
  return <div className="text-[12px] text-muted">{text}</div>;
}

// ----------------------------------------------------------------------------- needs

function ActionButton({ action, onAction }: { action: NeedAction; onAction: OnAction }) {
  const [done, setDone] = useState(false);
  const label = action.type === "command" ? (done ? "Copied" : action.label) : action.label;
  return (
    <button
      type="button"
      onClick={() => {
        onAction(action);
        if (action.type === "command") {
          setDone(true);
          setTimeout(() => setDone(false), 1500);
        }
      }}
      title={action.type === "command" ? action.command : undefined}
      className="shrink-0 rounded-md border border-line px-2 py-0.5 text-[12px] text-accent hover:bg-accent-soft"
    >
      {label}
    </button>
  );
}

function NeedRow({ item, onAction }: { item: NeedItem; onAction: OnAction }) {
  return (
    <li className="flex items-start gap-3 py-2">
      <div className="min-w-0 flex-1">
        <div className="text-[13px] font-medium">{item.title}</div>
        <div className="selectable text-[12px] text-muted">{item.reason}</div>
      </div>
      {item.action && <ActionButton action={item.action} onAction={onAction} />}
    </li>
  );
}

function Count({ n, tone }: { n: number; tone: "warn" | "accent" }) {
  const cls = tone === "warn" ? "bg-warn-soft text-warn" : "bg-accent-soft text-accent";
  return <span className={`rounded-full px-2 text-[12px] font-semibold ${cls}`} aria-label={`${n} items`}>{n}</span>;
}

export function NeedsCards({ section, onAction }: { section: Section<{ items: NeedItem[] }>; onAction: OnAction }) {
  const [all, setAll] = useState(false);
  const items = section.data?.items ?? [];
  const { decisions, decisionCount, suggestions, info } = splitNeeds(items, all ? Number.MAX_SAFE_INTEGER : 5);
  const unavailable = section.data === null;
  return (
    <>
      <div className="grid grid-cols-1 items-start gap-4 @xl:grid-cols-2">
        <section aria-labelledby="needs-decision" className="glass-card border-l-4 border-l-warn p-4">
          <div className="mb-1 flex items-center gap-2">
            <h2 id="needs-decision" className="text-[13px] font-semibold text-warn">Needs your decision</h2>
            <Count n={decisionCount} tone="warn" />
          </div>
          {unavailable ? (
            <Unavailable section={section} />
          ) : decisions.length === 0 ? (
            <div className="py-2 text-[13px] text-muted">Nothing needs your decision.</div>
          ) : (
            <ul className="divide-y divide-line">
              {decisions.map((d) => <NeedRow key={d.id} item={d} onAction={onAction} />)}
            </ul>
          )}
          {decisionCount > 5 && (
            <button type="button" onClick={() => setAll((v) => !v)} className="mt-1 text-[12px] font-medium text-accent hover:underline">
              {all ? "Show fewer" : `View all ${decisionCount}`}
            </button>
          )}
        </section>
        <section aria-labelledby="needs-suggestion" className="glass-card border-l-4 border-l-accent p-4">
          <div className="mb-1 flex items-center gap-2">
            <h2 id="needs-suggestion" className="text-[13px] font-semibold text-accent">Suggested next steps</h2>
            <Count n={suggestions.length} tone="accent" />
          </div>
          {unavailable ? (
            <Unavailable section={section} />
          ) : suggestions.length === 0 ? (
            <div className="py-2 text-[13px] text-muted">No suggestions right now.</div>
          ) : (
            <ul className="divide-y divide-line">
              {suggestions.map((s) => <NeedRow key={s.id} item={s} onAction={onAction} />)}
            </ul>
          )}
        </section>
      </div>
      {info.length > 0 && (
        <ul className="space-y-1 px-1" aria-label="Notes">
          {info.map((i) => (
            <li key={i.id} className="flex items-center gap-2 text-[12px] text-muted">
              <span>{i.title}</span>
              {i.action && <ActionButton action={i.action} onAction={onAction} />}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

// ----------------------------------------------------------------------------- weather

function shortDay(label: string): string {
  if (label === "today") return "Today";
  if (label === "tomorrow") return "Tmrw";
  return label.slice(0, 3);
}

export function WeatherCard({ section, now, initialOpen = false }: { section: Section<WeatherData>; now: Date; initialOpen?: boolean }) {
  const w = section.data;
  const [open, setOpen] = useState(initialOpen);
  const hourly = w?.hourly ?? [];
  const hasDetails = !!w && (hourly.length > 0 || w.sunrise != null || w.sunset != null);
  return (
    <Card title={w?.place ? `Weather · ${w.place}` : "Weather"} extra={<FreshnessLabel section={section} now={now} />}>
      {!w ? (
        <Unavailable section={section} />
      ) : (
        <Fresh section={section} now={now}>
          <button
            type="button"
            className="flex w-full flex-wrap items-center gap-x-8 gap-y-3 rounded-lg text-left"
            aria-expanded={open}
            aria-controls="weather-details"
            onClick={() => setOpen(!open)}
          >
            <div className="flex items-center gap-3">
              <WeatherIcon conditions={w.conditions} isDay={w.is_day} size={52} />
              <div>
                <div className="font-mono text-[40px] font-medium leading-none" aria-label={`${num(w.temp_f)} degrees`}>{deg(w.temp_f)}</div>
                <div className="mt-1 text-[13px] capitalize">{w.conditions}</div>
              </div>
            </div>
            <dl className="grid grid-cols-3 gap-x-6 text-[12px]">
              <dt className="text-muted">High</dt>
              <dt className="text-muted">Low</dt>
              <dt className="text-muted">Rain</dt>
              <dd className="font-mono text-[15px]">{deg(w.high_f)}</dd>
              <dd className="font-mono text-[15px]">{deg(w.low_f)}</dd>
              <dd className="font-mono text-[15px]">{num(w.rain_chance_pct, "%")}</dd>
            </dl>
            <span className="ml-auto text-[12px] text-accent" aria-hidden="true">{open ? "Hide details ▴" : "Details ▾"}</span>
          </button>
          {open && (
            <div id="weather-details" className="mt-3 space-y-3 border-t border-line pt-3">
              <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-[12px] sm:grid-cols-4">
                <div><dt className="text-muted">Feels like</dt><dd className="font-mono text-[15px]">{deg(w.feels_like_f)}</dd></div>
                <div><dt className="text-muted">Wind</dt><dd className="font-mono text-[15px]">{num(w.wind_mph, " mph")}</dd></div>
                <div><dt className="text-muted">Sunrise</dt><dd className="font-mono text-[15px]">{w.sunrise ?? "–"}</dd></div>
                <div><dt className="text-muted">Sunset</dt><dd className="font-mono text-[15px]">{w.sunset ?? "–"}</dd></div>
              </dl>
              {hourly.length > 0 ? (
                <div>
                  <h3 className="mb-1 text-[12px] font-semibold text-muted">Next {hourly.length} hours</h3>
                  <ol className="flex gap-3 overflow-x-auto pb-1" aria-label="Hourly forecast">
                    {hourly.map((h, i) => (
                      <li key={`${i}-${h.time}`} className="flex min-w-[52px] flex-col items-center gap-0.5 text-center">
                        <span className="text-[12px] text-muted">{i === 0 ? "Now" : h.time}</span>
                        <WeatherIcon conditions={h.conditions} isDay={h.is_day ?? true} size={22} />
                        <span className="font-mono text-[13px]">{deg(h.temp_f)}</span>
                        <span className="font-mono text-[12px] text-muted">{num(h.rain_chance_pct, "%")}</span>
                      </li>
                    ))}
                  </ol>
                  <p className="mt-1 text-[12px] text-muted">Under each temperature: chance of rain.</p>
                </div>
              ) : !hasDetails ? (
                <p className="text-[12px] text-muted">More detail appears after the next refresh.</p>
              ) : null}
              {w.days.length > 0 && (
                <ul className="space-y-0.5 text-[13px]" aria-label="Daily details">
                  {w.days.map((d) => (
                    <li key={d.date} className="flex items-center gap-3">
                      <span className="w-[72px] text-muted">{d.label}</span>
                      <span className="min-w-0 flex-1 truncate capitalize">{d.conditions}</span>
                      <span className="font-mono text-[12px] text-muted">{num(d.rain_chance_pct, "%")} rain</span>
                      <span className="font-mono">{deg(d.high_f)} / {deg(d.low_f)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {w.days.length > 0 && (
            <ol className="mt-4 grid grid-cols-7 gap-1 border-t border-line pt-3" aria-label="7-day forecast">
              {w.days.map((d) => (
                <li key={d.date} className="flex flex-col items-center gap-1 text-center">
                  <span className="text-[12px] text-muted">{shortDay(d.label)}</span>
                  <WeatherIcon conditions={d.conditions} isDay={true} size={24} />
                  <span className="font-mono text-[12px]">{deg(d.high_f)}</span>
                  <span className="font-mono text-[12px] text-muted">{deg(d.low_f)}</span>
                </li>
              ))}
            </ol>
          )}
        </Fresh>
      )}
    </Card>
  );
}

// ----------------------------------------------------------------------------- today (calendar + reminders)

export function CommuteCard({ section, now }: { section: Section<CommuteData>; now: Date }) {
  const c = section.data;
  const toward = !c?.active ? "" : c.outbound === true ? " · to Work" : c.outbound === false ? " · to Home" : "";
  const minutesLabel = c?.minutes === null || c?.minutes === undefined ? "unknown time" : `${c.minutes} ${c.minutes === 1 ? "minute" : "minutes"}`;
  return (
    <Card title={c ? `Commute${toward}` : "Commute"} extra={<FreshnessLabel section={section} now={now} />}>
      {!c ? (
        <Unavailable section={section} />
      ) : !c.active ? (
        <p className="text-[13px] text-muted">{c.note?.trim() || "Not a commute time."}</p>
      ) : (
        <Fresh section={section} now={now}>
          <div className="flex flex-wrap items-baseline gap-x-8 gap-y-2">
            <div>
              <div className="font-mono text-[40px] font-medium leading-none" aria-label={minutesLabel}>
                {c.minutes ?? "—"}{c.minutes !== null && <span className="ml-1 text-[16px] text-muted">min</span>}
              </div>
              <div className="mt-1 text-[13px]">
                {c.from && c.to ? `${c.from} to ${c.to}` : "Drive"}{c.distance_miles !== null ? ` · ${c.distance_miles < 10 ? c.distance_miles.toFixed(1) : Math.round(c.distance_miles)} mi` : ""}
              </div>
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[12px]">
              {c.delay_minutes !== null && c.delay_minutes > 0 && (<><dt className="text-muted">Traffic</dt><dd className="text-warn">+{c.delay_minutes} min</dd></>)}
              {c.typical_minutes !== null && (<><dt className="text-muted">Usually</dt><dd>{c.typical_minutes} min</dd></>)}
              {c.leave_by && (<><dt className="text-muted">Leave by</dt><dd className="font-semibold">{c.leave_by}</dd></>)}
              {c.source && (<><dt className="text-muted">Source</dt><dd>{c.source}</dd></>)}
            </dl>
          </div>
        </Fresh>
      )}
    </Card>
  );
}

export function MailCard({ section, now }: { section: Section<MailData>; now: Date }) {
  const m = section.data;
  if (m && !m.enabled) return null; // switched off in Settings: no card
  const count = m && m.unread_count !== null ? `${m.unread_count}${m.capped ? "+" : ""}` : null;
  return (
    <Card title="Mail" extra={<FreshnessLabel section={section} now={now} />}>
      {!m ? (
        <Unavailable section={section} />
      ) : (
        <Fresh section={section} now={now}>
          {m.items.length === 0 ? (
            <p className="text-[13px] text-muted">{m.unread_count ? `${count} unread in the last 2 days.` : "No unread mail in the last 2 days."}</p>
          ) : (
            <>
              <p className="mb-2 text-[12px] text-muted">
                {count} unread in the last 2 days{m.flagged_count ? ` · ${m.flagged_count} flagged` : ""}
              </p>
              <ul className="space-y-1.5" aria-label="Unread mail">
                {m.items.map((it, i) => (
                  <li key={i} className="grid grid-cols-[1fr_auto] gap-x-3 text-[13px]">
                    <span className="min-w-0 truncate"><span className="font-semibold">{it.flagged ? "⚑ " : ""}{it.sender}</span> · {it.subject}</span>
                    <span className="text-[12px] text-muted">{it.received}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </Fresh>
      )}
    </Card>
  );
}

export function CalendarCard(props: { calendar: Section<CalendarData>; reminders: Section<RemindersData>; now: Date }) {
  const { calendar, reminders, now } = props;
  const events = calendar.data?.events ?? [];
  return (
    <Card title="Today" extra={<FreshnessLabel section={calendar} now={now} />}>
      {!calendar.data ? (
        <Unavailable section={calendar} />
      ) : (
        <Fresh section={calendar} now={now}>
          {events.length === 0 ? (
            <div className="text-[13px] text-muted">Nothing scheduled</div>
          ) : (
            <ul className="space-y-2">
              {events.map((ev, i) => (
                <li key={i} className="flex items-baseline gap-3">
                  <span className="w-[68px] shrink-0 font-mono text-[12px] text-muted">{ev.all_day ? "All day" : (ev.start ?? "–")}</span>
                  {ev.course && (
                    <span className="shrink-0 rounded border border-line bg-bg px-1.5 font-mono text-[12px] font-medium">{ev.course}</span>
                  )}
                  <span className="selectable min-w-0 truncate text-[13px]">{ev.title}</span>
                </li>
              ))}
            </ul>
          )}
        </Fresh>
      )}
      <div className="mt-3 border-t border-line pt-2 text-[12px]">
        {reminders.data ? (
          <span className={reminders.data.overdue ? "text-warn" : "text-muted"}>{reminders.data.line}</span>
        ) : (
          <span className="text-muted">Reminders: {reminders.status === "updating" ? "checking…" : (reminders.reason ?? "unavailable")}</span>
        )}
      </div>
    </Card>
  );
}

// ----------------------------------------------------------------------------- mac

export function Sparkline({ values, label }: { values: (number | null)[]; label: string }) {
  const pts = values.map((v, i) => [i, v] as const).filter((p): p is readonly [number, number] => p[1] !== null);
  if (pts.length < 2) return <div className="h-[28px] text-[12px] text-muted">Trend builds as Master Chief watches</div>;
  const n = values.length - 1;
  const path = pts.map(([i, v]) => `${((i / n) * 100).toFixed(1)},${(28 - (Math.min(100, Math.max(0, v)) / 100) * 26 - 1).toFixed(1)}`).join(" ");
  return (
    <svg viewBox="0 0 100 28" preserveAspectRatio="none" className="h-[28px] w-full text-accent" role="img" aria-label={label}>
      <polyline points={path} fill="none" stroke="currentColor" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function Tile(props: { label: string; value: string; children?: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-line p-3">
      <div className="text-[12px] text-muted">{props.label}</div>
      <div className="font-mono text-[20px] font-medium">{props.value}</div>
      {props.children}
    </div>
  );
}

function battery(m: MacData): string {
  if (m.battery_pct === null) return "–";
  return `${m.battery_pct}%${m.power_source === "AC power" ? " · on power" : ""}`;
}

export function MacCard({ section, history, now }: { section: Section<MacData>; history: MacSample[]; now: Date }) {
  const m = section.data;
  const health = m ? (
    <span className={`text-[12px] font-medium ${m.health === "healthy" ? "text-good" : "text-warn"}`}>
      {m.health === "healthy" ? "Healthy" : "Needs attention"}
    </span>
  ) : null;
  return (
    <Card title="Mac" extra={<span className="flex items-baseline gap-3">{health}<FreshnessLabel section={section} now={now} /></span>}>
      {!m ? (
        <Unavailable section={section} />
      ) : (
        <Fresh section={section} now={now}>
          <div className="grid grid-cols-2 gap-3">
            <Tile label="Memory free" value={num(m.memory_free_pct, "%")}>
              <Sparkline values={history.map((s) => s.memory_free_pct)} label="Memory free, last 30 minutes" />
            </Tile>
            <Tile label="CPU load" value={num(m.cpu_load_pct, "%")}>
              <Sparkline values={history.map((s) => s.cpu_load_pct)} label="CPU load, last 30 minutes" />
            </Tile>
          </div>
          <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[12px]">
            <dt className="text-muted">Disk free</dt>
            <dd className="font-mono">{m.disk_free_gb === null ? "–" : `${m.disk_free_gb} GB`}</dd>
            <dt className="text-muted">Battery</dt>
            <dd className="font-mono">{battery(m)}</dd>
            <dt className="text-muted">Loaded model</dt>
            <dd className="font-mono">{m.loaded_models === null ? "unknown" : m.loaded_models.length ? m.loaded_models.join(", ") : "none"}</dd>
            {m.uptime && (
              <>
                <dt className="text-muted">Uptime</dt>
                <dd className="font-mono">{m.uptime}</dd>
              </>
            )}
          </dl>
          {m.attention.length > 0 && (
            <ul className="mt-2 text-[12px] text-warn">
              {m.attention.map((a) => <li key={a}>{a}</li>)}
            </ul>
          )}
        </Fresh>
      )}
    </Card>
  );
}

// ----------------------------------------------------------------------------- agents and builds

export function AgentsCard() {
  return (
    <Card title="Agent activity">
      <p className="text-[13px] text-muted">
        No agents running. When Master Chief delegates work, each agent shows here with Working, Waiting or Done, and a Stop button.
      </p>
    </Card>
  );
}

/** How long ago a scan finished, in plain words. */
export function scanAge(iso: string, now: Date): string {
  const mins = Math.max(0, Math.round((now.getTime() - Date.parse(iso)) / 60_000));
  if (mins < 2) return "just now";
  if (mins < 60) return `${mins} minutes ago`;
  const hours = Math.round(mins / 60);
  if (hours < 36) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  const days = Math.round(hours / 24);
  return `${days} days ago`;
}

function repoWork(r: DevWorkRepo): string {
  const parts: string[] = [];
  if (r.modified > 0) parts.push(`${r.modified} changed`);
  if (r.untracked > 0) parts.push(`${r.untracked} new`);
  if (r.ahead > 0) parts.push(`${r.ahead} not pushed`);
  return parts.join(", ");
}

/** Dev work from the last Development scan the owner ran. It never starts a scan or reads a repo. */
export function DevWorkCard({ work, failed, now, onAction }: { work: DevWork | null; failed?: boolean; now: Date; onAction: OnAction }) {
  const scanAgain = (
    <button
      type="button"
      className="rounded-md border border-line px-2 py-1 text-[12px] hover:bg-surface"
      onClick={() => onAction({ type: "page", label: "Scan again", page: "agents" })}
    >
      {work ? "Scan again" : "Open scan"}
    </button>
  );
  return (
    <Card title="Dev work" extra={work ? <span className="text-[12px] text-muted">checked {scanAge(work.finished_at, now)}</span> : null}>
      {!work ? (
        <div className="space-y-2">
          <p className="text-[13px] text-muted">
            {failed
              ? "Could not read the last scan summary. You can run a new scan."
              : "No development scan yet. Run one and this card shows which projects have unsaved or unpushed work."}
          </p>
          {scanAgain}
        </div>
      ) : (
        <div className="space-y-2">
          <p className="text-[13px]">
            {work.needs_attention > 0
              ? `${work.needs_attention} of ${work.repositories} projects have unsaved or unpushed work.`
              : work.unchecked === 0
                ? `All ${work.repositories} projects are clean and pushed.`
                : `No unsaved or unpushed work found in the ${work.repositories - work.unchecked} projects that could be read.`}
            {work.unchecked > 0 ? ` ${work.unchecked} could not be checked.` : ""}
            {work.partial ? " This scan was incomplete." : ""}
          </p>
          {work.repos.length > 0 && (
            <ul className="space-y-1">
              {work.repos.map((r, i) => (
                <li key={`${i}-${r.name}`} className="text-[13px]">
                  <span className="font-medium">{r.name}</span>
                  {r.branch ? <span className="text-muted"> on {r.branch}</span> : null}
                  <span className="text-muted"> · {repoWork(r)}</span>
                </li>
              ))}
              {work.needs_attention > work.repos.length && (
                <li className="text-[12px] text-muted">and {work.needs_attention - work.repos.length} more</li>
              )}
            </ul>
          )}
          {scanAgain}
        </div>
      )}
    </Card>
  );
}

export function BuildsCard({ section, now }: { section: Section<BuildsData>; now: Date }) {
  const items = section.data?.items ?? [];
  return (
    <Card title="Recent builds" extra={<FreshnessLabel section={section} now={now} />}>
      {!section.data ? (
        <Unavailable section={section} />
      ) : items.length === 0 ? (
        <div className="text-[13px] text-muted">No merges on main yet.</div>
      ) : (
        <Fresh section={section} now={now}>
          <ul className="space-y-1.5">
            {items.map((b) => (
              <li key={b.ref} className="flex items-baseline gap-2 text-[13px]">
                <span className="text-good" aria-hidden="true">●</span>
                <span className="min-w-0 flex-1 truncate">{b.title}</span>
                {b.pr !== null && <span className="font-mono text-[12px] text-muted">#{b.pr}</span>}
                <span className="font-mono text-[12px] text-muted">{b.ref}</span>
              </li>
            ))}
          </ul>
        </Fresh>
      )}
    </Card>
  );
}

// ----------------------------------------------------------------------------- the page

type TodayProps = {
  home: HomeState;
  now: Date;
  briefing: boolean;
  onBrief: () => void;
  onAction: OnAction;
  onRetry: () => void;
};

export function TodayPage({ home, now, briefing, onBrief, onAction, onRetry }: TodayProps) {
  const snap = home.state === "ready" ? home.snap : null;
  const [devWork, setDevWork] = useState<DevWork | null>(null);
  const [devWorkFailed, setDevWorkFailed] = useState(false);
  useEffect(() => {
    let live = true;
    const load = () => {
      void window.chief.devScanLast().then(
        (w) => { if (live) { setDevWork(toDevWork(w)); setDevWorkFailed(false); } },
        () => { if (live) setDevWorkFailed(true); },
      );
    };
    load();
    window.addEventListener("focus", load); // coming back from a scan or another app refreshes it
    return () => { live = false; window.removeEventListener("focus", load); };
  }, []);
  const [guardian, setGuardian] = useState<GuardianView | null>(null);
  useEffect(() => {
    void window.chief.filesGuardian?.().then((g) => { if (g.ok) setGuardian(g); }, () => {});
  }, []);
  return (
    <div className="@container mx-auto max-w-[1280px] space-y-4 p-6">
      <header className="flex flex-wrap items-end gap-3">
        <div className="min-w-0 flex-1">
          <h1 className="text-[22px] font-semibold">{greetingFor(now)}</h1>
          <div className="text-[13px] text-muted">
            {dateLine(now)}
            {snap?.place ? ` · ${snap.place}` : ""}
          </div>
        </div>
        <button
          type="button"
          onClick={onBrief}
          disabled={briefing}
          className="min-h-[44px] rounded-lg bg-accent px-4 text-[13px] font-medium text-on-accent hover:opacity-90 disabled:opacity-50"
        >
          {briefing ? "Building brief…" : "Today's brief"}
        </button>
        <button
          type="button"
          disabled
          aria-describedby="dev-mode-note"
          className="min-h-[44px] rounded-lg border border-line px-4 text-[13px] text-muted disabled:cursor-not-allowed"
        >
          Dev Mode
        </button>
        <span id="dev-mode-note" className="w-full text-right text-[12px] text-muted sm:w-auto">coming with the Mac helper</span>
      </header>

      {home.state === "loading" && <div className="text-[13px] text-muted">Loading today…</div>}
      {home.state === "error" && (
        <div className="flex items-center gap-3 glass-card p-4 text-[13px]">
          <span className="text-muted">{home.text}</span>
          <button type="button" onClick={onRetry} className="text-[13px] font-medium text-accent hover:underline">Retry</button>
        </div>
      )}
      {snap?.stopped && (
        <div className="glass-card border-bad/40 p-3 text-[13px] text-bad">Master Chief is stopped. Nothing refreshes until you resume.</div>
      )}

      {snap && (
        <>
          <NeedsCards section={snap.needs} onAction={onAction} />
          {guardian?.settings.enabled && <GuardianDigest view={guardian} />}
          {/* The bento: tiles of different sizes. One column when narrow, four when the window is wide. */}
          <div className="grid grid-cols-1 gap-4 @2xl:grid-cols-2 @5xl:grid-cols-4" data-bento="today">
            <div className="@5xl:col-span-2"><CalendarCard calendar={snap.calendar} reminders={snap.reminders} now={now} /></div>
            <div className="@5xl:col-span-2"><WeatherCard section={snap.weather} now={now} /></div>
            {snap.commute && <div className="@5xl:col-span-2"><CommuteCard section={snap.commute} now={now} /></div>}
            {snap.mail && snap.mail.data?.enabled !== false && <div className="@5xl:col-span-2"><MailCard section={snap.mail} now={now} /></div>}
            <div className="@5xl:col-span-2"><BuildsCard section={snap.builds} now={now} /></div>
            <div className="@5xl:col-span-2"><MacCard section={snap.mac} history={snap.mac_history} now={now} /></div>
            <div className="@5xl:col-span-2"><DevWorkCard work={devWork} failed={devWorkFailed} now={now} onAction={onAction} /></div>
            <div className="@5xl:col-span-2"><AgentsCard /></div>
          </div>
        </>
      )}
    </div>
  );
}

export function MacPage({ home, now }: { home: HomeState; now: Date }) {
  return (
    <div className="mx-auto max-w-[800px] space-y-4 p-6">
      <h1 className="text-[22px] font-semibold">Mac</h1>
      {home.state === "ready" ? <MacCard section={home.snap.mac} history={home.snap.mac_history} now={now} /> : <div className="text-[13px] text-muted">Loading…</div>}
    </div>
  );
}

export function AgentsPage({ home, now }: { home: HomeState; now: Date }) {
  return (
    <div className="mx-auto max-w-[900px] space-y-4 p-6">
      <h1 className="text-[22px] font-semibold">Agents & builds</h1>
      <section aria-labelledby="task-center-heading">
        <h2 id="task-center-heading" className="mb-3 text-[15px] font-semibold">
          Task center
        </h2>
        <TaskCenter />
      </section>
      {home.state === "ready" ? <BuildsCard section={home.snap.builds} now={now} /> : <div className="text-[13px] text-muted">Loading…</div>}
    </div>
  );
}
