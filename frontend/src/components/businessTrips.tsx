"use client";

// Steuern › Anlage N › Dienstreisen (phase-4b.md §16, D403; no mockup, Q-O246). One card in the
// Anlage N tab (title, the owner's deductible sum, one line) opens a side panel: the owner's
// trips, then the trips proposed from the „Dienstreisen“ bookings; a trip opens its form in the
// same panel, which asks only what the bank cannot know („Erstattet?“, the days, abroad, the
// breakfasts) and saves through POST /return-inputs. Every euro figure is the API's (principle
// 1): GET /business-trips computes each trip; the form never adds anything up.
import { useCallback, useEffect, useId, useState, type KeyboardEvent } from "react";

import { api, ok } from "@/api/client";
import { ApiError, ruleCodes } from "@/api/errors";
import type { Owner } from "@/api/schemas";
import type { components } from "@/api/types";
import { useFormat, useT } from "@/i18n";
import { businessTrips as messages } from "@/i18n/businessTrips";

import { DetailPanel, useChildLink, useDetail } from "./DetailPanel";
import { decimalInput, toMoneyString } from "./input";
import { Button, Calc, CardHead, Chip, PanelBody, PanelHead, PanelStep, SegSwitch, useKitFormat, type CalcLine } from "./kit";
import { TaxRow, TaxRows } from "./taxRows";
import { useLoad, type Loaded } from "./useLoad";

type Trips = components["schemas"]["BusinessTrips"];
type TripView = components["schemas"]["BusinessTripView"];
type Proposal = components["schemas"]["TripProposal"];
type Payment = components["schemas"]["TripPayment"];
type Fact = components["schemas"]["BusinessTripFact"];
type Cost = components["schemas"]["TripCost"];
type Reimbursement = "full" | "partial" | "none";

export const TRIPS_DETAIL = "trips";
export const TRIPS_ANCHOR = "tax-n-trips";
/** §7.46 (2), D629: the panel's id of an empty trip form („+ Dienstreise“). */
const NEW_TRIP = "neu";

export function useBusinessTrips(year: number): Loaded<Trips> {
  const load = useCallback(
    () => ok(api.GET("/api/business-trips", { params: { query: { tax_year: year } } })),
    [year],
  );
  return useLoad(load);
}

const mine = (trips: Trips, ownerId: string) => (trips.trips ?? []).filter((v) => v.row.owner_id === ownerId);
const proposalsFor = (trips: Trips, ownerId: string) =>
  (trips.proposals ?? []).filter((p) => p.owner_id == null || p.owner_id === ownerId);

/** The card in the Anlage N tab (frame 22): „Dienstreisen ›“, the owner's deductible sum and one
 * line; the card opens the panel. §7.46 (2), D629: always there once the trips are read, also
 * with no trip, no proposal and no Anlage N draft (`amount` null: no sum), with „+ Dienstreise“
 * for an empty trip form; a to-do's link to `#tax-n-trips` lands on it once it has loaded. */
export function TripsCard({
  trips,
  ownerId,
  amount,
}: {
  trips: Loaded<Trips>;
  ownerId: string;
  /** The owner's deductible sum, the Anlage N draft's own figure (components.trips.amount);
   * null without a draft. */
  amount: string | null;
}) {
  const t = useT(messages);
  const f = useFormat();
  const detail = useDetail(TRIPS_DETAIL);
  const data = trips.data;
  const loaded = data !== undefined;
  // The to-dos link here by its anchor; the card renders after its read, so the browser's own
  // jump to the hash may have happened before it existed (taxInputs.tsx's pattern).
  useEffect(() => {
    if (loaded && typeof window !== "undefined" && window.location.hash === `#${TRIPS_ANCHOR}`) {
      document.getElementById(TRIPS_ANCHOR)?.scrollIntoView();
    }
  }, [loaded]);
  if (!data) return null;
  const own = mine(data, ownerId);
  const proposals = proposalsFor(data, ownerId);
  const missing = own.filter((v) => (v.warnings ?? []).some((w) => w.code === "anlage_n.trip_days_missing")).length;
  return (
    <section className="k-card k-top k-tone-cdr" id={TRIPS_ANCHOR} aria-labelledby={`${TRIPS_ANCHOR}-h`}>
      <a {...detail.linkProps("list")} className="k-head k-head-link" id={`${TRIPS_ANCHOR}-h`}>
        <span className="k-title">
          <span className="k-ic" aria-hidden="true">
            D
          </span>
          {t.title}
        </span>
        <span className="k-more" aria-hidden="true">
          ›
        </span>
      </a>
      {amount !== null ? <span className="k-big3">{f.money(amount)}</span> : null}
      <p className="k-oneline">
        {own.length > 0 ? `${t.summary(own.length, missing)} · ${t.deductibleChip}` : t.none}
        {proposals.length > 0 ? ` · ${t.proposalsWaiting(proposals.length)}` : ""}
      </p>
      <p className="k-oneline">
        <a {...detail.linkProps(NEW_TRIP)} className="link">
          {t.newTrip}
        </a>
      </p>
    </section>
  );
}

type Texts = (typeof messages)["en"];

const kindText = (t: Texts, kind: string): string =>
  kind === "fare" ? t.kind_fare : kind === "hotel" ? t.kind_hotel : t.kind_other;

/** Whole cents of a money string ("12.30"), to compare paybacks without floats. */
function cents(amount: string | null | undefined): number {
  if (!amount) return 0;
  const [whole, part = ""] = amount.replace("-", "").split(".");
  return Number(whole) * 100 + Number((part + "00").slice(0, 2));
}

function fromCents(value: number): string {
  return `${Math.floor(value / 100)}.${String(value % 100).padStart(2, "0")}`;
}

/** The same date three calendar months later (the month's last day when it has none), §16.9. */
function threeMonthsLater(day: string): string {
  const [y = 0, m = 1, d = 1] = day.split("-").map(Number);
  const index = m - 1 + 3;
  const year = y + Math.floor(index / 12);
  const month = (index % 12) + 1;
  const last = new Date(Date.UTC(year, month, 0)).getUTCDate();
  return `${year}-${String(month).padStart(2, "0")}-${String(Math.min(d, last)).padStart(2, "0")}`;
}

function reimbursementText(value: string | null | undefined, t: Texts): string {
  if (value === "full") return t.full;
  if (value === "partial") return t.partial;
  if (value === "none") return t.notReimbursed;
  return t.askReimbursed;
}

function daysOf(first?: string | null, last?: string | null): number | null {
  if (!first || !last) return null;
  return Math.round((Date.parse(last) - Date.parse(first)) / 86_400_000) + 1;
}

/** The side panel: the list, or one trip's form (id `t-<row>`), or a proposal's (`p-<n>`). */
export function TripsPanel({
  trips,
  owner,
  owners,
  year,
  amount,
  onChanged,
}: {
  trips: Loaded<Trips>;
  owner: Owner;
  owners: Owner[];
  year: number;
  /** The owner's deductible sum (the Anlage N draft's components.trips.amount); null without
   * a draft (§7.46 (2), D629: no sum is shown then, never 0,00 €). */
  amount: string | null;
  onChanged: () => void;
}) {
  const t = useT(messages);
  const detail = useDetail(TRIPS_DETAIL);
  const data = trips.data;
  if (!detail.id || !data) return null;
  const own = mine(data, owner.id);
  const proposals = proposalsFor(data, owner.id);
  const payments = new Map((data.payments ?? []).map((p) => [p.allocation_id, p]));
  const id = detail.id;
  if (id.startsWith("t-")) {
    const view = own.find((v) => v.row.id === id.slice(2));
    if (view) {
      return (
        <DetailPanel title={t.formTitle} backLabel={t.back} onClose={detail.close}>
          <TripForm
            key={view.row.id}
            view={view}
            owner={owner}
            owners={owners}
            year={year}
            payments={payments}
            onSaved={(rowId) => {
              onChanged();
              // A save writes a new row (a correction supersedes): stay on the trip under its new id.
              detail.open(rowId ? `t-${rowId}` : "list");
            }}
            onRemoved={() => {
              onChanged();
              detail.open("list");
            }}
          />
        </DetailPanel>
      );
    }
  }
  if (id === NEW_TRIP) {
    return (
      <DetailPanel title={t.formTitle} backLabel={t.back} onClose={detail.close}>
        <TripForm
          key={id}
          owner={owner}
          owners={owners}
          year={year}
          payments={payments}
          onSaved={(rowId) => {
            onChanged();
            detail.open(rowId ? `t-${rowId}` : "list");
          }}
          onRemoved={() => {
            onChanged();
            detail.open("list");
          }}
        />
      </DetailPanel>
    );
  }
  if (id.startsWith("p-")) {
    const proposal = proposals[Number(id.slice(2))];
    if (proposal) {
      return (
        <DetailPanel title={t.formTitle} backLabel={t.back} onClose={detail.close}>
          <TripForm
            key={id}
            proposal={proposal}
            owner={owner}
            owners={owners}
            year={year}
            payments={payments}
            onSaved={() => {
              onChanged();
              detail.open("list");
            }}
            onRemoved={() => {
              onChanged();
              detail.open("list");
            }}
          />
        </DetailPanel>
      );
    }
  }
  return (
    <DetailPanel title={t.title} onClose={detail.close}>
      <TripsList own={own} proposals={proposals} payments={payments} unpaired={data.unpaired_credits ?? []} owners={owners} amount={amount} />
    </DetailPanel>
  );
}

/** The panel's list (frame 23): the owner's sum, their trips, the bookings that become trips and
 * the paybacks without a trip, each as a card. */
function TripsList({
  own,
  proposals,
  payments,
  unpaired,
  owners,
  amount,
}: {
  own: TripView[];
  proposals: Proposal[];
  payments: Map<string, Payment>;
  unpaired: string[];
  owners: Owner[];
  amount: string | null;
}) {
  const t = useT(messages);
  const f = useFormat();
  const detail = useDetail(TRIPS_DETAIL);
  const child = useChildLink(detail);
  const nameOf = (id: string | null | undefined) => owners.find((o) => o.id === id)?.full_name ?? "";
  return (
    <>
      <PanelHead
        number={amount !== null ? f.money(amount) : undefined}
        tone="cdr"
        chips={
          <>
            <Chip>{t.tripsCount(own.length)}</Chip>
            <Chip neutral>{t.deductibleChip}</Chip>
          </>
        }
        sub={t.panelSub}
      />
      <PanelBody>
        <section className="k-card k-top k-tone-cdr" aria-label={t.yourTrips}>
          <CardHead icon="D" aside={String(own.length)}>
            {t.yourTrips}
          </CardHead>
          {own.length > 0 ? (
            <TaxRows label={t.yourTrips}>
              {own.map((v) => {
                const days = daysOf(v.detail.first_day, v.detail.last_day);
                return (
                  <TaxRow
                    key={v.row.id}
                    link={child(`t-${v.row.id}`)}
                    title={v.detail.label}
                    sub={`${nameOf(v.row.owner_id)} · ${days == null ? t.noDays : t.days(days)} · ${reimbursementText(v.detail.reimbursement, t)}`}
                    figure={f.money(v.detail.deductible)}
                  />
                );
              })}
            </TaxRows>
          ) : (
            <p className="k-oneline">{t.noneShort}</p>
          )}
          <p className="k-oneline">
            <a {...child(NEW_TRIP)} className="link">
              {t.newTrip}
            </a>
          </p>
        </section>
        <section className="k-card k-top k-tone-cfr" aria-label={t.fromBookings}>
          <CardHead icon="B" aside={String(proposals.length)}>
            {t.fromBookings}
          </CardHead>
          {proposals.length > 0 ? (
            <TaxRows label={t.fromBookings}>
              {proposals.map((p, index) => {
                const dates = p.costs.map((c) => c.paid_on ?? "").filter(Boolean).sort();
                const from = dates[0] ? f.date(dates[0]) : "";
                const last = dates[dates.length - 1];
                const to = last && last !== dates[0] ? f.date(last) : null;
                return (
                  <TaxRow
                    key={index}
                    link={child(`p-${index}`)}
                    title={t.proposalLabel(from, to)}
                    sub={reimbursementText(p.reimbursement, t)}
                    figure={f.money(p.costs_total)}
                    warn={!p.reimbursement}
                  />
                );
              })}
            </TaxRows>
          ) : (
            <p className="k-oneline">{t.noneShort}</p>
          )}
        </section>
        <section className="k-card k-top k-tone-cmo" aria-label={t.unpaired}>
          <CardHead icon="E">{t.unpaired}</CardHead>
          {unpaired.length > 0 ? (
            <TaxRows label={t.unpaired}>
              {unpaired.map((id) => {
                const p = payments.get(id);
                return p ? <TaxRow key={id} plain title={p.payee ?? t.payback} sub={f.date(p.booking_date)} figure={f.money(p.amount)} /> : null;
              })}
            </TaxRows>
          ) : (
            <p className="k-oneline">{t.noneShort}</p>
          )}
        </section>
        <p className="tax-k-note">{t.panelHint}</p>
      </PanelBody>
    </>
  );
}

/** One payment of the trip in the form: a booking (`allocation_id`) or one paid without a booking
 * (none; D550). `key` only tells the rows apart on the screen. */
/** `unsaved`: a cash payment added in the form and not stored yet (§7.45 3: it shows cashNote). */
type CostState = Cost & { included: boolean; key: string; unsaved?: boolean };

/** §7.45 3: Enter in a small cash form's field runs that form's own button (`run`), never the
 * trip's „Speichern“ (the browser's implicit submit of the enclosing form). */
function enterRuns(run: () => void) {
  return (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Enter" || !(event.target instanceof HTMLInputElement)) return;
    event.preventDefault();
    run();
  };
}

let costKeys = 0;
const nextCostKey = () => `c${++costKeys}`;

/** One trip's form: from a saved row (`view`, saved as a correction) or a proposal. */
function TripForm({
  view,
  proposal,
  owner,
  owners,
  year,
  payments,
  onSaved,
  onRemoved,
}: {
  view?: TripView;
  proposal?: Proposal;
  owner: Owner;
  owners: Owner[];
  year: number;
  payments: Map<string, Payment>;
  /** After a save, with the new row's id. */
  onSaved: (rowId: string | null) => void;
  onRemoved: () => void;
}) {
  const t = useT(messages);
  const f = useFormat();
  const k = useKitFormat();
  const ids = useId();
  const fact = view?.row.value as Fact | undefined;
  const firstPaid = (proposal?.costs ?? []).map((c) => c.paid_on ?? "").filter(Boolean).sort()[0] ?? `${year}-01-01`;
  const [label, setLabel] = useState(fact?.label ?? t.defaultLabel(f.month(firstPaid.slice(0, 7))));
  const [ownerId, setOwnerId] = useState<string>(
    view?.row.owner_id ?? proposal?.owner_id ?? (owners.length === 1 ? owner.id : ""),
  );
  const [reimbursement, setReimbursement] = useState<Reimbursement | "">(
    (fact?.reimbursement as Reimbursement | undefined) ?? (proposal?.reimbursement as Reimbursement | undefined) ?? "",
  );
  const [reimbursed, setReimbursed] = useState(
    decimalInput(
      fact?.reimbursement === "partial"
        ? fact.reimbursed
        : proposal?.reimbursement === "partial"
          ? proposal.reimbursed
          : null,
    ),
  );
  const [firstDay, setFirstDay] = useState(fact?.first_day ?? proposal?.first_day ?? "");
  const [lastDay, setLastDay] = useState(fact?.last_day ?? proposal?.last_day ?? "");
  const [over8h, setOver8h] = useState(Boolean(fact?.away_over_8h));
  const [abroad, setAbroad] = useState(Boolean(fact?.abroad));
  const [breakfasts, setBreakfasts] = useState(String(fact?.breakfasts ?? 0));
  const [costs, setCosts] = useState<CostState[]>(
    (fact?.costs ?? proposal?.costs ?? []).map((c) => ({ ...c, included: true, key: nextCostKey() })),
  );
  // §16.9: a paired payback can be released; „Nein“ names none
  const [paybacks, setPaybacks] = useState(
    (fact?.reimbursement_allocation_ids ?? proposal?.reimbursement_allocation_ids ?? []).map((id) => ({
      id,
      included: true,
    })),
  );
  const pairedIds = reimbursement === "none" ? [] : paybacks.filter((p) => p.included).map((p) => p.id);
  // §16.10: the bookings of this trip that are no Dienstreise any more (served ids only)
  const gone = new Set(view?.gone_booking_ids ?? []);
  const pairedCents = pairedIds.reduce((sum, id) => sum + cents(payments.get(id)?.amount), 0);
  const typed = reimbursement === "partial" ? toMoneyString(reimbursed) : null;
  const belowPaybacks = typed != null && typed.ok && cents(typed.value) < pairedCents;
  const daysProblem =
    firstDay && lastDay
      ? firstDay.slice(0, 4) !== lastDay.slice(0, 4)
        ? t.newYear
        : lastDay >= threeMonthsLater(firstDay)
          ? t.tooLong
          : null
      : null;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const proposedDays = !view && Boolean(proposal?.first_day);
  const oneDay = firstDay !== "" && firstDay === lastDay;
  // „Zahlung ohne Buchung hinzufügen“ (D550): the small form, open or not, and its fields.
  const [adding, setAdding] = useState(false);
  const [cashAmount, setCashAmount] = useState("");
  const [cashDate, setCashDate] = useState("");
  const [cashKind, setCashKind] = useState<Cost["kind"]>("fare");
  const [cashError, setCashError] = useState<string | null>(null);
  // A cash payment's small edit form (frame 24): opened by a tap on its row, one at a time.
  const [editing, setEditing] = useState<{ key: string; amount: string; date: string; kind: Cost["kind"] } | null>(null);
  const [editError, setEditError] = useState<string | null>(null);

  function openEdit(c: CostState) {
    if (editing?.key === c.key) {
      setEditing(null);
      return;
    }
    setEditing({ key: c.key, amount: decimalInput(c.amount), date: c.paid_on ?? "", kind: c.kind });
    setEditError(null);
  }

  /** „Speichern“ and „Entfernen“ of the small form: the list changes, and a saved trip is saved
   * with it at once (a new row version), so nothing changed there waits for the trip's own
   * „Speichern“. A trip not saved yet keeps the change until its first save. */
  function applyEdit(next: CostState[]) {
    setCosts(next);
    setEditing(null);
    setEditError(null);
    if (view && ready) void post(false, next);
  }

  function saveEdit() {
    if (!editing) return;
    const parsed = toMoneyString(editing.amount);
    if (!parsed.ok || cents(parsed.value) <= 0) {
      setEditError(parsed.ok ? t.cashAmount : parsed.message);
      return;
    }
    applyEdit(
      costs.map((x) => (x.key === editing.key ? { ...x, amount: parsed.value, paid_on: editing.date || null, kind: editing.kind } : x)),
    );
  }

  function addCash() {
    const parsed = toMoneyString(cashAmount);
    if (!parsed.ok || cents(parsed.value) <= 0) {
      setCashError(parsed.ok ? t.cashAmount : parsed.message);
      return;
    }
    setCosts([
      ...costs,
      {
        kind: cashKind,
        amount: parsed.value,
        allocation_id: null,
        paid_on: cashDate || null,
        included: true,
        key: nextCostKey(),
        unsaved: true,
      },
    ]);
    setAdding(false);
    setCashAmount("");
    setCashDate("");
    setCashKind("fare");
    setCashError(null);
  }

  function value(paidBack: string, list: CostState[]): Fact {
    const days = firstDay && lastDay ? { first_day: firstDay, last_day: lastDay } : {};
    return {
      label: label.trim(),
      reimbursement: reimbursement as Reimbursement,
      reimbursed: reimbursement === "partial" ? paidBack : "0.00",
      ...days,
      away_over_8h: oneDay && over8h,
      abroad,
      breakfasts: Number(breakfasts) || 0,
      costs: list
        .filter((c) => c.included)
        .map((c) => ({ kind: c.kind, amount: c.amount, allocation_id: c.allocation_id ?? null, paid_on: c.paid_on ?? null })),
      reimbursement_allocation_ids: pairedIds,
    } as Fact;
  }

  async function post(withdrawn: boolean, list: CostState[] = costs) {
    let paidBack = "0.00";
    if (!withdrawn && reimbursement === "partial") {
      const parsed = toMoneyString(reimbursed);
      if (!parsed.ok) {
        setError(parsed.message);
        return;
      }
      paidBack = parsed.value;
    }
    const v = withdrawn && fact ? fact : value(paidBack, list);
    // A saved trip keeps its year and owner (a correction supersedes a row of the same scope);
    // a new one takes the year of its first day.
    const taxYear = view ? view.row.tax_year : v.first_day ? Number(v.first_day.slice(0, 4)) : year;
    if (view && v.first_day && Number(v.first_day.slice(0, 4)) !== view.row.tax_year) {
      setError(t.otherYear(view.row.tax_year));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const row = await ok(
        api.POST("/api/return-inputs", {
          body: {
            owner_id: ownerId,
            kind: "business_trip",
            tax_year: taxYear,
            value: v,
            ...(view ? { supersedes_id: view.row.id } : {}),
            ...(withdrawn ? { withdrawn: true } : {}),
          } as components["schemas"]["ReturnInputCreate"],
        }),
      );
      if (withdrawn) onRemoved();
      else onSaved(view ? row.id : null);
    } catch (err) {
      const codes = err instanceof ApiError && err.body ? ruleCodes(err.body) : [];
      const goneKept = [...costs.filter((c) => c.included).map((c) => c.allocation_id), ...pairedIds].some(
        (id) => id != null && gone.has(id),
      );
      setError(
        err instanceof ApiError && (err.status === 409 || codes.includes("return_input.trip_booking_taken"))
          ? t.taken
          : codes.includes("return_input.trip_booking_gone") || (err instanceof ApiError && err.status === 422 && goneKept)
            ? t.gone
            : t.failed,
      );
    } finally {
      setBusy(false);
    }
  }

  const ready =
    label.trim() !== "" &&
    ownerId !== "" &&
    reimbursement !== "" &&
    (reimbursement !== "partial" || reimbursed !== "") &&
    daysProblem == null;
  const d = view?.detail;
  const days = daysOf(firstDay, lastDay);
  const ownerName = owners.find((o) => o.id === ownerId)?.full_name ?? owner.full_name;
  const calc: CalcLine[] = d
    ? [
        { key: "fares", op: "", label: t.fares, value: f.money(d.fares) },
        { key: "lodging", op: "+", label: t.lodging, value: f.money(d.lodging) },
        ...(isZero(d.other) ? [] : [{ key: "other", op: "+" as const, label: t.other, value: f.money(d.other) }]),
        { key: "meals", op: "+", label: t.meals, value: f.money(d.meals) },
        { key: "reimbursed", op: "−", label: t.minusReimbursed, value: f.money(d.reimbursed) },
        { key: "deductible", op: "=", label: t.deductible, value: f.money(d.deductible) },
      ]
    : [];
  return (
    <form
      className="tax-k-trip"
      onSubmit={(event) => {
        event.preventDefault();
        if (ready) void post(false);
      }}
    >
      <PanelHead
        number={d ? f.money(d.deductible) : "–"}
        tone="cdr"
        chips={
          <>
            <Chip>{t.deductibleChip}</Chip>
            {days != null ? <Chip neutral>{t.days(days)}</Chip> : null}
          </>
        }
        sub={`${label.trim() || t.formTitle} · ${ownerName}`}
      />
      <PanelBody>
        <PanelStep title={t.trip}>
          <div className="stack tax-k-fields">
            <label htmlFor={`${ids}-label`}>{t.label}</label>
            <input id={`${ids}-label`} type="text" value={label} onChange={(e) => setLabel(e.target.value)} maxLength={120} />
            {owners.length > 1 ? (
              <>
                <label htmlFor={`${ids}-owner`}>{t.owner}</label>
                <select id={`${ids}-owner`} value={ownerId} disabled={Boolean(view)} onChange={(e) => setOwnerId(e.target.value)}>
                  <option value="">{t.pickOwner}</option>
                  {owners.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.full_name}
                    </option>
                  ))}
                </select>
              </>
            ) : null}
            <fieldset className="stack">
              <legend>{t.reimbursed}</legend>
              <SegSwitch<Reimbursement>
                label={t.reimbursed}
                value={reimbursement === "" ? null : reimbursement}
                onChange={setReimbursement}
                options={[
                  { value: "full", label: t.yes },
                  { value: "partial", label: t.partly },
                  { value: "none", label: t.no },
                ]}
              />
              {reimbursement === "partial" ? (
                <>
                  <label htmlFor={`${ids}-amount`}>{t.reimbursedAmount}</label>
                  <input
                    id={`${ids}-amount`}
                    type="text"
                    inputMode="decimal"
                    value={reimbursed}
                    onChange={(e) => setReimbursed(e.target.value)}
                  />
                  {belowPaybacks ? <p className="muted">{t.belowPaybacks(f.money(fromCents(pairedCents)))}</p> : null}
                </>
              ) : null}
              {reimbursement === "none" && paybacks.length > 0 ? <p className="muted">{t.paybacksReleased}</p> : null}
            </fieldset>
            <label htmlFor={`${ids}-first`}>{t.firstDay}</label>
            <input id={`${ids}-first`} type="date" value={firstDay} onChange={(e) => setFirstDay(e.target.value)} />
            <label htmlFor={`${ids}-last`}>{t.lastDay}</label>
            <input id={`${ids}-last`} type="date" value={lastDay} onChange={(e) => setLastDay(e.target.value)} />
            {daysProblem ? <p className="notice notice-error">{daysProblem}</p> : null}
            {proposedDays ? <p className="muted">{t.daysProposed}</p> : null}
            {oneDay ? (
              <label className="inline">
                <input type="checkbox" checked={over8h} onChange={(e) => setOver8h(e.target.checked)} />
                {t.over8h}
              </label>
            ) : null}
            <label className="inline">
              <input type="checkbox" checked={abroad} onChange={(e) => setAbroad(e.target.checked)} />
              {t.abroad}
            </label>
            {abroad ? <p className="muted">{t.abroadNote}</p> : null}
            <label htmlFor={`${ids}-breakfasts`}>{t.breakfasts}</label>
            <input
              id={`${ids}-breakfasts`}
              type="number"
              min={0}
              max={92}
              value={breakfasts}
              onChange={(e) => setBreakfasts(e.target.value)}
            />
          </div>
        </PanelStep>
        <PanelStep title={t.payments}>
          <div className="tax-k-pays" role="group" aria-label={t.payments}>
            {costs.map((c) => {
              if (!c.allocation_id) {
                // A payment without a booking (D550, frame 24): one compact row; a tap opens its
                // small form (Betrag, Datum, Art, „Speichern“, „Entfernen“).
                const name = t.cashLine(kindText(t, c.kind), c.paid_on ? k.numDay(c.paid_on) : "");
                const open = editing?.key === c.key;
                return (
                  <div key={c.key} className="tax-k-payitem">
                    <button
                      type="button"
                      className="tax-k-pay tax-k-cash"
                      aria-expanded={open}
                      aria-label={t.cashEditOf(name, f.money(c.amount))}
                      onClick={() => openEdit(c)}
                    >
                      <span className="tax-k-pay-n">{name}</span>
                      <b>{f.money(c.amount)}</b>
                      <span className="k-more" aria-hidden="true">
                        ›
                      </span>
                    </button>
                    {c.unsaved ? <p className="tax-k-note">{t.cashNote}</p> : null}
                    {open && editing ? (
                      <div className="tax-k-cashform" role="group" aria-label={name} onKeyDown={enterRuns(() => (busy ? undefined : saveEdit()))}>
                        <label htmlFor={`${ids}-${c.key}-amount`}>{t.cashAmount}</label>
                        <input
                          id={`${ids}-${c.key}-amount`}
                          type="text"
                          inputMode="decimal"
                          value={editing.amount}
                          onChange={(e) => setEditing({ ...editing, amount: e.target.value })}
                        />
                        <label htmlFor={`${ids}-${c.key}-date`}>{t.cashDate}</label>
                        <input
                          id={`${ids}-${c.key}-date`}
                          type="date"
                          value={editing.date}
                          onChange={(e) => setEditing({ ...editing, date: e.target.value })}
                        />
                        <span className="tax-k-fieldname">{t.cashKind}</span>
                        <SegSwitch<Cost["kind"]>
                          label={t.cashKind}
                          value={editing.kind}
                          onChange={(kind) => setEditing({ ...editing, kind })}
                          options={[
                            { value: "fare", label: t.cashFare },
                            { value: "hotel", label: t.kind_hotel },
                            { value: "other", label: t.kind_other },
                          ]}
                        />
                        {editError ? <p className="notice notice-error">{editError}</p> : null}
                        <div className="k-btns">
                          <Button onClick={saveEdit} disabled={busy}>
                            {t.save}
                          </Button>
                          <Button secondary onClick={() => applyEdit(costs.filter((x) => x.key !== c.key))} disabled={busy}>
                            {t.cashCancelShort}
                          </Button>
                        </div>
                      </div>
                    ) : null}
                  </div>
                );
              }
              // A bank payment comes from its booking: no form, only whether it counts for this
              // trip (one left out stays free for another trip).
              const p = payments.get(c.allocation_id);
              return (
                <label key={c.key} className="tax-k-pay tax-k-bank">
                  <span className="tax-k-pay-n">
                    <input
                      type="checkbox"
                      checked={c.included}
                      onChange={(e) => setCosts(costs.map((x) => (x.key === c.key ? { ...x, included: e.target.checked } : x)))}
                    />
                    <span>
                      {p?.payee ?? kindText(t, c.kind)}
                      <span className="k-sub">{c.paid_on ? f.date(c.paid_on) : ""}</span>
                      {gone.has(c.allocation_id) ? <span className="k-sub tax-k-gone">{t.gone}</span> : null}
                    </span>
                  </span>
                  <b>{f.money(c.amount)}</b>
                </label>
              );
            })}
            {reimbursement === "none"
              ? null
              : paybacks.map((pb, index) => {
                  const p = payments.get(pb.id);
                  const lost = gone.has(pb.id);
                  return p || lost ? (
                    <label key={pb.id} className="tax-k-pay tax-k-bank">
                      <span className="tax-k-pay-n">
                        <input
                          type="checkbox"
                          checked={pb.included}
                          onChange={(e) => setPaybacks(paybacks.map((x, i) => (i === index ? { ...x, included: e.target.checked } : x)))}
                        />
                        <span>
                          {t.payback}: {p?.payee ?? ""}
                          <span className="k-sub">{p ? f.date(p.booking_date) : ""}</span>
                          {lost ? <span className="k-sub tax-k-gone">{t.gone}</span> : null}
                        </span>
                      </span>
                      {p ? <b>{f.money(p.amount)}</b> : null}
                    </label>
                  ) : null;
                })}
          </div>
          {adding ? (
            <div className="tax-k-cashform" role="group" aria-label={t.cashTitle} onKeyDown={enterRuns(addCash)}>
              <label htmlFor={`${ids}-cash-amount`}>{t.cashAmount}</label>
              <input
                id={`${ids}-cash-amount`}
                type="text"
                inputMode="decimal"
                value={cashAmount}
                onChange={(e) => setCashAmount(e.target.value)}
              />
              <label htmlFor={`${ids}-cash-date`}>{t.cashDate}</label>
              <input id={`${ids}-cash-date`} type="date" value={cashDate} onChange={(e) => setCashDate(e.target.value)} />
              <span className="tax-k-fieldname">{t.cashKind}</span>
              <SegSwitch<Cost["kind"]>
                label={t.cashKind}
                value={cashKind}
                onChange={setCashKind}
                options={[
                  { value: "fare", label: t.cashFare },
                  { value: "hotel", label: t.kind_hotel },
                  { value: "other", label: t.kind_other },
                ]}
              />
              {cashError ? <p className="notice notice-error">{cashError}</p> : null}
              <div className="k-btns">
                <Button onClick={addCash}>{t.cashAdd2}</Button>
                <Button secondary onClick={() => setAdding(false)}>
                  {t.cashCancel}
                </Button>
              </div>
            </div>
          ) : (
            <button type="button" className="link tax-k-addcash" onClick={() => setAdding(true)}>
              {t.cashAdd}
            </button>
          )}
          <p className="tax-k-note">{t.paymentsHint}</p>
        </PanelStep>
        {d ? (
          <PanelStep title={t.figures}>
            <Calc lines={calc} label={t.figures} />
            <p className="tax-k-note">{t.savedFirst}</p>
          </PanelStep>
        ) : null}
        {error ? <p className="notice notice-error">{error}</p> : null}
        <div className="k-btns tax-k-col-btns">
          <button type="submit" className="k-btn" disabled={!ready || busy}>
            {busy ? t.saving : t.save}
          </button>
          {view ? (
            <button type="button" className="k-btn k-sec" disabled={busy} onClick={() => void post(true)}>
              {t.remove}
            </button>
          ) : null}
        </div>
      </PanelBody>
    </form>
  );
}

function isZero(value: string | null | undefined): boolean {
  return value == null || /^-?0*(\.0*)?$/.test(value);
}
