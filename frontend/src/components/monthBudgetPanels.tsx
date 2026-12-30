// The budget's side panels on Haushalt › Monat (phase 10 §7.14, mockup 33a v12 frames 12–17):
// „Euer Budget“ (12), Notwendiges and Wünsche this month (13, 15), a category's subcategories
// over the window (14), Sparen (15b), „Ziele ändern“ (16) and „Kategorien verschieben“ (17).
// Every euro figure is the server's (D269): GET /household-budget (BudgetView: the window's lines,
// their groups and codes, `running` with the month's groups, `saving_destinations`), GET
// /household/lines for a code's payments and GET /household/recurring for a fixed payment's
// question. Nothing here sums or subtracts money; a bar's width, an order and a target's step of
// one point are display arithmetic only. The targets and the classes are saved through the plan's
// `saveLevers` (D274), as the old goals and class panels saved them.
"use client";

import { useCallback, useMemo, useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { toCents } from "@/components/cashflow";
import {
  DetailPanel,
  useChildLink,
  type Detail,
} from "@/components/DetailPanel";
import {
  categoryLabel,
  groupLabel,
  groupTone,
  letter,
  loadLines,
  negative,
  ONE_OFF_YEAR_SUFFIX,
  usePaymentLink,
  unsigned,
  useMonthWords,
  type MonthState,
} from "@/components/householdMonthCards";
import { BudgetBridgeLine, useGoalDetails } from "@/components/budgetKeep";
import { budgetLabelOf, identityLines, savedApplies, type FixedBudgetView } from "@/components/fixedBudget";
import {
  ABO_PREFIX,
  AiSubscriptionPanel,
  FixedPaymentPanel,
  FixedPaymentsCard,
  GoalCheckCard,
  JudgedCard,
  VariableCard,
} from "@/components/fixedBudgetLine";
import { type PlanReady } from "@/components/householdPlan";
import {
  loadRecurring,
  postSeriesMark,
  seriesId,
} from "@/components/householdRecurring";
import {
  Bar,
  BigFigure,
  Button,
  Buttons,
  Calc,
  Card,
  CardFoot,
  CardHead,
  CategoryRow,
  Chip,
  ControlRow,
  Dot,
  Fold,
  Footnotes,
  OneLine,
  PanelBody,
  PanelHead,
  PanelNote,
  PaymentRow,
  RowList,
  SegSwitch,
  Stepper,
  SubCategory,
  type CalcLine,
  type Status,
  type Tone,
  useKitFormat,
} from "@/components/kit";
import { usePlanFormat } from "@/components/planFormat";
import { ONE_OFF_SHEET } from "@/components/planningBudget";
import { LoadingLine } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useT } from "@/i18n";
import { budgetPanels } from "@/i18n/budgetPanels";
import { fixedBudget } from "@/i18n/fixedBudget";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { HOUSEHOLD_PLAY } from "@/lib/planningRoutes";

type BudgetView = components["schemas"]["BudgetView"];
type BudgetLine = components["schemas"]["BudgetLine"];
type BudgetCode = components["schemas"]["BudgetCode"];
type BudgetClass = components["schemas"]["BudgetClass"];
type BudgetTargets = components["schemas"]["BudgetTargets"];
type BudgetReference = components["schemas"]["BudgetReference"];
type BudgetFixedPayment = components["schemas"]["BudgetFixedPayment"];
type AllocationCategory = components["schemas"]["AllocationCategory"];
type CategoryPayment = components["schemas"]["CategoryPayment"];
type BudgetRunningCode = components["schemas"]["BudgetRunningCode"];
type Messages = (typeof budgetPanels)["de"];

/** The budget's panel ids of `#d-monatsbudget-<id>` that open „Euer Budget“ (frame 12); `puffer`
 * leads to Reserve. */
const BUDGET_IDS = ["offen", "rest"];
/** A Variabel group's panel under `#d-budget-var-<class>.<group>` (§7.56 2, frame 17.2). */
const VARIABLE_PREFIX = "var-";
/** „Kategorien verschieben“ under `#d-budget-<id>`, from Notwendiges, Wünsche or the budget. */
const MOVE_PREFIX = "verschieben";
/** A list of more than five rows shows four and folds the rest (mockups README rule 10). */
const FOLD_AFTER = 5;

type LineKey = "need" | "want";

/** Which of the panels a hash opens, or null for none of them. */
export type BudgetPanelKind =
  | { frame: "budget" }
  | { frame: "line"; key: LineKey }
  | { frame: "saving" }
  | { frame: "group"; key: LineKey; group: string; variable?: boolean }
  | { frame: "move"; key: LineKey }
  | { frame: "abo"; key: string }
  | { frame: "goals" };

/** The panel for the open ids: the budget's (`monatsbudget`), a class's (`budget`) and the
 * goals' (`goals`, its one-off sheet left to the plan's own panel). */
export function budgetPanelKind(ids: {
  budget: string | null;
  budgetClass: string | null;
  goals: string | null;
}): BudgetPanelKind | null {
  if (ids.goals !== null && ids.goals !== ONE_OFF_SHEET)
    return { frame: "goals" };
  const id = ids.budgetClass;
  if (id === "need" || id === "want") return { frame: "line", key: id };
  // §7.18 (f) 3, frame 11: an AI series' own panel, opened from Notwendiges or Wünsche
  if (id !== null && id.startsWith(ABO_PREFIX)) return { frame: "abo", key: id.slice(ABO_PREFIX.length) };
  if (id === "saving") return { frame: "saving" };
  if (id === MOVE_PREFIX || id === `${MOVE_PREFIX}-need`)
    return { frame: "move", key: "need" };
  if (id === `${MOVE_PREFIX}-want`) return { frame: "move", key: "want" };
  if (id !== null) {
    // §7.56 2 (D662, frame 17.2): a Variabel group opens its payments of the month
    const variable = id.startsWith(VARIABLE_PREFIX);
    const [key, group] = (variable ? id.slice(VARIABLE_PREFIX.length) : id).split(".");
    if ((key === "need" || key === "want") && group)
      return variable ? { frame: "group", key, group, variable } : { frame: "group", key, group };
  }
  if (ids.budget !== null && BUDGET_IDS.includes(ids.budget))
    return { frame: "budget" };
  return null;
}

/** The detail kinds the panels link to and close. */
export interface BudgetPanelDetails {
  budget: Detail;
  budgetClass: Detail;
  goals: Detail;
  oneOff: Detail;
  free: Detail;
}

const LINE_TONE: Record<string, Tone> = {
  need: "cn",
  want: "cw",
  saving: "cs",
  uncategorized: "muted",
  one_off: "co",
};

function lineName(b: Messages, key: string): string {
  return key === "need"
    ? b.need
    : key === "want"
      ? b.want
      : key === "saving"
        ? b.saving
        : key === "one_off"
          ? b.oneOffRow("")
          : b.uncategorized;
}

function markStatus(line: { mark?: { colour: string } | null }): Status | null {
  const colour = line.mark?.colour;
  return colour === "green" ? "good" : colour === "amber" ? "ok" : null;
}

/** „Jun.–Okt.“: the window's first and last closed month. */
function useSpan(view: BudgetView): string {
  const kf = useKitFormat();
  const months = view.window.months ?? [];
  const first = months[0];
  const last = months[months.length - 1];
  if (!first || !last) return "";
  return first === last
    ? kf.shortMonth(first)
    : `${kf.shortMonth(first)}–${kf.shortMonth(last)}`;
}

function lineOf(view: BudgetView, key: string): BudgetLine | undefined {
  return (view.lines ?? []).find((line) => line.key === key);
}

/** A money figure with its sign only when it is negative. */
function money(
  kf: { euro: (v: string) => string; signedEuro: (v: string) => string },
  value: string,
): string {
  return negative(value) ? kf.signedEuro(value) : kf.euro(value);
}

/**
 * The open budget panel (frames 12–17) in its DetailPanel, or null when `kind` opens none or the
 * budget has no window yet (the plan's own panel then says why).
 */
export function MonthBudgetPanels({
  kind,
  view,
  state,
  ready,
  details,
  fixed,
  onChanged,
}: {
  kind: BudgetPanelKind;
  view: BudgetView | undefined;
  state: MonthState;
  ready: PlanReady | null;
  details: BudgetPanelDetails;
  /** GET /household-budget/fixed of the month running today (phase 10 §7.15 (g)), once read. */
  fixed?: FixedBudgetView;
  onChanged: () => void;
}): ReactNode {
  const b = useT(budgetPanels);
  const close =
    kind.frame === "goals"
      ? details.goals.close
      : kind.frame === "budget"
        ? details.budget.close
        : details.budgetClass.close;
  const title =
    kind.frame === "budget"
      ? b.title
      : kind.frame === "line"
        ? lineName(b, kind.key)
        : kind.frame === "saving"
          ? b.saving
          : kind.frame === "group"
            ? groupLabel(kind.group)
            : kind.frame === "move"
              ? b.moveTitle
              : kind.frame === "abo"
                ? (() => {
                    const row = view && fixedRow(view, kind.key)?.row;
                    return (row?.name || row?.label) || b.household;
                  })()
                : b.goalsTitle;
  if (view === undefined) {
    return (
      <DetailPanel title={title} backLabel={b.household} onClose={close}>
        <LoadingLine />
      </DetailPanel>
    );
  }
  if (view.income == null) return null;
  return (
    <DetailPanel title={title} backLabel={b.household} onClose={close}>
      {kind.frame === "budget" ? (
        <BudgetPanel view={view} state={state} details={details} fixed={fixed} />
      ) : null}
      {kind.frame === "line" ? (
        <LinePanel
          lineKey={kind.key}
          view={view}
          state={state}
          details={details}
          fixed={fixed}
          onChanged={onChanged}
        />
      ) : null}
      {kind.frame === "saving" ? (
        <SavingPanel view={view} state={state} details={details} />
      ) : null}
      {kind.frame === "group" ? (
        <GroupPanel
          lineKey={kind.key}
          group={kind.group}
          view={view}
          state={state}
          fixed={fixed}
          variable={kind.variable ?? false}
        />
      ) : null}
      {kind.frame === "move" ? (
        <MovePanel
          lineKey={kind.key}
          view={view}
          ready={ready}
          onDone={details.budgetClass.back}
          onChanged={onChanged}
        />
      ) : null}
      {kind.frame === "abo" ? (
        <AboPanel
          seriesKey={kind.key}
          view={view}
          fixed={fixed}
          onDone={details.budgetClass.back}
          onChanged={onChanged}
        />
      ) : null}
      {kind.frame === "goals" ? (
        <GoalsPanel
          view={view}
          ready={ready}
          onDone={details.goals.back}
          onChanged={onChanged}
        />
      ) : null}
    </DetailPanel>
  );
}

/** The Budget's fixed payment with this key and the class it sits in. */
function fixedRow(view: BudgetView, key: string): { row: BudgetFixedPayment; line: string } | undefined {
  for (const line of view.lines ?? []) {
    const row = (line.fixed ?? []).find((p) => p.key === key);
    if (row) return { row, line: line.key };
  }
  return undefined;
}

/** 33a v16 frames 8, 9, 11: a fixed payment's own panel: an Abo the AI recognised
 * (fixedBudgetLine.AiSubscriptionPanel), else a series the code found (FixedPaymentPanel, §7.27
 * (c), D380) with what the saved budget plans for it. */
function AboPanel({
  seriesKey,
  view,
  fixed,
  onDone,
  onChanged,
}: {
  seriesKey: string;
  view: BudgetView;
  fixed?: FixedBudgetView;
  onDone: () => void;
  onChanged: () => void;
}) {
  const b = useT(budgetPanels);
  const f = useT(fixedBudget);
  const recurring = useLoad(loadRecurring);
  const found = fixedRow(view, seriesKey);
  if (found === undefined) return <OneLine>{f.paymentGone}</OneLine>;
  if (recurring.data === undefined && recurring.error == null) return <LoadingLine />;
  const series = (recurring.data?.series ?? []).find((s) => seriesId(s) === seriesKey);
  const className = lineName(b, found.line);
  const tone = LINE_TONE[found.line] ?? "cw";
  // §7.55 3 (frame 17.5): the payments the card joins to this row by their name
  const line = lineOf(view, found.line);
  const joined = (line?.fixed_named ?? []).find((entry) => entry.keys[0] === seriesKey);
  const extras = (joined?.keys.slice(1) ?? [])
    .map((key) => (line?.fixed ?? []).find((p) => p.key === key))
    .filter((p): p is BudgetFixedPayment => p !== undefined);
  if (series?.source === "ai")
    return (
      <AiSubscriptionPanel
        row={found.row}
        className={className}
        tone={tone}
        extras={extras}
        onDone={onDone}
        onChanged={onChanged}
      />
    );
  // undefined without a saved budget; null when the saved budget does not hold this payment
  const saved = fixed?.saved ? (fixed.saved.fixed ?? []).find((x) => x.key === seriesKey) ?? null : undefined;
  return (
    <FixedPaymentPanel
      row={found.row}
      className={className}
      tone={tone}
      saved={saved}
      extras={extras}
      onDone={onDone}
      onChanged={onChanged}
    />
  );
}

// --- Frame 12: Euer Budget ---

function BudgetPanel({
  view,
  state,
  details,
  fixed,
}: {
  view: BudgetView;
  state: MonthState;
  details: BudgetPanelDetails;
  fixed?: FixedBudgetView;
}) {
  if (state.running && fixed && savedApplies(fixed, state.month) && fixed.saved && fixed.identity)
    return <FixedBudgetPanel fixed={fixed} state={state} details={details} />;
  return <TargetBudgetPanel view={view} state={state} details={details} />;
}

const CHECK_LINK: Record<string, string> = {
  needs: "need",
  wants: "want",
  saving: "saving",
  housing: "need.housing",
};

/** Frame 5 of 33a v16: the saved budget in fixed euros, its shares against the targets (a check,
 * D323) and the one sum the plan rests on (the D321 identity, GET /household-budget/fixed). */
function FixedBudgetPanel({
  fixed,
  state,
  details,
}: {
  fixed: FixedBudgetView;
  state: MonthState;
  details: BudgetPanelDetails;
}) {
  const b = useT(budgetPanels);
  const t = useT(fixedBudget);
  const p = usePlanFormat();
  const { kf } = useMonthWords(state);
  const classLink = useChildLink(details.budgetClass);
  const goalsLink = useChildLink(details.goals);
  const oneOffLink = useChildLink(details.oneOff);
  const goalDetails = useGoalDetails();
  const saved = fixed.saved;
  const identity = fixed.identity;
  if (!saved || !identity) return null;
  const figures = state.differences?.figures;
  const oneOffYear = figures && toCents(figures.one_off_year ?? "0") !== 0n ? figures.one_off_year : null;
  const name = (key: string) =>
    key === "needs" ? b.need : key === "wants" ? b.want : key === "saving" ? t.savingPlanned : t.housing;
  const tone: Record<string, Tone> = { needs: "cn", wants: "cw", saving: "cs", housing: "cwo" };
  const rows = (fixed.checks ?? []).map((check) => {
    const share = check.share != null ? p.wholePercent(check.share) : null;
    const target = p.percentValue(check.mark.target);
    const sub =
      share == null
        ? undefined
        : check.key === "saving"
          ? t.shareOfAtLeast(share, target)
          : check.key === "housing"
            ? `${t.shareOf(share, target)} · ${t.inNeeds}`
            : t.shareOf(share, target);
    const status: Status = check.mark.colour === "green" ? "good" : "ok";
    return (
      <CategoryRow
        key={check.key}
        icon={letter(name(check.key))}
        tone={tone[check.key]}
        label={name(check.key)}
        sub={sub}
        chip={<Dot status={status} />}
        figure={money(kf, check.monthly)}
        link={classLink(CHECK_LINK[check.key] ?? "need")}
      />
    );
  });
  return (
    <>
      <PanelHead
        eyebrow={t.householdFrom(`${kf.shortMonth(saved.from_month)} ${saved.from_month.slice(0, 4)}`)}
        tone="cn"
        number={kf.euro(saved.total)}
        sub={t.fixedSub}
      >
        <RowList>
          {rows}
          {oneOffYear ? (
            <CategoryRow
              icon="E"
              tone="co"
              label={b.oneOffRow(state.month.slice(0, 4))}
              sub={b.notInBudget}
              figure={kf.euro(unsigned(oneOffYear))}
              link={oneOffLink(`${state.month}${ONE_OFF_YEAR_SUFFIX}`)}
            />
          ) : null}
        </RowList>
        <CardFoot action={<a {...goalsLink(ONE_OFF_SHEET)}>{b.whatCountsOneOff} ›</a>} />
      </PanelHead>
      <PanelBody>
        <Card label={t.howItAddsUp}>
          <CardHead>{t.howItAddsUp}</CardHead>
          <Calc label={t.howItAddsUp} lines={identityLines(t, kf, identity, saved.total)} />
          <BudgetBridgeLine source="saved" details={goalDetails} />
        </Card>
        <Buttons>
          <Button secondary link={goalsLink("eigene")}>
            {b.changeGoals} ›
          </Button>
          <Button secondary link={classLink(MOVE_PREFIX)}>
            {b.moveCategories}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

/** Frame 12 of 33a v12: the budget from the targets, before a fixed budget is saved. */
function TargetBudgetPanel({
  view,
  state,
  details,
}: {
  view: BudgetView;
  state: MonthState;
  details: BudgetPanelDetails;
}) {
  const b = useT(budgetPanels);
  const p = usePlanFormat();
  const { kf } = useMonthWords(state);
  const span = useSpan(view);
  const classLink = useChildLink(details.budgetClass);
  const goalsLink = useChildLink(details.goals);
  const oneOffLink = useChildLink(details.oneOff);
  const income = view.income;
  if (!income) return null;
  const running = view.running ?? null;
  const targets = view.targets ?? {};
  const figures = state.differences?.figures;
  const oneOffYear =
    figures && toCents(figures.one_off_year ?? "0") !== 0n
      ? figures.one_off_year
      : null;
  // §7.51 4 (D654): the targets' budget in its two parts, when the server sends them
  const split =
    running != null &&
    running.need_budget != null &&
    running.want_budget != null;
  // Frame 12 draws the one-offs once, as „Einmaliges <Jahr>“: the window's one-off mean is no
  // row of its own beside it (it shows only when the year has none, a one-off of last year).
  const rows = (view.lines ?? [])
    .filter(
      (line) => line.key !== "uncategorized" || toCents(line.monthly) !== 0n,
    )
    .filter((line) => line.key !== "one_off" || oneOffYear == null)
    .map((line) => {
      const status = markStatus(line);
      const share = line.share != null ? p.wholePercent(line.share) : null;
      const shareSub =
        share != null && line.target != null
          ? b.shareTarget(
              share,
              line.key !== "saving",
              p.percentValue(line.target),
            )
          : share != null
            ? b.shareOnly(share)
            : undefined;
      // §7.51 4 (D654): with the targets' budget, Notwendiges and Wünsche show their part of it
      // (the server's need_budget + want_budget = budget, the head), the mean spent beside it;
      // every other row stands outside that sum and says so. Without the parts, as before.
      const part = !split
        ? null
        : line.key === "need"
          ? running.need_budget
          : line.key === "want"
            ? running.want_budget
            : null;
      const sub =
        part != null && line.target != null && share != null
          ? b.meanShareTarget(
              money(kf, line.monthly),
              share,
              true,
              p.percentValue(line.target),
            )
          : split && part == null
            ? b.outsideBudget(shareSub ?? "")
            : shareSub;
      return (
        <CategoryRow
          key={line.key}
          icon={letter(lineName(b, line.key))}
          tone={LINE_TONE[line.key]}
          label={lineName(b, line.key)}
          sub={sub}
          chip={status ? <Dot status={status} /> : undefined}
          figure={part != null ? kf.euro(part) : money(kf, line.monthly)}
          link={line.key === "uncategorized" ? undefined : classLink(line.key)}
        />
      );
    });
  const calc: CalcLine[] = [
    { op: "", label: b.meanIncome(span), value: kf.euro(income.monthly) },
  ];
  if (running?.need_budget != null && running.want_budget != null) {
    calc.push(
      {
        op: "",
        label: b.partOf(
          b.need,
          p.percentValue(targets.needs_max),
          kf.euro(income.monthly),
        ),
        value: kf.euro(running.need_budget),
      },
      {
        op: "+",
        label: b.partOf(
          b.want,
          p.percentValue(targets.wants_max),
          kf.euro(income.monthly),
        ),
        value: kf.euro(running.want_budget),
      },
      { op: "=", label: b.budgetPerMonth, value: kf.euro(running.budget) },
    );
  }
  return (
    <>
      <PanelHead
        eyebrow={b.eyebrowMean(b.household, span)}
        tone="cn"
        number={running ? kf.euro(running.budget) : kf.euro(income.monthly)}
        sub={running ? b.perMonthOf(kf.euro(income.monthly)) : b.noBudget}
      >
        <RowList>
          {rows}
          {oneOffYear ? (
            <CategoryRow
              icon="E"
              tone="co"
              label={b.oneOffRow(state.month.slice(0, 4))}
              sub={b.notInBudget}
              figure={kf.euro(unsigned(oneOffYear))}
              link={oneOffLink(`${state.month}${ONE_OFF_YEAR_SUFFIX}`)}
            />
          ) : null}
        </RowList>
        <CardFoot
          action={<a {...goalsLink(ONE_OFF_SHEET)}>{b.whatCountsOneOff} ›</a>}
        />
      </PanelHead>
      <PanelBody>
        <Card label={b.howCalculated}>
          <CardHead>{b.howCalculated}</CardHead>
          <Calc label={b.howCalculated} lines={calc} />
        </Card>
        <Buttons>
          <Button secondary link={goalsLink("eigene")}>
            {b.changeGoals} ›
          </Button>
          <Button secondary link={classLink(MOVE_PREFIX)}>
            {b.moveCategories}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

// --- Frames 13, 15: Notwendiges, Wünsche ---

function LinePanel({
  lineKey,
  view,
  state,
  details,
  fixed,
  onChanged,
}: {
  lineKey: LineKey;
  view: BudgetView;
  state: MonthState;
  details: BudgetPanelDetails;
  fixed?: FixedBudgetView;
  onChanged: () => void;
}) {
  const b = useT(budgetPanels);
  const p = usePlanFormat();
  const { kf } = useMonthWords(state);
  const span = useSpan(view);
  const classLink = useChildLink(details.budgetClass);
  const line = lineOf(view, lineKey);
  const running = view.running ?? null;
  const tone = LINE_TONE[lineKey];
  const name = lineName(b, lineKey);
  const month = running?.month ?? state.month;
  const short = kf.shortMonth(month);
  const spent = running
    ? lineKey === "need"
      ? running.need
      : running.want
    : null;
  const part = running
    ? lineKey === "need"
      ? running.need_budget
      : running.want_budget
    : null;
  const left = running
    ? lineKey === "need"
      ? running.need_left
      : running.want_left
    : null;
  // The groups the month's differences name, with their difference (a chip only for those).
  const named = new Map<string, string>();
  for (const g of state.differences?.figures?.groups ?? []) {
    if (g.named === true && g.difference != null)
      named.set(g.group, g.difference);
  }
  const groups = (running?.month_groups ?? []).filter(
    (g) => g.key === lineKey && toCents(g.amount) !== 0n,
  );
  const asked = (line?.fixed ?? []).filter(
    (row) => row.state === "maybe_ended",
  );
  const status = line ? markStatus(line) : null;
  const meanTone: Tone = status === "ok" ? "warn" : "up";
  // Phase 10 §7.15 (g), 33a v16 frames 6, 7: with a saved budget for the month running today, its
  // categories against their amounts and the class's share against its target.
  const inBudget = state.running && savedApplies(fixed, state.month);
  const judged = inBudget ? (fixed?.judgement ?? []).filter((j) => j.budget_class === lineKey) : [];
  const check = inBudget ? (fixed?.checks ?? []).find((c) => c.key === (lineKey === "need" ? "needs" : "wants")) : undefined;
  const checkIncome = fixed?.identity?.income;
  const fill =
    spent != null && part != null && toCents(part) > 0n
      ? Number(spent) / Number(part)
      : 0;
  return (
    <>
      <PanelHead
        eyebrow={b.eyebrowMonth(b.budget, `${short} ${month.slice(0, 4)}`)}
        tone={tone}
        icon={letter(name)}
        label={b.spentIn(short)}
        number={spent != null ? kf.euro(spent) : undefined}
        chips={
          part != null && left != null ? (
            <>
              <Chip nb>{b.ofBudget(kf.euro(part))}</Chip>
              {negative(left) ? (
                <Chip nb tone="warn">
                  {b.over(kf.euro(unsigned(left)))}
                </Chip>
              ) : (
                <Chip nb>{b.left(kf.euro(left))}</Chip>
              )}
            </>
          ) : undefined
        }
      >
        {part != null ? (
          <Bar tone={tone} fill={fill} over={left != null && negative(left)} />
        ) : null}
      </PanelHead>
      <PanelBody>
        {line ? (
          <FixedPaymentsCard
            line={line}
            tone={tone ?? "cn"}
            inBudget={inBudget}
            onChanged={onChanged}
            link={classLink}
            span={span}
          />
        ) : null}
        {line ? <VariableCard line={line} link={(group) => classLink(`${VARIABLE_PREFIX}${lineKey}.${group}`)} /> : null}
        {judged.length > 0 && fixed ? (
          <JudgedCard rows={judged} label={budgetLabelOf(fixed)} link={classLink} tone={tone} />
        ) : running ? (
          <Card label={b.thisMonth}>
            <CardHead aside={<b>{b.againstMean}</b>}>{b.thisMonth}</CardHead>
            {groups.length > 0 ? (
              <RowList>
                {groups.map((g) => {
                  const difference = named.get(g.group);
                  const label = groupLabel(g.group);
                  return (
                    <CategoryRow
                      key={g.group}
                      icon={letter(label)}
                      tone={groupTone(g.group)}
                      label={label}
                      chip={
                        difference != null ? (
                          <Chip tone={negative(difference) ? "up" : "warn"}>
                            {kf.signedEuro(difference)}
                          </Chip>
                        ) : undefined
                      }
                      figure={money(kf, g.amount)}
                      link={classLink(`${lineKey}.${g.group}`)}
                    />
                  );
                })}
              </RowList>
            ) : (
              <OneLine>{b.noSpending}</OneLine>
            )}
          </Card>
        ) : null}
        {asked.map((row) => (
          <EndedQuestion
            key={row.key}
            row={row}
            month={running ? short : null}
            onChanged={onChanged}
          />
        ))}
        {check && checkIncome != null ? (
          <GoalCheckCard check={check} income={checkIncome} upTo />
        ) : null}
        {line ? (
          <Card variant="top" tone={meanTone} label={b.meanOver(span)}>
            <CardHead icon="Ø">{b.meanOver(span)}</CardHead>
            <BigFigure>{money(kf, line.monthly)}</BigFigure>
            <span className="k-chips">
              {line.mark ? (
                line.mark.colour === "green" ? (
                  <Chip tone="up">{b.inTarget}</Chip>
                ) : (
                  <Chip tone="warn">
                    {b.overTarget(kf.euro(unsigned(line.mark.gap_monthly)))}
                  </Chip>
                )
              ) : null}
              <Chip nb tone={line.mark ? meanTone : undefined}>
                {line.target != null && line.share != null
                  ? b.shareMax(
                      p.wholePercent(line.share),
                      p.percentValue(line.target),
                    )
                  : line.share != null
                    ? p.wholePercent(line.share)
                    : b.noTarget}
              </Chip>
            </span>
          </Card>
        ) : null}
        <Buttons>
          <Button secondary link={classLink(`${MOVE_PREFIX}-${lineKey}`)}>
            {b.moveCategories}
          </Button>
          <Button secondary link={{ href: HOUSEHOLD_PLAY }}>
            {b.play} ›
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

/** „Handyvertrag beendet?“ (frame 13): a fixed payment the recurring read thinks may have ended,
 * answered as on the recurring card (D296): „Ja, beendet“ hides the series, „Läuft weiter“ keeps
 * it and stores `running` (§7.45 7, D626), so the question is not asked again. */
function EndedQuestion({
  row,
  month,
  onChanged,
}: {
  row: BudgetFixedPayment;
  month: string | null;
  onChanged: () => void;
}) {
  const b = useT(budgetPanels);
  const kf = useKitFormat();
  const recurring = useLoad(loadRecurring);
  const [kept, setKept] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (kept) return null;
  const series = recurring.data?.series?.find((s) => seriesId(s) === row.key);
  const amount = kf.euro(row.monthly);
  async function ended() {
    if (!series) return;
    setBusy(true);
    setError(null);
    try {
      await postSeriesMark(series, "hidden");
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  // §7.45 7 (D626): „Läuft weiter“ is stored as the payment panel's „Läuft noch“ is (`running`), so
  // the question is not asked again on the next load; hidden at once, back with the error on failure.
  async function running() {
    if (!series) return;
    setKept(true);
    setBusy(true);
    setError(null);
    try {
      await postSeriesMark(series, "running");
      onChanged();
    } catch (caught) {
      setKept(false);
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  const title = row.name || row.label;
  return (
    <Card variant="top" tone="warn" label={b.endedAsk(title)}>
      <CardHead icon="?">{b.endedAsk(title)}</CardHead>
      <OneLine>
        {month ? b.noDebitIn(month, amount) : b.noDebit(amount)}
      </OneLine>
      {error != null ? <ErrorNotice error={error} /> : null}
      <Buttons>
        <Button
          secondary
          disabled={busy || !series}
          onClick={() => void ended()}
        >
          {b.yesEnded}
        </Button>
        <Button secondary disabled={busy || !series} onClick={() => void running()}>
          {b.stillRunning}
        </Button>
      </Buttons>
    </Card>
  );
}

// --- Frame 14: a category of Notwendiges or Wünsche, the month shown and its mean ---

/** §7.50 1 (D648): a category's panel opens on the month shown: „Ausgegeben im <Mon.>“ with the
 * group's amount (`running.month_groups`), with a saved fixed budget for the month running today
 * the chips of its judgement summed by the server (`judgement_groups`); then the month's
 * subcategories (`running.month_codes`) with their payments (GET /household/month-lines, read
 * once for the month), the first open; then „Ø <span>“ with the window's mean and the
 * subcategories' means, folded. Without a running block (no targets, no saved budget) only the
 * mean, as before. */
function GroupPanel({
  lineKey,
  group,
  view,
  state,
  fixed,
  variable = false,
}: {
  lineKey: LineKey;
  group: string;
  view: BudgetView;
  state: MonthState;
  fixed?: FixedBudgetView;
  /** §7.56 2 (D662, frame 17.2): opened from „Variabel“: the month's payments by name, newest
   * first, in place of the subcategories; the window's mean below as before. */
  variable?: boolean;
}) {
  const b = useT(budgetPanels);
  const p = usePlanFormat();
  const { kf } = useMonthWords(state);
  const span = useSpan(view);
  const line = lineOf(view, lineKey);
  const running = view.running ?? null;
  const mean = (line?.group_means ?? []).find((g) => g.group === group);
  const tone = groupTone(group);
  const month = running?.month ?? state.month;
  const short = kf.shortMonth(month);
  const spent = running
    ? ((running.month_groups ?? []).find(
        (g) => g.key === lineKey && g.group === group,
      )?.amount ?? null)
    : null;
  const codes = (running?.month_codes ?? []).filter(
    (c) => c.key === lineKey && c.group === group && toCents(c.amount) !== 0n,
  );
  // As Notwendiges and Wünsche (frames 13, 15): the saved budget's chips for the month running
  // today only; the server sums the group's judgement rows (never added here).
  const inBudget = state.running && savedApplies(fixed, state.month);
  const judged = inBudget
    ? (fixed?.judgement_groups ?? []).find(
        (j) => j.budget_class === lineKey && j.group === group,
      )
    : undefined;
  const fill =
    judged && toCents(judged.budget) > 0n
      ? Number(judged.spent) / Number(judged.budget)
      : 0;
  const meanCard = (
    <GroupMeanCard
      lineKey={lineKey}
      group={group}
      view={view}
      folded={running != null}
    />
  );
  if (!running) {
    return (
      <>
        <PanelHead
          eyebrow={b.eyebrowMean(lineName(b, lineKey), span)}
          tone={tone}
          number={mean ? money(kf, mean.monthly) : undefined}
          chips={
            mean?.share != null ? (
              <Chip nb>{b.ofIncome(p.wholePercent(mean.share))}</Chip>
            ) : undefined
          }
        />
        <PanelBody>{meanCard}</PanelBody>
      </>
    );
  }
  return (
    <>
      <PanelHead
        eyebrow={b.eyebrowMonth(
          variable ? b.variable : lineName(b, lineKey),
          `${short} ${month.slice(0, 4)}`,
        )}
        tone={tone}
        icon={letter(groupLabel(group))}
        label={b.spentIn(short)}
        number={money(kf, spent ?? "0.00")}
        chips={
          judged ? (
            <>
              <Chip nb>{b.ofBudget(kf.euro(judged.budget))}</Chip>
              {negative(judged.left) ? (
                <Chip nb tone="warn">
                  {b.over(kf.euro(unsigned(judged.left)))}
                </Chip>
              ) : (
                <Chip nb>{b.leftOver(kf.euro(judged.left))}</Chip>
              )}
            </>
          ) : undefined
        }
      >
        {judged ? (
          <Bar tone={tone} fill={fill} over={negative(judged.left)} />
        ) : null}
      </PanelHead>
      <PanelBody>
        {/* „nichts ausgegeben“ only when the group's amount says so; an answer without the
            month's codes (none served) shows no card rather than a wrong sentence. */}
        {variable ? (
          <Card label={b.paymentsIn(short)}>
            <CardHead>{b.paymentsIn(short)}</CardHead>
            <MonthGroupPayments month={month} codes={codes} tone={tone} fixedRows={line?.fixed ?? []} />
          </Card>
        ) : codes.length > 0 ? (
          <Card label={b.subcategories(short)}>
            <CardHead>{b.subcategories(short)}</CardHead>
            <MonthSubcategories month={month} codes={codes} tone={tone} />
          </Card>
        ) : spent == null || toCents(spent) === 0n ? (
          <Card label={b.subcategories(short)}>
            <CardHead>{b.subcategories(short)}</CardHead>
            <OneLine>{b.nothingInGroup(short)}</OneLine>
          </Card>
        ) : null}
        {meanCard}
      </PanelBody>
    </>
  );
}

/** The month's subcategories of a group, each with its amount (the server's `month_codes`) and
 * the month's payments under it, the first open; the month's lines read once for all of them;
 * more than five fold behind „Alle N ▾“. */
function MonthSubcategories({
  month,
  codes,
  tone,
}: {
  month: string;
  codes: BudgetRunningCode[];
  tone: Tone;
}) {
  const b = useT(budgetPanels);
  const kf = useKitFormat();
  const load = useCallback(
    () =>
      ok(
        api.GET("/api/household/month-lines", { params: { query: { month } } }),
      ),
    [month],
  );
  const lines = useLoad(load);
  const row = (code: BudgetRunningCode, index: number) => (
    <SubCategory
      key={code.category}
      label={categoryLabel(code.category)}
      figure={money(kf, code.amount)}
      defaultOpen={index === 0}
    >
      {lines.data === undefined ? (
        lines.error != null ? (
          <ErrorNotice error={lines.error} />
        ) : (
          <LoadingLine />
        )
      ) : (
        <Payments
          payments={
            (lines.data.lines ?? []).find((l) => l.category === code.category)
              ?.payments ?? []
          }
          tone={tone}
          none={b.noPaymentsMonth}
        />
      )}
    </SubCategory>
  );
  if (codes.length <= FOLD_AFTER) return <>{codes.map(row)}</>;
  const shown = FOLD_AFTER - 1;
  return (
    <Fold
      openLabel={b.allSubcategories(codes.length)}
      closeLabel={b.fewer}
      more={codes.slice(shown).map((c, i) => row(c, i + shown))}
    >
      {codes.slice(0, shown).map(row)}
    </Fold>
  );
}

/** §7.56 2 (D662, frame 17.2): a group's payments of the month, newest first, each by its
 * payee's name (D660), a fixed payment marked „fest“; the month's lines read once (GET
 * /household/month-lines, the same read as the subcategories'); more than five fold. */
function MonthGroupPayments({
  month,
  codes,
  tone,
  fixedRows,
}: {
  month: string;
  codes: BudgetRunningCode[];
  tone: Tone;
  fixedRows: BudgetFixedPayment[];
}) {
  const b = useT(budgetPanels);
  const kf = useKitFormat();
  const paymentLink = usePaymentLink();
  const recurring = useLoad(loadRecurring);
  const load = useCallback(
    () => ok(api.GET("/api/household/month-lines", { params: { query: { month } } })),
    [month],
  );
  const lines = useLoad(load);
  if (lines.data === undefined)
    return lines.error != null ? <ErrorNotice error={lines.error} /> : <LoadingLine />;
  const inGroup = new Set<string>(codes.map((c) => c.category));
  const payments = (lines.data.lines ?? [])
    .filter((l) => inGroup.has(l.category))
    .flatMap((l) => l.payments ?? [])
    .sort((a, z) => (a.booked_on < z.booked_on ? 1 : a.booked_on > z.booked_on ? -1 : 0));
  // the class's fixed payments, by their series' payments (GET /household/recurring, kept)
  const fixedKeys = new Set(fixedRows.map((row) => row.key));
  const fixedIds = new Set(
    (recurring.data?.series ?? [])
      .filter((series) => fixedKeys.has(seriesId(series)))
      .flatMap((series) => (series.lines ?? []).map((l) => l.allocation_id)),
  );
  if (payments.length === 0) return <p className="k-one">{b.noPaymentsMonth}</p>;
  const row = (payment: CategoryPayment) => (
    <PaymentRow
      key={payment.allocation_id}
      day={kf.numDay(payment.booked_on)}
      label={payment.name || payment.payee || payment.purpose || categoryLabel(payment.category)}
      sub={
        payment.one_off ? b.oneOffBadge : fixedIds.has(payment.allocation_id) ? b.fixedMark : undefined
      }
      tone={tone}
      figure={kf.euro(unsigned(payment.amount))}
      link={paymentLink(payment)}
    />
  );
  if (payments.length <= FOLD_AFTER) return <>{payments.map(row)}</>;
  const shown = FOLD_AFTER - 1;
  return (
    <Fold openLabel={b.allPayments(payments.length)} closeLabel={b.fewer} more={payments.slice(shown).map(row)}>
      {payments.slice(0, shown).map(row)}
    </Fold>
  );
}

/** „Ø <span>“: the group's mean over the window and its subcategories' means, each opening its
 * payments in the window's months (what the panel showed before §7.50); `folded` (under the
 * month) puts the subcategories behind „Unterkategorien (N) ▾“. */
function GroupMeanCard({
  lineKey,
  group,
  view,
  folded,
}: {
  lineKey: LineKey;
  group: string;
  view: BudgetView;
  folded: boolean;
}) {
  const b = useT(budgetPanels);
  const p = usePlanFormat();
  const kf = useKitFormat();
  const span = useSpan(view);
  const line = lineOf(view, lineKey);
  const mean = (line?.group_means ?? []).find((g) => g.group === group);
  const codes = (line?.codes ?? []).filter(
    (code) => code.group === group && toCents(code.total) !== 0n,
  );
  const tone = groupTone(group);
  const months = view.window.months ?? [];
  const rows = codes.map((code, index) => (
    <SubCategory
      key={code.category}
      label={categoryLabel(code.category)}
      figure={money(kf, code.monthly)}
      count={b.meanPerMonth}
      defaultOpen={!folded && index === 0}
    >
      <WindowPayments months={months} category={code.category} tone={tone} />
    </SubCategory>
  ));
  if (!folded) {
    return (
      <Card label={b.subcategories(span)}>
        <CardHead>{b.subcategories(span)}</CardHead>
        {codes.length > 0 ? rows : <OneLine>{b.noPayments}</OneLine>}
      </Card>
    );
  }
  return (
    <Card label={b.meanCard(span)}>
      <CardHead icon="Ø">{b.meanCard(span)}</CardHead>
      <BigFigure>{mean ? money(kf, mean.monthly) : kf.euro("0.00")}</BigFigure>
      {mean?.share != null ? (
        <span className="k-chips">
          <Chip nb>{b.ofIncome(p.wholePercent(mean.share))}</Chip>
        </span>
      ) : null}
      {codes.length > 0 ? (
        <Fold
          openLabel={b.subcategoriesOpen(codes.length)}
          closeLabel={b.fewer}
          more={rows}
        >
          {null}
        </Fold>
      ) : null}
    </Card>
  );
}

/** The payments of one code in each of the window's months, oldest first (GET /household/lines
 * per month, read when the subcategory opens). */
function WindowPayments({
  months,
  category,
  tone,
}: {
  months: string[];
  category: AllocationCategory;
  tone: Tone;
}) {
  const b = useT(budgetPanels);
  const key = months.join(",");
  const load = useCallback(async () => {
    const read = await Promise.all(
      key
        .split(",")
        .filter(Boolean)
        .map((month) => loadLines(month, category)),
    );
    return read.flatMap((lines) => lines.payments ?? []);
  }, [key, category]);
  const state = useLoad(load);
  if (state.data === undefined)
    return state.error != null ? (
      <ErrorNotice error={state.error} />
    ) : (
      <LoadingLine />
    );
  return <Payments payments={state.data} tone={tone} none={b.noPayments} />;
}

/** Payment rows, oldest first: the day, the payee, „Einmalig“ for a payment marked one-off (it
 * stays out of its code's amount), the amount; `none` when there is none. */
function Payments({
  payments: given,
  tone,
  none,
}: {
  payments: CategoryPayment[];
  tone: Tone;
  none: string;
}) {
  const b = useT(budgetPanels);
  const kf = useKitFormat();
  const paymentLink = usePaymentLink();
  const payments = [...given].sort((a, z) =>
    a.booked_on < z.booked_on ? -1 : a.booked_on > z.booked_on ? 1 : 0,
  );
  if (payments.length === 0) return <p className="k-one">{none}</p>;
  return (
    <>
      {payments.map((payment) => (
        <PaymentRow
          key={payment.allocation_id}
          day={kf.numDay(payment.booked_on)}
          label={
            payment.name || payment.payee || payment.purpose || categoryLabel(payment.category)
          }
          sub={payment.one_off ? b.oneOffBadge : undefined}
          tone={tone}
          figure={kf.euro(unsigned(payment.amount))}
          link={paymentLink(payment)}
        />
      ))}
    </>
  );
}

// --- Frame 15b: Sparen ---

function SavingPanel({
  view,
  state,
  details,
}: {
  view: BudgetView;
  state: MonthState;
  details: BudgetPanelDetails;
}) {
  const b = useT(budgetPanels);
  const p = usePlanFormat();
  const { kf } = useMonthWords(state);
  const span = useSpan(view);
  const freeLink = useChildLink(details.free);
  const saving = lineOf(view, "saving");
  const income = view.income;
  if (!saving || !income) return null;
  const others = (view.lines ?? []).filter((line) => line.key !== "saving");
  const calc: CalcLine[] = [
    { op: "", label: b.meanIncomeShort, value: kf.euro(income.monthly) },
    ...others.map((line): CalcLine => ({
      op: "−",
      label: b.lineMean(lineName(b, line.key)),
      value: kf.euro(unsigned(line.monthly)),
      key: line.key,
    })),
    { op: "=", label: b.lineMean(b.saving), value: money(kf, saving.monthly) },
  ];
  if (saving.share != null) {
    calc.push(
      {
        op: "÷",
        label: b.meanIncomeShort,
        value: kf.euro(income.monthly),
        result: false,
        key: "income-again",
      },
      {
        op: "=",
        label: b.savingRate,
        value: p.wholePercent(saving.share),
        key: "rate",
      },
    );
  }
  const destinations = view.saving_destinations ?? [];
  const rest = view.saving_rest ?? null;
  return (
    <>
      <PanelHead
        eyebrow={b.eyebrowMean(b.budget, span)}
        tone="cs"
        icon="S"
        label={b.savingHead}
        number={money(kf, saving.monthly)}
        chips={
          <>
            {saving.share != null ? (
              <Chip nb>{b.ofIncomeSaving(p.wholePercent(saving.share))}</Chip>
            ) : null}
            {saving.mark ? (
              saving.mark.colour === "green" ? (
                <Chip tone="up">
                  {b.savingTarget(p.percentValue(saving.mark.target))}
                </Chip>
              ) : (
                <Chip tone="warn">
                  {b.underTarget(kf.euro(unsigned(saving.mark.gap_monthly)))}
                </Chip>
              )
            ) : null}
          </>
        }
      />
      <PanelBody>
        <Card label={b.soCalculated}>
          <CardHead>{b.soCalculated}</CardHead>
          <Calc label={b.soCalculated} lines={calc} />
        </Card>
        {destinations.length > 0 || rest != null ? (
          <Card label={b.whereItGoes}>
            <CardHead>{b.whereItGoes}</CardHead>
            <RowList>
              {destinations.map((d) => (
                <CategoryRow
                  key={d.account_id}
                  icon={letter(d.account_label)}
                  tone="cs"
                  label={d.account_label}
                  figure={money(kf, d.monthly)}
                />
              ))}
              {rest != null && toCents(rest) !== 0n ? (
                negative(rest) ? (
                  <CategoryRow
                    icon="!"
                    tone="warn"
                    label={b.moreMovedThan}
                    figure={kf.signedEuro(rest)}
                  />
                ) : (
                  <CategoryRow
                    icon="G"
                    tone="cs"
                    label={b.staysOnCurrent}
                    figure={kf.euro(rest)}
                  />
                )
              ) : null}
            </RowList>
          </Card>
        ) : null}
        {state.view?.free != null ? (
          <Buttons>
            <Button secondary link={freeLink(state.month)}>
              {b.freeToInvest} ›
            </Button>
          </Buttons>
        ) : null}
      </PanelBody>
    </>
  );
}

// --- Frame 16: Ziele ändern ---

type GoalKey = "needs_max" | "wants_max" | "saving_min" | "housing_max";
const GOAL_KEYS: GoalKey[] = [
  "needs_max",
  "wants_max",
  "saving_min",
  "housing_max",
];
const SPLIT_KEY: Record<
  Exclude<GoalKey, "housing_max">,
  "needs" | "wants" | "saving"
> = {
  needs_max: "needs",
  wants_max: "wants",
  saving_min: "saving",
};

/** A target as whole points for the stepper; „33.3“ reads 33. Display only. */
function points(value: string | null | undefined): number | null {
  if (value == null || value === "") return null;
  const n = Math.round(Number(value));
  return Number.isFinite(n) ? n : null;
}

/** „60–70 %“: a range of whole points, or one value. */
function range(values: number[]): string {
  const sorted = [...new Set(values)].sort((a, z) => a - z);
  if (sorted.length === 0) return "";
  const first = sorted[0];
  const last = sorted[sorted.length - 1];
  return first === last ? `${first} %` : `${first}–${last} %`;
}

/** The references' values for one target, one entry per source in the rule file's order. */
function compareValues(
  b: Messages,
  references: BudgetReference[],
  key: GoalKey,
): string {
  if (key === "housing_max") {
    const upTo: string[] = [];
    const above: string[] = [];
    for (const ref of references.filter((r) => r.kind === "housing")) {
      const first = (ref.thresholds ?? [])[0];
      if (!first) continue;
      if (first.above == null && first.up_to != null)
        upTo.push(`${points(first.up_to)} %`);
      else if (first.above != null && first.up_to == null)
        above.push(b.overTooMuch(`${points(first.above)} %`));
    }
    return [...upTo, ...above].join(" · ");
  }
  const field = SPLIT_KEY[key];
  const bySource = new Map<string, number[]>();
  for (const ref of references.filter((r) => r.kind === "split")) {
    const value = points(ref[field]);
    if (value == null) continue;
    bySource.set(ref.source, [...(bySource.get(ref.source) ?? []), value]);
  }
  return [...bySource.values()].map(range).join(" · ");
}

function splitLegend(
  b: Messages,
  references: BudgetReference[],
): string | null {
  const bySource = new Map<string, string[]>();
  for (const ref of references.filter((r) => r.kind === "split")) {
    bySource.set(ref.source, [
      ...(bySource.get(ref.source) ?? []),
      ref.label.replaceAll("/", " / "),
    ]);
  }
  if (bySource.size === 0) return null;
  return b.splitLegend(
    [...bySource.entries()]
      .map(([source, labels]) => b.splitBy(labels.join(b.and), source))
      .join("; "),
  );
}

function housingLegend(
  b: Messages,
  references: BudgetReference[],
): string | null {
  const parts: string[] = [];
  for (const ref of references.filter((r) => r.kind === "housing")) {
    const first = (ref.thresholds ?? [])[0];
    if (!first) continue;
    if (first.up_to != null)
      parts.push(b.upTo(`${points(first.up_to)} %`, first.label, ref.source));
    else if (first.above != null)
      parts.push(b.above(`${points(first.above)} %`, first.label, ref.source));
  }
  return parts.length > 0 ? b.housingLegend(parts.join(", ")) : null;
}

function GoalsPanel({
  view,
  ready,
  onDone,
  onChanged,
}: {
  view: BudgetView;
  ready: PlanReady | null;
  onDone: () => void;
  onChanged: () => void;
}) {
  const b = useT(budgetPanels);
  const p = usePlanFormat();
  const saved: BudgetTargets = view.targets ?? {};
  const [texts, setTexts] = useState<Record<GoalKey, string | null>>(() => ({
    needs_max: saved.needs_max ?? null,
    wants_max: saved.wants_max ?? null,
    saving_min: saved.saving_min ?? null,
    housing_max: saved.housing_max ?? null,
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const references = view.references ?? [];
  const first = references.find((r) => r.kind === "split");
  const firstHousing =
    references.find((r) => r.kind === "housing")?.thresholds?.[0]?.up_to ??
    null;
  const today: Record<GoalKey, string | null | undefined> = {
    needs_max: lineOf(view, "need")?.share,
    wants_max: lineOf(view, "want")?.share,
    saving_min: lineOf(view, "saving")?.share,
    housing_max: view.housing?.share,
  };
  const label: Record<GoalKey, string> = {
    needs_max: b.need,
    wants_max: b.want,
    saving_min: b.saving,
    housing_max: b.housing,
  };
  const icon: Record<GoalKey, string> = {
    needs_max: "N",
    wants_max: "W",
    saving_min: "S",
    housing_max: "W",
  };
  const tone: Record<GoalKey, Tone> = {
    needs_max: "cn",
    wants_max: "cw",
    saving_min: "cs",
    housing_max: "cwo",
  };
  const changed = GOAL_KEYS.some(
    (key) => (texts[key] ?? null) !== (saved[key] ?? null),
  );
  // A target not set yet starts from the first published split's number (D275: a reference only
  // fills the form), the housing share from the first housing reference's limit.
  const start = (key: GoalKey): number => {
    if (key === "housing_max") return points(firstHousing) ?? 30;
    return points(first?.[SPLIT_KEY[key]]) ?? 0;
  };
  const step = (key: GoalKey, by: number) => {
    setTexts((previous) => {
      const now = points(previous[key]);
      const next =
        now == null ? start(key) : Math.max(0, Math.min(100, now + by));
      return { ...previous, [key]: `${next}.0` };
    });
  };
  const shown = (key: GoalKey) => points(texts[key]);
  const head = ["needs_max", "wants_max", "saving_min"]
    .map((key) => shown(key as GoalKey) ?? "–")
    .join(" / ");
  async function save() {
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      const next: BudgetTargets = {
        needs_max: texts.needs_max,
        wants_max: texts.wants_max,
        saving_min: texts.saving_min,
        housing_max: texts.housing_max,
      };
      await ready.saveLevers(["budget_targets"], {
        ...ready.draft,
        budget_targets: next,
      });
      onChanged();
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  const notes = [
    splitLegend(b, references),
    housingLegend(b, references),
  ].filter((text): text is string => text !== null);
  return (
    <>
      <PanelHead
        eyebrow={b.budget}
        tone="up"
        number={head}
        chips={<Chip nb>{b.goalsSplit}</Chip>}
      />
      <PanelBody>
        <Card label={b.yourGoals}>
          <CardHead>{b.yourGoals}</CardHead>
          {GOAL_KEYS.map((key) => {
            const value = shown(key);
            const todayText =
              today[key] != null ? p.wholePercent(today[key]) : "–";
            const compare = compareValues(b, references, key);
            return (
              <ControlRow
                key={key}
                icon={icon[key]}
                tone={tone[key]}
                label={label[key]}
                sub={
                  <>
                    {key === "saving_min"
                      ? b.atLeast(todayText)
                      : b.atMost(todayText)}
                    {compare ? (
                      <>
                        <br />
                        <span style={{ opacity: 0.85 }}>
                          {b.compare(compare)}
                        </span>
                      </>
                    ) : null}
                  </>
                }
                control={
                  <Stepper
                    value={value != null ? `${value} %` : "–"}
                    lessLabel={b.less(label[key])}
                    moreLabel={b.more(label[key])}
                    onLess={() => step(key, -1)}
                    onMore={() => step(key, 1)}
                    changed={(texts[key] ?? null) !== (saved[key] ?? null)}
                    disabled={busy || !ready}
                  />
                }
              />
            );
          })}
          {notes.length > 0 ? (
            <Footnotes notes={notes.map((text) => ({ text }))} />
          ) : null}
        </Card>
        {error != null ? <ErrorNotice error={error} /> : null}
        {!ready ? <PanelNote>{b.noBudget}</PanelNote> : null}
        <Buttons>
          <Button
            disabled={busy || !changed || !ready}
            onClick={() => void save()}
          >
            {busy ? b.saving_ : b.save}
          </Button>
          <Button secondary disabled={busy} onClick={onDone}>
            {b.cancel}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

// --- Frame 17: Kategorien verschieben ---

/** One row of the sheet: a spending group whose codes share one class, or one code of a group
 * whose codes the household split between the classes. */
interface MoveRow {
  id: string;
  group: string;
  label: string;
  codes: BudgetCode[];
  mean: string;
}

/** How many rows show before „und N weitere“. */
const MOVE_SHOWN = 8;

function moveRows(view: BudgetView): MoveRow[] {
  const rows: MoveRow[] = [];
  const byGroup = new Map<string, BudgetCode[]>();
  for (const key of ["need", "want"]) {
    for (const code of lineOf(view, key)?.codes ?? []) {
      byGroup.set(code.group, [...(byGroup.get(code.group) ?? []), code]);
    }
  }
  // The groups in the order the lines serve them (largest mean first), Notwendiges first.
  const order: string[] = [];
  for (const key of ["need", "want"]) {
    for (const g of lineOf(view, key)?.group_means ?? [])
      if (!order.includes(g.group)) order.push(g.group);
  }
  for (const group of byGroup.keys())
    if (!order.includes(group)) order.push(group);
  for (const group of order) {
    const codes = byGroup.get(group) ?? [];
    if (codes.length === 0) continue;
    const classes = new Set(codes.map((c) => c.budget_class));
    if (classes.size === 1) {
      const key = codes[0]?.budget_class === "want" ? "want" : "need";
      const mean =
        lineOf(view, key)?.group_means?.find((g) => g.group === group)
          ?.monthly ?? "0.00";
      rows.push({ id: group, group, label: groupLabel(group), codes, mean });
    } else {
      for (const code of codes)
        rows.push({
          id: code.category,
          group,
          label: categoryLabel(code.category),
          codes: [code],
          mean: code.monthly,
        });
    }
  }
  return rows;
}

function MovePanel({
  lineKey,
  view,
  ready,
  onDone,
  onChanged,
}: {
  lineKey: LineKey;
  view: BudgetView;
  ready: PlanReady | null;
  onDone: () => void;
  onChanged: () => void;
}) {
  const b = useT(budgetPanels);
  const kf = useKitFormat();
  const rows = useMemo(() => moveRows(view), [view]);
  const [chosen, setChosen] = useState<Record<string, BudgetClass>>({});
  const [all, setAll] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const line = lineOf(view, lineKey);
  const classOfRow = (row: MoveRow): BudgetClass =>
    chosen[row.id] ?? (row.codes[0]?.budget_class === "want" ? "want" : "need");
  const changed = rows.some(
    (row) =>
      chosen[row.id] !== undefined &&
      chosen[row.id] !== (row.codes[0]?.budget_class ?? "need"),
  );
  async function save() {
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      const next: Record<string, BudgetClass> = {
        ...(ready.draft.budget_class_overrides ?? {}),
      };
      for (const row of rows) {
        const picked = chosen[row.id];
        if (picked === undefined) continue;
        for (const code of row.codes) {
          if (code.default_class === picked) delete next[code.category];
          else next[code.category] = picked;
        }
      }
      await ready.saveLevers(["budget_class_overrides"], {
        ...ready.draft,
        budget_class_overrides: next,
      });
      onChanged();
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  const shown = all ? rows : rows.slice(0, MOVE_SHOWN);
  const hidden = rows.length - shown.length;
  return (
    <>
      <PanelHead
        eyebrow={b.eyebrowMonth(b.budget, lineName(b, lineKey))}
        tone={LINE_TONE[lineKey]}
        number={line ? money(kf, line.monthly) : undefined}
        chips={<Chip nb>{lineKey === "need" ? b.needToday : b.wantToday}</Chip>}
      />
      <PanelBody>
        <Card label={b.whatBelongs}>
          <CardHead>{b.whatBelongs}</CardHead>
          {rows.length === 0 ? <OneLine>{b.noGroups}</OneLine> : null}
          {shown.map((row) => {
            const value = classOfRow(row);
            return (
              <ControlRow
                key={row.id}
                mv
                icon={letter(row.label)}
                tone={groupTone(row.group)}
                label={row.label}
                sub={b.meanShort(money(kf, row.mean))}
                control={
                  <SegSwitch<BudgetClass>
                    label={b.classOf(row.label)}
                    options={[
                      { value: "need", label: b.needOne },
                      { value: "want", label: b.wantOne },
                    ]}
                    value={value}
                    tone={value === "want" ? "cw" : "cn"}
                    disabled={busy || !ready}
                    onChange={(next) =>
                      setChosen((previous) => ({ ...previous, [row.id]: next }))
                    }
                  />
                }
              />
            );
          })}
          {hidden > 0 || all ? (
            <button
              type="button"
              className="k-lnkrow"
              style={{
                justifyContent: "center",
                border: 0,
                background: "none",
                width: "100%",
              }}
              onClick={() => setAll((a) => !a)}
            >
              {all ? b.fewerGroups : b.moreGroups(hidden)}
            </button>
          ) : null}
        </Card>
        {error != null ? <ErrorNotice error={error} /> : null}
        <Buttons>
          <Button
            disabled={busy || !changed || !ready}
            onClick={() => void save()}
          >
            {busy ? b.saving_ : b.save}
          </Button>
          <Button secondary disabled={busy} onClick={onDone}>
            {b.cancel}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}
