// „Behalten“ on a proposed cut (phase 10 §7.18 (c), D331): the button on each cut of Monat's
// „Vorschlag“ and „Budget prüfen“ panels and of Ziel's plan, the folded list „Behalten (n) ▾“
// with „Nicht mehr behalten“, and what is still missing with the two ways out. POST
// /household-budget/keep stores the answer (a keep on a cut of the adopted plan's budget adopts
// the plan again, its collision asked as on adopting); every figure is the server's.
"use client";

import { useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { useBudgetWrite, type Resolutions } from "@/components/budgetCollision";
import { negative, nonZero, unsigned } from "@/components/householdMonthCards";
import { Button, type CalcLine, Card, CardHead, CategoryRow, Fold, OneLine, PanelNote, useKitFormat } from "@/components/kit";
import { useLoad } from "@/components/useLoad";
import { useT } from "@/i18n";
import { budgetKeep } from "@/i18n/budgetKeep";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { HOUSEHOLD_GOAL } from "@/lib/planningRoutes";

import "./budgetKeep.css";

type BudgetKept = components["schemas"]["BudgetKept"];
type BudgetLineChange = components["schemas"]["BudgetLineChange"];
type KeptPlan = components["schemas"]["GoalKeptPlan"];
type KeepKind = components["schemas"]["BudgetKeepKind"];
type KeepAnswer = components["schemas"]["BudgetKeepAnswer"];
type KeepMessages = (typeof budgetKeep)["de"];
type BudgetBridge = components["schemas"]["GoalBudgetBridge"];
type CutsBridge = components["schemas"]["GoalCutsBridge"];
type Kf = ReturnType<typeof useKitFormat>;

/** The target of a cut row: its fixed payment, else its category. */
export function keepTarget(c: BudgetLineChange): { kind: KeepKind; key: string } {
  return c.fixed_key != null ? { kind: "fixed", key: c.fixed_key } : { kind: "category", key: c.key };
}

/** POST /household-budget/keep, then `onDone` (the caller reloads what it shows). `onBusy` hears
 * when a keep starts and ends, so a save beside it can wait (§7.18 (c), D349). */
export function useKeep(onDone: () => void, onBusy?: (busy: boolean) => void) {
  const { run, dialog } = useBudgetWrite<unknown>();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  async function send(kind: KeepKind, key: string, answer: KeepAnswer) {
    if (busy != null) return;
    setBusy(`${kind}:${key}`);
    onBusy?.(true);
    setError(null);
    try {
      const answered = await run((resolutions?: Resolutions) =>
        ok(api.POST("/api/household-budget/keep", { body: { kind, key, answer, ...(resolutions ? { resolutions } : {}) } })),
      );
      if (answered !== null) onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
      onBusy?.(false);
    }
  }
  return { send, busy, error, dialog };
}

export type Keeper = ReturnType<typeof useKeep>;

/** „Behalten“ on one cut row, small and in the accent colour, under the row's own line. */
export function KeepButton({ change, keeper }: { change: BudgetLineChange; keeper: Keeper }) {
  const t = useT(budgetKeep);
  const { kind, key } = keepTarget(change);
  const busy = keeper.busy === `${kind}:${key}`;
  return (
    <button
      type="button"
      className="kb-keep"
      data-testid="budget-keep"
      disabled={keeper.busy != null}
      aria-busy={busy}
      onClick={() => void keeper.send(kind, key, "keep")}
    >
      {busy ? t.keeping : t.keep}
    </button>
  );
}

/** „Behalten (n) ▾“: the kept items, folded, each with „Nicht mehr behalten“; null without one. */
export function KeptCard({
  kept,
  keeper,
  label,
}: {
  kept: BudgetKept[];
  keeper: Keeper;
  label: (key: string) => string;
}) {
  const t = useT(budgetKeep);
  const kf = useKitFormat();
  if (kept.length === 0) return null;
  const rows = kept.map((k) => {
    const key = k.fixed_key ?? k.key;
    // §7.24 (b) 4 (D358): which other cuts grow so the plan still gets its money
    const covers = (k.covered_by ?? []).map((c) => t.coverItem(kf.euro(c.more), c.name || c.label || label(c.key)));
    return (
      <CategoryRow
        bare
        key={`${k.kind}-${key}`}
        label={k.name || k.label || label(k.key)}
        sub={
          <>
            {t.keptSub(kf.shortDay(k.kept_on))}{" "}
            <button
              type="button"
              className="kb-keep"
              data-testid="budget-release"
              disabled={keeper.busy != null}
              onClick={() => void keeper.send(k.kind, key, "release")}
            >
              {t.release}
            </button>
            {covers.length > 0 ? (
              <span className="kb-covered" data-testid="budget-kept-covered">
                {" "}
                {t.coveredBy(covers.join(", "))}
              </span>
            ) : null}
          </>
        }
        figure={k.amount != null ? kf.euro(k.amount) : ""}
      />
    );
  });
  // the card's head names them; past five rows the rest folds (rule 10)
  return (
    <Card label={t.keptTitle(kept.length)}>
      <div data-testid="budget-kept">
        <CardHead>{t.keptTitle(kept.length)}</CardHead>
        {rows.length > 5 ? (
          <Fold openLabel={t.allKept(rows.length)} closeLabel={t.fewerKept} more={rows.slice(5)}>
            {rows.slice(0, 5)}
          </Fold>
        ) : (
          rows
        )}
      </div>
      <PanelNote>{t.keptNote}</PanelNote>
    </Card>
  );
}

/** GET /household-goal/details for Monat's panels (the bridge line, what is still missing);
 * null while it loads or without a goal. */
export function useGoalDetails() {
  return useLoad(loadGoalDetails).data ?? null;
}

type GoalDetails = NonNullable<ReturnType<typeof useGoalDetails>>;

/** §7.18 (c) 4 on Monat: what the plan still misses with the keeps, the goal's ways out and the
 * way to Ziel (the server's `kept_plan`, as Ziel's plan panel shows it). */
export function KeptMissingLine({
  details,
  kept,
  label,
}: {
  details: GoalDetails | null;
  kept: BudgetKept[];
  label: (key: string) => string;
}) {
  const t = useT(budgetKeep);
  const kf = useKitFormat();
  const keptPlan = details?.kept_plan;
  if (!keptPlan) return null;
  return (
    <KeptMissing
      keptPlan={keptPlan}
      kept={kept}
      label={label}
      monthYear={(month) => `${kf.monthName(month)} ${month.slice(0, 4)}`}
      goalLink={
        <Button secondary link={{ href: `${HOUSEHOLD_GOAL}#d-ziel-festlegen` }}>
          {t.changeGoal} ›
        </Button>
      }
    />
  );
}

/** The keep's errors and the collision question; render once in the panel. */
export function KeepFeedback({ keeper }: { keeper: Keeper }) {
  return (
    <>
      {keeper.error != null ? <ErrorNotice error={keeper.error} /> : null}
      {keeper.dialog}
    </>
  );
}

/** §7.18 (c) 4: what the plan still misses with the keeps, and the two ways out. */
export function KeptMissing({
  keptPlan,
  kept,
  label,
  monthYear,
  goalLink,
}: {
  keptPlan: KeptPlan;
  kept: BudgetKept[];
  label: (key: string) => string;
  monthYear: (month: string) => string;
  goalLink?: ReactNode;
}) {
  const t = useT(budgetKeep);
  const kf = useKitFormat();
  const names = kept.map((k) => k.name || k.label || label(k.key));
  const missing = kf.euro(keptPlan.missing);
  return (
    <Card variant="top" tone="warn" label={t.missingTitle}>
      <div data-testid="kept-missing">
        <CardHead icon="!">{t.missingTitle}</CardHead>
        <OneLine>{names.length > 0 ? t.missingWithout(names.join(t.and), missing) : t.missingPlain(missing)}</OneLine>
        <OneLine>{keptPlan.later != null ? t.later(monthYear(keptPlan.later)) : t.laterNever}</OneLine>
        {keptPlan.smaller_months != null ? (
          <OneLine>{t.smallerMonths(keptPlan.smaller_months)}</OneLine>
        ) : keptPlan.smaller != null ? (
          <OneLine>{t.smaller(kf.euro(keptPlan.smaller))}</OneLine>
        ) : null}
        {goalLink}
      </div>
    </Card>
  );
}

const loadGoalDetails = () => ok(api.GET("/api/household-goal/details")).catch(() => null);

/** §7.18 (d) 3: Monat's line under the identity, chain 1 of the plan (GET /household-goal/details
 * `budget_bridge`), shown only when the bridge is of the budget the identity shows. */
export function BudgetBridgeLine({ source, details }: { source: BudgetBridge["source"]; details: GoalDetails | null }) {
  const t = useT(budgetKeep);
  const kf = useKitFormat();
  const bridge = details?.budget_bridge;
  if (!bridge || bridge.source !== source) return null;
  const flat = nonZero(bridge.rental_cash)
    ? `${negative(bridge.rental_cash) ? "−" : "+"} ${t.bridgeLine(kf.euro(unsigned(bridge.rental_cash)), kf.euro(bridge.buffer), kf.euro(bridge.invested))}`
    : t.bridgeLineNoFlat(kf.euro(bridge.buffer), kf.euro(bridge.invested));
  return (
    <div className="kb-bridge" data-testid="budget-bridge-line">
      <OneLine>{flat}</OneLine>
      <OneLine>
        {negative(bridge.extra_saving)
          ? t.bridgeLine2Short(kf.euro(bridge.plan), kf.euro(unsigned(bridge.extra_saving)))
          : t.bridgeLine2(kf.euro(bridge.plan), kf.euro(bridge.extra_saving))}
      </OneLine>
    </div>
  );
}

/** §7.18 (d) 1: chain 1 on Ziel's plan panel, every line the server's (S + C − P = W; of it M
 * the plan and X saved on top, or short of the plan when X is below 0). */
export function budgetBridgeLines(t: KeepMessages, kf: Kf, b: BudgetBridge): CalcLine[] {
  const lines: CalcLine[] = [{ key: "saving", op: "", label: t.bridgeSaving, value: kf.euro(b.saving) }];
  if (nonZero(b.rental_cash))
    lines.push({ key: "flat", op: negative(b.rental_cash) ? "−" : "+", label: t.bridgeFlat, value: kf.euro(unsigned(b.rental_cash)) });
  lines.push({ key: "buffer", op: "−", label: t.bridgeBuffer, value: kf.euro(b.buffer) });
  lines.push({ key: "invested", op: "=", label: t.bridgeInvested, value: kf.euro(b.invested) });
  lines.push({ key: "plan", op: "", label: t.bridgePlan, value: kf.euro(b.plan) });
  lines.push(
    negative(b.extra_saving)
      ? { key: "extra", op: "", label: t.bridgeShort, value: kf.euro(unsigned(b.extra_saving)) }
      : { key: "extra", op: "", label: t.bridgeExtra, value: kf.euro(b.extra_saving) },
  );
  return lines;
}

/** §7.18 (d) 2: chain 2, why the cuts are as large as they are; parts of 0 are left out. */
export function cutsBridgeLines(t: KeepMessages, kf: Kf, b: CutsBridge): CalcLine[] {
  const parts: [string, string, string][] = [
    ["extra", t.cutsExtra, b.extra],
    ["buffer", t.cutsBuffer, b.buffer_on_extra],
    ["refunds", t.cutsRefunds, b.refunds],
    ["fixed", t.cutsFixedAbove, b.fixed_above_mean],
    ["rounding", t.cutsRounding, b.rounding],
    ["overshoot", t.cutsOvershoot, b.overshoot],
  ];
  const lines: CalcLine[] = [];
  for (const [key, label, value] of parts) {
    if (key !== "extra" && !nonZero(value)) continue;
    const first = lines.length === 0;
    lines.push({ key, op: first ? "" : negative(value) ? "−" : "+", label, value: kf.euro(first ? value : unsigned(value)) });
  }
  lines.push({ key: "cuts", op: "=", label: t.cutsTotal, value: kf.euro(b.cuts) });
  return lines;
}
