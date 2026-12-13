"use client";

// Übersicht's „Eure Bereiche“ and „Zu prüfen“ (phase 10 §7.14, mockup 33k frames 1, 1b, 3, 4,
// 12, 14). „Eure Bereiche“ replaces the tiles Anlegbar, Cashflow, Immobilie, Depot, Krypto, Bank
// and the separate goal tile: one row per section with its figure, each jumping straight to its
// tab with no panel of its own (Luis, 29 Nov 2026), and a row only for what exists (frame 3).
// „Zu prüfen“ is one card with the count and what it holds; its panel stays. Every euro figure is
// the server's: GET /household-budget's `running`, GET /household-goal, GET /health's reserve
// part, GET /net-worth/parts' `assets_total` and GET /net-worth/overview's bank class; the
// browser only counts accounts and inbox items and formats.
import type { components } from "@/api/types";
import { todayIso } from "@/components/format";
import { hasGap, usePathWord } from "@/components/goalPathWord";
import type { Health } from "@/components/healthShared";
import { dueYear, GOAL_FORM_HREF, GOAL_PAGE, goalWordText, type HouseholdGoal } from "@/components/householdGoal";
import { Card, CardHead, Chip, LinkRow, RowList, type Tone, useKitFormat } from "@/components/kit";
import { usePlanFormat } from "@/components/planFormat";
import type { Loaded } from "@/components/useLoad";
import { useT } from "@/i18n";
import { goalText } from "@/i18n/goal";
import { overview } from "@/i18n/overview";
import { overviewAreas as catalogue } from "@/i18n/overviewAreas";
import { HOUSEHOLD_BUDGET, HOUSEHOLD_RESERVE } from "@/lib/planningRoutes";

type NetWorth = components["schemas"]["NetWorth"];
type NetWorthLine = components["schemas"]["NetWorthLine"];
type NetWorthParts = components["schemas"]["NetWorthParts"];
type BudgetView = components["schemas"]["BudgetView"];
type InboxItem = components["schemas"]["InboxItem"];
type GoalWord = components["schemas"]["GoalWord"];
type OT = (typeof overview)["de"];

/** Haushalt › Monat, where the running month's spending is (HOUSEHOLD_TABS' first tab). */
const HOUSEHOLD_MONTH = "/household?tab=monat";

const GRID = (
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <rect x="3" y="3" width="7" height="7" rx="1.5" />
    <rect x="14" y="3" width="7" height="7" rx="1.5" />
    <rect x="3" y="14" width="7" height="7" rx="1.5" />
    <rect x="14" y="14" width="7" height="7" rx="1.5" />
  </svg>
);

const INBOX = (
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M4 13l2-8h12l2 8v6H4z" />
    <path d="M4 13h5l1 2h4l1-2h5" />
  </svg>
);

/** The goal word's chip colour, as Haushalt › Ziel's pill colours it (19f). */
const WORD_TONE: Partial<Record<GoalWord, Tone>> = { on_track: "up", feasible: "go", ambitious: "warn", hardly: "down" };

const BANK_KINDS = new Set<NetWorthLine["account_kind"]>(["bank_current", "bank_savings"]);

/** The bank accounts the net worth counts (current and savings), each account once. */
function bankAccounts(lines: NetWorthLine[]): number {
  return new Set(lines.filter((l) => l.account_kind && BANK_KINDS.has(l.account_kind)).map((l) => l.account_id)).size;
}

function isZero(value: string | null | undefined): boolean {
  return value == null || /^-?0*(\.0*)?$/.test(value);
}

/** While a read is on its way „…“, after an error „–“. */
function waiting(state: Loaded<unknown>): string {
  return state.error ? "–" : "…";
}

export interface AreasData {
  netWorth: Loaded<NetWorth>;
  health: Loaded<Health>;
  goal: Loaded<HouseholdGoal>;
  budget: Loaded<BudgetView>;
  parts: Loaded<NetWorthParts>;
}

function GoalRow({ goal }: { goal: Loaded<HouseholdGoal> }) {
  const t = useT(catalogue);
  const g = useT(goalText);
  const kf = useKitFormat();
  const p = usePlanFormat();
  const value = goal.data;
  const path = usePathWord(value);
  const set = value?.goal;
  if (value === undefined) return <LinkRow link={{ href: GOAL_PAGE, "data-back": "none" }} label={t.goal} sub={t.goalPlace} figure={waiting(goal)} />;
  if (!set || value.word === "none") return <LinkRow link={{ href: GOAL_FORM_HREF, "data-back": "none" }} label={t.goal} sub={t.goalPlace} figure={g.setGoal} />;
  const year = dueYear(set);
  const label = set.kind === "reserve_months" ? t.goalReserve(p.short(set.target), year) : t.goalTarget(kf.euro(set.target), year);
  const word = path?.word ?? value.word;
  const tone = word ? WORD_TONE[word] : undefined;
  const text = path?.text ?? goalWordText(g, value);
  return <LinkRow link={{ href: GOAL_PAGE, "data-back": "none" }} label={label} sub={t.goalPlace} figure={tone ? <Chip tone={tone}>{text}</Chip> : text} />;
}

/** „Eure Bereiche“ (33k frame 1): Monatsbudget, Ziel, Reserve, Eure Anlagen, Bankkonten. */
export function AreasCard({ data, className }: { data: AreasData; className?: string }) {
  const t = useT(catalogue);
  const kf = useKitFormat();
  const { netWorth, health, budget, parts } = data;
  const running = budget.data?.running ?? null;
  const reserve = (health.data?.verdict?.parts ?? []).find((part) => part.figure === "reserve");
  const assets = parts.data?.assets_total;
  const lines = netWorth.data?.lines ?? [];
  const banks = bankAccounts(lines);

  let budgetRow;
  if (budget.data === undefined) {
    budgetRow = <LinkRow link={{ href: HOUSEHOLD_MONTH, "data-back": "none" }} label={t.budget(kf.shortMonth(todayIso()))} sub={t.budgetPlace} figure={waiting(budget)} />;
  } else if (running) {
    const over = running.left.startsWith("-");
    const figure = over ? t.budgetOver(kf.euro(running.left.slice(1))) : t.budgetLeft(kf.euro(running.left));
    budgetRow = <LinkRow link={{ href: HOUSEHOLD_MONTH, "data-back": "none" }} label={t.budget(kf.shortMonth(running.month))} sub={t.budgetPlace} figure={figure} />;
  } else {
    // No budget yet (fewer than three closed months, or no targets saved): the row leads to the
    // Budget tab, where the targets are set (33k frame 3 „kein Budget“).
    budgetRow = (
      <LinkRow link={{ href: HOUSEHOLD_BUDGET, "data-back": "none" }} label={t.budget(kf.shortMonth(todayIso()))} sub={t.budgetPlace} figure={t.noBudget} />
    );
  }

  return (
    <Card variant="top" tone="kf" label={t.title} className={className}>
      <CardHead icon={GRID}>{t.title}</CardHead>
      <RowList>
        {budgetRow}
        <GoalRow goal={data.goal} />
        {reserve ? (
          <LinkRow
            link={{ href: HOUSEHOLD_RESERVE, "data-back": "none" }}
            label={t.reserve}
            sub={t.reservePlace}
            figure={hasGap(reserve.gap) ? t.reserveGap(kf.euro(reserve.gap)) : t.reserveReached}
          />
        ) : null}
        {assets != null && !isZero(assets) ? <LinkRow link={{ href: "/assets", "data-back": "none" }} label={t.assets} sub={t.assetsPlace} figure={kf.euro(assets)} /> : null}
        {banks > 0 ? (
          <LinkRow link={{ href: "/accounts?art=bank", "data-back": "none" }} label={t.banks(banks)} sub={t.banksPlace} figure={kf.euro(netWorth.data?.by_class.bank ?? "0.00")} />
        ) : null}
      </RowList>
    </Card>
  );
}

/** What waits, by kind: „4 Umsätze · 2 Dokumente · 1 weitere Frage“. */
export function reviewText(items: InboxItem[], t: OT): string {
  const lines = items.filter((item) => item.transaction_id).length;
  const documents = items.filter((item) => !item.transaction_id && (item.document_id || item.proposal_id)).length;
  const other = items.length - lines - documents;
  return [lines ? t.reviewLines(lines) : null, documents ? t.reviewDocuments(documents) : null, other ? t.reviewOther(other) : null]
    .filter(Boolean)
    .join(" · ");
}

/** „Zu prüfen“ (33k frame 1b): the count and what it holds; tapped, the page Zu prüfen itself
 * (Luis's test of 30 Nov 2026: its panel only repeated the card and linked on). */
export function ReviewCard({ inbox, className }: { inbox: Loaded<InboxItem[]>; className?: string }) {
  const t = useT(catalogue);
  const o = useT(overview);
  const items = inbox.data;
  return (
    <Card variant="top" tone="kb" link={{ href: "/inbox", "data-back": "none" }} className={className}>
      <CardHead icon={INBOX} more>
        {o.review}
      </CardHead>
      {items === undefined ? (
        <span className="k-one">{waiting(inbox)}</span>
      ) : (
        <>
          <span className="k-big2">{t.reviewOpen(String(items.length))}</span>
          <span className="k-one">{items.length === 0 ? o.reviewNothing : reviewText(items, o)}</span>
        </>
      )}
    </Card>
  );
}
