"use client";

// Haushalt › Ziel's side panels in the redesign (phase 10 §7.14, mockup 33c version 17 frames
// 12–22, without 16 and 19): the plan, the goal and its words, when the goal comes, the
// assumptions, the risks, the return needed, what to do, the plan saved, and the path. Each step is
// a card; every euro is the server's (D269), and an "=" row is drawn only when the server's parts
// add up to its total (reserveView.sumsTo, goalView.diffHolds). What the server does not send yet
// (the net worth's pieces, what grows by itself, the past windows' returns) is left out.

import { type ReactNode } from "react";

import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { goalText } from "@/i18n/goal";
import { goalPathText } from "@/i18n/goalPath";
import { goalScreenText } from "@/i18n/goalScreen";
import { planPageText } from "@/i18n/planPage";
import { HOUSEHOLD_PLAN_PAGE, RATE_LEVER } from "@/lib/planningRoutes";

import { type Detail, useChildLink } from "./DetailPanel";
import { type PathView } from "./goalPathWord";
import { actionOf, diffHolds, hasPlan, largestDelay, monthOf, monthsBetween, wordTone } from "./goalView";
import { type GoalExtras, lastRow, useDayYear, useDelayText, useMonthYear, ZIEL_IDS } from "./householdGoalScreen";
import {
  Button,
  Buttons,
  Calc,
  type CalcLine,
  Chip,
  FigureRow,
  Fold,
  LinkCard,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  RowList,
  type Tone,
  useKitFormat,
  YearTable,
} from "./kit";
import { usePlanFormat } from "./planFormat";
import { foldRows, isPositive, sumsTo } from "./reserveView";

type HouseholdGoal = components["schemas"]["HouseholdGoal"];
type GoalWord = components["schemas"]["GoalWord"];
type HouseholdPlan = components["schemas"]["HouseholdPlan"];
type BudgetSide = components["schemas"]["BudgetSide"];

const MONTH_TAB = "/household?tab=monat";
const RATES_HREF = `/assets#${RATE_LEVER}`;
const PROPERTY_HREF = "/assets?tab=immobilie";

export interface GoalPanelProps {
  goal: HouseholdGoal;
  view: PathView | null;
  extras: GoalExtras;
  /** The household plan PlanProvider read (the split's shares). */
  plan: HouseholdPlan | null;
  detail: Detail;
  adopt: () => void;
  adopting: boolean;
  adoptError: ReactNode;
}

/** The panel's title for an id of the redesign, or null when the id is not one of them (or has
 * nothing to show). */
export function useGoalPanelTitle(): (id: string, props: GoalPanelProps) => string | null {
  const t = useT(goalScreenText);
  return (id, { goal, view, extras }) => {
    const path = view?.path ?? null;
    switch (id) {
      case ZIEL_IDS.plan:
        return view && hasPlan(view.state) ? t.planTitle : null;
      case ZIEL_IDS.words:
        return goal.goal ? t.goalTitle : null;
      case ZIEL_IDS.when:
        return goal.goal && goal.issue == null ? (path?.plan_reached && view && hasPlan(view.state) ? t.whenTitle : t.asNowTitle) : null;
      case ZIEL_IDS.assumptions:
        return extras.plan || path ? t.assumptionsTitle : null;
      case ZIEL_IDS.risks:
        return extras.plan?.risks ? t.risksTitle : null;
      case ZIEL_IDS.returnNeeded:
        return path?.return_needed ? t.returnTitle : null;
      case ZIEL_IDS.todo:
        return view && path ? t.doTitle : null;
      case ZIEL_IDS.saved:
        return view?.adopted ? t.savedTitle : null;
      case ZIEL_IDS.path:
        return lastRow(extras)?.path_net_worth != null ? t.pathTitle : null;
      default:
        return null;
    }
  };
}

export function GoalPanelBody({ id, ...props }: GoalPanelProps & { id: string }) {
  switch (id) {
    case ZIEL_IDS.plan:
      return <PlanPanel {...props} />;
    case ZIEL_IDS.words:
      return <WordsPanel {...props} />;
    case ZIEL_IDS.when:
      return <WhenPanel {...props} />;
    case ZIEL_IDS.assumptions:
      return <AssumptionsPanel {...props} />;
    case ZIEL_IDS.risks:
      return <RisksPanel {...props} />;
    case ZIEL_IDS.returnNeeded:
      return <ReturnPanel {...props} />;
    case ZIEL_IDS.todo:
      return <TodoPanel {...props} />;
    case ZIEL_IDS.saved:
      return <SavedPanel {...props} />;
    case ZIEL_IDS.path:
      return <PathPanel {...props} />;
    default:
      return null;
  }
}

/** The panel's steps numbered as 33c writes them („1 · Was fehlt“), counting only the steps
 * that show. */
function stepNumbers(): (title: string) => string {
  let n = 0;
  return (title) => `${++n} · ${title}`;
}

/** The budget the plan names: the saved one once the plan is adopted and still current, else the
 * proposal the adopt would save (§7.15 ruling 2). */
function planSide(props: GoalPanelProps): BudgetSide | null {
  const sides = props.extras.budget?.sides ?? null;
  if (!sides) return null;
  if (props.view?.current && sides.saved) return sides.saved;
  return sides.proposal;
}

/** Ø income − the budget = saved, its "=" only when the server's three figures hold. */
function useBudgetLines(income: string | null | undefined, side: BudgetSide | null, label?: string): CalcLine[] {
  const t = useT(goalScreenText);
  const p = usePlanFormat();
  if (income == null || side == null) return [];
  const holds = diffHolds(income, side.total, side.saving);
  const name = label ?? t.plannedSaving;
  return [
    { key: "income", op: "", label: t.meanIncome, value: p.euro(income) },
    { key: "budget", op: "−", label: t.budget, value: p.euro(side.total) },
    holds
      ? { key: "saving", op: "=", label: name, value: p.euro(side.saving) }
      : { key: "saving", op: "", label: name, value: p.euro(side.saving), result: true },
  ];
}

/** Frame 12 (12b): how the plan comes about, from what the server sends: the reserve above its
 * target, what the goal needs a month, the plan from the budget, where it goes, what is invested
 * today and the most that can be invested. */
function PlanPanel(props: GoalPanelProps) {
  const { goal, view, extras, plan } = props;
  const t = useT(goalScreenText);
  const num = stepNumbers();
  const tp = useT(goalPathText);
  const p = usePlanFormat();
  const monthYear = useMonthYear();
  const childLink = useChildLink(props.detail);
  const side = planSide(props);
  // The budget's saving is the plan (§7.15 ruling 2): one "=" row then, named as 33c frame 12 does.
  const samePlan = side != null && view?.monthly != null && sumsTo([side.saving], view.monthly);
  const budgetLines = useBudgetLines(extras.budget?.income, side, samePlan ? t.planMonthly : undefined);
  if (!view) return null;
  const path = view.path;
  const due = goal.goal ? monthYear(goal.goal.due_month) : "";
  const heute = extras.plan?.heute ?? null;
  const save = actionOf(path, "save_monthly");
  const shares = plan?.investment_split?.shares ?? null;
  const above = path.above_target ?? heute?.above_target ?? null;
  const c = path.ceiling;
  const ceilingHolds = sumsTo(
    [c.income, c.rental_cash, `-${c.need}`, `-${c.wants_kept}`, `-${c.other_spending}`, `-${c.buffer}`].map((v) => v.replace(/^--/, "")),
    c.ceiling,
  );
  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        number={p.euro(view.monthly)}
        tone="go"
        sub={goal.noetig != null ? t.planHeadSub(p.euro(goal.noetig)) : t.planHeadPlain}
      />
      <PanelBody>
        {heute?.reserve_target != null ? (
          <PanelStep title={num(t.stepReserve)}>
            <Calc
              label={t.stepReserve}
              lines={[
                { key: "reserve", op: "", label: t.reserveToday, value: p.euro(heute.reserve) },
                { key: "target", op: "−", label: t.reserveTarget, value: p.euro(heute.reserve_target) },
                diffHolds(heute.reserve, heute.reserve_target, above)
                  ? { key: "once", op: "=", label: t.investOnce, value: p.euro(above) }
                  : { key: "once", op: "", label: t.investOnce, value: p.euro(isPositive(above) ? above : "0"), result: true },
              ]}
            />
          </PanelStep>
        ) : null}
        {goal.noetig != null ? (
          <PanelStep title={num(t.stepNeed)}>
            <Calc
              label={t.stepNeed}
              lines={[
                ...(goal.months_left != null ? [{ key: "months", op: "" as const, label: t.monthsUntil(due), value: String(goal.months_left) }] : []),
                { key: "need", op: "", label: t.needMonthly, value: p.euro(goal.noetig), result: true },
              ]}
            />
            <PanelNote>{t.needNote(due)}</PanelNote>
          </PanelStep>
        ) : null}
        <PanelStep title={num(t.stepPlan)}>
          {budgetLines.length > 0 ? <Calc label={t.stepPlan} lines={budgetLines} /> : null}
          {samePlan ? null : (
            <Calc label={t.planMonthly} lines={[{ key: "plan", op: "", label: t.planMonthly, value: p.euro(view.monthly), result: true }]} />
          )}
          <PanelNote>{side ? t.planNote : t.noBudget}</PanelNote>
          <PanelNote>{t.monthNote}</PanelNote>
        </PanelStep>
        {save?.amount_depot != null && save.amount_crypto != null ? (
          <PanelStep title={num(t.stepWhere)}>
            <RowList>
              <FigureRow label={shares ? t.share(t.funds, p.percentValue(shares.depot)) : t.funds} figure={p.euro(save.amount_depot)} />
              <FigureRow label={shares ? t.share(t.crypto, p.percentValue(shares.crypto)) : t.crypto} figure={p.euro(save.amount_crypto)} />
            </RowList>
          </PanelStep>
        ) : null}
        {path.today ? (
          <PanelStep title={num(t.stepToday)}>
            <RowList>
              <FigureRow label={t.investedToday} figure={p.euro(path.today.invested)} />
              <FigureRow label={t.savedNotInvested} figure={p.euro(path.today.saved_not_invested)} />
            </RowList>
          </PanelStep>
        ) : null}
        <PanelStep title={num(t.stepCeiling)}>
          <Calc
            label={t.stepCeiling}
            lines={[
              { key: "income", op: "", label: tp.rowIncome, value: p.euro(c.income) },
              { key: "rental", op: "+", label: tp.rowRental, value: p.euro(c.rental_cash) },
              { key: "need", op: "−", label: tp.rowNeed, value: p.euro(c.need) },
              { key: "wants", op: "−", label: tp.rowWants, value: p.euro(c.wants_kept) },
              { key: "other", op: "−", label: tp.rowOther, value: p.euro(c.other_spending) },
              { key: "buffer", op: "−", label: tp.rowBuffer, value: p.euro(c.buffer) },
              ceilingHolds
                ? { key: "ceiling", op: "=", label: tp.rowCeiling, value: p.euro(c.ceiling) }
                : { key: "ceiling", op: "", label: tp.rowCeiling, value: p.euro(c.ceiling), result: true },
            ]}
          />
        </PanelStep>
        <LinkCard link={{ href: HOUSEHOLD_PLAN_PAGE }} label={t.planPage} sub={t.planPageSub} />
        <Buttons>
          <Button secondary link={childLink(ZIEL_IDS.basis)}>
            {t.changeSplit}
          </Button>
          <Button secondary link={{ href: RATES_HREF }}>
            {t.changeRates}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

/** Frame 13: how far the net worth is, and the four words, today's marked. */
function WordsPanel(props: GoalPanelProps) {
  const { goal } = props;
  const t = useT(goalScreenText);
  const num = stepNumbers();
  const g = useT(goalText);
  const p = usePlanFormat();
  const monthYear = useMonthYear();
  const childLink = useChildLink(props.detail);
  const set = goal.goal;
  if (!set) return null;
  const current: GoalWord | null = props.view ? (hasPlan(props.view.state) ? (props.view.state === "on_track" ? "on_track" : "feasible") : props.view.state === "ambitious" ? "ambitious" : "hardly") : goal.word ?? null;
  const words: { word: GoalWord; name: string; text: string }[] = [
    { word: "on_track", name: g.onTrack, text: t.wordOnTrack },
    { word: "feasible", name: g.feasible, text: t.wordFeasible },
    { word: "ambitious", name: g.ambitious, text: t.wordAmbitious },
    { word: "hardly", name: g.hardly, text: t.wordHardly },
  ];
  const target = goal.target ?? set.target;
  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        number={goal.percent != null ? p.percentValue(goal.percent) : p.euro(target)}
        tone={wordTone(current)}
        sub={goal.value_today != null ? t.goalHeadSub(p.euro(goal.value_today), p.euro(target), monthYear(set.due_month)) : undefined}
      />
      <PanelBody>
        {goal.value_today != null && goal.percent != null ? (
          <PanelStep title={num(t.stepHowFar)}>
            <Calc
              label={t.stepHowFar}
              lines={[
                { key: "nw", op: "carry", label: t.netWorth, value: p.euro(goal.value_today) },
                { key: "goal", op: "÷", label: t.goal, value: p.euro(target) },
                { key: "pct", op: "=", label: t.reachedLabel, value: p.percentValue(goal.percent) },
              ]}
            />
          </PanelStep>
        ) : null}
        <PanelStep title={num(t.stepWords)}>
          <ul className="zgoal-words" aria-label={t.stepWords}>
            {words.map((row) => (
              <li key={row.word} className="zgoal-wrow" data-current={row.word === current ? "true" : undefined}>
                <Chip tone={wordTone(row.word)}>{row.name}</Chip>
                <span>{row.text}</span>
              </li>
            ))}
          </ul>
          <PanelNote>{t.wordNote}</PanelNote>
          <PanelNote>{t.wordRule}</PanelNote>
        </PanelStep>
        <Buttons>
          <Button secondary link={childLink(ZIEL_IDS.form)}>
            {t.changeGoal}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

/** Frame 15: when the goal comes, the net worth year by year (the server's points; the first
 * year over the goal marked) and each sale. */
function WhenPanel(props: GoalPanelProps) {
  const { goal, view } = props;
  const t = useT(goalScreenText);
  const num = stepNumbers();
  const p = usePlanFormat();
  const monthYear = useMonthYear();
  const set = goal.goal;
  if (!set) return null;
  const due = set.due_month;
  const withPlan = view != null && hasPlan(view.state) && view.path.plan_reached != null && !(view.adopted?.moved && view.followed);
  const reached = withPlan ? view.path.plan_reached! : (goal.reached ?? null);
  let sub: string | undefined;
  if (reached) {
    const n = monthsBetween(reached, due);
    sub = n > 0 ? t.whenHeadBefore(n, monthYear(due)) : n < 0 ? t.whenHeadAfter(-n, monthYear(due)) : t.whenHeadAt(monthYear(due));
  }
  const points = goal.path ?? [];
  const reachedYear = reached ? reached.slice(0, 4) : null;
  const hasRoute = points.some((point) => point.balanced != null);
  const rows = points.map((point) => ({
    key: point.month,
    year: (
      <>
        {point.month.endsWith("-12") ? point.month.slice(0, 4) : monthYear(point.month)}
        {reachedYear && point.month.startsWith(reachedYear) && !withPlan ? (
          <>
            {" "}
            <Chip tone="up">{t.atGoalTag}</Chip>
          </>
        ) : null}
      </>
    ),
    a: p.euro(point.as_is),
    b: hasRoute && point.balanced != null ? p.euro(point.balanced) : "",
  }));
  const { shown, folded } = foldRows(rows);
  const head: [ReactNode, ReactNode, ReactNode] = [t.colYear, t.colAsNow, hasRoute ? t.colPlan : ""];
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={reached ? monthYear(reached) : t.notWithin} tone="up" sub={sub} />
      <PanelBody>
        <PanelStep title={num(t.stepUntil(due.slice(0, 4)))}>
          <Calc
            label={t.stepUntil(due.slice(0, 4))}
            lines={[
              ...(goal.value_today != null ? [{ key: "today", op: "" as const, label: t.netWorthToday, value: p.euro(goal.value_today) }] : []),
              { key: "due", op: "", label: t.netWorthAt(monthYear(due)), value: p.euro(goal.projected), result: true },
            ]}
          />
          {(goal.sales ?? []).length > 0 ? (
            <RowList>
              {(goal.sales ?? []).map((sale) => (
                <FigureRow key={sale.year} label={t.sale(sale.year)} figure={p.euro(sale.net_proceeds)} />
              ))}
            </RowList>
          ) : null}
          <PanelNote>{t.untilNote}</PanelNote>
        </PanelStep>
        {rows.length > 0 ? (
          <PanelStep title={num(t.stepYears)}>
            <Fold
              openLabel={t.more(rows.length)}
              closeLabel={t.fewer}
              more={folded.length > 0 ? <YearTable head={["", "", ""]} rows={folded} /> : undefined}
            >
              <YearTable head={head} rows={shown} label={t.stepYears} />
            </Fold>
          </PanelStep>
        ) : null}
      </PanelBody>
    </>
  );
}

/** Frame 17: the typed mix's return, the rest of the net worth's rates and how often the house
 * prices reached a property's rate; the buttons to the rates, the split and the property. */
function AssumptionsPanel(props: GoalPanelProps) {
  const { view, extras, plan } = props;
  const t = useT(goalScreenText);
  const num = stepNumbers();
  const pp = useT(planPageText);
  const kf = useKitFormat();
  const p = usePlanFormat();
  const childLink = useChildLink(props.detail);
  const a = extras.plan?.assumptions ?? null;
  const typed = view?.path.typed_rate ?? null;
  const shares = plan?.investment_split?.shares ?? null;
  const signed = (rate: string) => (rate.startsWith("-") ? kf.rate(rate) : `+${kf.rate(rate)}`);
  const mix: CalcLine[] = [];
  if (a?.rates.depot != null) mix.push({ key: "depot", op: "", label: shares ? t.share(t.funds, p.percentValue(shares.depot)) : t.funds, value: kf.rate(a.rates.depot) });
  if (a?.rates.crypto != null) mix.push({ key: "crypto", op: "", label: shares ? t.share(t.crypto, p.percentValue(shares.crypto)) : t.crypto, value: kf.rate(a.rates.crypto) });
  if (typed != null) mix.push({ key: "typed", op: "", label: t.inYear, value: kf.rate(typed), result: true });
  const history = (a?.properties ?? []).filter((property) => property.house_prices != null);
  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        number={typed != null ? kf.rate(typed) : t.noRates}
        tone="accent"
        sub={shares ? t.assumptionsHeadSub(p.percentValue(shares.depot), p.percentValue(shares.crypto)) : t.assumptionsHeadPlain}
      />
      <PanelBody>
        {mix.length > 0 ? (
          <PanelStep title={num(t.stepMix)}>
            <Calc label={t.stepMix} lines={mix} />
            <PanelNote>{t.noRateNote}</PanelNote>
          </PanelStep>
        ) : null}
        {a ? (
          <PanelStep title={num(t.stepRest)}>
            <RowList>
              {a.rates.reserve != null ? <FigureRow label={t.reserve} figure={t.perYear(kf.rate(a.rates.reserve))} /> : null}
              {(a.properties ?? []).map((property) => (
                <FigureRow
                  key={property.key}
                  label={`${property.label ?? pp.propertyKind(property.kind)} · ${property.kept ? t.kept : t.soldIn(property.sale_year ?? 0)}`}
                  figure={property.value_change != null ? t.perYear(signed(property.value_change)) : "–"}
                />
              ))}
            </RowList>
          </PanelStep>
        ) : null}
        {history.length > 0 ? (
          <PanelStep title={num(t.stepHistory)}>
            <RowList>
              {history.map((property) => (
                <FigureRow
                  key={property.key}
                  label={`${t.houses} · ${property.label ?? pp.propertyKind(property.kind)}`}
                  figure={t.windowsReached(property.house_prices!.reached, property.house_prices!.windows)}
                />
              ))}
            </RowList>
            <PanelNote>{t.windowsNote(history[0]!.house_prices!.window_years)}</PanelNote>
          </PanelStep>
        ) : null}
        <Buttons>
          <Button secondary link={{ href: RATES_HREF }}>
            {t.changeRates}
          </Button>
          <Button secondary link={childLink(ZIEL_IDS.basis)}>
            {t.changeSplit}
          </Button>
          <Button secondary link={{ href: PROPERTY_HREF }}>
            {t.propertyScenario}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

/** Frame 18: each risk as the plan's month plus the delay, ending on the month the goal would
 * then come. */
function RisksPanel(props: GoalPanelProps) {
  const t = useT(goalScreenText);
  const num = stepNumbers();
  const kf = useKitFormat();
  const monthYear = useMonthYear();
  const delay = useDelayText();
  const risks = props.extras.plan?.risks ?? null;
  if (!risks) return null;
  const most = largestDelay(risks);
  const base = risks.base_reached;
  const typed = props.view?.path.typed_rate ?? null;
  const weak = risks.weak_markets;
  const worst = Object.values(weak.worst ?? {});
  const step = (
    key: string,
    title: string,
    row: string,
    risk: { available: boolean; reached?: string | null; delay_months?: number | null; not_until?: string | null },
  ) => (
    <PanelStep key={key} title={num(title)}>
      {risk.available && base && risk.delay_months != null && risk.reached ? (
        <Calc
          label={title}
          lines={[
            { key: "plan", op: "", label: t.planAt, value: monthYear(base) },
            { key: "delay", op: "+", label: row, value: t.delayMonths(risk.delay_months) },
            { key: "at", op: "=", label: t.atGoal, value: monthYear(risk.reached) },
          ]}
        />
      ) : (
        <RowList>
          <FigureRow label={row} figure={delay(risk)} />
        </RowList>
      )}
    </PanelStep>
  );
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={most != null && most > 0 ? t.upTo(most) : t.noDelay} tone="warn" sub={t.risksHeadSub} />
      <PanelBody>
        {step("weak", t.weakPlain, worst.length === 1 && typed != null ? t.weakRow(kf.rate(worst[0]!), kf.rate(typed)) : t.weakRowPlain, weak)}
        {step("income", t.incomeGap(risks.income_gap.months), t.incomeRow(risks.income_gap.months), risks.income_gap)}
        {step("repair", t.repairPlain, risks.repair.amount ? t.repairRow(kf.euro(risks.repair.amount)) : t.repairPlain, risks.repair)}
      </PanelBody>
    </>
  );
}

/** Frame 20 (Ehrgeizig): the most that can be invested a month, the return that would close the
 * goal with it, and how often the household's mix reached it. */
function ReturnPanel(props: GoalPanelProps) {
  const { goal, view } = props;
  const t = useT(goalScreenText);
  const num = stepNumbers();
  const kf = useKitFormat();
  const p = usePlanFormat();
  if (!view?.path.return_needed) return null;
  const path = view.path;
  const due = goal.goal?.due_month ?? "";
  const monthYear = (month: string) => `${kf.shortMonth(month)} ${month.slice(0, 4)}`;
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={kf.rate(path.return_needed!)} tone="warn" sub={t.returnHeadSub(p.euro(path.ceiling.ceiling))} />
      <PanelBody>
        <PanelStep title={num(t.stepMost)}>
          <Calc label={t.stepMost} lines={[{ key: "most", op: "", label: t.mostMonthly, value: p.euro(path.ceiling.ceiling), result: true }]} />
        </PanelStep>
        <PanelStep title={num(t.stepReturn)}>
          <Calc
            label={t.stepReturn}
            lines={[
              { key: "most", op: "carry", label: t.mostMonthly, value: p.euro(path.ceiling.ceiling) },
              { key: "goal", op: "", label: `${t.goal} ${due ? monthYear(due) : ""}`, value: p.euro(goal.target) },
              { key: "rate", op: "=", label: t.returnNeeded, value: kf.rate(path.return_needed!) },
            ]}
          />
        </PanelStep>
        <PanelStep title={num(t.stepHow)}>
          {view.windows != null && view.reached_windows != null ? (
            <RowList>
              <FigureRow label={path.window_years != null ? t.windowsNote(path.window_years) : t.returnNeeded} figure={t.windowsReached(view.reached_windows, view.windows)} />
            </RowList>
          ) : (
            <PanelNote>{t.noHistory}</PanelNote>
          )}
          {path.mix_today_share != null && path.mix_future_share != null ? (
            <RowList>
              <FigureRow label={t.mixToday} figure={p.percentValue(path.mix_today_share)} />
              <FigureRow label={t.mixFuture} figure={p.percentValue(path.mix_future_share)} />
            </RowList>
          ) : null}
        </PanelStep>
      </PanelBody>
    </>
  );
}

/** One step of „Was ihr tun müsst“: what to do, the grey line under it, and its amount. */
function DoRow({ n, label, sub }: { n: number; label: ReactNode; sub?: ReactNode }) {
  return (
    <FigureRow
      lead={
        <span className="zgoal-n" aria-hidden="true">
          {n}
        </span>
      }
      label={label}
      sub={sub}
    />
  );
}

/** Frames 21, 21b: what to do, once today and each month, what adopting changes on each tab, and
 * „Diesen Plan übernehmen“. */
function TodoPanel(props: GoalPanelProps) {
  const { view, extras } = props;
  const t = useT(goalScreenText);
  const num = stepNumbers();
  const p = usePlanFormat();
  const kf = useKitFormat();
  if (!view) return null;
  const path = view.path;
  const side = planSide(props);
  const save = actionOf(path, "save_monthly");
  const keep = actionOf(path, "keep_reserve");
  const now = actionOf(path, "invest_now");
  const heute = extras.plan?.heute ?? null;
  const once = now?.amount ?? path.above_target ?? null;
  const onceDepot = now?.amount_depot ?? path.above_target_depot ?? null;
  const onceCrypto = now?.amount_crypto ?? path.above_target_crypto ?? null;
  const row = view.current ? lastRow(extras) : null;
  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        number={p.euro(view.monthly)}
        tone="go"
        sub={isPositive(once) ? t.doHeadOnce(p.euro(once)) : t.doHeadSub}
        chips={row ? <Chip tone="up">{t.doneIn(kf.monthName(monthOf(row.month_end)))}</Chip> : undefined}
      />
      <PanelBody>
        <PanelStep title={num(t.stepDo)}>
          <RowList label={t.stepDo}>
            <DoRow n={1}
              label={t.once(p.euro(isPositive(once) ? once : "0"))}
              sub={
                isPositive(once) && onceDepot != null && onceCrypto != null
                  ? t.split(p.euro(onceDepot), p.euro(onceCrypto))
                  : heute
                    ? t.onceNone(p.euro(heute.reserve))
                    : undefined
              }
            />
            <DoRow n={2}
              label={t.monthly(p.euro(save?.amount ?? view.monthly))}
              sub={save?.amount_depot != null && save.amount_crypto != null ? t.split(p.euro(save.amount_depot), p.euro(save.amount_crypto)) : undefined}
            />
            {keep?.amount != null ? <DoRow n={3} label={keep.within_target === false ? t.fill(p.euro(keep.amount)) : t.keep(p.euro(keep.amount))} /> : null}
            {side ? <DoRow n={keep?.amount != null ? 4 : 3} label={t.stayBudget(p.euro(side.total))} sub={t.wantsOf(p.euro(side.want))} /> : null}
          </RowList>
        </PanelStep>
        <PanelStep title={num(t.stepChanges)}>
          <RowList>
            <FigureRow label={t.tabMonth} sub={side ? t.tabMonthText(p.euro(side.total), p.euro(side.saving)) : undefined} />
            <FigureRow label={t.tabGoal} sub={t.tabGoalText} />
            <FigureRow label={t.tabPlay} sub={t.tabPlayText} />
          </RowList>
          <PanelNote>{side ? t.savedNote(p.euro(side.total), p.euro(side.saving)) : t.savedNotePlain}</PanelNote>
        </PanelStep>
        {path.adoptable && !view.current ? (
          <div className="zgoal-btn">
            <Button onClick={props.adopt} disabled={props.adopting}>
              {props.adopting ? t.adopting : view.adopted ? t.adoptNew : t.adopt}
            </Button>
          </div>
        ) : null}
        {props.adoptError}
      </PanelBody>
    </>
  );
}

/** Frame 21c: the plan and its budget saved together; Monat reads against it from now on. */
function SavedPanel(props: GoalPanelProps) {
  const t = useT(goalScreenText);
  const num = stepNumbers();
  const p = usePlanFormat();
  const saved = props.extras.budget?.sides?.saved ?? null;
  const lines = useBudgetLines(props.extras.budget?.income, saved);
  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        number={saved ? p.euro(saved.total) : props.view ? p.euro(props.view.monthly) : "–"}
        tone="up"
        sub={saved ? t.savedHeadSub : t.savedNotePlain}
        chips={saved ? <Chip tone="up">{t.savingChip(p.euro(saved.saving))}</Chip> : undefined}
      />
      <PanelBody>
        {lines.length > 0 ? (
          <PanelStep title={num(t.savedTitle)}>
            <Calc label={t.savedTitle} lines={lines} />
          </PanelStep>
        ) : null}
        <Buttons>
          <Button link={{ href: MONTH_TAB }}>{t.toMonth} ›</Button>
          <Button secondary onClick={props.detail.close}>
            {t.done}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

/** Frame 22: the last month-end's net worth against the plan's path, then month by month. */
function PathPanel(props: GoalPanelProps) {
  const t = useT(goalScreenText);
  const num = stepNumbers();
  const p = usePlanFormat();
  const kf = useKitFormat();
  const monthYear = useMonthYear();
  const dayYear = useDayYear();
  const rows = (props.extras.tracking?.rows ?? []).filter((row) => row.path_net_worth != null);
  const last = rows.length > 0 ? rows[rows.length - 1]! : null;
  if (!last) return null;
  const gap = last.net_worth_gap;
  const behind = isPositive(gap);
  const tone: Tone = behind ? "warn" : "up";
  const table = [...rows].reverse().map((row) => ({
    key: row.month_end,
    year: monthYear(monthOf(row.month_end)),
    a: p.euro(row.net_worth),
    b: p.euro(row.path_net_worth),
  }));
  const { shown, folded } = foldRows(table);
  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        number={behind ? `−${p.euro(gap)}` : t.onPathWord}
        tone={tone}
        sub={t.atDay(behind ? t.belowPath : t.onPath, dayYear(last.month_end))}
      />
      <PanelBody>
        <PanelStep title={num(t.stepEnd(kf.monthName(monthOf(last.month_end))))}>
          <Calc
            label={t.stepEnd(kf.monthName(monthOf(last.month_end)))}
            lines={[
              { key: "nw", op: "", label: t.netWorthOn(dayYear(last.month_end)), value: p.euro(last.net_worth) },
              { key: "path", op: "−", label: t.pathOfPlan, value: p.euro(last.path_net_worth) },
              ...(behind && diffHolds(last.path_net_worth, last.net_worth, gap)
                ? [{ key: "gap", op: "=" as const, label: t.belowRow, value: `−${p.euro(gap)}` }]
                : []),
            ]}
          />
        </PanelStep>
        <PanelStep title={num(t.stepMonths)}>
          <Fold openLabel={t.older(folded.length)} closeLabel={t.fewer} more={folded.length > 0 ? <YearTable head={["", "", ""]} rows={folded} /> : undefined}>
            <YearTable head={[t.colMonth, t.colNetWorth, t.colPath]} rows={shown} label={t.stepMonths} />
          </Fold>
          {props.view?.monthly ? <PanelNote>{t.pathNoteInvest(p.euro(props.view.monthly))}</PanelNote> : null}
          <PanelNote>{t.pathNote}</PanelNote>
        </PanelStep>
      </PanelBody>
    </>
  );
}
