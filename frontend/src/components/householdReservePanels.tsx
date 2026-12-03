"use client";

// Haushalt › Reserve's side panels (phase 10 §7.14, mockup 33d version 5 frames 6–9b): the
// reserve, the accounts that count, the ways to the target, „Reserve-Ziel ändern“ and „Puffer
// ändern“. Each step is a card; every euro is the server's (D269), an "=" row drawn only when the
// server's parts add up to its total (reserveView.sumsTo).

import { type FormEvent, type ReactNode, useId, useRef, useState } from "react";

import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { planning } from "@/i18n/planning";
import { reserveText } from "@/i18n/reserve";
import { HOUSEHOLD_PLAY } from "@/lib/planningRoutes";

import { DetailPanel, type Detail, useChildLink } from "./DetailPanel";
import { fillLevers, type HouseholdLevers, toSignedRate } from "./healthShared";
import {
  BUFFER_KEYS,
  halves,
  type PlanData,
  type PlanReady,
  percentText,
  planName,
  RESERVE_KEYS,
  SavingsPlans,
  surplusRow,
  unsigned,
} from "./householdPlan";
import { accountLabel, balanceText, countedAccounts, oneDecimal, useMonthYear, wayName, wayWhen } from "./householdReserve";
import {
  Button,
  Buttons,
  Calc,
  type CalcLine,
  Chip,
  ControlRow,
  Footnotes,
  Fn,
  LinkCard,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  Stepper,
  Toggle,
  type Tone,
  useKitFormat,
} from "./kit";
import { usePlanFormat } from "./planFormat";
import { PlanError } from "./planningBudget";
import {
  divisionHolds,
  isNegative,
  isPositive,
  orderPaths,
  pausedKey,
  reserveLevel,
  roundingDiffers,
  staleTodos,
  sumsTo,
  windowSpan,
} from "./reserveView";
import { usePlanPreview } from "./spendingPlay";

type Account = components["schemas"]["Account"];
type HouseholdPlan = components["schemas"]["HouseholdPlan"];
type Reserve = components["schemas"]["Reserve"];

const RESERVE_KINDS = new Set<Account["kind"]>(["bank_current", "bank_savings", "credit_card"]);

export function ReservePanels({ id, ready, detail }: { id: string; ready: PlanReady; detail: Detail }) {
  const r = useT(reserveText);
  let title: string;
  let body: ReactNode;
  switch (id) {
    case "reserve":
      title = r.reserveTitle;
      body = <ReservePanel data={ready.shown} detail={detail} />;
      break;
    case "konten":
      title = r.countsTitle;
      body = <AccountsPanel ready={ready} />;
      break;
    case "wege":
      title = r.waysTitle;
      body = <WaysPanel data={ready.shown} />;
      break;
    case "ziel":
      title = r.changeTarget;
      body = <TargetForm ready={ready} detail={detail} />;
      break;
    case "puffer":
      title = r.bufferFormTitle;
      body = <BufferForm ready={ready} detail={detail} />;
      break;
    default:
      return null;
  }
  return (
    <DetailPanel title={title} backLabel={r.back} onClose={detail.close}>
      {body}
    </DetailPanel>
  );
}

/** „Jun.–Okt.“: the closed months the means run over. */
function useSpan(plan: HouseholdPlan): string {
  const kf = useKitFormat();
  const span = windowSpan(plan.window_from, plan.newest_closed);
  return span.map((month) => kf.shortMonth(month)).join("–");
}

/** The state chip and the target chip of the reserve, as on its card. */
function ReserveChips({ plan, reserve }: { plan: HouseholdPlan; reserve: Reserve }) {
  const r = useT(reserveText);
  const f = usePlanFormat();
  const level = reserveLevel(reserve, plan.above_target);
  const stale = staleTodos(reserve).length > 0;
  return (
    <>
      {stale ? (
        <Chip tone="warn">{r.checkStand}</Chip>
      ) : level === "below" ? (
        <Chip tone="warn">{r.missing(f.euro(reserve.gap))}</Chip>
      ) : level === "above" ? (
        <Chip tone="up">{r.above}</Chip>
      ) : (
        <Chip tone="up">{r.reached}</Chip>
      )}
      <Chip nb>{r.ofTarget(f.euro(reserve.target))}</Chip>
    </>
  );
}

function headTone(plan: HouseholdPlan, reserve: Reserve): Tone {
  const level = reserveLevel(reserve, plan.above_target);
  if (level === "none") return "accent";
  return level === "below" || staleTodos(reserve).length > 0 ? "warn" : "up";
}

// --- frame 6, the reserve's panel -------------------------------------------------------------

function ReservePanel({ data, detail }: { data: PlanData; detail: Detail }) {
  const r = useT(reserveText);
  const f = usePlanFormat();
  const childLink = useChildLink(detail);
  const plan = data.plan;
  const reserve = plan.reserve;
  const span = useSpan(plan);
  if (!reserve) return null;
  const counted = countedAccounts(reserve);
  // An account with money on its way: its statement balance, then that money as its own line
  // (the server's two parts, which make the account's balance; Luis, 3 Dec 2026).
  const transit = new Map((plan.reserve_in_transit ?? []).map((part) => [part.account_id, part]));
  const accountLines: CalcLine[] = counted.flatMap((account, index) => {
    const name = accountLabel(data, account.account_id);
    const moving = transit.get(account.account_id);
    const value = moving ? moving.statement : account.balance;
    const negative = isNegative(value);
    const line: CalcLine = {
      key: account.account_id,
      op: index === 0 ? (negative ? "−" : "") : negative ? "−" : "+",
      label: account.kind === "credit_card" && negative ? r.cardOpen(name) : name,
      value: f.euro(unsigned(value)),
    };
    if (!moving) return [line];
    return [
      line,
      {
        key: `${account.account_id}-transit`,
        op: isNegative(moving.in_transit) ? "−" : "+",
        label: r.inTransitLine(name),
        value: f.euro(unsigned(moving.in_transit)),
      },
    ];
  });
  if (sumsTo(counted.map((account) => account.balance), reserve.amount)) {
    accountLines.push({ key: "sum", op: "=", label: r.reserveToday, value: f.euro(reserve.amount) });
  }
  const depotCounted = counted.some((account) => account.kind === "depot");

  const parts = plan.reserve_need_parts ?? null;
  const needLines: CalcLine[] = parts
    ? [
        { key: "fixed", op: "", label: r.needFixed, value: f.euro(parts.fixed) },
        {
          key: "variable",
          op: isNegative(parts.variable) ? "−" : "+",
          label: r.needVariable,
          value: f.euro(unsigned(parts.variable)),
        },
        ...(isPositive(parts.flat_gap)
          ? [
              {
                key: "flat",
                op: "+" as const,
                label: (
                  <>
                    {r.needFlat} <Fn n={1} />
                  </>
                ),
                value: f.euro(parts.flat_gap),
              },
            ]
          : []),
        ...(sumsTo([parts.fixed, parts.variable, parts.flat_gap], reserve.need)
          ? [{ key: "need", op: "=" as const, label: r.needMonthly, value: f.euro(reserve.need) }]
          : []),
      ]
    : [{ key: "need", op: "", label: r.needMonthly, value: f.euro(reserve.need), result: true }];

  const months = reserve.months ?? null;
  return (
    <>
      <PanelHead
        eyebrow={r.eyebrow}
        number={f.euro(reserve.amount)}
        tone={headTone(plan, reserve)}
        chips={<ReserveChips plan={plan} reserve={reserve} />}
      />
      <PanelBody>
        <PanelStep title={r.step1}>
          <Calc lines={accountLines} label={r.step1} />
          <PanelNote>{depotCounted ? r.depotNoteCounted : r.depotNote}</PanelNote>
        </PanelStep>
        <PanelStep title={r.step2(span)}>
          <Calc lines={needLines} label={r.needMonthly} />
          <LinkCard link={{ href: "/household#d-budget-need" }} label={r.needCategories} sub={`${r.needMonat} › ${r.needCategoriesSub}`} />
          {parts ? (
            <Footnotes
              notes={[...(isPositive(parts.flat_gap) ? [{ n: 1, text: r.flatNote }] : []), { text: r.wantsNote }]}
            />
          ) : (
            <PanelNote>{r.previewNeedNote}</PanelNote>
          )}
        </PanelStep>
        {months != null ? (
          <PanelStep title={r.step3}>
            <Calc
              label={r.step3}
              lines={[
                { key: "reserve", op: "carry", label: r.reserve, value: f.euro(reserve.amount) },
                { key: "need", op: "÷", label: r.needMonthly, value: f.euro(reserve.need) },
                { key: "months", op: "=", label: r.lastsFor, value: r.monthsValue(oneDecimal(months, f.locale)) },
              ]}
            />
          </PanelStep>
        ) : null}
        <PanelStep title={r.step4}>
          <Calc
            label={r.step4}
            lines={[
              { key: "need", op: "carry", label: r.needMonthly, value: f.euro(reserve.need) },
              { key: "months", op: "×", label: r.months, value: f.short(reserve.target_months) },
              { key: "target", op: "=", label: r.target, value: f.euro(reserve.target) },
            ]}
          />
          <Calc
            label={r.step4}
            lines={[
              { key: "reserve", op: "", label: r.reserve, value: f.euro(reserve.amount) },
              { key: "target", op: "−", label: r.target, value: f.euro(reserve.target) },
              isPositive(reserve.gap)
                ? { key: "gap", op: "=", label: r.belowRow, value: f.euro(reserve.gap) }
                : { key: "above", op: "=", label: r.aboveRow, value: f.euro(plan.above_target ?? "0") },
            ]}
          />
          {roundingDiffers(reserve.need, reserve.target_months, reserve.target) ? (
            <PanelNote>{r.roundingNote(f.short(reserve.target_months), f.euro(reserve.need), f.euro(reserve.target))}</PanelNote>
          ) : null}
        </PanelStep>
        <Buttons>
          <Button secondary link={childLink("ziel")}>
            {r.changeTarget}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

// --- frame 7, the accounts' panel -------------------------------------------------------------

interface AccountChoice {
  id: string;
  kind: Account["kind"];
  rental: boolean;
  balance: string | null;
  byDefault: boolean;
}

/** Every account that can count: the private current, savings and card accounts, and the
 * accounts the server offers to add (a depot, the rental account); the depot off by default. */
function accountChoices(data: PlanData): AccountChoice[] {
  const rows = data.plan.reserve?.accounts ?? [];
  const byId = new Map(rows.map((row) => [row.account_id, row]));
  const choices: AccountChoice[] = data.accounts
    .filter((account) => RESERVE_KINDS.has(account.kind) || byId.has(account.id))
    .map((account) => {
      const row = byId.get(account.id);
      return {
        id: account.id,
        kind: account.kind,
        rental: account.purpose === "rental",
        balance: row?.balance ?? null,
        byDefault: row ? row.origin !== "added" : false,
      };
    });
  for (const candidate of data.plan.reserve_candidates ?? []) {
    const known = choices.find((choice) => choice.id === candidate.account_id);
    if (known) {
      known.balance ??= candidate.balance;
      continue;
    }
    choices.push({ id: candidate.account_id, kind: candidate.kind, rental: candidate.rental, balance: candidate.balance, byDefault: false });
  }
  return choices;
}

function AccountsPanel({ ready }: { ready: PlanReady }) {
  const r = useT(reserveText);
  const f = usePlanFormat();
  const kf = useKitFormat();
  const data = ready.shown;
  const plan = data.plan;
  const reserve = plan.reserve;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const saved = fillLevers(ready.data.plan.levers);
  const added = new Set(saved.reserve_accounts?.added ?? []);
  const removed = new Set(saved.reserve_accounts?.removed ?? []);
  // Frame 7's order: the accounts a reserve counts by default first, each part largest balance
  // first, so a debt ends the part and the depot comes last; a switch never moves its row.
  const choices = [...accountChoices(ready.data)].sort(
    (a, b) => Number(b.byDefault) - Number(a.byDefault) || Number(b.balance ?? 0) - Number(a.balance ?? 0),
  );
  const counted = reserve ? countedAccounts(reserve) : [];
  const depotCounted = counted.some((account) => account.kind === "depot");
  const isOn = (choice: AccountChoice) => (choice.byDefault ? !removed.has(choice.id) : added.has(choice.id));

  // A switch saves at once (frame 7 has no „Speichern“): only `reserve_accounts`, built from the
  // saved levers, never from Durchspielen's draft.
  async function toggle(choice: AccountChoice, on: boolean) {
    const nextAdded = new Set(added);
    const nextRemoved = new Set(removed);
    if (choice.byDefault) {
      if (on) nextRemoved.delete(choice.id);
      else nextRemoved.add(choice.id);
    } else if (on) nextAdded.add(choice.id);
    else nextAdded.delete(choice.id);
    const levers: HouseholdLevers = { ...saved, reserve_accounts: { added: [...nextAdded], removed: [...nextRemoved] } };
    setBusy(true);
    setError(null);
    try {
      await ready.saveLevers(["reserve_accounts"], levers);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const rate = plan.levers.value_change?.reserve ?? null;
  const interest = plan.reserve_interest ?? null;
  return (
    <>
      <PanelHead
        eyebrow={r.eyebrow}
        number={r.accountsCount(counted.length)}
        tone="cs"
        chips={
          <>
            {reserve ? <Chip nb>{f.euro(reserve.amount)}</Chip> : null}
            <Chip nb>{depotCounted ? r.depotOn : r.depotOff}</Chip>
          </>
        }
      />
      <PanelBody>
        <PanelStep title={r.accountsStep}>
          <div className="reserve-switches" role="list" aria-label={r.accountsList}>
            {choices.map((choice) => {
              const on = isOn(choice);
              const name = accountLabel(ready.data, choice.id);
              const sub =
                choice.kind === "credit_card"
                  ? r.cardSub
                  : choice.kind === "depot" && !on
                    ? r.depotSub
                    : choice.rental && !on
                      ? r.rentalSub
                      : undefined;
              return (
                <div role="listitem" key={choice.id}>
                  <ControlRow
                    mv
                    label={name}
                    sub={sub}
                    control={
                      <span className="reserve-switch">
                        <b>{choice.balance != null ? balanceText(f, choice.balance) : ""}</b>
                        <Toggle on={on} disabled={busy} label={r.countAccount(name)} tone="cs" onChange={(next) => void toggle(choice, next)} />
                      </span>
                    }
                  />
                </div>
              );
            })}
          </div>
          {busy ? <PanelNote>{r.savingAccounts}</PanelNote> : null}
          {error != null ? <PlanError error={error} /> : null}
          <PanelNote>{r.tickedNote}</PanelNote>
        </PanelStep>
        <PanelStep title={r.interestStep}>
          {rate != null && interest != null && reserve ? (
            <Calc
              label={r.interestStep}
              lines={[
                { key: "reserve", op: "", label: r.reserve, value: f.euro(reserve.amount) },
                { key: "rate", op: "×", label: r.interestRateLabel, value: kf.rate(rate) },
                { key: "months", op: "÷", label: r.perYearMonths, value: "12" },
                { key: "monthly", op: "=", label: r.aboutMonthly, value: f.euro(interest) },
              ]}
            />
          ) : (
            <PanelNote>{r.noInterest}</PanelNote>
          )}
        </PanelStep>
      </PanelBody>
    </>
  );
}

// --- frame 8, the ways' panel -----------------------------------------------------------------

function WaysPanel({ data }: { data: PlanData }) {
  const r = useT(reserveText);
  const t = useT(planning);
  const f = usePlanFormat();
  const monthYear = useMonthYear();
  const plan = data.plan;
  const reserve = plan.reserve;
  const span = useSpan(plan);
  if (!reserve) return null;
  const generic = data.mode === "generic";
  const plans = plan.plans ?? [];
  const investable = surplusRow(plan, "investable")?.amount ?? null;
  const left = plan.investable_left ?? null;
  const savedLines: CalcLine[] = generic
    ? plans.length > 0
      ? [{ key: "plans", op: "", label: r.plansTogether, value: f.euro(plan.already_invested) }]
      : []
    : plans.map((p, index) => ({
        key: p.key,
        op: index === 0 ? "" : "+",
        label: r.planRow(planName(p, data.accounts, t)),
        value: f.euro(p.monthly),
      }));
  if (left != null) {
    savedLines.push({
      key: "rest",
      op: savedLines.length === 0 ? (isNegative(left) ? "−" : "") : isNegative(left) ? "−" : "+",
      label: r.restRow,
      value: f.euro(unsigned(left)),
    });
  }
  const parts = generic ? [plans.length > 0 ? plan.already_invested : "0", left] : [...plans.map((p) => p.monthly), left];
  if (investable != null && sumsTo(parts, investable)) {
    savedLines.push({ key: "saved", op: "=", label: r.savedRow, value: f.euro(investable) });
  }
  const horizon = plan.levers.horizon_months ?? 60;
  const paths = orderPaths(plan.paths ?? []);
  const others = generic
    ? []
    : (plan.paths_others ?? []).map((key) => planName(plans.find((p) => p.key === key), data.accounts, t));

  return (
    <>
      <PanelHead
        eyebrow={r.eyebrow}
        number={f.euro(reserve.gap)}
        tone="warn"
        chips={
          <>
            <Chip tone="warn">{r.missingChip}</Chip>
            <Chip nb>{r.atOf(f.euro(reserve.amount), f.euro(reserve.target))}</Chip>
          </>
        }
      />
      <PanelBody>
        <PanelStep title={r.waysStep1}>
          <Calc
            label={r.waysStep1}
            lines={[
              { key: "target", op: "", label: r.target, value: f.euro(reserve.target) },
              { key: "amount", op: "−", label: r.reserveToday, value: f.euro(reserve.amount) },
              { key: "gap", op: "=", label: r.missingRow, value: f.euro(reserve.gap) },
            ]}
          />
        </PanelStep>
        {savedLines.length > 0 ? (
          <PanelStep title={r.waysStep2(span)}>
            <Calc label={r.savedRow} lines={savedLines} />
            <PanelNote>{r.restNote}</PanelNote>
          </PanelStep>
        ) : null}
        {paths.map((path, index) => {
          const key = pausedKey(path.key);
          const perMonth = path.to_reserve_first_month;
          const divide =
            path.key === "as_is"
              ? r.divideRest
              : path.key === "reserve_first"
                ? r.divideAll
                : generic || !key
                  ? r.divideRestAndOne
                  : r.divideRestAnd(planName(plans.find((p) => p.key === key), data.accounts, t));
          const holds = divisionHolds(reserve.gap, perMonth, path.months_needed);
          const lines: CalcLine[] = holds
            ? [
                { key: "gap", op: "carry", label: r.missingRow, value: f.euro(reserve.gap) },
                { key: "per", op: "÷", label: divide, value: f.euro(perMonth) },
                // 33d v5 frame 8 tints only „Voll im“; „= Monate“ is a plain row.
                { key: "months", op: "=", label: r.months, value: String(path.months_needed), result: false },
                { key: "full", op: "carry", label: r.fullIn, value: monthYear(path.reached as string), result: true },
              ]
            : [
                { key: "gap", op: "carry", label: r.missingRow, value: f.euro(reserve.gap) },
                { key: "per", op: "", label: r.intoReserve, value: isPositive(perMonth) ? f.euro(perMonth) : r.wayNothing },
                path.reached
                  ? { key: "full", op: "carry", label: r.fullIn, value: monthYear(path.reached), result: true }
                  : { key: "full", op: "carry", label: r.notInSight, value: wayWhen(path, horizon, r, monthYear), result: true },
              ];
          return (
            <section key={path.key} data-path={path.key} className="reserve-way-step">
              <PanelStep title={r.wayStep(index + 3, wayName(path, data, r, t))}>
                <Calc label={wayName(path, data, r, t)} lines={lines} />
                {!holds && isPositive(perMonth) ? <PanelNote>{r.monthByMonth}</PanelNote> : null}
                {key ? <PanelNote>{r.pausedNote}</PanelNote> : null}
                {index === paths.length - 1 ? <PanelNote>{r.noneBetter}</PanelNote> : null}
              </PanelStep>
            </section>
          );
        })}
        <Footnotes
          notes={[
            ...(others.length > 0 ? [{ text: r.othersNote(others.join(", ")) }] : []),
            ...(isPositive(plan.paths_on_rental_account) ? [{ text: r.rentalNote(f.euro(plan.paths_on_rental_account)) }] : []),
            ...(plan.flat_change ? [{ text: r.flatLater(monthYear(plan.flat_change.month)) }] : []),
          ]}
        />
        <Buttons>
          <Button secondary link={{ href: HOUSEHOLD_PLAY }}>
            {r.toPlay}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

// --- frames 9 and 9b, the two forms -----------------------------------------------------------

function FormButtons({ busy, disabled, onCancel }: { busy: boolean; disabled: boolean; onCancel: () => void }) {
  const r = useT(reserveText);
  return (
    <Buttons>
      <Button type="submit" disabled={busy || disabled}>
        {busy ? r.saving : r.save}
      </Button>
      <Button type="button" secondary disabled={busy} onClick={onCancel}>
        {r.cancel}
      </Button>
    </Buttons>
  );
}

/** Saves `keys` of `levers` over the stored default; afterwards the reserve's panel (the target
 * form, opened from it), or back where the form came from (the buffer, opened from its own card:
 * Luis's test of 2 Dec 2026 found it landing on the reserve's panel). */
function useLeverSave(
  ready: PlanReady,
  detail: Detail,
  keys: readonly (keyof HouseholdLevers)[],
  after: "reserve" | "back" = "reserve",
) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function save(event: FormEvent<HTMLFormElement>, levers: HouseholdLevers) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await ready.saveLevers(keys, levers);
      if (after === "reserve") detail.open("reserve");
      else detail.back();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, save };
}

function TargetForm({ ready, detail }: { ready: PlanReady; detail: Detail }) {
  const r = useT(reserveText);
  const f = usePlanFormat();
  const ids = useId();
  const childLink = useChildLink(detail);
  const [initial] = useState(() => fillLevers(ready.data.plan.levers));
  const [levers, setLevers] = useState(initial);
  const [rateText, setRateText] = useState(() => percentText(initial.value_change?.reserve));
  const [rateError, setRateError] = useState<string | undefined>(undefined);
  const rateInput = useRef<HTMLInputElement>(null);
  const { busy, error, save } = useLeverSave(ready, detail, RESERVE_KEYS);
  const changed = RESERVE_KEYS.some((key) => JSON.stringify(levers[key]) !== JSON.stringify(initial[key]));
  const preview = usePlanPreview(ready.data.plan, levers, changed);
  const shown = changed ? preview.withChanges : ready.data.plan;
  const reserve = shown.reserve ?? ready.data.plan.reserve;
  const target = halves(levers.reserve_target_months);
  const setTarget = (next: number) =>
    setLevers((previous) => ({ ...previous, reserve_target_months: String(Math.max(1, Math.min(48, next)) / 2) }));
  const months = f.short(String(target / 2));

  function applyRate(raw: string) {
    setRateText(raw);
    if (raw.trim() === "") {
      setRateError(undefined);
      setLevers((previous) => ({ ...previous, value_change: { ...previous.value_change, reserve: null } }));
      return;
    }
    const parsed = toSignedRate(raw, 3);
    if (!parsed.ok) {
      setRateError(parsed.message);
      return;
    }
    // A savings account's rate: slightly negative to 10 % (Luis, 3 Dec 2026; ±50 % was the
    // funds' and crypto's range and read as implausible here). The server keeps the wider
    // range shared with them.
    if (Number(parsed.value) < -0.01 || Number(parsed.value) > 0.1) {
      setRateError(r.rateRange);
      return;
    }
    setRateError(undefined);
    setLevers((previous) => ({ ...previous, value_change: { ...previous.value_change, reserve: parsed.value } }));
  }

  const counted = (ready.data.plan.reserve?.accounts ?? []).filter((account) => account.origin !== "removed");
  const depotCounted = counted.some((account) => account.kind === "depot");
  return (
    <form onSubmit={(event) => void save(event, levers)} aria-label={r.changeTarget}>
      <PanelHead
        eyebrow={r.eyebrow}
        number={<span data-testid="reserve-new-target">{f.euro(reserve?.target)}</span>}
        tone="accent"
        chips={<Chip nb>{r.monthsOfNeeds(months)}</Chip>}
      />
      <PanelBody>
        {/* Frame 9 draws the form as one card: months, the rate, the accounts and the new target. */}
        <section className="k-card k-step-block reserve-form">
          <h3 className="k-step">{r.monthsField}</h3>
          <Stepper
            value={months}
            changed={levers.reserve_target_months !== initial.reserve_target_months}
            lessLabel={r.monthsDown}
            moreLabel={r.monthsUp}
            onLess={target > 1 ? () => setTarget(target - 1) : undefined}
            onMore={target < 48 ? () => setTarget(target + 1) : undefined}
          />
          <PanelNote>{r.monthsHint}</PanelNote>
          {/* Frame 9: one box „2 %“, the unit beside the typed value; no hint, an error when invalid. */}
          <div className={rateError ? "field field-invalid reserve-rate" : "field reserve-rate"}>
            <label htmlFor={`${ids}-rate`}>{r.rateField}</label>
            {/* A tap anywhere in the box types into the field (Luis, 2 Dec 2026: only the
                narrow input at its left took a tap). */}
            <span className="reserve-rate-box" onClick={() => rateInput.current?.focus()}>
              <input
                ref={rateInput}
                id={`${ids}-rate`}
                type="text"
                inputMode="decimal"
                size={Math.max(1, rateText.length)}
                style={{ width: `${Math.max(1, rateText.length)}ch` }}
                value={rateText}
                aria-invalid={rateError ? true : undefined}
                aria-describedby={rateError ? `${ids}-rate-error` : undefined}
                onChange={(event) => applyRate(event.target.value)}
              />
              <span aria-hidden="true">%</span>
            </span>
            {rateError ? (
              <ul className="field-errors" id={`${ids}-rate-error`}>
                <li>{rateError}</li>
              </ul>
            ) : null}
          </div>
          <h3 className="k-step">{r.accountsField}</h3>
          <LinkCard link={childLink("konten")} label={r.accountsValue(counted.length, depotCounted)} />
          {reserve ? (
            <Calc
              label={r.newTarget}
              lines={[
                { key: "need", op: "", label: r.needMonthly, value: f.euro(reserve.need) },
                { key: "months", op: "×", label: r.months, value: months },
                { key: "target", op: "=", label: r.newTarget, value: f.euro(reserve.target) },
              ]}
            />
          ) : null}
        </section>
        {error != null ? <PlanError error={error} /> : null}
        {preview.error != null && changed ? <PlanError error={preview.error} /> : null}
        <FormButtons busy={busy} disabled={!changed || rateError !== undefined || preview.pending} onCancel={detail.back} />
      </PanelBody>
    </form>
  );
}

function BufferForm({ ready, detail }: { ready: PlanReady; detail: Detail }) {
  const r = useT(reserveText);
  const f = usePlanFormat();
  const [initial] = useState(() => fillLevers(ready.data.plan.levers));
  const [levers, setLevers] = useState(initial);
  const { busy, error, save } = useLeverSave(ready, detail, BUFFER_KEYS, "back");
  const changed = BUFFER_KEYS.some((key) => JSON.stringify(levers[key]) !== JSON.stringify(initial[key]));
  const preview = usePlanPreview(ready.data.plan, levers, changed);
  const shown = changed ? preview.withChanges : ready.data.plan;
  const amount = surplusRow(shown, "buffer")?.amount ?? null;
  const percent = Number(levers.buffer_percent);
  const setPercent = (next: number) => setLevers((previous) => ({ ...previous, buffer_percent: String(Math.max(0, Math.min(50, next))) }));
  const value = amount != null ? f.euro(unsigned(amount)) : "–";
  return (
    <form onSubmit={(event) => void save(event, levers)} aria-label={r.bufferFormTitle}>
      <PanelHead
        eyebrow={r.eyebrow}
        number={<span data-testid="reserve-buffer-amount">{value}</span>}
        tone="accent"
        chips={<Chip nb>{r.perMonthChip}</Chip>}
      />
      <PanelBody>
        <PanelStep title={r.bufferField}>
          {/* The setting stays a percent (`buffer_percent`); beside it, what it means in euros, the
              plan's own buffer row of the preview, following each tap. */}
          <div className="reserve-buffer-step">
            <Stepper
              value={f.percentValue(levers.buffer_percent)}
              changed={levers.buffer_percent !== initial.buffer_percent}
              lessLabel={r.bufferDown}
              moreLabel={r.bufferUp}
              onLess={percent > 0 ? () => setPercent(percent - 5) : undefined}
              onMore={percent < 50 ? () => setPercent(percent + 5) : undefined}
            />
            <span className="reserve-buffer-euro" data-testid="reserve-buffer-euro">
              {r.bufferAbout(value)}
            </span>
          </div>
          <PanelNote>{r.bufferHint}</PanelNote>
          <PanelNote>{r.bufferNote}</PanelNote>
        </PanelStep>
        {/* Not drawn in 33d v5 frame 9b: the savings plans' own amounts and pauses, the only place
            to change them (`plan_overrides`, saved with the buffer as before). */}
        <section className="k-card k-step-block reserve-plans">
          <SavingsPlans data={ready.data} draft={levers} setDraft={setLevers} />
        </section>
        <Footnotes notes={[{ text: r.bufferStepNote }]} />
        {error != null ? <PlanError error={error} /> : null}
        {preview.error != null && changed ? <PlanError error={preview.error} /> : null}
        <FormButtons busy={busy} disabled={!changed || preview.pending} onCancel={detail.back} />
      </PanelBody>
    </form>
  );
}
