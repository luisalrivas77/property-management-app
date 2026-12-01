// The running month's forecast on Haushalt › Monat (phase 10 §7.14, D319; Luis 1 Dec 2026:
// „Forecast“): the side panels of „Einkommen“ and „Voraussichtlich frei zum Anlegen“ while the
// month runs and GET /household-budget serves `running.forecast`. Each income source and each
// spending group says whether it counts what is booked („bisher X“) or the usual month („üblich
// Y“), then the chain income − spending − repayment = what will likely be free, then the plan.
// Every figure is the server's (BudgetForecast, D269); nothing here sums or subtracts money.
"use client";

import type { ReactNode } from "react";

import type { components } from "@/api/types";
import {
  categoryLabel,
  groupLabel,
  type MonthState,
  negative,
  nonZero,
  unsigned,
  useMonthWords,
} from "@/components/householdMonthCards";
import { Calc, type CalcLine, Chip, Fn, Footnotes, PanelBody, PanelHead, PanelStep, useKitFormat } from "@/components/kit";
import { useT } from "@/i18n";
import { monthText } from "@/i18n/householdMonth";
import { forecastText } from "@/i18n/monthForecast";

type BudgetForecast = components["schemas"]["BudgetForecast"];
type BudgetForecastBasis = components["schemas"]["BudgetForecastBasis"];

/** The running month's forecast, when the server sent one for the month shown. */
export function monthForecast(state: MonthState): BudgetForecast | null {
  return state.running ? (state.budget?.forecast ?? null) : null;
}

/** „Prognose“, the chip on every forecast figure. */
export function ForecastChip({ nb }: { nb?: boolean }) {
  const f = useT(forecastText);
  return (
    <Chip neutral={!nb} nb={nb}>
      {f.chip}
    </Chip>
  );
}

function useForecastLines(forecast: BudgetForecast) {
  const f = useT(forecastText);
  const kf = useKitFormat();
  const counted = (basis: BudgetForecastBasis, amount: string) =>
    basis === "usual" ? f.usual(kf.euro(unsigned(amount))) : f.soFar(kf.euro(unsigned(amount)));

  const income: CalcLine[] = forecast.sources.map((s, i) => ({
    key: s.category ?? "flat",
    op: i === 0 ? (negative(s.amount) ? "−" : "") : negative(s.amount) ? "−" : "+",
    label: s.category ? categoryLabel(s.category) : f.flatNet,
    value: counted(s.basis, s.amount),
  }));
  income.push({ op: "=", label: f.incomeLine, value: `≈ ${kf.euro(forecast.income)}` });

  const spending: CalcLine[] = forecast.groups.map((g, i) => {
    // A group counted at its usual month with spending already booked says so beside its name.
    const label: ReactNode =
      g.basis === "usual" && nonZero(g.actual) ? (
        <>
          {groupLabel(g.group)} <span className="muted">· {f.soFar(kf.euro(g.actual))}</span>
        </>
      ) : (
        groupLabel(g.group)
      );
    return { key: `${g.key}:${g.group}`, op: i === 0 ? "" : "+", label, value: counted(g.basis, g.amount) };
  });
  if (nonZero(forecast.one_off)) spending.push({ key: "one-off", op: spending.length === 0 ? "" : "+", label: f.oneOffs, value: kf.euro(forecast.one_off) });
  spending.push({ op: "=", label: f.spendingLine, value: `≈ ${kf.euro(forecast.spending)}` });
  return { income, spending };
}

/** „Einkommen“'s panel while the month runs with a forecast: the sources, each „bisher“ or
 * „üblich“, adding up to the forecast income. */
export function ForecastIncomePanel({ state, forecast }: { state: MonthState; forecast: BudgetForecast }) {
  const m = useT(monthText);
  const f = useT(forecastText);
  const { kf, longShort } = useMonthWords(state);
  const { income } = useForecastLines(forecast);
  return (
    <>
      <PanelHead eyebrow={m.eyebrow(longShort)} number={`≈ ${kf.euro(forecast.income)}`} tone="up" chips={[<ForecastChip key="forecast" nb />]} />
      <PanelBody>
        <PanelStep title={f.stepIncome}>
          <Calc label={f.stepIncome} lines={income} />
          <Footnotes notes={[{ text: f.incomeNote }, { text: f.finalNote }]} />
        </PanelStep>
      </PanelBody>
    </>
  );
}

/** „Voraussichtlich frei zum Anlegen“'s panel while the month runs with a forecast: income and
 * spending by the month's end, the loan's repayment, what will likely be free, then the plan. */
export function ForecastFreePanel({ state, forecast }: { state: MonthState; forecast: BudgetForecast }) {
  const m = useT(monthText);
  const f = useT(forecastText);
  const { kf, longShort } = useMonthWords(state);
  const { income, spending } = useForecastLines(forecast);
  const plan = state.budget?.plan ?? null;
  const difference = forecast.plan_difference ?? null;
  const free: CalcLine[] = [
    { op: "", label: f.incomeLine, value: `≈ ${kf.euro(forecast.income)}` },
    { op: "−", label: f.spendingLine, value: `≈ ${kf.euro(forecast.spending)}` },
  ];
  const repayment = nonZero(forecast.principal);
  if (repayment)
    free.push({
      op: "−",
      label: (
        <>
          {m.principal}
          <Fn n={1} />
        </>
      ),
      value: kf.euro(forecast.principal),
    });
  free.push({ op: "=", label: m.estimateLine, value: `≈ ${kf.euro(forecast.free)}` });
  const chips: ReactNode[] = [<ForecastChip key="forecast" nb />];
  if (plan != null)
    chips.push(
      <Chip key="plan" nb>
        {m.planChip(kf.euro(plan))}
      </Chip>,
    );
  let planLines: CalcLine[] | null = null;
  if (plan != null && difference != null) {
    planLines = [{ op: "carry", label: m.estimateLine, value: `≈ ${kf.euro(forecast.free)}` }];
    // The plan compares the usual month, without one-offs (MonthFreeCard's closed months too).
    if (nonZero(forecast.one_off)) planLines.push({ op: "+", label: f.oneOffs, value: kf.euro(forecast.one_off) });
    planLines.push(
      { op: "−", label: m.planLine, value: kf.euro(plan) },
      { op: "=", label: negative(difference) ? m.underPlanLineSoon : m.overPlanLineSoon, value: `≈ ${kf.signedEuro(difference)}` },
    );
  }
  const notes: { n?: number; text: ReactNode }[] = [{ text: f.spendingNote }, { text: f.finalNote }];
  if (repayment) notes.unshift({ n: 1, text: m.principalNote });
  return (
    <>
      <PanelHead eyebrow={m.eyebrow(longShort)} number={`≈ ${kf.euro(forecast.free)}`} tone="up" chips={chips} />
      <PanelBody>
        <PanelStep title={`1 · ${f.stepIncome}`}>
          <Calc label={f.stepIncome} lines={income} />
          <Footnotes notes={[{ text: f.incomeNote }]} />
        </PanelStep>
        <PanelStep title={`2 · ${f.stepSpending}`}>
          <Calc label={f.stepSpending} lines={spending} />
        </PanelStep>
        <PanelStep title={`3 · ${f.stepFree}`}>
          <Calc label={f.stepFree} lines={free} />
          {planLines ? null : <Footnotes notes={notes} />}
        </PanelStep>
        {planLines ? (
          <PanelStep title={`4 · ${m.stepPlan}`}>
            <Calc label={m.stepPlan} lines={planLines} />
            <Footnotes notes={notes} />
          </PanelStep>
        ) : null}
      </PanelBody>
    </>
  );
}
