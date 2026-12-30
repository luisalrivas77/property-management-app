// The fixed budget in euros on Haushalt › Monat (phase 10 §7.15 (g), D320–D326; mockup 33a v16):
// the proposal without a saved budget with „Budget übernehmen“ (frame 30), its panel „Vorschlag“
// (43), the to-do card „Budget prüfen“ (44) and its panel (45), and „Budget gespeichert“ (46, 47).
// Every euro figure is the server's (GET /household-budget/fixed: `proposal`, `identity`,
// `proposal_identity`, `sides`, `triggers`); nothing here adds or subtracts money (D269). A save
// sends the proposal's own amounts back (POST /household-budget/fixed) through the collision
// question „Welcher Betrag gilt?“ (budgetCollision.tsx).
"use client";

import { useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import { ApiError, ruleCodes } from "@/api/errors";
import type { components } from "@/api/types";
import { useBudgetWrite, type Resolutions } from "@/components/budgetCollision";
import {
  BudgetBridgeLine,
  KeepButton,
  KeepFeedback,
  KeptCard,
  KeptMissingLine,
  useGoalDetails,
  useKeep,
} from "@/components/budgetKeep";
import type { Detail, DetailLinkProps } from "@/components/DetailPanel";
import { categoryLabel, groupLabel, negative, nonZero, unsigned } from "@/components/householdMonthCards";
import {
  BigFigure,
  Button,
  Buttons,
  Calc,
  Card,
  CardHead,
  CategoryRow,
  Chip,
  CompareTable,
  Fold,
  OneLine,
  PanelBody,
  PanelHead,
  SetupBox,
  type CalcLine,
  useKitFormat,
} from "@/components/kit";
import { LoadingLine } from "@/components/ui";
import { useT } from "@/i18n";
import { fixedBudget } from "@/i18n/fixedBudget";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { HOUSEHOLD_GOAL } from "@/lib/planningRoutes";

import "./fixedBudget.css";

export type FixedBudgetView = components["schemas"]["FixedBudgetView"];
type BudgetIdentity = components["schemas"]["BudgetIdentity"];
type BudgetTrigger = components["schemas"]["BudgetTrigger"];
type BudgetLineChange = components["schemas"]["BudgetLineChange"];
type Messages = (typeof fixedBudget)["de"];
type Kf = ReturnType<typeof useKitFormat>;

/** The detail kind of the panels here: `#d-festbudget-vorschlag`, `-pruefen`, `-gespeichert`. */
export const FIXED_DETAIL = "festbudget";
export const FIXED_IDS = ["vorschlag", "pruefen", "gespeichert"] as const;
export type FixedPanelId = (typeof FIXED_IDS)[number];

export function fixedPanelId(id: string | null): FixedPanelId | null {
  return FIXED_IDS.find((known) => known === id) ?? null;
}

export async function loadFixedBudget(month: string): Promise<FixedBudgetView> {
  return ok(api.GET("/api/household-budget/fixed", { params: { query: { month } } }));
}

/** Whether a saved budget applies to `month` (its first month on or before it). */
export function savedApplies(fixed: FixedBudgetView | undefined, month: string): boolean {
  const from = fixed?.saved?.from_month;
  return from != null && from <= month;
}

/** Whether Monat offers the proposal for `month` (frame 30): no saved budget applies and there is
 * a proposal with a budget to adopt (none of 0 €, a household without spending). */
export function offersProposal(fixed: FixedBudgetView | undefined, month: string): boolean {
  const total = fixed?.sides?.proposal.total ?? fixed?.proposal?.total;
  return fixed?.proposal != null && nonZero(total) && !savedApplies(fixed, month);
}

/** A budget category's name: its group's („Wohnen“), or its own when two share one group. */
export function budgetLabelOf(fixed: FixedBudgetView | undefined): (key: string) => string {
  const groups = new Map<string, string>();
  for (const c of fixed?.proposal?.categories ?? []) groups.set(c.key, c.group);
  for (const j of fixed?.judgement ?? []) groups.set(j.key, j.group);
  const count = new Map<string, number>();
  for (const group of groups.values()) count.set(group, (count.get(group) ?? 0) + 1);
  return (key) => {
    const group = groups.get(key);
    return group != null && count.get(group) === 1 ? groupLabel(group) : categoryLabel(key as never);
  };
}

const PROPOSAL_CHANGED = "household_scenario.budget_proposal_changed";

/** Whether a save was refused because the proposal changed since it was read (D349). */
function proposalChanged(error: unknown): boolean {
  return error instanceof ApiError && error.body != null && ruleCodes(error.body).includes(PROPOSAL_CHANGED);
}

/** POST /household-budget/fixed with the proposal's own amounts and cancelled fixed wants, and its
 * fingerprint (§7.18 (c), D349): a proposal that is no longer today's is refused 409, nothing is
 * stored; then `onChanged` reads it again and `changed` says so in one line. */
function useSaveProposal(fixed: FixedBudgetView, onSaved: () => void, onChanged: () => void) {
  const { run, dialog } = useBudgetWrite<unknown>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [changed, setChanged] = useState(false);
  const proposal = fixed.proposal;
  const mark = fixed.proposal_fingerprint;
  async function save() {
    if (!proposal || busy) return;
    setBusy(true);
    setError(null);
    setChanged(false);
    const amounts = Object.fromEntries((proposal.categories ?? []).map((c) => [c.key, c.amount]));
    const cancelled = (proposal.fixed ?? []).filter((f) => f.cancelled).map((f) => f.key);
    const body = { amounts, cancelled, ...(mark != null ? { proposal_fingerprint: mark } : {}) };
    try {
      const answer = await run((resolutions?: Resolutions) =>
        ok(api.POST("/api/household-budget/fixed", { body: { ...body, ...(resolutions ? { resolutions } : {}) } })),
      );
      if (answer !== null) onSaved();
    } catch (caught) {
      if (proposalChanged(caught)) {
        setChanged(true);
        onChanged();
      } else setError(caught);
    } finally {
      setBusy(false);
    }
  }
  return { save, busy, error, changed, dialog, possible: proposal != null };
}

/** The line after a refused save of a stale proposal (D349): it changed, check it, save again. */
function ChangedLine({ changed }: { changed: boolean }) {
  const t = useT(fixedBudget);
  if (!changed) return null;
  return (
    <p className="notice notice-warn" role="status" data-testid="budget-proposal-changed">
      {t.proposalChanged}
    </p>
  );
}

/** Income − budget (− the planned one-offs) = planned saving, the D321 identity's own lines. */
export function identityLines(t: Messages, kf: Kf, identity: BudgetIdentity, budget: string): CalcLine[] {
  const lines: CalcLine[] = [
    { op: "", label: t.meanIncome, value: kf.euro(identity.income) },
    { op: "−", label: t.budget, value: kf.euro(budget) },
  ];
  if (nonZero(identity.one_offs))
    lines.push({ op: "−", label: t.oneOffsPlanned, value: kf.euro(identity.one_offs) });
  lines.push({ op: "=", label: t.plannedSaving, value: kf.euro(identity.saving) });
  return lines;
}

// --- Frame 30: no budget yet ---

/** „Noch kein Budget. Für euer Ziel: … geplant gespart.“ with „Budget übernehmen“ and
 * „Vorschlag ›“, inside Monat's budget card. Null without a proposal (below three months). */
export function BudgetProposalBox({
  fixed,
  proposalLink,
  onSaved,
  onChanged,
  held = false,
}: {
  fixed: FixedBudgetView;
  proposalLink: DetailLinkProps;
  onSaved: () => void;
  /** Reads the proposal again after a save refused as stale (D349). */
  onChanged: () => void;
  /** A keep or the reload after it is running: the proposal shown may be stale (D349). */
  held?: boolean;
}) {
  const t = useT(fixedBudget);
  const kf = useKitFormat();
  const { save, busy, error, changed, dialog } = useSaveProposal(fixed, onSaved, onChanged);
  const proposal = fixed.proposal;
  const total = fixed.sides?.proposal.total ?? proposal?.total;
  const saving = fixed.proposal_identity?.saving ?? proposal?.saving;
  if (!proposal || total == null || saving == null) return null;
  const goal = proposal.goal_need != null;
  return (
    <div className="fixed-budget-offer" data-testid="budget-offer">
      <SetupBox
        action={
          <Buttons>
            <Button onClick={() => void save()} disabled={busy || held} aria-busy={busy || held}>
              {busy ? t.adopting : t.adopt}
            </Button>
            <Button secondary link={proposalLink}>
              {t.proposalLink} ›
            </Button>
          </Buttons>
        }
      >
        {goal ? t.noBudgetGoal(kf.euro(total), kf.euro(saving)) : t.noBudgetPlain(kf.euro(total), kf.euro(saving))}
        {nonZero(proposal.missing) && proposal.missing != null ? ` ${t.missing(kf.euro(proposal.missing))}` : null}
      </SetupBox>
      <ChangedLine changed={changed} />
      {error != null ? <ErrorNotice error={error} /> : null}
      {dialog}
    </div>
  );
}

// --- Frame 44: „Budget prüfen“ on Monat ---

function triggerLine(t: Messages, kf: Kf, trigger: BudgetTrigger): string {
  const label = trigger.name || trigger.label || "";
  const saved = kf.euro(trigger.saved);
  const now = kf.euro(trigger.now);
  switch (trigger.kind) {
    case "fixed_ended":
      return t.fixedEnded(label, saved);
    case "fixed_merged":
      return t.fixedMerged(label, saved);
    case "fixed_new":
      return t.fixedNew(label, now);
    case "fixed_changed":
      return t.fixedChanged(label, now, saved);
    case "income_moved":
      return t.incomeMoved(now, saved);
    default:
      return t.goalNeedsMore(now, saved);
  }
}

/** The to-do „Budget prüfen“ on top of Monat (D325): the first reason in one sentence, „Ansehen“. */
export function BudgetCheckCard({ fixed, link, className }: { fixed: FixedBudgetView; link: DetailLinkProps; className?: string }) {
  const t = useT(fixedBudget);
  const kf = useKitFormat();
  const first = (fixed.triggers ?? [])[0];
  if ((fixed.todos ?? []).length === 0 || first === undefined) return null;
  return (
    <Card variant="top" tone="warn" label={t.checkTitle} className={className}>
      <CardHead icon="!" link={link}>
        {t.checkTitle}
      </CardHead>
      <OneLine>{triggerLine(t, kf, first)}</OneLine>
      <Buttons>
        <Button link={link}>
          {t.look}
        </Button>
      </Buttons>
    </Card>
  );
}

// --- Frames 43, 45, 46, 47: the panels ---

export function FixedBudgetPanel({
  id,
  fixed,
  month,
  detail,
  onSaved,
  onDismissed,
  held = false,
  onKeeping,
}: {
  id: FixedPanelId;
  fixed: FixedBudgetView | undefined;
  /** The month running today, "YYYY-MM". */
  month: string;
  detail: Detail;
  /** After a save: reload, then show „Budget gespeichert“. */
  onSaved: () => void;
  onDismissed: () => void;
  /** A keep or the reload after it is running: „Budget übernehmen“ waits (§7.18 (c), D349). */
  held?: boolean;
  /** Hears when a keep in the panel starts and ends, so the page holds its saves too. */
  onKeeping?: (busy: boolean) => void;
}): ReactNode {
  const kf = useKitFormat();
  const monthLabel = `${kf.shortMonth(month)} ${month.slice(0, 4)}`;
  if (fixed === undefined) return <LoadingLine />;
  const hold = { held, onKeeping };
  if (id === "vorschlag") return <ProposalPanel fixed={fixed} detail={detail} onSaved={onSaved} onChanged={onDismissed} {...hold} />;
  if (id === "pruefen")
    return <CheckPanel fixed={fixed} monthLabel={monthLabel} detail={detail} onSaved={onSaved} onDismissed={onDismissed} {...hold} />;
  return <SavedPanel fixed={fixed} detail={detail} />;
}

/** The title each panel shows in its DetailPanel. */
export function fixedPanelTitle(t: Messages, id: FixedPanelId): string {
  return id === "vorschlag" ? t.proposalTitle : id === "pruefen" ? t.checkTitle : t.savedTitle;
}

/** A line's difference as a chip: „gleich“, or the signed euros (a cut in the wants' tone). */
function DifferenceChip({ value }: { value: string }) {
  const t = useT(fixedBudget);
  const kf = useKitFormat();
  if (!nonZero(value)) return <Chip nb>{t.same}</Chip>;
  return (
    <Chip nb tone={negative(value) ? "up" : "warn"}>
      {kf.signedEuro(value)}
    </Chip>
  );
}

/** Rows that fold after five (rule 10). */
function FoldRows({ rows }: { rows: ReactNode[] }) {
  const t = useT(fixedBudget);
  if (rows.length <= 5) return <>{rows}</>;
  return (
    <Fold openLabel={t.allRows(rows.length)} closeLabel={t.fewer} more={rows.slice(5)}>
      {rows.slice(0, 5)}
    </Fold>
  );
}

interface Hold {
  /** A keep or the reload after it is running (D349). */
  held: boolean;
  onKeeping?: (busy: boolean) => void;
}

function ProposalPanel({
  fixed,
  detail,
  onSaved,
  onChanged,
  held,
  onKeeping,
}: {
  fixed: FixedBudgetView;
  detail: Detail;
  onSaved: () => void;
  /** After „Behalten“ (§7.18 (c)): reload, the panel stays. */
  onChanged: () => void;
} & Hold) {
  const t = useT(fixedBudget);
  const kf = useKitFormat();
  const label = budgetLabelOf(fixed);
  const { save, busy, error, changed, dialog } = useSaveProposal(fixed, onSaved, onChanged);
  const keeper = useKeep(onChanged, onKeeping);
  const waiting = held || keeper.busy != null;
  const details = useGoalDetails();
  const proposal = fixed.proposal;
  const sides = fixed.sides;
  const identity = fixed.proposal_identity;
  if (!proposal || !sides) return null;
  const categories = new Map((proposal.categories ?? []).map((c) => [c.key, c]));
  const row = (c: BudgetLineChange) => {
    const own = c.fixed_key == null ? categories.get(c.key) : undefined;
    const sub =
      c.fixed_key != null
        ? `${t.fixedPayment} · ${t.usual(kf.euro(c.before))}`
        : own?.reference != null && own.budget_class === "want"
          ? t.usualReference(kf.euro(c.before), kf.euro(own.reference))
          : t.usual(kf.euro(c.before));
    // §7.18 (c): every cut carries „Behalten“ (a kept line is never cut, so it has none)
    const cut = negative(c.difference) && !c.kept;
    return (
      <CategoryRow
        bare
        key={`${c.key}-${c.fixed_key ?? ""}`}
        label={c.fixed_key != null ? `${c.name || c.label || label(c.key)}${!nonZero(c.after) ? ` · ${t.cancelled}` : ""}` : label(c.key)}
        sub={
          cut ? (
            <>
              {sub}
              <KeepButton change={c} keeper={keeper} />
            </>
          ) : (
            sub
          )
        }
        chip={<DifferenceChip value={c.difference} />}
        figure={kf.euro(c.after)}
      />
    );
  };
  const moved = (c: BudgetLineChange) => nonZero(c.difference);
  const changes = sides.proposal_changes ?? [];
  const needs = changes.filter((c) => c.budget_class === "need" && c.fixed_key == null);
  const wantsCut = changes.filter((c) => c.budget_class === "want" && moved(c));
  const wantsKept = changes.filter((c) => c.budget_class === "want" && c.fixed_key == null && !moved(c));
  const other = changes.filter((c) => c.budget_class == null && c.fixed_key == null);
  return (
    <>
      <PanelHead
        eyebrow={proposal.goal_need != null ? t.proposalEyebrowGoal : t.proposalEyebrow}
        tone="cn"
        number={kf.euro(sides.proposal.total)}
        sub={t.perMonthInstead(kf.euro(sides.usual.total))}
      />
      <PanelBody>
        {identity ? (
          <Card label={t.howItAddsUp}>
            <CardHead>{t.howItAddsUp}</CardHead>
            <Calc label={t.howItAddsUp} lines={identityLines(t, kf, identity, sides.proposal.total)} />
            <BudgetBridgeLine source="proposal" details={details} />
          </Card>
        ) : null}
        <Card label={t.perGroup}>
          <CardHead>{t.perGroup}</CardHead>
          <CategoryRow
            bare
            icon="N"
            tone="cn"
            label={t.needs}
            sub={t.usualFixed(kf.euro(sides.usual.need), kf.euro(sides.usual.need_fixed))}
            chip={<DifferenceChip value={sides.proposal_less_usual.need} />}
            figure={kf.euro(sides.proposal.need)}
          />
          <CategoryRow
            bare
            icon="W"
            tone="cw"
            label={t.wants}
            sub={t.usualFixed(kf.euro(sides.usual.want), kf.euro(sides.usual.want_fixed))}
            chip={<DifferenceChip value={sides.proposal_less_usual.want} />}
            figure={kf.euro(sides.proposal.want)}
          />
        </Card>
        {needs.length > 0 ? (
          <Card label={needs.some(moved) ? t.needsChange : t.needsStay}>
            <CardHead>{needs.some(moved) ? t.needsChange : t.needsStay}</CardHead>
            <FoldRows rows={needs.map(row)} />
          </Card>
        ) : null}
        {wantsCut.length > 0 ? (
          <Card label={t.wantsCut}>
            <CardHead>{t.wantsCut}</CardHead>
            <FoldRows rows={wantsCut.map(row)} />
          </Card>
        ) : null}
        <KeptCard kept={fixed.kept ?? []} keeper={keeper} label={label} />
        <KeptMissingLine details={details} kept={fixed.kept ?? []} label={label} />
        {wantsKept.length > 0 ? (
          <Card label={t.wantsStay}>
            <CardHead>{t.wantsStay}</CardHead>
            <FoldRows rows={wantsKept.map(row)} />
          </Card>
        ) : null}
        {other.length > 0 ? (
          <Card label={t.unclassified}>
            <CardHead>{t.unclassified}</CardHead>
            <FoldRows rows={other.map(row)} />
          </Card>
        ) : null}
        <ChangedLine changed={changed} />
        {error != null ? <ErrorNotice error={error} /> : null}
        <KeepFeedback keeper={keeper} />
        <Buttons>
          <Button onClick={() => void save()} disabled={busy || waiting} aria-busy={busy || waiting}>
            {busy ? t.adopting : t.adopt}
          </Button>
          <Button secondary onClick={detail.close}>
            {t.cancel}
          </Button>
        </Buttons>
        {dialog}
      </PanelBody>
    </>
  );
}

/** The proposal's cuts against the usual month, each once (§7.18 (b)); a kept line is never cut. */
function cutsInProposal(changes: BudgetLineChange[]): BudgetLineChange[] {
  return changes.filter((c) => negative(c.difference) && !c.kept);
}

function triggerHead(t: Messages, trigger: BudgetTrigger): string {
  switch (trigger.kind) {
    case "fixed_ended":
      return t.headEnded;
    case "fixed_merged":
      return t.headMerged;
    case "fixed_new":
      return t.headNew;
    case "fixed_changed":
      return t.headChanged;
    case "income_moved":
      return t.headIncome;
    case "kept_cut":
      return t.headKept;
    default:
      return t.headGoal;
  }
}

function triggerSub(t: Messages, trigger: BudgetTrigger, label0: (key: string) => string): string {
  if (trigger.kind === "kept_cut") return t.keptSub(trigger.name || trigger.label || (trigger.code != null ? label0(trigger.code) : ""));
  const label = trigger.name || trigger.label || "";
  const what =
    trigger.kind === "fixed_ended"
      ? t.endedSub(label)
      : trigger.kind === "fixed_merged"
        ? t.mergedSub(label)
        : trigger.kind === "fixed_new"
          ? t.newSub(label)
          : trigger.kind === "fixed_changed"
            ? t.changedSub(label)
            : trigger.kind === "income_moved"
              ? t.incomeSub
              : t.goalSub;
  if (trigger.difference == null) return what;
  return `${negative(trigger.difference) ? t.less : t.more}: ${what}`;
}

function CheckPanel({
  fixed,
  monthLabel,
  detail,
  onSaved,
  onDismissed,
  held,
  onKeeping,
}: {
  fixed: FixedBudgetView;
  monthLabel: string;
  detail: Detail;
  onSaved: () => void;
  onDismissed: () => void;
} & Hold) {
  const t = useT(fixedBudget);
  const kf = useKitFormat();
  const label = budgetLabelOf(fixed);
  const { save, busy, error, changed, dialog } = useSaveProposal(fixed, onSaved, onDismissed);
  const keeper = useKeep(onDismissed, onKeeping);
  const waiting = held || keeper.busy != null;
  const [dismissing, setDismissing] = useState(false);
  const [dismissError, setDismissError] = useState<unknown>(null);
  const sides = fixed.sides;
  const saved = sides?.saved;
  const fingerprint = fixed.fingerprint;
  async function dismiss() {
    if (fingerprint == null || dismissing) return;
    setDismissing(true);
    setDismissError(null);
    try {
      await ok(api.POST("/api/household-budget/fixed/dismiss", { body: { fingerprint } }));
      onDismissed();
      detail.close();
    } catch (caught) {
      setDismissError(caught);
    } finally {
      setDismissing(false);
    }
  }
  const className = (c: BudgetLineChange) => (c.budget_class === "need" ? t.needs : c.budget_class === "want" ? t.wants : t.unclassified);
  return (
    <>
      <PanelHead eyebrow={t.checkEyebrow(monthLabel)} tone="warn" />
      <PanelBody>
        {(fixed.triggers ?? []).map((trigger, index) => (
          <Card key={`${trigger.kind}-${trigger.key ?? index}`} variant="top" tone="warn" label={triggerHead(t, trigger)}>
            <CardHead icon="!">{triggerHead(t, trigger)}</CardHead>
            {trigger.difference != null ? <BigFigure>{kf.euro(unsigned(trigger.difference))}</BigFigure> : null}
            <OneLine>{triggerSub(t, trigger, label)}</OneLine>
          </Card>
        ))}
        {sides && saved ? (
          <Card label={t.checkTitle}>
            <CompareTable
              head={["", t.colSaved, t.colProposal]}
              muted="value"
              rows={[
                { label: t.needs, value: kf.euro(saved.need), mean: kf.euro(sides.proposal.need) },
                { label: t.wants, value: kf.euro(saved.want), mean: kf.euro(sides.proposal.want) },
                { label: t.budget, value: kf.euro(saved.total), mean: kf.euro(sides.proposal.total) },
                { label: t.plannedSaving, value: kf.euro(saved.saving), mean: kf.euro(sides.proposal.saving) },
              ]}
            />
          </Card>
        ) : null}
        {sides ? (
          <Card label={t.whatChanges}>
            <CardHead>{t.whatChanges}</CardHead>
            <FoldRows
              rows={(sides.saved_changes ?? []).map((c) => (
                <CategoryRow
                  bare
                  key={`${c.key}-${c.fixed_key ?? ""}`}
                  label={c.fixed_key != null ? t.fixedOf(className(c)) : label(c.key)}
                  sub={
                    c.fixed_key != null
                      ? c.merged_into != null
                        ? t.merged(c.merged_into_name || c.merged_into)
                        : !nonZero(c.after)
                          ? t.ended(c.name || c.label || "")
                          : `${c.name || c.label || ""} · ${kf.euro(c.before)} → ${kf.euro(c.after)}`
                      : `${kf.euro(c.before)} → ${kf.euro(c.after)}`
                  }
                  figure={kf.signedEuro(c.difference)}
                />
              ))}
            />
            <CategoryRow bare label={t.everythingElse} sub={t.staysAsSaved} figure={`±${kf.euro("0.00")}`} />
          </Card>
        ) : null}
        {sides && cutsInProposal(sides.proposal_changes ?? []).length > 0 ? (
          <Card label={t.wantsCut}>
            <CardHead>{t.wantsCut}</CardHead>
            <FoldRows
              rows={cutsInProposal(sides.proposal_changes ?? []).map((c) => (
                <CategoryRow
                  bare
                  key={`${c.key}-${c.fixed_key ?? ""}`}
                  label={c.fixed_key != null ? (c.name || c.label || label(c.key)) : label(c.key)}
                  sub={
                    <>
                      {`${kf.euro(c.before)} → ${kf.euro(c.after)}`}
                      <KeepButton change={c} keeper={keeper} />
                    </>
                  }
                  figure={kf.signedEuro(c.difference)}
                />
              ))}
            />
          </Card>
        ) : null}
        <KeptCard kept={fixed.kept ?? []} keeper={keeper} label={label} />
        <KeepFeedback keeper={keeper} />
        <ChangedLine changed={changed} />
        {error != null ? <ErrorNotice error={error} /> : null}
        {dismissError != null ? <ErrorNotice error={dismissError} /> : null}
        <Buttons>
          <Button onClick={() => void save()} disabled={busy || waiting || fixed.proposal == null} aria-busy={busy || waiting}>
            {busy ? t.adopting : t.saveNew}
          </Button>
          <Button secondary onClick={() => void dismiss()} disabled={dismissing || fingerprint == null}>
            {t.notNow}
          </Button>
        </Buttons>
        {dialog}
      </PanelBody>
    </>
  );
}

function SavedPanel({ fixed, detail }: { fixed: FixedBudgetView; detail: Detail }) {
  const t = useT(fixedBudget);
  const kf = useKitFormat();
  const saved = fixed.saved;
  const identity = fixed.identity;
  if (!saved || !identity) return <LoadingLine />;
  return (
    <>
      <PanelHead
        eyebrow={t.savedEyebrow(`${kf.shortMonth(saved.from_month)} ${saved.from_month.slice(0, 4)}`)}
        tone="up"
        number={kf.euro(saved.total)}
        sub={t.budgetPerMonth}
      >
        <span className="k-chips">
          <Chip tone="up">{t.savedSaving(kf.euro(identity.saving))}</Chip>
        </span>
      </PanelHead>
      <PanelBody>
        <Card label={t.howItAddsUp}>
          <Calc label={t.howItAddsUp} lines={identityLines(t, kf, identity, saved.total)} />
        </Card>
        <Buttons>
          <Button link={{ href: HOUSEHOLD_GOAL }}>{t.toGoal} ›</Button>
          <Button secondary onClick={detail.close}>
            {t.done}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}
