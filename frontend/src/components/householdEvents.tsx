"use client";

// The planned events on Haushalt › Durchspielen (phase 10 §7.25 (h), D362–D368; mockup 33e v25
// frames 19–25): „Geplante Ereignisse“ with the stored levers listed beside the events, the
// picker, the four forms each topped by „Dieses Ereignis allein“, and the event lines of „Was
// das bewirkt“. Every euro shown is the server's (GET /household-events, the preview's `events`,
// POST /household-events/alone) or one the household typed (D269); nothing is summed here.
import { type ReactNode, useEffect, useState } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { eventsText } from "@/i18n/events";
import { ErrorNotice } from "@/lib/ErrorNotice";

import type { PlayModel } from "./householdPlay";
import type { IncomeChange, OneOff, PlannedEvent } from "./householdPlayDraft";
import { decimalInput, toMoneyString } from "./input";
import { Button, Buttons, Card, CardHead, Chip, OneLine, SegSwitch, type Tone, useKitFormat } from "./kit";
import { ALLOCATION_CATEGORY } from "./labels";
import { monthAfter, moneyDifference, monthsBetween } from "./playDraft";

import "./householdEvents.css";

export type HouseholdEvents = components["schemas"]["HouseholdEvents"];
export type EventRow = components["schemas"]["EventRow"];
export type EventPreparation = components["schemas"]["EventPreparation"];
type EventPerson = components["schemas"]["EventPerson"];
type EventAlone = components["schemas"]["EventAlone"];
type AllocationCategory = components["schemas"]["AllocationCategory"];
type Kind = PlannedEvent["kind"];

export const EVENT_TONE: Record<Kind, Tone> = { parental_leave: "eve", purchase: "eva", pay_change: "evg", new_cost: "evk" };
export const EVENT_ICON: Record<Kind, string> = { parental_leave: "E", purchase: "A", pay_change: "G", new_cost: "K" };
const KIND_SLUG: Record<Kind, string> = { parental_leave: "elternzeit", purchase: "anschaffung", pay_change: "gehalt", new_cost: "kosten" };
const SLUG_KIND: Record<string, Kind> = Object.fromEntries(Object.entries(KIND_SLUG).map(([kind, slug]) => [slug, kind as Kind]));

/** The panel ids under Durchspielen's detail kind: the picker, a new event of a kind, a saved
 * event by its place, and a stored parental-leave income change planned as a leave. */
export const EVENT_PANEL = "ereignis";
const newPanel = (kind: Kind) => `${EVENT_PANEL}-neu-${KIND_SLUG[kind]}`;
const editPanel = (index: number) => `${EVENT_PANEL}-${index}`;
const fromIncomePanel = (index: number) => `${EVENT_PANEL}-aus-${index}`;

/** "2027-03" → „Mär. 2027“. */
export function useMonthYearOf(): (month: string | null | undefined) => string {
  const kf = useKitFormat();
  return (month) => (month ? `${kf.shortMonth(month)} ${month.slice(0, 4)}` : "–");
}

/** GET /household-events, read again when `again` moves; null while it loads or when it fails. */
export function useHouseholdEvents(again: unknown, enabled = true): HouseholdEvents | null {
  const [state, setState] = useState<{ of: unknown; view: HouseholdEvents | null } | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    ok(api.GET("/api/household-events")).then(
      (view) => !cancelled && setState({ of: again, view }),
      () => !cancelled && setState({ of: again, view: null }),
    );
    return () => {
      cancelled = true;
    };
  }, [again, enabled]);
  return state && state.of === again ? state.view : null;
}

/** An event's name: „Elternzeit Person B“, „Küche“, „Gehalt Person A“, „Kinderbetreuung“. */
export function useEventName(): (event: PlannedEvent, names: Record<string, string>) => string {
  const t = useT(eventsText);
  return (event, names) => {
    const who = event.owner_id ? names[event.owner_id] : undefined;
    switch (event.kind) {
      case "parental_leave":
        return who ? t.leaveOf(who) : t.leave;
      case "purchase":
        return event.label ?? t.purchase;
      case "pay_change":
        return who ? t.payOf(who) : t.payHousehold;
      default:
        return event.code ? (ALLOCATION_CATEGORY[event.code as AllocationCategory] ?? event.code) : t.newCost;
    }
  };
}

export function namesOf(people: EventPerson[] | null | undefined): Record<string, string> {
  return Object.fromEntries((people ?? []).map((p) => [p.owner_id, p.name]));
}

/** An event's sub-line and figure in a row (33e frame 19). */
/** „Jan.–Nov. 2027“ within one year, „Sep. 2027–Feb. 2028“ across two. */
export function useSpanOf(): (from: string, to: string | null | undefined) => string {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const my = useMonthYearOf();
  return (from, to) =>
    to == null ? my(from) : from.slice(0, 4) === to.slice(0, 4) ? t.span(kf.shortMonth(from), my(to)) : t.span(my(from), my(to));
}

export function useEventLine(): (event: PlannedEvent, row: EventRow | undefined) => { sub: string; figure: string } {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const my = useMonthYearOf();
  const spanOf = useSpanOf();
  return (event, row) => {
    switch (event.kind) {
      case "parental_leave":
        return {
          sub: `${spanOf(event.from_month, event.to_month)} · ${t.monthly}`,
          figure: row?.monthly != null ? kf.signedEuro(row.monthly) : "…",
        };
      case "purchase": {
        const from = event.paid_from === "reserve" ? t.fromReserve : event.paid_from === "investments" ? t.fromInvestments : t.preparedBefore;
        return { sub: `${my(event.from_month)} · ${from}`, figure: kf.euro(event.amount) };
      }
      case "pay_change":
        return { sub: `${t.fromMonth(my(event.from_month))} · ${t.monthly}`, figure: kf.signedEuro(event.monthly_net) };
      default:
        return { sub: `${t.fromMonth(my(event.from_month))} · ${t.monthly}`, figure: kf.euro(event.amount) };
    }
  };
}

export function EventIcon({ kind }: { kind: Kind }) {
  return (
    <span className={`ev-ic k-tone-${EVENT_TONE[kind]}`} aria-hidden="true">
      {EVENT_ICON[kind]}
    </span>
  );
}

// --- Durchspielen: the card ------------------------------------------------------------------

/** The events in the order of their month (the mockup's list), each with its index in the
 * draft, which names its panel and its row in the server's answer. */
export function byMonth(events: PlannedEvent[]): { event: PlannedEvent; index: number }[] {
  return events.map((event, index) => ({ event, index })).sort((a, b) => a.event.from_month.localeCompare(b.event.from_month) || a.index - b.index);
}

/** The draft's events: as typed, else as saved. */
export function draftEvents(model: PlayModel): PlannedEvent[] {
  return model.draft.events ?? model.start.savedEvents;
}

/** The server's rows for the draft (the preview's `events`, else GET /household-events). */
function eventRows(model: PlayModel): EventRow[] {
  return model.shown.answer?.events?.events ?? (model.draft.events ? [] : (model.events?.events ?? []));
}

/** „Geplante Ereignisse“ (frames 19 and 25): each event a row opening its form, the stored
 * levers listed as rows of their own (§7.25 (a)), „+ Ereignis hinzufügen ›“. */
export function EventsCard({ model }: { model: PlayModel }) {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const my = useMonthYearOf();
  const name = useEventName();
  const line = useEventLine();
  const events = draftEvents(model);
  const rows = eventRows(model);
  const spanOf = useSpanOf();
  const names = namesOf(model.events?.people);
  const income: IncomeChange[] = model.draft.income ?? model.start.savedIncome;
  const oneOffs: OneOff[] = (model.draft.oneOffs ?? model.start.savedOneOffs).filter((o) => !String(o.source ?? "").startsWith("return_estimate"));
  const spending = model.plan.levers?.spending_changes ?? [];
  const count = events.length + income.length + oneOffs.length + spending.length;
  return (
    <Card variant="top" tone="accent" label={t.title} className="ev-card">
      <CardHead icon="E" aside={<b>{count}</b>}>
        {t.title}
      </CardHead>
      <div className="ev-rs" data-testid="event-rows">
        {byMonth(events).map(({ event, index }) => {
          const { sub, figure } = line(event, rows[index]);
          return (
            <a key={`e${index}`} {...model.detail.linkProps(editPanel(index))} className="ev-r" data-testid="event-row">
              <EventIcon kind={event.kind} />
              <span className="n">
                {name(event, names)}
                <span className="m">{sub}</span>
              </span>
              <b className={model.shown.pending ? "play-pending" : undefined}>{figure}</b>
              <span className="ar" aria-hidden="true">
                ›
              </span>
            </a>
          );
        })}
        {income.map((change, index) => {
          const leave = change.note_code === "parental_leave";
          const span = change.to_month ? spanOf(change.from_month, change.to_month) : t.fromMonth(my(change.from_month));
          return (
            <a
              key={`i${index}`}
              {...model.detail.linkProps(leave ? fromIncomePanel(index) : "einkommen")}
              className="ev-r"
              data-testid="legacy-row"
            >
              <EventIcon kind={leave ? "parental_leave" : "pay_change"} />
              <span className="n">
                {leave ? t.legacyLeave : t.legacyIncome}
                <span className="m">
                  {span} · {t.legacyNote}
                </span>
              </span>
              <b>{kf.signedEuro(change.monthly_net)}</b>
              <span className="ar" aria-hidden="true">
                ›
              </span>
            </a>
          );
        })}
        {oneOffs.map((oneOff, index) => (
          <a key={`o${index}`} {...model.detail.linkProps("einmalig")} className="ev-r" data-testid="legacy-row">
            <EventIcon kind="purchase" />
            <span className="n">
              {oneOff.label ? t.legacyOneOff(oneOff.label) : t.legacyOneOffBare}
              <span className="m">
                {my(oneOff.month)} · {t.legacyNote}
              </span>
            </span>
            <b>{kf.signedEuro(oneOff.amount)}</b>
            <span className="ar" aria-hidden="true">
              ›
            </span>
          </a>
        ))}
        {spending.map((change, index) => (
          <div key={`s${index}`} className="ev-r na" data-testid="legacy-row">
            <EventIcon kind="new_cost" />
            <span className="n">
              {t.legacySpending}: {ALLOCATION_CATEGORY[change.code as AllocationCategory] ?? change.code}
              <span className="m">
                {t.fromMonth(my(change.from_month))} · {t.legacyNote}
              </span>
            </span>
            <b>{change.monthly != null ? kf.euro(change.monthly) : change.percent != null ? `${change.percent} %` : ""}</b>
          </div>
        ))}
      </div>
      <a {...model.detail.linkProps(EVENT_PANEL)} className="ev-add">
        <span>{t.add}</span>
        <span aria-hidden="true">›</span>
      </a>
    </Card>
  );
}

/** The lines „Was das bewirkt“ gains (frame 25): per prepared event what is set aside now or a
 * month, what the reserve pays or is missing, and the saving a month once every event started. */
export function EventEffectRows({ model }: { model: PlayModel }) {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const my = useMonthYearOf();
  const name = useEventName();
  const view = model.shown.answer?.events;
  if (!view || !model.draft.events) return null;
  const names = namesOf(view.people);
  const events = draftEvents(model);
  const rows: { key: string; label: string; sub: string; figure: string }[] = [];
  for (const row of (view.events ?? [])) {
    const prep = row.preparation;
    const event = events[row.index];
    if (!prep || !event) continue;
    const label = event.kind === "parental_leave" ? t.theLeave : name(event, names);
    if (Number(prep.from_above) > 0) rows.push({ key: `a${row.index}`, label: t.effectSetAsideNow, sub: t.effectFor(label), figure: kf.euro(prep.from_above) });
    if (prep.monthly != null && Number(prep.saved) > 0) {
      const last = (prep.saves ?? []).at(-1)?.month;
      rows.push({ key: `s${row.index}`, label: t.effectSave(name(event, names)), sub: t.effectSaveSub(my(last)), figure: kf.euro(prep.monthly) });
    }
    if (Number(prep.from_reserve) > 0) rows.push({ key: `r${row.index}`, label: t.effectFromReserve, sub: t.effectFor(label), figure: kf.euro(prep.from_reserve) });
    if (Number(prep.missing) > 0) rows.push({ key: `m${row.index}`, label: t.effectMissing, sub: t.effectFor(label), figure: kf.euro(prep.missing) });
  }
  if (view.saving_after && view.saving_now != null) {
    rows.push({
      key: "after",
      label: t.effectSavedFrom(my(view.saving_after.month)),
      sub: t.effectToday(kf.euro(view.saving_now)),
      figure: kf.euro(view.saving_after.amount),
    });
  }
  return (
    <>
      {rows.map((item) => (
        <div key={item.key} className="k-row play-effect" data-effect={`event-${item.key}`}>
          <span className="k-label">
            <span>
              {item.label}
              <span className="k-sub">{item.sub}</span>
            </span>
          </span>
          <span className={`k-fig${model.shown.pending ? " play-pending" : ""}`}>{item.figure}</span>
          <span />
        </div>
      ))}
    </>
  );
}

// --- Durchspielen: the panels ----------------------------------------------------------------

/** The title of an event panel, null for an id that is none. */
export function useEventPanelTitle(): (id: string, model: PlayModel) => string | null {
  const t = useT(eventsText);
  return (id, model) => {
    const opened = openedEvent(id, model);
    if (opened === null) return null;
    if (opened === "picker") return t.pickerTitle;
    return { parental_leave: t.leave, purchase: t.purchase, pay_change: t.payChange, new_cost: t.newCost }[opened.event.kind];
  };
}

type Opened = "picker" | { event: PlannedEvent; index: number | null; incomeIndex: number | null };

function openedEvent(id: string, model: PlayModel): Opened | null {
  if (id === EVENT_PANEL) return "picker";
  if (!id.startsWith(`${EVENT_PANEL}-`)) return null;
  const rest = id.slice(EVENT_PANEL.length + 1);
  if (rest.startsWith("neu-")) {
    const kind = SLUG_KIND[rest.slice(4)];
    return kind ? { event: blankEvent(kind, model), index: null, incomeIndex: null } : null;
  }
  if (rest.startsWith("aus-")) {
    const index = Number(rest.slice(4));
    const change = (model.draft.income ?? model.start.savedIncome)[index];
    if (!change || change.note_code !== "parental_leave") return null;
    return { event: leaveFromIncome(change, model), index: null, incomeIndex: index };
  }
  const index = Number(rest);
  const event = Number.isInteger(index) ? draftEvents(model)[index] : undefined;
  return event ? { event, index, incomeIndex: null } : null;
}

const plus = (month: string, n: number) => {
  let m = month;
  for (let i = 0; i < n; i += 1) m = monthAfter(m);
  return m;
};

function firstPerson(model: PlayModel): EventPerson | undefined {
  const people = model.events?.people ?? [];
  return people.find((p) => p.net_monthly != null) ?? people[0];
}

function blankEvent(kind: Kind, model: PlayModel): PlannedEvent {
  const first = model.firstMonth;
  const person = firstPerson(model);
  switch (kind) {
    case "parental_leave": {
      const from = plus(first, 2);
      return {
        kind,
        owner_id: person?.owner_id ?? null,
        from_month: from,
        to_month: plus(from, 11),
        lost_net: person?.net_monthly ?? null,
        elterngeld: person?.elterngeld ?? null,
        kindergeld: model.events?.kindergeld ?? null,
        kindergeld_from: model.events?.kindergeld ? from : null,
      };
    }
    case "purchase":
      return { kind, label: null, from_month: plus(first, 5), amount: null, paid_from: "prepare" };
    case "pay_change":
      return { kind, owner_id: person?.owner_id ?? null, from_month: plus(first, 1), monthly_net: null };
    default:
      return { kind, code: "hh_childcare", from_month: plus(first, 1), amount: null };
  }
}

/** §7.25 (a): a stored income change noted as a parental leave, as the leave form starts it
 * („Als Elternzeit planen“): its months. §7.46 (1), D628: „Nettogehalt fällt weg“ is the person's
 * net pay as the app knows it (the payslip's, else the wage certificate's, as a fresh leave
 * starts) and Elterngeld the app's proposal, never the change's amount, which has the Elterngeld
 * netted in already (taking it counted the Elterngeld twice); no net pay known: typed. */
function leaveFromIncome(change: IncomeChange, model: PlayModel): PlannedEvent {
  const person = firstPerson(model);
  return {
    kind: "parental_leave",
    owner_id: person?.owner_id ?? null,
    from_month: change.from_month,
    to_month: change.to_month ?? plus(change.from_month, 11),
    lost_net: person?.net_monthly ?? null,
    elterngeld: person?.elterngeld ?? null,
    kindergeld: null,
    kindergeld_from: null,
  };
}

/** The picker (frame 20) or a form (frames 21–24), with „Dieses Ereignis allein“. */
export function EventPanelBody({ id, model }: { id: string; model: PlayModel }) {
  const opened = openedEvent(id, model);
  if (opened === null) return null;
  if (opened === "picker") return <EventPicker model={model} />;
  return <EventForm key={id} model={model} {...opened} />;
}

function EventPicker({ model }: { model: PlayModel }) {
  const t = useT(eventsText);
  const kinds: [Kind, string, string][] = [
    ["parental_leave", t.leave, t.leaveLine],
    ["purchase", t.purchase, t.purchaseLine],
    ["pay_change", t.payChange, t.payChangeLine],
    ["new_cost", t.newCost, t.newCostLine],
  ];
  return (
    <>
      <p className="k-one">{t.pickerQuestion}</p>
      <div className="ev-grid">
        {kinds.map(([kind, title, line]) => (
          <Card key={kind} variant="top" tone={EVENT_TONE[kind]} link={model.detail.linkProps(newPanel(kind))}>
            <CardHead icon={EVENT_ICON[kind]} more>
              {title}
            </CardHead>
            <OneLine>{line}</OneLine>
          </Card>
        ))}
      </div>
    </>
  );
}

/** A money field: the text as typed, the value only when it reads as an amount (≥ 0). */
function MoneyInput({
  label,
  value,
  onChange,
  small,
  signed,
}: {
  label: string;
  value: string | null | undefined;
  onChange: (value: string | null) => void;
  small?: ReactNode;
  signed?: boolean;
}) {
  const [text, setText] = useState(value ? decimalInput(value).replace(/,00$/, "") : "");
  const [bad, setBad] = useState(false);
  return (
    <span className="ev-in" aria-invalid={bad || undefined}>
      <input
        type="text"
        inputMode="decimal"
        aria-label={label}
        value={text}
        onChange={(event) => {
          const next = event.target.value;
          setText(next);
          if (next.trim() === "") {
            setBad(false);
            onChange(null);
            return;
          }
          const parsed = toMoneyString(next);
          const wrong = !parsed.ok || (!signed && parsed.value.startsWith("-"));
          setBad(wrong);
          if (parsed.ok && !wrong) onChange(parsed.value);
        }}
      />
      <small>{small ?? "€"}</small>
    </span>
  );
}

function MonthSelect({ label, value, months, onChange }: { label: string; value: string; months: string[]; onChange: (month: string) => void }) {
  const my = useMonthYearOf();
  const options = months.includes(value) ? months : [value, ...months];
  return (
    <span className="ev-in">
      <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)}>
        {options.map((m) => (
          <option key={m} value={m}>
            {my(m)}
          </option>
        ))}
      </select>
    </span>
  );
}

const positive = (value: string | null | undefined) => value != null && Number(value) > 0;

/** Whether the server would take the event (the shape PlannedEvent checks). */
function complete(event: PlannedEvent): boolean {
  switch (event.kind) {
    case "parental_leave":
      return event.to_month != null && event.to_month >= event.from_month && event.lost_net != null && (event.kindergeld == null) === (event.kindergeld_from == null);
    case "purchase":
      return positive(event.amount);
    case "pay_change":
      return event.monthly_net != null && Number(event.monthly_net) !== 0;
    default:
      return event.code != null && positive(event.amount);
  }
}

/** Leaves out the fields a kind does not use and the empty Kindergeld. */
function cleaned(event: PlannedEvent): PlannedEvent {
  const out = Object.fromEntries(Object.entries(event).filter(([, v]) => v !== null && v !== undefined && v !== "")) as PlannedEvent;
  return out;
}

/** POST /household-events/alone for the form's event, 300 ms after the last keystroke. */
function useAlone(event: PlannedEvent | null): { answer: EventAlone | null; error: unknown; pending: boolean } {
  const key = event ? JSON.stringify(event) : null;
  const [state, setState] = useState<{ key: string; answer: EventAlone | null; error: unknown } | null>(null);
  useEffect(() => {
    if (key === null) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      ok(api.POST("/api/household-events/alone", { body: { event: JSON.parse(key) as PlannedEvent } })).then(
        (answer) => !cancelled && setState({ key, answer, error: null }),
        (error: unknown) => !cancelled && setState({ key, answer: null, error }),
      );
    }, 300);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [key]);
  const current = state && state.key === key ? state : null;
  return { answer: current?.answer ?? null, error: current?.error ?? null, pending: key !== null && current === null };
}

/** The headline of an event's own effect (frames 21–24). */
export function usePrepLine(): (event: PlannedEvent, prep: EventPreparation | null | undefined) => string {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const my = useMonthYearOf();
  return (event, prep) => {
    if (prep) {
      if (prep.monthly != null && Number(prep.saved) > 0) return t.saveMonthly(kf.euro(prep.monthly), my((prep.saves ?? []).at(-1)?.month));
      if (Number(prep.from_above) > 0) return t.setAsideNow(kf.euro(prep.from_above));
      if (Number(prep.from_reserve) > 0) return t.fromTheReserve(kf.euro(prep.from_reserve));
      if (Number(prep.missing) > 0) return t.missingUpTo(kf.euro(prep.missing));
    }
    switch (event.kind) {
      case "pay_change":
        return t.changePerMonth(kf.signedEuro(event.monthly_net), my(event.from_month));
      case "new_cost":
        return t.morePerMonth(kf.euro(event.amount), my(event.from_month));
      case "purchase":
        return t.onceIn(kf.euro(event.amount), my(event.from_month));
      default:
        return "";
    }
  };
}

function AloneCard({ event, alone }: { event: PlannedEvent | null; alone: ReturnType<typeof useAlone> }) {
  const t = useT(eventsText);
  const my = useMonthYearOf();
  const prepLine = usePrepLine();
  const { answer, error, pending } = alone;
  const later = answer?.months_later ?? null;
  const tone: Tone = later != null && later < 0 ? "up" : "warn";
  return (
    <Card variant="top" tone={tone} label={t.alone} className="k-maincard ev-alone">
      <CardHead icon="G">{t.alone}</CardHead>
      <span className={`k-xl${pending ? " play-pending" : ""}`} data-testid="alone-month">
        {answer ? (answer.month ? my(answer.month) : answer.without ? t.notReached : "–") : "…"}
      </span>
      {later != null ? (
        <span className="k-chips k-main-chips">
          <Chip tone={tone}>{later > 0 ? t.later(later) : later < 0 ? t.earlier(-later) : t.same}</Chip>
        </span>
      ) : null}
      {answer && event ? <span className="k-one">{prepLine(event, answer.row.preparation)}</span> : null}
      {error != null ? <ErrorNotice error={error} /> : null}
    </Card>
  );
}

function EventForm({ model, event: start, index, incomeIndex }: { model: PlayModel; event: PlannedEvent; index: number | null; incomeIndex: number | null }) {
  const t = useT(eventsText);
  const kf = useKitFormat();
  const my = useMonthYearOf();
  const [event, setEvent] = useState<PlannedEvent>(start);
  const [payMode, setPayMode] = useState<"net" | "delta">("delta");
  const [newNet, setNewNet] = useState<string | null>(null);
  const people = model.events?.people ?? [];
  const months = model.futureMonths;
  const set = (patch: Partial<PlannedEvent>) => setEvent((previous) => ({ ...previous, ...patch }));
  const person = people.find((p) => p.owner_id === event.owner_id) ?? null;
  // A leave started without an Elterngeld (no net pay known) takes the app's proposal for the
  // typed net pay until the household types its own (principle 7: proposed, then confirmed);
  // the proposal is the server's, remembered from the last „Dieses Ereignis allein“ answer.
  const [egTyped, setEgTyped] = useState(false);
  const [proposedEg, setProposedEg] = useState<string | null>(null);
  const egAuto = event.kind === "parental_leave" && !egTyped && start.elterngeld == null;
  const effective = egAuto ? { ...event, elterngeld: proposedEg } : event;
  const ready = complete(effective) ? cleaned(effective) : null;
  // one POST /household-events/alone per typed state: the card and the leave's proposals
  const alone = useAlone(ready);
  const proposals = alone.answer?.row.proposals ?? null;
  // the stored income change „Als Elternzeit planen“ replaces (§7.46 (1), D628)
  const replaced = incomeIndex !== null ? ((model.draft.income ?? model.start.savedIncome)[incomeIndex] ?? null) : null;
  const seenEg = proposals?.elterngeld ?? null;
  if (egAuto && seenEg != null && seenEg !== proposedEg) setProposedEg(seenEg);

  const save = () => {
    if (!ready) return;
    const events = [...draftEvents(model)];
    if (index === null) events.push(ready);
    else events[index] = ready;
    model.play.set((draft) => {
      const next = { ...draft, events };
      if (incomeIndex !== null) {
        const income = [...(draft.income ?? model.start.savedIncome)];
        income.splice(incomeIndex, 1);
        next.income = income;
      }
      return next;
    });
    model.detail.close();
  };
  const remove = () => {
    if (index !== null) model.play.set((draft) => ({ ...draft, events: draftEvents(model).filter((_, i) => i !== index) }));
    model.detail.close();
  };

  const who =
    people.length > 0 ? (
      <>
        <p className="fl">
          <span>{t.who}</span>
        </p>
        <SegSwitch
          label={t.who}
          options={people.map((p) => ({ value: p.owner_id, label: p.name }))}
          value={event.owner_id ?? null}
          onChange={(owner) => {
            const next = people.find((p) => p.owner_id === owner);
            if (event.kind === "parental_leave") set({ owner_id: owner, lost_net: next?.net_monthly ?? event.lost_net, elterngeld: next?.elterngeld ?? event.elterngeld });
            else set({ owner_id: owner });
          }}
        />
      </>
    ) : null;
  const proposalTag = (value: string | null | undefined, proposed: string | null | undefined) =>
    proposed != null && value != null && Number(value) === Number(proposed) ? <span className="ev-prop">{t.proposal}</span> : null;

  let fields: ReactNode;
  switch (event.kind) {
    case "parental_leave":
      fields = (
        <>
          {who}
          <div className="ev-2">
            <div>
              <p className="fl">
                <span>{t.from}</span>
              </p>
              <MonthSelect
                label={t.from}
                value={event.from_month}
                months={months}
                onChange={(m) =>
                  // Kindergeld's start follows the leave's until the household picks its own;
                  // an end before the new start moves to the start's eleventh month after.
                  set({
                    from_month: m,
                    ...(event.kindergeld_from === event.from_month ? { kindergeld_from: m } : {}),
                    ...(event.to_month != null && event.to_month < m ? { to_month: plus(m, 11) } : {}),
                  })
                }
              />
            </div>
            <div>
              <p className="fl">
                <span>{t.to}</span>
              </p>
              <MonthSelect label={t.to} value={event.to_month ?? event.from_month} months={months} onChange={(m) => set({ to_month: m })} />
            </div>
          </div>
          <p className="fl">
            <span>{t.lostNet}</span>
            {proposalTag(event.lost_net, proposals?.lost_net ?? person?.net_monthly)}
          </p>
          <MoneyInput key={`lost-${event.owner_id}`} label={t.lostNet} value={event.lost_net} onChange={(v) => set({ lost_net: v })} small={t.monthly} />
          <p className="fl">
            <span>{t.elterngeld}</span>
            {proposalTag(effective.elterngeld, proposals?.elterngeld ?? person?.elterngeld)}
          </p>
          <MoneyInput
            key={`eg-${event.owner_id}-${proposedEg ?? ""}`}
            label={t.elterngeld}
            value={effective.elterngeld}
            onChange={(v) => {
              setEgTyped(true);
              set({ elterngeld: v });
            }}
            small={t.monthly}
          />
          <p className="fl">
            <span>{t.kindergeldFrom}</span>
            {proposalTag(event.kindergeld, proposals?.kindergeld ?? model.events?.kindergeld)}
          </p>
          <div className="ev-2">
            <MonthSelect label={t.kindergeldFrom} value={event.kindergeld_from ?? event.from_month} months={months} onChange={(m) => set({ kindergeld_from: m })} />
            <MoneyInput
              label={t.kindergeldAmount}
              value={event.kindergeld}
              onChange={(v) => set({ kindergeld: v, kindergeld_from: v ? (event.kindergeld_from ?? event.from_month) : null })}
              small={t.monthly}
            />
          </div>
          {person?.net_month ? (
            <p className="ev-hint">{person.net_source === "payslip" ? t.netSourcePayslip(my(person.net_month)) : t.netSourceCertificate(my(person.net_month))}</p>
          ) : null}
          <p className="ev-hint">{t.proposalNote}</p>
          {incomeIndex !== null ? <p className="ev-hint">{t.asLeaveNote}</p> : null}
          {replaced ? (
            // §7.46 (1), D628: the leave's monthly effect (the server's) beside the old row's
            <p className="ev-hint" data-testid="leave-compare">
              {t.leaveCompare(alone.answer?.row.monthly != null ? kf.signedEuro(alone.answer.row.monthly) : "…", kf.signedEuro(replaced.monthly_net))}
            </p>
          ) : null}
        </>
      );
      break;
    case "purchase":
      fields = (
        <>
          <p className="fl">
            <span>{t.name}</span>
          </p>
          <span className="ev-in">
            <input type="text" aria-label={t.name} maxLength={80} value={event.label ?? ""} onChange={(e) => set({ label: e.target.value.trim() === "" ? null : e.target.value })} />
          </span>
          <p className="fl">
            <span>{t.monthField}</span>
          </p>
          <MonthSelect label={t.monthField} value={event.from_month} months={months} onChange={(m) => set({ from_month: m })} />
          <p className="fl">
            <span>{t.amount}</span>
          </p>
          <MoneyInput label={t.amount} value={event.amount} onChange={(v) => set({ amount: v })} />
          <p className="fl">
            <span>{t.paidFrom}</span>
          </p>
          <SegSwitch
            label={t.paidFrom}
            options={[
              { value: "prepare", label: t.prepare },
              { value: "reserve", label: t.reserve },
              { value: "investments", label: t.investments },
            ]}
            value={event.paid_from ?? "prepare"}
            onChange={(v) => set({ paid_from: v })}
          />
        </>
      );
      break;
    case "pay_change":
      fields = (
        <>
          {who}
          <p className="fl">
            <span>{t.fromMonthField}</span>
          </p>
          <MonthSelect label={t.fromMonthField} value={event.from_month} months={months} onChange={(m) => set({ from_month: m })} />
          {person?.net_monthly != null ? (
            <>
              <p className="fl">
                <span>{t.payKind}</span>
              </p>
              <SegSwitch
                label={t.payKind}
                options={[
                  { value: "net", label: t.newNet },
                  { value: "delta", label: t.plusMinus },
                ]}
                value={payMode}
                onChange={setPayMode}
              />
            </>
          ) : null}
          {payMode === "net" && person?.net_monthly != null ? (
            <>
              <p className="fl">
                <span>{t.newNetField}</span>
              </p>
              <MoneyInput
                key="net"
                label={t.newNetField}
                value={newNet}
                small={t.todayNet(kf.euro(person.net_monthly))}
                onChange={(v) => {
                  setNewNet(v);
                  // the change a month the event stores: the typed new net less the server's net
                  // pay, as the income row nets a typed income against the mean (playDraft)
                  set({ monthly_net: v == null ? null : moneyDifference(v, person.net_monthly!) });
                }}
              />
            </>
          ) : (
            <>
              <p className="fl">
                <span>{t.changeField}</span>
              </p>
              <MoneyInput key="delta" label={t.changeField} value={event.monthly_net} signed onChange={(v) => set({ monthly_net: v })} small={t.monthly} />
            </>
          )}
          <p className="ev-hint">{t.noEnd}</p>
        </>
      );
      break;
    default:
      fields = (
        <>
          <p className="fl">
            <span>{t.category}</span>
          </p>
          <span className="ev-in">
            <select aria-label={t.category} value={event.code ?? ""} onChange={(e) => set({ code: e.target.value as AllocationCategory })}>
              {costCodes(model, event.code).map((code) => (
                <option key={code} value={code}>
                  {model.nameOf(code)}
                </option>
              ))}
            </select>
          </span>
          <p className="fl">
            <span>{t.fromMonthField}</span>
          </p>
          <MonthSelect label={t.fromMonthField} value={event.from_month} months={months} onChange={(m) => set({ from_month: m })} />
          <p className="fl">
            <span>{t.perMonth}</span>
          </p>
          <MoneyInput label={t.perMonth} value={event.amount} onChange={(v) => set({ amount: v })} />
          <p className="ev-hint">{t.noEnd}</p>
        </>
      );
  }
  return (
    <>
      <AloneCard event={ready} alone={alone} />
      <Card className="ev-f" label={t.title}>
        {fields}
      </Card>
      {!ready ? <p className="ev-hint">{t.invalid}</p> : null}
      <Buttons>
        <Button onClick={save} disabled={!ready}>
          {incomeIndex !== null ? t.asLeave : t.saveEvent}
        </Button>
        {index !== null ? (
          <Button secondary onClick={remove}>
            {t.remove}
          </Button>
        ) : null}
      </Buttons>
    </>
  );
}

/** The spending categories a new cost may name: the budget's, the chosen one kept. */
function costCodes(model: PlayModel, chosen: string | null | undefined): string[] {
  const codes = (model.fixed?.proposal?.categories ?? []).map((c) => c.key as string);
  if (!codes.includes("hh_childcare")) codes.unshift("hh_childcare");
  if (chosen && !codes.includes(chosen)) codes.unshift(chosen);
  return codes;
}

/** How many months from the newest closed month to `month` (Ziel's „Start in … Monaten“). */
export function monthsFrom(newest: string | null | undefined, month: string): number {
  return newest ? monthsBetween(newest, month) : 0;
}
