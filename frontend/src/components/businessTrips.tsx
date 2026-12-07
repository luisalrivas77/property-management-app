"use client";

// Steuern › Anlage N › Dienstreisen (phase-4b.md §16, D403; no mockup, Q-O246). One card in the
// Anlage N tab (title, the owner's deductible sum, one line) opens a side panel: the owner's
// trips, then the trips proposed from the „Dienstreisen“ bookings; a trip opens its form in the
// same panel, which asks only what the bank cannot know („Erstattet?“, the days, abroad, the
// breakfasts) and saves through POST /return-inputs. Every euro figure is the API's (principle
// 1): GET /business-trips computes each trip; the form never adds anything up.
import { useCallback, useId, useState } from "react";

import { api, ok } from "@/api/client";
import { ApiError, ruleCodes } from "@/api/errors";
import type { Owner } from "@/api/schemas";
import type { components } from "@/api/types";
import { useFormat, useT } from "@/i18n";
import { businessTrips as messages } from "@/i18n/businessTrips";

import { DetailPanel, useDetail } from "./DetailPanel";
import { decimalInput, toMoneyString } from "./input";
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

/** The card in the Werbungskosten column: title, the owner's deductible sum, one line, „›“. */
export function TripsCard({
  trips,
  ownerId,
  amount,
}: {
  trips: Loaded<Trips>;
  ownerId: string;
  /** The owner's deductible sum, the Anlage N draft's own figure (components.trips.amount). */
  amount: string;
}) {
  const t = useT(messages);
  const f = useFormat();
  const detail = useDetail(TRIPS_DETAIL);
  const data = trips.data;
  if (!data) return null;
  const own = mine(data, ownerId);
  const proposals = proposalsFor(data, ownerId);
  if (own.length === 0 && proposals.length === 0) return null;
  const missing = own.filter((v) => (v.warnings ?? []).some((w) => w.code === "anlage_n.trip_days_missing")).length;
  return (
    <section className="card tax-lines" id={TRIPS_ANCHOR} aria-labelledby={`${TRIPS_ANCHOR}-h`}>
      <ul className="tax-line-list">
        <li className="tax-line">
          <div className="tax-line-main">
            <p className="tax-line-label" id={`${TRIPS_ANCHOR}-h`}>
              <a {...detail.linkProps("list")} className="tax-line-open">
                {t.title} ›
              </a>
            </p>
            <p className="tax-line-sub">
              {own.length > 0 ? t.summary(own.length, missing) : t.none}
              {proposals.length > 0 ? ` · ${t.proposalsWaiting(proposals.length)}` : ""}
            </p>
          </div>
          <div className="tax-line-amount">
            <span className="num">{f.money(amount)}</span>
          </div>
        </li>
      </ul>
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
  onChanged,
}: {
  trips: Loaded<Trips>;
  owner: Owner;
  owners: Owner[];
  year: number;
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
        <DetailPanel title={view.detail.label} backLabel={t.back} onClose={detail.close}>
          <TripForm
            key={view.row.id}
            view={view}
            owner={owner}
            owners={owners}
            year={year}
            payments={payments}
            onSaved={() => {
              onChanged();
              detail.open("list");
            }}
          />
        </DetailPanel>
      );
    }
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
          />
        </DetailPanel>
      );
    }
  }
  return (
    <DetailPanel title={t.title} onClose={detail.close}>
      <TripsList own={own} proposals={proposals} payments={payments} unpaired={data.unpaired_credits ?? []} />
    </DetailPanel>
  );
}

function TripsList({
  own,
  proposals,
  payments,
  unpaired,
}: {
  own: TripView[];
  proposals: Proposal[];
  payments: Map<string, Payment>;
  unpaired: string[];
}) {
  const t = useT(messages);
  const f = useFormat();
  const detail = useDetail(TRIPS_DETAIL);
  return (
    <div className="stack">
      <p className="muted">{t.panelHint}</p>
      {own.length > 0 ? (
        <section className="stack" aria-label={t.yourTrips}>
          <h3>{t.yourTrips}</h3>
          <ul className="tax-line-list">
            {own.map((v) => {
              const days = daysOf(v.detail.first_day, v.detail.last_day);
              return (
                <li key={v.row.id} className="tax-line">
                  <div className="tax-line-main">
                    <p className="tax-line-label">
                      <a {...detail.childLinkProps(`t-${v.row.id}`, t.title)} className="tax-line-open">
                        {v.detail.label} ›
                      </a>
                    </p>
                    <p className="tax-line-sub">
                      {t.tripLine(reimbursementText(v.detail.reimbursement, t), days == null ? t.noDays : t.days(days))}
                    </p>
                  </div>
                  <div className="tax-line-amount">
                    <span className="num">{f.money(v.detail.deductible)}</span>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}
      {proposals.length > 0 ? (
        <section className="stack" aria-label={t.fromBookings}>
          <h3>{t.fromBookings}</h3>
          <ul className="tax-line-list">
            {proposals.map((p, index) => {
              const dates = p.costs.map((c) => c.paid_on ?? "").filter(Boolean).sort();
              const from = dates[0] ? f.date(dates[0]) : "";
              const last = dates[dates.length - 1];
              const to = last && last !== dates[0] ? f.date(last) : null;
              return (
                <li key={index} className="tax-line">
                  <div className="tax-line-main">
                    <p className="tax-line-label">
                      <a {...detail.childLinkProps(`p-${index}`, t.title)} className="tax-line-open">
                        {t.proposalLabel(from, to)} ›
                      </a>
                    </p>
                    <p className="tax-line-sub">{reimbursementText(p.reimbursement, t)}</p>
                  </div>
                  <div className="tax-line-amount">
                    <span className="num">{f.money(p.costs_total)}</span>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}
      {unpaired.length > 0 ? (
        <section className="stack" aria-label={t.unpaired}>
          <h3>{t.unpaired}</h3>
          <ul className="tax-line-list">
            {unpaired.map((id) => {
              const p = payments.get(id);
              return p ? (
                <li key={id} className="tax-line">
                  <div className="tax-line-main">
                    <p className="tax-line-label">{p.payee ?? t.payback}</p>
                    <p className="tax-line-sub">{f.date(p.booking_date)}</p>
                  </div>
                  <div className="tax-line-amount">
                    <span className="num">{f.money(p.amount)}</span>
                  </div>
                </li>
              ) : null;
            })}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

type CostState = Cost & { included: boolean };

/** One trip's form: from a saved row (`view`, saved as a correction) or a proposal. */
function TripForm({
  view,
  proposal,
  owner,
  owners,
  year,
  payments,
  onSaved,
}: {
  view?: TripView;
  proposal?: Proposal;
  owner: Owner;
  owners: Owner[];
  year: number;
  payments: Map<string, Payment>;
  onSaved: () => void;
}) {
  const t = useT(messages);
  const f = useFormat();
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
    (fact?.costs ?? proposal?.costs ?? []).map((c) => ({ ...c, included: true })),
  );
  // §16.9: a paired payback can be released; „Nein“ names none
  const [paybacks, setPaybacks] = useState(
    (fact?.reimbursement_allocation_ids ?? proposal?.reimbursement_allocation_ids ?? []).map((id) => ({
      id,
      included: true,
    })),
  );
  const pairedIds = reimbursement === "none" ? [] : paybacks.filter((p) => p.included).map((p) => p.id);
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

  function value(paidBack: string): Fact {
    const days = firstDay && lastDay ? { first_day: firstDay, last_day: lastDay } : {};
    return {
      label: label.trim(),
      reimbursement: reimbursement as Reimbursement,
      reimbursed: reimbursement === "partial" ? paidBack : "0.00",
      ...days,
      away_over_8h: oneDay && over8h,
      abroad,
      breakfasts: Number(breakfasts) || 0,
      costs: costs
        .filter((c) => c.included)
        .map((c) => ({ kind: c.kind, amount: c.amount, allocation_id: c.allocation_id, paid_on: c.paid_on })),
      reimbursement_allocation_ids: pairedIds,
    } as Fact;
  }

  async function post(withdrawn: boolean) {
    let paidBack = "0.00";
    if (!withdrawn && reimbursement === "partial") {
      const parsed = toMoneyString(reimbursed);
      if (!parsed.ok) {
        setError(parsed.message);
        return;
      }
      paidBack = parsed.value;
    }
    const v = withdrawn && fact ? fact : value(paidBack);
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
      await ok(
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
      onSaved();
    } catch (err) {
      const codes = err instanceof ApiError && err.body ? ruleCodes(err.body) : [];
      setError(
        err instanceof ApiError && (err.status === 409 || codes.includes("return_input.trip_booking_taken"))
          ? t.taken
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
  return (
    <form
      className="stack"
      onSubmit={(event) => {
        event.preventDefault();
        if (ready) void post(false);
      }}
    >
      <label htmlFor={`${ids}-label`}>{t.label}</label>
      <input id={`${ids}-label`} type="text" value={label} onChange={(e) => setLabel(e.target.value)} maxLength={120} />
      {owners.length > 1 ? (
        <>
          <label htmlFor={`${ids}-owner`}>{t.owner}</label>
          <select
            id={`${ids}-owner`}
            value={ownerId}
            disabled={Boolean(view)}
            onChange={(e) => setOwnerId(e.target.value)}
          >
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
        <div className="row">
          {(
            [
              ["full", t.yes],
              ["partial", t.partly],
              ["none", t.no],
            ] as const
          ).map(([key, text]) => (
            <label key={key} className="inline">
              <input
                type="radio"
                name={`${ids}-reimbursement`}
                checked={reimbursement === key}
                onChange={() => setReimbursement(key)}
              />
              {text}
            </label>
          ))}
        </div>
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
      <div className="row">
        <span className="stack">
          <label htmlFor={`${ids}-first`}>{t.firstDay}</label>
          <input id={`${ids}-first`} type="date" value={firstDay} onChange={(e) => setFirstDay(e.target.value)} />
        </span>
        <span className="stack">
          <label htmlFor={`${ids}-last`}>{t.lastDay}</label>
          <input id={`${ids}-last`} type="date" value={lastDay} onChange={(e) => setLastDay(e.target.value)} />
        </span>
      </div>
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
      {costs.length > 0 || paybacks.length > 0 ? (
        <fieldset className="stack">
          <legend>{t.payments}</legend>
          <p className="muted">{t.paymentsHint}</p>
          {costs.map((c, index) => {
            const p = c.allocation_id ? payments.get(c.allocation_id) : undefined;
            return (
              <div key={c.allocation_id ?? index} className="row">
                <label className="inline">
                  <input
                    type="checkbox"
                    checked={c.included}
                    onChange={(e) =>
                      setCosts(costs.map((x, i) => (i === index ? { ...x, included: e.target.checked } : x)))
                    }
                  />
                  {p?.payee ?? kindText(t, c.kind)} · {c.paid_on ? f.date(c.paid_on) : ""}
                </label>
                <select
                  aria-label={kindText(t, c.kind)}
                  value={c.kind}
                  onChange={(e) =>
                    setCosts(costs.map((x, i) => (i === index ? { ...x, kind: e.target.value as Cost["kind"] } : x)))
                  }
                >
                  {(["fare", "hotel", "other"] as const).map((k) => (
                    <option key={k} value={k}>
                      {kindText(t, k)}
                    </option>
                  ))}
                </select>
                <span className="num">{f.money(c.amount)}</span>
              </div>
            );
          })}
          {reimbursement === "none"
            ? null
            : paybacks.map((pb, index) => {
                const p = payments.get(pb.id);
                return p ? (
                  <div key={pb.id} className="row">
                    <label className="inline">
                      <input
                        type="checkbox"
                        checked={pb.included}
                        onChange={(e) =>
                          setPaybacks(paybacks.map((x, i) => (i === index ? { ...x, included: e.target.checked } : x)))
                        }
                      />
                      {t.payback}: {p.payee ?? ""} · {f.date(p.booking_date)}
                    </label>
                    <span className="num">{f.money(p.amount)}</span>
                  </div>
                ) : null;
              })}
        </fieldset>
      ) : null}
      {d ? (
        <section className="tax-line-calc" aria-label={t.figures}>
          <h3>{t.figures}</h3>
          <dl className="facts">
            <div>
              <dt>{t.fares}</dt>
              <dd className="num">{f.money(d.fares)}</dd>
            </div>
            <div>
              <dt>{t.lodging}</dt>
              <dd className="num">{f.money(d.lodging)}</dd>
            </div>
            <div>
              <dt>{t.other}</dt>
              <dd className="num">{f.money(d.other)}</dd>
            </div>
            <div>
              <dt>{t.meals}</dt>
              <dd className="num">{f.money(d.meals)}</dd>
            </div>
            <div>
              <dt>{t.minusReimbursed}</dt>
              <dd className="num">{f.money(d.reimbursed)}</dd>
            </div>
            <div>
              <dt>{t.deductible}</dt>
              <dd className="num">{f.money(d.deductible)}</dd>
            </div>
          </dl>
        </section>
      ) : null}
      {error ? <p className="notice notice-error">{error}</p> : null}
      <div className="row">
        <button type="submit" disabled={!ready || busy}>
          {busy ? t.saving : t.save}
        </button>
        {view ? (
          <button type="button" className="secondary" disabled={busy} onClick={() => void post(true)}>
            {t.remove}
          </button>
        ) : null}
      </div>
    </form>
  );
}
