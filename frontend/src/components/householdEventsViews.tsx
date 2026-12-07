"use client";

// The planned events outside Durchspielen (phase 10 §7.25 (h); mockup 33c v18 frames 28–30,
// 33d v6 frames 14–15): Ziel's timeline, „So bereitet ihr euch vor“ and „Geld über der
// Reserve“ with its months, Reserve's money set aside beside the reserve, and Monat's month
// inside an event as the plan has it. Every euro is GET /household-events' (D269).
import { type ReactNode, useState } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { eventsText } from "@/i18n/events";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { HOUSEHOLD_GOAL } from "@/lib/planningRoutes";

import {
  EVENT_ICON,
  EVENT_TONE,
  type EventRow,
  type HouseholdEvents,
  monthsFrom,
  namesOf,
  useEventName,
  useMonthYearOf,
  useSpanOf,
} from "./householdEvents";
import type { PlannedEvent } from "./householdPlayDraft";
import { Bar, Button, Buttons, Calc, Card, CardHead, Chip, MainCard, OneLine, PanelStep, SegSwitch, type Tone, useKitFormat } from "./kit";
import { barFill } from "./reserveView";
import { usePlanFormat } from "./planFormat";

import "./householdEvents.css";

type EventMonth = components["schemas"]["EventMonth"];

/** The panel ids on Ziel (detail kind `ziel`). */
export const EVENT_ZIEL_IDS = { prepare: "vorbereiten", above: "ueber-reserve" } as const;

const MONTH_TAB = "/household?monat=";

const prepared = (row: EventRow) => row.preparation != null;
/** The answer's rows in the order of their month, as the card on Durchspielen lists them. */
const inMonthOrder = (view: HouseholdEvents) =>
  [...(view.events ?? [])].sort((a, b) => a.event.from_month.localeCompare(b.event.from_month) || a.index - b.index);
const setAsideOf = (view: HouseholdEvents) => inMonthOrder(view).filter(prepared);

// --- Ziel ------------------------------------------------------------------------------------

/** „Ereignisse ›“ under the goal (frame 28): each event on a line from today to the goal's month,
 * a leave as a bar, the others as dots. Drawn only, no figure. */
export function EventsTimeline({ view, until, link }: { view: HouseholdEvents; until: string | null | undefined; link: { href: string } }) {
  const t = useT(eventsText);
  const my = useMonthYearOf();
  const name = useEventName();
  const names = namesOf(view.people);
  const start = view.newest_closed;
  if (!start || (view.events ?? []).length === 0) return null;
  const events = inMonthOrder(view).map((r) => r.event);
  const last = [until, ...events.map((e) => e.to_month ?? e.from_month)].filter((m): m is string => !!m).sort().at(-1) ?? start;
  const span = Math.max(1, monthsFrom(start, last));
  const x = (month: string) => 10 + (280 * Math.min(span, Math.max(0, monthsFrom(start, month)))) / span;
  return (
    <a {...link} className="ev-tl" data-testid="events-timeline">
      <span className="ev-tlh">
        <span>{t.timeline}</span>
        <span aria-hidden="true">›</span>
      </span>
      <svg viewBox="0 0 300 52" role="img" aria-label={t.timelineAria(my(last))}>
        <rect x="10" y="32" width="280" height="4" rx="2" style={{ fill: "var(--kit-track, var(--kit-border))" }} />
        {events.map((e, i) =>
          e.kind === "parental_leave" && e.to_month ? (
            <rect
              key={`b${i}`}
              x={x(e.from_month)}
              y="14"
              width={Math.max(4, x(e.to_month) - x(e.from_month))}
              height="7"
              rx="3.5"
              className={`k-tone-${EVENT_TONE[e.kind]}`}
              style={{ fill: "var(--k)" }}
            />
          ) : null,
        )}
        <circle cx="10" cy="34" r="4.5" style={{ fill: "var(--kit-surf)", stroke: "var(--kit-text2)", strokeWidth: 2 }} />
        {events.map((e, i) => (
          <circle key={`d${i}`} cx={x(e.from_month)} cy="34" r="5" className={`k-tone-${EVENT_TONE[e.kind]}`} style={{ fill: "var(--k)", stroke: "var(--kit-surf)", strokeWidth: 2 }} />
        ))}
        {until ? <circle cx={x(until)} cy="34" r="6" style={{ fill: "var(--kit-up)", stroke: "var(--kit-surf)", strokeWidth: 2 }} /> : null}
        <text x="10" y="50">
          {t.today}
        </text>
        <text x="290" y="50" textAnchor="end">
          {my(last)}
        </text>
      </svg>
      <span className="ev-lg">
        {events.map((e, i) => (
          <span key={i}>
            <i className={`ev-dot k-tone-${EVENT_TONE[e.kind]}`} />
            {name(e, names)}
          </span>
        ))}
      </span>
    </a>
  );
}

/** ↗ „Geld über der Reserve“ (frame 28): what lies above the target and over how many months the
 * rest is invested; the panel holds the months. */
export function AboveReserveCard({ view, link }: { view: HouseholdEvents; link: { href: string } }) {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const above = view.above;
  if (!above || Number(above.amount) <= 0) return null;
  return (
    <Card variant="top" tone="up" link={link} className="ev-above">
      <CardHead icon="↗" more>
        {t.aboveTitle}
      </CardHead>
      <span className="ev-big" data-testid="above-amount">
        {kf.euro(above.amount)}
      </span>
      <OneLine>{t.aboveLine(above.months)}</OneLine>
    </Card>
  );
}

/** „So bereitet ihr euch vor“ (frame 29): the money set aside now and a month, a card per prepared
 * event (§7.25 (c): saved month by month, at once from above the reserve, the reserve, missing),
 * the others „Ohne Vorsorge“. */
export function PreparePanel({ view, aboveLink }: { view: HouseholdEvents; aboveLink: { href: string } }) {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const my = useMonthYearOf();
  const name = useEventName();
  const names = namesOf(view.people);
  const rows = setAsideOf(view);
  const others = inMonthOrder(view).filter((r) => !prepared(r));
  const monthly = rows.map((r) => r.preparation!).filter((p) => p.monthly != null && Number(p.saved) > 0);
  const lastSave = monthly.flatMap((p) => (p.saves ?? []).map((s) => s.month)).sort().at(-1);
  return (
    <>
      <MainCard
        title={t.prepareTitle}
        number={kf.euro(view.set_aside_now)}
        tone="accent"
        chips={
          <>
            <Chip nb>{t.prepareNow}</Chip>
            {monthly.length > 0 && lastSave ? <Chip nb>{t.prepareMonthly(kf.euro(maxOf(monthly.map((p) => p.monthly!))), my(lastSave))}</Chip> : null}
          </>
        }
      />
      <div className="ev-grid">
        {rows.map((row) => {
          const p = row.preparation!;
          const label = name(row.event, names);
          const atOnce = Number(p.from_above) > 0;
          const saved = Number(p.saved) > 0;
          const big = saved && !atOnce ? t.perMonthAmount(kf.euro(p.monthly)) : kf.euro(saved ? p.need : p.from_above);
          const line = atOnce && saved ? t.partlyEach : atOnce ? t.fromAbove : saved ? t.monthByMonth((p.saves ?? []).length) : "";
          return (
            <Card key={row.index} variant="top" tone={EVENT_TONE[row.event.kind]} label={t.prepareFor(label)}>
              <CardHead icon={EVENT_ICON[row.event.kind]}>{t.prepareFor(label)}</CardHead>
              <span className="ev-big">{big}</span>
              <span className="k-chips">
                <Chip nb>{row.event.kind === "purchase" ? `${label} · ${my(row.event.from_month)}` : t.startsIn(monthsFrom(view.newest_closed, p.start))}</Chip>
                {Number(p.from_reserve) > 0 ? <Chip tone="warn">{t.reserveEmergency(kf.euro(p.from_reserve))}</Chip> : null}
                {Number(p.missing) > 0 ? <Chip tone="down">{t.missingUpTo(kf.euro(p.missing))}</Chip> : null}
              </span>
              {line ? <OneLine>{line}</OneLine> : null}
            </Card>
          );
        })}
        {others.length > 0 ? (
          <Card variant="top" tone="muted" label={t.noPrep}>
            <CardHead icon="·">{t.noPrep}</CardHead>
            <div className="ev-rs">
              {others.map((row) => (
                <div key={row.index} className="ev-r na">
                  <span className={`ev-ic k-tone-${EVENT_TONE[row.event.kind]}`} aria-hidden="true">
                    {EVENT_ICON[row.event.kind]}
                  </span>
                  <span className="n">
                    {name(row.event, names)}
                    <span className="m">{t.fromMonth(my(row.event.from_month))}</span>
                  </span>
                  <b>{row.once != null ? kf.euro(row.once.replace(/^-/, "")) : row.event.kind === "new_cost" ? kf.euro(row.event.amount) : row.monthly != null ? kf.signedEuro(row.monthly) : ""}</b>
                </div>
              ))}
            </div>
            <OneLine>{t.noPrepLine}</OneLine>
          </Card>
        ) : null}
        <Card variant="top" tone="up" link={aboveLink}>
          <CardHead icon="↗" more>
            {t.aboveTitle}
          </CardHead>
          <OneLine>{t.aboveLink}</OneLine>
        </Card>
      </div>
    </>
  );
}

/** The largest of server amounts (one of them, not a sum). */
function maxOf(values: string[]): string {
  return values.reduce((a, b) => (Number(b) > Number(a) ? b : a));
}

const SPREADS = [6, 12, 18, 24] as const;

/** „Geld über der Reserve“ (frame 30): what remains to invest, over 6 / 12 / 18 / 24 months, the
 * plan's part per kind; „Speichern“ writes the months (POST /household-events/invest-months). */
export function AbovePanel({ view, onSaved }: { view: HouseholdEvents; onSaved: () => void }) {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const f = usePlanFormat();
  const my = useMonthYearOf();
  const above = view.above;
  const [months, setMonths] = useState<number>(above?.months ?? 12);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (!above) return null;
  const changed = months !== above.months;
  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      await ok(api.POST("/api/household-events/invest-months", { body: { months } }));
      onSaved();
    } catch (caught) {
      setError(caught);
    } finally {
      setSaving(false);
    }
  };
  const options = SPREADS.includes(above.months as (typeof SPREADS)[number]) ? SPREADS : [...SPREADS, above.months].sort((a, b) => a - b);
  return (
    <>
      <MainCard title={t.aboveTitle} number={kf.euro(above.amount)} tone="up" sub={t.aboveOver(kf.euro(above.target))} />
      <PanelStep title={`1 · ${t.aboveStep1}`}>
        <Calc
          lines={[
            { op: "", label: t.aboveAmount, value: kf.euro(above.amount) },
            ...(Number(above.set_aside) > 0 ? [{ op: "−" as const, label: t.aboveSetAside, value: kf.euro(above.set_aside) }] : []),
            { op: "=", label: t.aboveToInvest, value: kf.euro(above.to_invest) },
          ]}
        />
      </PanelStep>
      <PanelStep title={`2 · ${t.aboveStep2}`}>
        <div className="ev-months">
          <SegSwitch
            label={t.aboveMonthsAria}
            options={options.map((n) => ({ value: String(n), label: String(n) }))}
            value={String(months)}
            onChange={(v) => setMonths(Number(v))}
          />
        </div>
        {!changed ? (
          <Calc
            lines={[
              { op: "carry", label: t.aboveToInvest, value: kf.euro(above.to_invest) },
              { op: "÷", label: t.aboveMonths, value: String(above.months) },
              { op: "=", label: t.abovePerMonth, value: kf.euro(above.per_month) },
            ]}
          />
        ) : null}
      </PanelStep>
      {!changed && Number(above.to_invest) > 0 ? (
        <Card variant="top" tone="cn" label={t.abovePlan}>
          <CardHead icon="P">{t.abovePlan}</CardHead>
          <div className="ev-rs">
            {Object.entries(above.by_class ?? {}).map(([cls, amount]) => (
              <div key={cls} className="ev-r2">
                <span className="n">
                  <i className={`ev-dot k-tone-${cls === "crypto" ? "cw" : "cn"}`} />
                  {cls === "crypto" ? t.aboveCrypto(f.percentValue(above.shares?.[cls as "depot" | "crypto"] ?? "0")) : t.aboveFunds(f.percentValue(above.shares?.[cls as "depot" | "crypto"] ?? "0"))}
                </span>
                <b>{kf.euro(amount)}</b>
              </div>
            ))}
          </div>
          {above.first_month && above.last_month ? (
            <span className="k-chips">
              <Chip nb>{t.aboveEach(my(above.first_month), my(above.last_month))}</Chip>
            </span>
          ) : null}
        </Card>
      ) : null}
      {error != null ? <ErrorNotice error={error} /> : null}
      <Buttons>
        <Button onClick={() => void save()} disabled={!changed || saving}>
          {t.save}
        </Button>
      </Buttons>
    </>
  );
}

// --- Reserve ---------------------------------------------------------------------------------

/** E, „Für Ereignisse zurückgelegt“ (frame 14): the money set aside now, each prepared event with
 * what is set aside of its need; beside the reserve, not in it. */
export function SetAsideCard({ view, link }: { view: HouseholdEvents; link: { href: string } }) {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const my = useMonthYearOf();
  const spanOf = useSpanOf();
  const name = useEventName();
  const names = namesOf(view.people);
  const rows = setAsideOf(view);
  if (rows.length === 0) return null;
  return (
    <Card variant="top" tone="eve" className="ev-setaside">
      <CardHead icon="E" link={link}>
        {t.setAsideTitle}
      </CardHead>
      <span className="ev-big" data-testid="set-aside">
        {kf.euro(view.set_aside_now)}
      </span>
      <OneLine>{t.setAsideLine}</OneLine>
      <div className="ev-ss">
        {rows.map((row) => {
          const p = row.preparation!;
          const full = Number(p.from_above) >= Number(p.need);
          const when = spanOf(row.event.from_month, row.event.to_month);
          const first = (p.saves ?? [])[0]?.month;
          return (
            <div key={row.index} className={`ev-srow k-tone-${EVENT_TONE[row.event.kind]}`}>
              <div className="t">
                <span>{name(row.event, names)}</span>
                <b>{full ? kf.euro(p.from_above) : t.setAsideOf(kf.euro(p.from_above), kf.euro(p.need))}</b>
              </div>
              <div className="ev-bar">
                <i style={{ width: `${Math.round(barFill(p.from_above, p.need) * 100)}%` }} />
              </div>
              <span className="m">
                {when} · {full ? t.fullySet : p.monthly && first ? t.savesFrom(kf.euro(p.monthly), my(first)) : t.missingUpTo(kf.euro(p.missing))}
              </span>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

/** ↗ „Zum Anlegen: …“ (frame 14), onwards to Ziel's panel. */
export function ToInvestCard({ view }: { view: HouseholdEvents }) {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const above = view.above;
  if (!above || Number(above.to_invest) <= 0) return null;
  return (
    <Card variant="top" tone="up" link={{ href: `${HOUSEHOLD_GOAL}#d-ziel-${EVENT_ZIEL_IDS.above}` }} className="reserve-above">
      <CardHead icon="↗" aside={t.toGoal} more>
        {t.toInvestTitle(kf.euro(above.to_invest))}
      </CardHead>
      <OneLine>{t.toInvestLine(above.months)}</OneLine>
    </Card>
  );
}

/** → „Ein Monat in der Elternzeit“ (frame 14), to Monat at the leave's first month. */
export function LeaveMonthCard({ view }: { view: HouseholdEvents }) {
  const t = useT(eventsText);
  const my = useMonthYearOf();
  const month = (view.months ?? []).find((m) => (view.events ?? [])[m.event_index]?.event.kind === "parental_leave");
  if (!month) return null;
  return (
    <Card variant="top" tone="accent" link={{ href: `${MONTH_TAB}${month.month}` }} className="ev-leavemonth">
      <CardHead icon="→" aside={my(month.month)} more>
        {t.leaveMonthTitle}
      </CardHead>
      <OneLine>{t.leaveMonthLine}</OneLine>
    </Card>
  );
}

// --- Monat -----------------------------------------------------------------------------------

/** A month inside a prepared event as the plan has it (frame 15): the income in rows, what the
 * money set aside pays, the saving with the savings plans running, the part of the money above
 * the reserve invested that month. */
export function EventPlanMonth({ view, month }: { view: HouseholdEvents; month: EventMonth }) {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const my = useMonthYearOf();
  const name = useEventName();
  const names = namesOf(view.people);
  const row = (view.events ?? [])[month.event_index];
  const event: PlannedEvent | undefined = row?.event;
  const who = event?.owner_id ? names[event.owner_id] : undefined;
  const label = event ? name(event, names) : "";
  const short = kf.shortMonth(month.month);
  const incomeName = (key: string): ReactNode => {
    switch (key) {
      case "elterngeld":
        return who ? t.elterngeldOf(who) : t.elterngeldBare;
      case "kindergeld":
        return t.kindergeldNew;
      default:
        return t.incomeRest;
    }
  };
  const savingName = (r: components["schemas"]["MonthRow"]): { name: ReactNode; tone: Tone } => {
    if (r.key === "plan") return { name: r.asset_class === "crypto" ? t.inCrypto : t.inFunds, tone: r.asset_class === "crypto" ? "cw" : "cn" };
    if (r.key === "set_aside") {
      const other = r.event_index != null ? (view.events ?? [])[r.event_index]?.event : undefined;
      return { name: t.forEvent(other ? name(other, names) : (r.label ?? "")), tone: other ? EVENT_TONE[other.kind] : "eva" };
    }
    return { name: t.rest, tone: "up" };
  };
  return (
    <div className="stack" data-testid="event-plan-month">
      {/* 33d frame 15: the month's income with its rows in one card (MainCard's markup) */}
      <Card variant="top" tone="up" className="k-maincard">
        <CardHead icon="€">{t.incomeIn(short)}</CardHead>
        <span className="k-xl">{`≈ ${kf.euro(month.income_total)}`}</span>
        <span className="k-chips k-main-chips">
          <Chip neutral>{t.forecast}</Chip>
          {event ? <Chip nb>{event.kind === "parental_leave" ? t.leave : label}</Chip> : null}
        </span>
        <div className="ev-rs">
          {(month.income ?? []).map((r) => (
            <div key={r.key} className="ev-r2">
              <span className="n">{incomeName(r.key)}</span>
              <b>{kf.euro(r.amount)}</b>
            </div>
          ))}
        </div>
      </Card>
      {Number(month.from_aside) > 0 && event ? (
        <Card variant="top" tone={EVENT_TONE[event.kind]} link={{ href: `${HOUSEHOLD_GOAL}#d-ziel-${EVENT_ZIEL_IDS.prepare}` }}>
          <CardHead icon={EVENT_ICON[event.kind]} more>
            {t.fromAside}
          </CardHead>
          <span className="ev-big">{kf.euro(month.from_aside)}</span>
          <OneLine>
            {Number(month.aside_left) > 0 ? t.asideLeft(event.kind === "parental_leave" ? t.leave : label, kf.euro(month.aside_left), my(event.to_month ?? event.from_month)) : t.asideDone(label)}
          </OneLine>
        </Card>
      ) : null}
      <Card variant="top" tone="cn" label={t.savedIn(short)}>
        <CardHead icon="S">{t.savedIn(short)}</CardHead>
        <span className="ev-big">{kf.euro(month.saving_total)}</span>
        <span className="k-chips">{month.emergency ? <Chip tone="warn">{t.plansPaused}</Chip> : <Chip tone="up">{t.plansRun}</Chip>}</span>
        <div className="ev-rs">
          {(month.saving ?? []).map((r, i) => {
            const { name: n, tone } = savingName(r);
            return (
              <div key={i} className="ev-r2">
                <span className="n">
                  <i className={`ev-dot k-tone-${tone}`} />
                  {n}
                </span>
                <b>{kf.euro(r.amount)}</b>
              </div>
            );
          })}
        </div>
      </Card>
      {month.invested_part != null && month.part_number != null && month.parts != null ? (
        <Card variant="top" tone="up" link={{ href: `${HOUSEHOLD_GOAL}#d-ziel-${EVENT_ZIEL_IDS.above}` }}>
          <CardHead icon="↗">{t.fromAbovePart}</CardHead>
          <span className="ev-big">{kf.euro(month.invested_part)}</span>
          <OneLine>{t.partOf(month.part_number, month.parts)}</OneLine>
        </Card>
      ) : null}
    </div>
  );
}

/** The bar's fill for a share of server amounts (drawn only). */
export { Bar };
