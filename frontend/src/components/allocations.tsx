"use client";

// Zuordnung (docs/phases/phase-2.md §8.1, §8.3, D25, D38): the side panel for one bank line.
//
// - GET /transactions/{id}/allocations gives the line, its current rows (proposed by a rule, a
//   matcher, a Beleg or the model; or confirmed; or none) and whether the answer may become a
//   rule. The panel loads it itself, so it opens for an inbox item and for an already
//   confirmed line from Konten › Umsätze alike; a correction is just another PUT.
// - The rows are editable: amount, category (the fixed taxonomy), property and, under it, unit,
//   tenancy and loan, service period, recurring, Beleg. Rows can be added and removed.
// - "Rest" = the line's amount minus the rows, in integer cents from the decimal strings (never
//   a float on euros). Bestätigen stays disabled until every amount parses and Rest is exactly
//   0. It is an input aid only: the server's sum check (allocation.sum_mismatch) decides.
// - "Künftig immer so zuordnen" only when can_learn_rule. Until the person ticks or unticks it,
//   it follows the rows (§8.1): on for one row whose category is not among
//   no_default_rule_categories (repairs, renovation, anything capitalized, the catch-alls),
//   off otherwise. Several rows (D51: a split the server learns as as_last_split, "wie
//   zuletzt aufgeteilt") start on when every category is set and not among those, there are
//   two or more different ones and none is loan interest or repayment (the loan schedule
//   learns those) or rent or its prepayment (the tenancy's schedule, or no rule: review F2),
//   since the server learns no copy of those and rule.not_learnable would refuse the whole
//   answer; off otherwise, and the person may still tick it. A line that arrives with rows
//   starts from the server's learn_rule_default and follows the rows once they are edited.
//   Otherwise an optional purpose pattern can still make a rule (D38). Phase 6 D160 amended
//   (5) (15 Nov 2026, Luis: „if it's disabled then it shouldn't show“): for one row whose
//   category is among unlearnable_categories (a private account's transfer or depot code, a
//   property bill, work and education, uncategorized), no rule is ever learned, so neither the
//   box nor a pattern field is shown, and learn_rule is sent false; rule.not_learnable would
//   refuse the whole answer, and its message still shows under the rows. learn_rule is always
//   sent explicitly: a typed pattern means "make a rule", whatever the server default for the
//   category would be.
// - Suggested purpose pattern (14 Nov 2026, principle 7): a line without an IBAN (a bank's own
//   „Entgeltabrechnung siehe Anlage …“) cannot learn a rule without a pattern, and a person does
//   not know which word to type. When the server sends suggested_purpose_pattern (`^` + the
//   purpose's first word; only for one current row, checked safe on the workspace's lines), the
//   panel shows the „Künftig immer so zuordnen“ box as for an IBAN line, starting from
//   learn_rule_default (which the server computes with the suggestion) and following the rows like
//   the IBAN box once they are edited, and under it the field „Erkannt am Anfang des
//   Verwendungszwecks“ pre-filled with the word (without `^`), editable, plus one hint line saying
//   which lines the rule books and, while the field still shows the suggestion, how many wait
//   (suggested_pattern_waiting). Ticked: learn_rule true and purpose_pattern the suggestion as sent,
//   or the edited text as plain text (regex-escaped, anchored with `^`, at most 200 characters in
//   all, else a message on the field); unticked: learn_rule false and no pattern. The suggestion
//   holds for the row's category it was checked for: another category, or a second row, falls
//   back to the plain pattern field below, whose own state stays empty. Without a suggestion the
//   panel is unchanged.
// - D49: one IBAN can send two kinds of payment (the Hausverwaltung's Hausgeld and its fee).
//   When the box is ticked for one row and the server lists other amounts still waiting from
//   the same IBAN (waiting_other_amounts), the panel asks whether those belong to the same
//   category: "Ja, alle so zuordnen" learns a rule for any amount, "Nein, nur Zahlungen über
//   …" one with same_amount_only. Nothing is preselected and Bestätigen stays disabled until
//   one is chosen; the answer holds for the category it was given for, so changing the
//   category asks again. Without that list there is no question and same_amount_only is false.
//   The list names at most five amounts; the question and its two answers say how many lines
//   wait in all (waiting_other_count, waiting_same_amount_count), so a payee whose lines are
//   nearly all different amounts (groceries) shows "111 Zahlungen", not five amounts of 1×.
//   Without the question, the hint says how many waiting lines of this amount the rule covers.
// - Phase 6 D160 (14 Nov 2026): a private line's rule on the payee's name is refused while the
//   payee's earlier lines are confirmed under another category (rule.conflicts). With the box
//   ticked for one row, the panel names those lines from name_history („3 frühere Zahlungen
//   von … sind als … bestätigt.“) and offers „Diese auch auf <Kategorie> umbuchen“, which sends
//   rebook_earlier: the server re-books them to the chosen category, then learns the rule, and
//   says how many it re-booked. Offered only when none of those categories is one no rule is
//   learned for (a transfer or depot code, a property bill, ...): the server would refuse.
//   Nor when an earlier line of the payee cannot be re-booked (rebook_blockers: a split, a
//   Beleg, a property or loan, a transfer or depot link, an open import or duplicate): the
//   panel then names that line by date and amount, says why and what to do, and links to it
//   (/inbox?umsatz=…), so it is changed by hand first; rule.rebook_blocked is the backstop.
// - Phase 6 D160 amended (4) (14 Nov 2026): a payment service (PayPal, Klarna) pays many
//   merchants, so on a private line the payee is the merchant the line names. The server sends
//   payee_label („PayPal: DisneyPlus“); the panel names it under the title and uses it wherever
//   it names the payee. A service's line whose merchant cannot be read (no_merchant) learns no
//   rule: no box and no pattern field are shown (D160 amended (5)), and learn_rule is sent
//   false (rule.no_merchant is the backstop, its message shown under the rows). The same for
//   a private line naming another own account's IBAN (own_iban, D160 amended (5)'s review
//   fixes): an own IBAN is always a transfer, so no rule is learned there (rule.not_learnable
//   is the backstop).
// - Phase 6 D451 (8 Dec 2026): when the payee's name rule is too broad (the name was confirmed
//   under two categories), the server sends narrow_rule: the same rule „only for payments of
//   this amount“ (D448). For one row whose category may become a rule (not unlearnable, not
//   among no_default_rule_categories) and equals narrow_rule.category when that is set, the panel
//   shows the „Künftig immer so zuordnen“ box naming „<payee> über <Betrag>“, unticked until the
//   person ticks it, with how many waiting payments of that amount it covers and a line that the
//   whole payee is not offered. Ticked: learn_rule and same_amount_only true, no pattern. Else
//   the suggested pattern or the typed field, as before.
// - Phase 6 D162 amended (8), review (15 Nov 2026): when the line is the out leg of a link to an
//   exchange's EUR deposit and the exchange could learn the line's IBAN as its deposit account
//   (deposit_iban_offer, computed by the server), an answer of „Übertrag auf eigenes Konto“
//   alone or with bank fees shows the box „IBAN als Einzahlungskonto von <Börse> merken“,
//   ticked, with the offer's sentence naming the paired deposit by date and amount, so a pair
//   the matcher made by amount and date alone is never learned without the person seeing it.
//   learn_deposit_iban is sent true only while the box is shown and ticked.
// - Phase 10 §7.35 „Left-outs“ 1 (D485–D487, mockup 35a frames 4, 9, 18): in Zu prüfen's panel
//   (`inbox`, also Konten › Umsätze) a row shows its category; amount, property, unit, tenancy,
//   loan, period, recurring, Beleg and „Zeile entfernen“ sit behind „Weitere Angaben“. Folding
//   changes what is shown, never what is saved: the body is built from the rows as before. The
//   fold is open by itself, with no toggle, while a row is not alone, a folded field carries a
//   value (or the one amount is not the line's), a row's category needs a property (any on a
//   rental account, frame 8; „Kosten der Immobilie, privat bezahlt“ on a private one) or a save
//   was refused naming a folded field. „Zeile hinzufügen“ opens it.
// - Phase 10 §7.48 (D646): when the server sends depot_payout_offer (a private current account's
//   credit naming an IBAN no account holds, not linked, a depot in the household), the Zuordnung
//   card ends with the quiet button „Aus eigenem Depot ausgezahlt“. It opens the card „Aus
//   welchem Depot?“: one short line, „Warum?“, then the offer's depots grouped by provider, one
//   button each. A tap is POST /transactions/{id}/paid-out-from-depot, which answers with the
//   line's panel as a save does (onSaved). Whether it is offered is the server's, never decided
//   here.
// - Phase 3 (§11 "Inputs"): under a confirmed line, its repairs and renovation rows get their
//   tax questions (components/taxInputs.tsx), in their own form beside this one.
import { useCallback, useEffect, useId, useMemo, useState, type FormEvent, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { type Formatter, localized, useFormat, useT } from "@/i18n";
import { allocationsText } from "@/i18n/allocations";
import { common } from "@/i18n/common";
import { inbox as inboxText } from "@/i18n/inbox";
import { paymentSheets } from "@/i18n/paymentSheets";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { differsFromBank } from "@/lib/payee";
import { zuPruefen } from "@/i18n/zuPruefen";

import { loadDirectory, partyNames, type Directory } from "./entities";
import { collector, Field, FormBanner, useFormErrors, type FieldMessages } from "./form";
import { decimalInput, toSignedMoneyString } from "./input";
import { ALLOCATION_CATEGORY, ALLOCATION_METHOD } from "./labels";
import { PAYMENT, useRecordLink } from "./RecordPanels";
import { CANDIDATE_PANEL, deductionsChanged } from "./deductions";
import { useChildLink, useDetail } from "./DetailPanel";
import { Card, CardHead, Chip, PanelHead, Toggle, type Tone } from "./kit";
import { CategoryField, PeriodRow, PropertyRow, ReceiptRow } from "./paymentSheets";
import { AllocationTaxInputs } from "./taxInputs";
import { ZpIcon, type ZpIconName } from "./zuPruefenIcons";
import { Loading } from "./ui";
import { useLoad } from "./useLoad";
// The payment panel's own styles (.zp-editor, .detail-body .zp-*) live in the inbox stylesheet; the panel
// loads them itself so it looks the same wherever it opens (Konten's Umsätze too).
import "@/app/(app)/inbox/inbox.css";

// Step 4's schemas have no alias in schemas.ts yet.
type Schemas = components["schemas"];
type Account = Schemas["Account"];
export type Allocation = Schemas["Allocation"];
export type AllocationCategory = Schemas["AllocationCategory"];
export type AllocationDraft = Schemas["AllocationDraft"];
export type TransactionAllocations = Schemas["TransactionAllocations"];
type DepotPayoutOffer = Schemas["DepotPayoutOffer"];
export type ConfirmAllocationsBody = Schemas["ConfirmAllocationsBody"];
type RebookBlocker = Schemas["RebookBlocker"];
type RebookBlockReason = Schemas["RebookBlockReason"];
type AllocationsText = (typeof allocationsText)["de"];

/** Why an earlier payment cannot be re-booked by „Diese auch auf … umbuchen“, and what to do
 * first (phase 6 D160, rebook_blockers). */
const REBOOK_BLOCK_TEXT: Record<RebookBlockReason, string> = localized<RebookBlockReason>(
  {
  not_open:
    "ihr Kontoauszug ist nicht abgestimmt, oder sie wartet auf die Entscheidung über eine mögliche Doppelbuchung. Erst das unter Zu prüfen erledigen.",
  split: "sie ist auf mehrere Kategorien aufgeteilt. Sie bitte öffnen und von Hand zuordnen.",
  scoped: "sie ist einer Immobilie, einem Mietverhältnis oder einem Darlehen zugeordnet. Sie bitte öffnen und von Hand ändern.",
  document: "an ihr hängt ein Beleg. Sie bitte öffnen und von Hand ändern.",
  category: "ihre Kategorie bucht Hausbuch nicht automatisch um. Sie bitte öffnen und von Hand ändern.",
  linked:
    "sie ist als Überweisung zwischen eigenen Konten oder als Depotbewegung verknüpft. Sie bitte öffnen und prüfen, ob sie wirklich zu diesem Empfänger gehört.",
  },
  {
    not_open:
      "its statement is not reconciled, or it is waiting for a decision about a possible duplicate. Deal with that under To review first.",
    split: "it is split across several categories. Please open it and categorise it by hand.",
    scoped: "it is assigned to a property, a tenancy or a loan. Please open it and change it by hand.",
    document: "a receipt is attached to it. Please open it and change it by hand.",
    category: "Hausbuch does not re-book its category automatically. Please open it and change it by hand.",
    linked:
      "it is linked as a transfer between own accounts or as a depot movement. Please open it and check whether it really belongs to this payee.",
  },
);

/** At most this many blocking payments are named one by one. */
const REBOOK_BLOCKERS_SHOWN = 5;

// --- money in cents ------------------------------------------------------------------------

const MONEY = /^(-?)(\d+)(?:\.(\d{1,2}))?$/;

/** "-310.00" → -31000n; null for anything that is not a decimal with at most two places. */
export function toCents(value: string): bigint | null {
  const match = MONEY.exec(value);
  if (!match) return null;
  const [, sign, euros = "0", cents = ""] = match;
  const total = BigInt(euros) * 100n + BigInt(cents.padEnd(2, "0"));
  return sign ? -total : total;
}

/** -31000n → "-310.00". */
export function centsToString(cents: bigint): string {
  const negative = cents < 0n;
  const abs = negative ? -cents : cents;
  return `${negative ? "-" : ""}${abs / 100n}.${String(abs % 100n).padStart(2, "0")}`;
}

// --- rows ----------------------------------------------------------------------------------

interface Row {
  key: number;
  /** As typed, German ("-180,00"); signed like the line: a debit's parts are negative. */
  amount: string;
  category: AllocationCategory | "";
  propertyId: string;
  unitId: string;
  tenancyId: string;
  loanId: string;
  periodStart: string;
  periodEnd: string;
  recurring: boolean;
  documentId: string | null;
}

let nextKey = 1;

function emptyRow(amount: string, propertyId: string): Row {
  return {
    key: nextKey++,
    amount,
    category: "",
    propertyId,
    unitId: "",
    tenancyId: "",
    loanId: "",
    periodStart: "",
    periodEnd: "",
    recurring: false,
    documentId: null,
  };
}

function rowOf(allocation: Allocation): Row {
  return {
    key: nextKey++,
    amount: decimalInput(allocation.amount),
    category: allocation.category,
    propertyId: allocation.property_id ?? "",
    unitId: allocation.unit_id ?? "",
    tenancyId: allocation.tenancy_id ?? "",
    loanId: allocation.loan_id ?? "",
    periodStart: allocation.service_period_start ?? "",
    periodEnd: allocation.service_period_end ?? "",
    recurring: allocation.recurring,
    documentId: allocation.document_id,
  };
}

/** The rows a line starts with: its current allocations, else one row over the whole amount
 * (on the household's only property, if it has exactly one and the line is the rental
 * account's; a private line starts without one, phase 6 D159). */
function initialRows(view: TransactionAllocations, directory: Directory, account: Account): Row[] {
  if (view.allocations.length > 0) return view.allocations.map(rowOf);
  const only =
    account.purpose === "rental" && directory.properties.length === 1 ? (directory.properties[0]?.id ?? "") : "";
  return [emptyRow(decimalInput(view.transaction.amount), only)];
}

/** A row's amount in cents, or null when it does not parse. */
function rowCents(row: Row): bigint | null {
  const parsed = toSignedMoneyString(row.amount);
  return parsed.ok ? toCents(parsed.value) : null;
}

/** The line's amount minus the rows, or null while any row's amount does not parse. */
const NO_SPLIT_COPY: ReadonlySet<AllocationCategory> = new Set<AllocationCategory>([
  "loan_interest",
  "loan_principal",
  "rent_cold",
  "operating_costs_prepayment",
]);

/** D51: whether a split starts with the rule box ticked, as the server's learn_rule_default
 * would for an as_last_split answer. */
function splitSuggested(rows: Row[], noDefault: ReadonlySet<AllocationCategory>): boolean {
  const categories = rows.map((row) => row.category);
  if (categories.some((category) => category === "" || noDefault.has(category))) return false;
  // Loan interest and repayment move with the schedule; rent is split by its tenancy's schedule
  // or not learned at all (review F2). The server learns no copy of either.
  if (categories.some((category) => category !== "" && NO_SPLIT_COPY.has(category))) return false;
  return new Set(categories).size >= 2;
}

function restOf(lineAmount: string, rows: Row[]): bigint | null {
  let rest = toCents(lineAmount);
  if (rest === null) return null;
  for (const row of rows) {
    const cents = rowCents(row);
    if (cents === null) return null;
    rest -= cents;
  }
  return rest;
}

const ROW_FIELDS = [
  "amount",
  "category",
  "property_id",
  "unit_id",
  "tenancy_id",
  "loan_id",
  "service_period_start",
  "service_period_end",
  "recurring",
  "document_id",
] as const;

const rowKey = (index: number, field: (typeof ROW_FIELDS)[number]) => `allocation_set.allocations.${index}.${field}`;

/** D485: the row fields behind „Weitere Angaben“ (the category alone stays shown). */
const FOLDED_FIELDS = ROW_FIELDS.filter((field) => field !== "category");

/** D486 (b): a folded field of `row` carries a value; with one row, an amount other than the line's. */
function foldedValue(row: Row, alone: boolean, lineAmount: string): boolean {
  if (row.propertyId || row.unitId || row.tenancyId || row.loanId || row.periodStart || row.periodEnd) return true;
  if (row.recurring || row.documentId) return true;
  return alone ? rowCents(row) !== toCents(lineAmount) : true;
}

/** D486 (c): the row's category needs a property: every category on a rental account (frame 8,
 * and the tax draft's draft.allocation_without_property), a property bill paid privately on a
 * private one. The server requires neither a property nor a period for any category. */
function needsProperty(row: Row, account: Account): boolean {
  return account.purpose === "rental" || row.category === "hh_property_cost";
}

// --- the panel -------------------------------------------------------------------------------

interface Loaded {
  view: TransactionAllocations;
  directory: Directory;
  /** The line's account: its purpose and kind decide the categories offered (phase 6 D159). */
  account: Account;
}

/**
 * The line and its editable split. `reasoning` / `question` are the inbox item's (an unmatched
 * line has no rows to carry them); a proposed row's own reasoning and question win.
 * `onSaved` gets the PUT's answer (the confirmed rows and the rule it created, if any).
 */
export function AllocationPanel({
  transactionId,
  reasoning,
  question,
  onSaved,
  inbox = false,
  kindSlot,
}: {
  transactionId: string;
  reasoning?: string | null;
  question?: string | null;
  onSaved: (result: TransactionAllocations) => void;
  /** Phase 10 §7.35 (D463–D465, D469): Zu prüfen's panel (stacked facts, cards, the rule card
   * always shown); off elsewhere, so Konten keeps its panel. */
  inbox?: boolean;
  /** „So zählt die Zahlung“, placed between Zuordnung and Regel (inbox only). */
  kindSlot?: ReactNode;
}) {
  const load = useCallback(async (): Promise<Loaded> => {
    const [view, directory] = await Promise.all([
      ok(api.GET("/api/transactions/{transaction_id}/allocations", { params: { path: { transaction_id: transactionId } } })),
      loadDirectory(),
    ]);
    const account = await ok(
      api.GET("/api/accounts/{account_id}", { params: { path: { account_id: view.transaction.account_id } } }),
    );
    return { view, directory, account };
  }, [transactionId]);
  const state = useLoad(load);
  return (
    <Loading state={state}>
      {({ view, directory, account }) => (
        <>
          {/* Keyed by the line, so another line starts with its own rows. */}
          <AllocationEditor
            key={view.transaction.id}
            view={view}
            directory={directory}
            account={account}
            reasoning={reasoning}
            question={question}
            onSaved={onSaved}
            inbox={inbox}
            kindSlot={kindSlot}
          />
          <AllocationTaxInputs allocations={view.allocations} />
          <MarkDeductibleAction view={view} account={account} />
        </>
      )}
    </Loading>
  );
}

/** "-380.00" → "380.00": the question names amounts without their sign ("Zahlungen über 380,00 €"). */
function unsigned(amount: string): string {
  return amount.startsWith("-") ? amount.slice(1) : amount;
}

function isCredit(amount: string): boolean {
  return !amount.startsWith("-") && !/^0+(\.0+)?$/.test(amount);
}

/** Manual fallback (phase 11): mark a confirmed private debit as a tax deduction candidate so it
 * appears in Steuern › Absetzbares even when automatic matchers or AI flagging skipped it. */
function MarkDeductibleAction({ view, account }: { view: TransactionAllocations; account: Account }) {
  const t = useT(allocationsText);
  const detail = useDetail(CANDIDATE_PANEL);
  const openCandidate = useChildLink(detail);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [created, setCreated] = useState<{ tax_year: number; key: string } | null>(null);

  const confirmed = view.allocations.some((a) => a.status === "confirmed");
  if (account.purpose !== "private" || isCredit(view.transaction.amount) || !confirmed) {
    return null;
  }

  async function mark() {
    setBusy(true);
    setError(null);
    try {
      const card = await ok(
        api.POST("/api/deduction-candidates/manual", {
          body: { transaction_id: view.transaction.id, deduction_key: "work_equipment" },
        }),
      );
      deductionsChanged(card.tax_year);
      setCreated({ tax_year: card.tax_year, key: card.key });
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack zp-mark-deductible">
      {created ? (
        <div className="row">
          <span className="muted">{t.markDeductibleDone}</span>
          <a {...openCandidate(`${created.tax_year}.${created.key}`)} className="link">
            {t.openDeductible}
          </a>
        </div>
      ) : (
        <>
          <div className="row">
            <button type="button" className="secondary" disabled={busy} onClick={() => void mark()}>
              {busy ? t.markingDeductible : t.markDeductible}
            </button>
          </div>
          <p className="muted hint">{t.markDeductibleHint}</p>
        </>
      )}
      <ErrorNotice error={error} />
    </div>
  );
}

function AllocationEditor({
  view,
  directory,
  account,
  reasoning,
  question,
  onSaved,
  inbox = false,
  kindSlot,
}: {
  view: TransactionAllocations;
  directory: Directory;
  account: Account;
  reasoning?: string | null;
  question?: string | null;
  onSaved: (result: TransactionAllocations) => void;
  inbox?: boolean;
  kindSlot?: ReactNode;
}) {
  const line = view.transaction;
  const current = view.allocations;
  const proposed = current.length > 0 && current[0]?.status === "proposed";
  const confirmed = current.length > 0 && current[0]?.status === "confirmed";
  const shownReasoning = (proposed ? current[0]?.reasoning : null) ?? reasoning ?? null;
  const shownQuestion = (proposed ? current[0]?.question : null) ?? question ?? null;
  // §7.57 3 (D663): the receipts the proposal named (a document match), offered as „KI-Vorschläge“.
  const proposedDocuments = proposed ? [...new Set(current.flatMap((part) => (part.document_id ? [part.document_id] : [])))] : [];

  const [rows, setRows] = useState<Row[]>(() => initialRows(view, directory, account));
  // §7.48 (D646): the depot chooser, opened by „Aus eigenem Depot ausgezahlt“
  const payoutOffer = view.depot_payout_offer ?? null;
  const [payoutOpen, setPayoutOpen] = useState(false);
  // null = not touched: the box follows the rows (see the header).
  const [learnChoice, setLearnChoice] = useState<boolean | null>(null);
  // D451: the narrower rule's box, unticked until the person ticks it.
  const [narrowChoice, setNarrowChoice] = useState(false);
  const [rowsEdited, setRowsEdited] = useState(false);
  const [pattern, setPattern] = useState("");
  // The suggested purpose pattern's field, kept apart from the plain one so that a pattern
  // shown there is never sent once the suggestion no longer applies.
  const [suggestedText, setSuggestedText] = useState(() => readablePattern(view.suggested_purpose_pattern ?? ""));
  // D49: the answer to "Gehören die auch zu …?", for the category it was given for.
  const [sameAmount, setSameAmount] = useState<{ category: AllocationCategory; only: boolean } | null>(null);
  // D160: „Diese auch auf … umbuchen“, off until ticked.
  const [rebook, setRebook] = useState(false);
  // D162 amended (8): „IBAN als Einzahlungskonto von … merken“, ticked until unticked.
  const [learnIban, setLearnIban] = useState(true);
  // §7.35 (b) 2, D464: the start of the purpose ticked (null: the first offered), and whether
  // „Anderen Anfang eintragen …“ opened the typed field.
  const [startChoice, setStartChoice] = useState<string | null>(null);
  const [otherStart, setOtherStart] = useState(false);
  // D485: „Weitere Angaben“ opened by the person (the fold may also be open by itself, D486).
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const learnId = useId();
  const patternId = useId();
  const allId = useId();
  const onlyId = useId();
  const rebookId = useId();
  const ibanId = useId();
  const t = useT(allocationsText);
  const c = useT(common);
  const z = useT(zuPruefen);
  const f = useFormat();

  const keys = useMemo(
    () => [
      ...rows.flatMap((_, index) => ROW_FIELDS.map((field) => rowKey(index, field))),
      "learn_rule",
      "purpose_pattern",
    ],
    [rows],
  );
  // The suggested purpose pattern holds for the category the server checked it for (the
  // line's one current row); another category falls back to the plain pattern field.
  const suggestedPattern = view.suggested_purpose_pattern ?? null;
  // No rule can be learned from this line at all, so no box, no suggested pattern and no
  // pattern field: a payment service's line naming no merchant (no_merchant), or a line
  // naming another own account's IBAN, always a transfer (own_iban, D160 amended (5)).
  const noRule = (view.no_merchant ?? false) || (view.own_iban ?? false);
  // §7.35 (b) 2, D464: in Zu prüfen the purpose's starts replace the one suggestion's field.
  // §7.46 (3), D630: for another category than the line's one current row (or a line with no
  // row yet) the starts are the server's for that category (GET …/purpose-starts), asked once
  // the category is picked; while they load, the card says no „keine Regel“.
  const sameCategory = current.length === 1 && rows.length === 1 && rows[0]?.category === current[0]?.category;
  const pickedCategory = rows.length === 1 ? (rows[0]?.category ?? "") : "";
  const askOther = Boolean(inbox) && !noRule && !view.can_learn_rule && !sameCategory && pickedCategory !== "";
  const other = useCategoryStarts(line.id, askOther ? pickedCategory : null);
  const otherLoading = askOther && other.pending;
  const starts =
    inbox && !noRule && !view.can_learn_rule
      ? sameCategory
        ? (view.suggested_purpose_starts ?? [])
        : askOther
          ? (other.answer?.starts ?? [])
          : []
      : [];
  const refusal = askOther ? (other.answer?.rule_refusal ?? null) : (view.rule_refusal ?? null);
  const start = starts.find((offer) => offer.pattern === startChoice) ?? starts[0] ?? null;
  const useStarts = start !== null;
  const suggestion =
    !useStarts &&
    !noRule &&
    suggestedPattern !== null &&
    !view.can_learn_rule &&
    current.length === 1 &&
    rows.length === 1 &&
    rows[0]?.category === current[0]?.category
      ? suggestedPattern
      : null;
  // D451: the narrower rule holds for the one category the payee's lines of this amount carry.
  const narrowOffer = view.narrow_rule ?? null;
  const narrowCategory = rows.length === 1 ? (rows[0]?.category ?? "") : "";
  const narrow =
    !noRule &&
    !view.can_learn_rule &&
    narrowOffer !== null &&
    narrowCategory !== "" &&
    !(view.unlearnable_categories ?? []).includes(narrowCategory) &&
    !view.no_default_rule_categories.includes(narrowCategory) &&
    (narrowOffer.category == null || narrowOffer.category === narrowCategory)
      ? narrowOffer
      : null;
  const ruleField =
    view.can_learn_rule || suggestion !== null || narrow !== null || (useStarts && !otherStart)
      ? "learn_rule"
      : "purpose_pattern";
  const form = useFormErrors(keys, {
    "rule.invalid_pattern": "purpose_pattern",
    "rule.not_learnable": ruleField,
    "rule.rebook_blocked": ruleField,
    "rule.no_merchant": ruleField,
  });

  const rest = restOf(line.amount, rows);
  const balanced = rest === 0n;
  // D486: the fold is open by itself while any of its reasons holds; then it has no toggle.
  const detailsForced =
    !inbox ||
    rows.length > 1 ||
    rows.some((row) => foldedValue(row, rows.length === 1, line.amount) || needsProperty(row, account)) ||
    rows.some((_, index) => FOLDED_FIELDS.some((field) => form.of(rowKey(index, field)).length > 0));
  const details = detailsForced || detailsOpen;

  const noDefault = new Set(view.no_default_rule_categories);
  // A split on a private account never becomes a rule (D160 learns one row only), so its box
  // starts unticked there.
  const suggested =
    rows.length === 1
      ? rows.every((row) => row.category === "" || !noDefault.has(row.category))
      : account.purpose === "rental" && splitSuggested(rows, noDefault);
  // D160 amended (5): one row of a category no rule is ever learned for: no box, learn_rule off.
  const unlearnable = new Set(view.unlearnable_categories ?? []);
  const onlyCategory = rows.length === 1 ? (rows[0]?.category ?? "") : "";
  const blocked = onlyCategory !== "" && unlearnable.has(onlyCategory) ? onlyCategory : null;
  const learn = blocked !== null ? false : (learnChoice ?? (current.length === 0 || rowsEdited ? suggested : view.learn_rule_default));

  const others = view.waiting_other_amounts ?? [];
  const listed = others.reduce((sum, other) => sum + other.count, 0);
  const otherCount = view.waiting_other_count ?? listed;
  const sameCount = view.waiting_same_amount_count ?? 0;
  const askedCategory = rows.length === 1 ? (rows[0]?.category ?? "") : "";
  const asked = view.can_learn_rule && learn && others.length > 0 && askedCategory !== "" ? askedCategory : null;
  const sameAmountOnly = asked !== null && sameAmount !== null && sameAmount.category === asked ? sameAmount.only : null;
  const unanswered = asked !== null && sameAmountOnly === null;
  // §7.35 (b), frame 5 (Q-O306): in Zu prüfen the rule's two ticks, „<payee> über <Betrag>“ and
  // „Jede Zahlung an <payee>“, on every payment a rule is learned from. With other amounts
  // waiting none is ticked until the person picks one (D49, as before); without, the whole payee
  // is ticked (today's rule) and the person may narrow it to the amount.
  const scopeOnly: boolean | null =
    askedCategory === "" ? null : sameAmount !== null && sameAmount.category === askedCategory ? sameAmount.only : asked !== null ? null : false;

  // D160: the payee's earlier lines confirmed under another category than the one chosen now.
  const earlier =
    view.can_learn_rule && learn && askedCategory !== ""
      ? (view.name_history ?? []).filter((entry) => entry.category !== askedCategory)
      : [];
  // An earlier line the re-book would refuse; one already in the chosen category is skipped.
  const blockers: RebookBlocker[] =
    earlier.length > 0 ? (view.rebook_blockers ?? []).filter((blocker) => blocker.category !== askedCategory) : [];
  const canRebook =
    earlier.length > 0 && blockers.length === 0 && earlier.every((entry) => !unlearnable.has(entry.category));
  // D162 amended (8): the box only for the transfer out (alone or with its bank fee).
  const ibanOffer = view.deposit_iban_offer ?? null;
  const transferOut =
    rows.some((row) => row.category === "internal_transfer_out") &&
    rows.every((row) => row.category === "internal_transfer_out" || row.category === "bank_fees");
  const showIbanBox = ibanOffer !== null && transferOut;
  const payeeLabel = view.payee_label ?? null;
  const payee = payeeLabel || line.counterparty_name?.trim() || t.thisPayee;

  function update(key: number, patch: Partial<Row>) {
    setRowsEdited(true);
    setRows((list) => list.map((row) => (row.key === key ? { ...row, ...patch } : row)));
  }

  function addRow() {
    const remaining = rest === null || rest === 0n ? "" : decimalInput(centsToString(rest));
    const property = rows[rows.length - 1]?.propertyId ?? "";
    setRowsEdited(true);
    // D487: a second row shows every amount.
    setDetailsOpen(true);
    setRows((list) => [...list, emptyRow(remaining, property)]);
  }

  function removeRow(key: number) {
    setRowsEdited(true);
    setRows((list) => (list.length > 1 ? list.filter((row) => row.key !== key) : list));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    event.stopPropagation();
    if (unanswered) return;
    const values = collector();
    const messages: FieldMessages = {};
    const drafts: AllocationDraft[] = [];
    rows.forEach((row, index) => {
      const amount = values.take(rowKey(index, "amount"), toSignedMoneyString(row.amount));
      if (row.category === "") (messages[rowKey(index, "category")] ??= []).push(t.categoryMissing);
      if (amount === undefined || row.category === "") return;
      drafts.push({
        amount,
        category: row.category,
        property_id: row.propertyId || null,
        unit_id: row.unitId || null,
        tenancy_id: row.tenancyId || null,
        loan_id: row.loanId || null,
        service_period_start: row.periodStart || null,
        service_period_end: row.periodEnd || null,
        recurring: row.recurring,
        document_id: row.documentId,
      });
    });
    const kept = suggestedText.trim();
    // The suggestion as the server sent it while the field still shows it; an edited text is
    // plain text, so it is escaped and anchored at the start, as the field's label says.
    const suggested =
      suggestion === null || !learn
        ? null
        : kept === readablePattern(suggestion)
          ? suggestion
          : `^${escapeRegExp(kept.replace(/^\^/, ""))}`;
    if (suggestion !== null && learn && kept.replace(/^\^/, "") === "") {
      (messages.purpose_pattern ??= []).push(t.patternEmpty);
    } else if (suggested !== null && suggested.length > PATTERN_MAX_LENGTH) {
      (messages.purpose_pattern ??= []).push(t.patternTooLong);
    }
    if (!values.ok || Object.keys(messages).length > 0) return form.invalid({ ...values.messages, ...messages });
    const typed = pattern.trim();
    const body: ConfirmAllocationsBody = {
      // The server reads only the rows: method, confidence and provenance become the person's.
      allocation_set: { transaction_id: line.id, allocations: drafts, method: "user", confidence: "1" },
      learn_rule: noRule
        ? false
        : useStarts && !otherStart
          ? learn
          : view.can_learn_rule || suggestion !== null
            ? learn
            : narrow !== null
              ? narrowChoice
              : typed !== "" && blocked === null,
      purpose_pattern: noRule || narrow !== null
        ? null
        : useStarts && !otherStart
          ? learn
            ? start.pattern
            : null
          : suggestion !== null
            ? suggested
            : view.can_learn_rule || typed === "" || blocked !== null
              ? null
              : typed,
      same_amount_only:
        (inbox ? view.can_learn_rule && learn && scopeOnly === true : asked !== null && sameAmountOnly === true) ||
        (narrow !== null && narrowChoice),
      rebook_earlier: canRebook && rebook,
      learn_deposit_iban: showIbanBox && learnIban,
    };
    setBusy(true);
    form.clear();
    try {
      const result = await ok(
        api.PUT("/api/transactions/{transaction_id}/allocations", {
          params: { path: { transaction_id: line.id } },
          body,
        }),
      );
      onSaved(result);
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  // §7.35 (b) 3, D465: how many waiting payments the ticked rule also books (the server's counts).
  const covers =
    noRule || blocked !== null
      ? 0
      : view.can_learn_rule
        ? learn
          ? sameCount + (sameAmountOnly === false ? otherCount : 0)
          : 0
        : narrow !== null
          ? narrowChoice
            ? (narrow.waiting ?? 0)
            : 0
          : useStarts && !otherStart && learn
            ? (start.waiting ?? 0)
            : 0;
  const ruleOff = noRule || blocked !== null || (!view.can_learn_rule && narrow === null && !useStarts && suggestion === null);
  const offReason =
    blocked !== null
      ? z.ruleOffCategory
      : refusal === "rule.too_broad"
        ? z.ruleOffTooBroad
        : refusal === "rule.no_merchant"
          ? z.ruleOffNoMerchant
          : refusal === "rule.own_iban"
            ? z.ruleOffOwnIban
            : refusal === "rule.no_payee"
              ? z.ruleOffNoPayee
              : z.ruleOffOther;
  // D160: the payee's earlier payments and the re-booking; in Zu prüfen its own card after the
  // rule (frame 5, „Frühere Zahlungen“).
  const earlierBlock = view.can_learn_rule && !noRule && blocked === null ? (
    earlier.length > 0 && askedCategory !== "" ? (
            <div className="allocation-rebook stack">
              {earlier.map((entry) => (
                <p key={entry.category} className="muted">
                  {t.earlier(entry.count, payee, ALLOCATION_CATEGORY[entry.category])}
                </p>
              ))}
              {blockers.length > 0 ? (
                <RebookBlocked blockers={blockers} payee={payee} />
              ) : null}
              {canRebook ? (
                <>
                  <label className="inline" htmlFor={rebookId}>
                    <input id={rebookId} type="checkbox" checked={rebook} onChange={(e) => setRebook(e.target.checked)} />
                    {t.rebook(ALLOCATION_CATEGORY[askedCategory])}
                  </label>
                  <p className="muted hint">{t.rebookHint}</p>
                </>
              ) : null}
            </div>
          ) : null
  ) : null;
  const payeeName = payeeLabel || line.counterparty_name?.trim() || t.thisBankAccount;
  const typedField = (
    <Field
      id={patternId}
      label={t.patternLabel}
      hint={t.patternHint}
      description={t.patternDescription}
      errors={form.of("purpose_pattern")}
    >
      <input type="text" value={pattern} onChange={(e) => setPattern(e.target.value)} autoComplete="off" maxLength={200} />
    </Field>
  );

  return (
    <form className={inbox ? "stack allocation-editor zp-editor" : "stack allocation-editor"} onSubmit={submit} noValidate>
      {inbox ? (
        <PaymentFacts
          line={line}
          account={account}
          payeeLabel={payeeLabel}
          source={proposed ? (current[0]?.method === "llm" ? z.chipAiProposal : z.chipRuleProposal) : confirmed ? z.chipConfirmed : null}
        />
      ) : null}
      {inbox ? null : proposed ? (
        <p className="allocation-source">
          <span className="ai-badge">{current[0]?.method === "llm" ? t.badgeAi : t.badgeAuto}</span>
          {t.suggestion(ALLOCATION_METHOD[current[0]?.method ?? "user"])}
        </p>
      ) : null}
      {inbox ? null : (() => {
        const primaryPayee = line.payee_name ?? payeeLabel ?? line.counterparty_name ?? null;
        const showRawBank = differsFromBank(primaryPayee, line.counterparty_name);
        const showPayeeLabel =
          Boolean(payeeLabel) &&
          differsFromBank(payeeLabel, primaryPayee) &&
          differsFromBank(payeeLabel, line.counterparty_name);
        return (
          <div>
            <h2 className="allocation-title">
              {primaryPayee ?? line.booking_text ?? t.noCounterparty} ·{" "}
              <span className={isCredit(line.amount) ? "amount-in" : undefined}>
                {isCredit(line.amount) ? "+" : ""}
                {f.money(line.amount)}
              </span>
            </h2>
            <p className="cell-detail">
              {t.bookingDay(f.date(line.booking_date))}
              {line.value_date && line.value_date !== line.booking_date ? t.valueDay(f.date(line.value_date)) : ""}
              {line.counterparty_iban_masked ? ` · ${line.counterparty_iban_masked}` : ""}
            </p>
            {showRawBank ? <p className="cell-detail">{line.counterparty_name}</p> : null}
            {showPayeeLabel && payeeLabel ? <p className="cell-detail">{t.payee(payeeLabel)}</p> : null}
            <p className="allocation-purpose">{line.purpose || t.noPurpose}</p>
            {line.booking_text ? <p className="cell-detail">{line.booking_text}</p> : null}
          </div>
        );
      })()}
      {!inbox && shownReasoning ? <p className="allocation-reasoning">{shownReasoning}</p> : null}
      {!inbox && shownQuestion ? <p className="allocation-question">{shownQuestion}</p> : null}
      {!inbox && confirmed ? (
        <div className="notice notice-info">
          <p>
            {t.confirmed(
              current[0]?.confirmed_at ? f.dateTime(current[0].confirmed_at) : null,
              ALLOCATION_METHOD[current[0]?.method ?? "user"],
            )}
          </p>
        </div>
      ) : null}

      <InboxCard inbox={inbox} title={z.allocation} tone="cn" icon="tag">
      {inbox && shownReasoning ? (
        // §7.35 (c) 4: the proposal's reasoning sits in the card that holds the answer, one line
        // with its source („KI“ or „Regel“); the server's own line for an unmatched payment too.
        <p className="zp-source">
          {proposed ? <Chip nb>{current[0]?.method === "llm" ? z.sourceAi : z.sourceRule}</Chip> : null}
          <span>{shownReasoning}</span>
        </p>
      ) : null}
      {inbox && shownQuestion ? <p className="zp-question">{shownQuestion}</p> : null}
      {inbox && confirmed ? (
        <p className="muted zp-line">
          {t.confirmed(
            current[0]?.confirmed_at ? f.dateTime(current[0].confirmed_at) : null,
            ALLOCATION_METHOD[current[0]?.method ?? "user"],
          )}
        </p>
      ) : null}
      <div className="allocation-rows">
        {rows.map((row, index) => (
          <RowFields
            key={row.key}
            row={row}
            index={index}
            split={rows.length > 1}
            directory={directory}
            account={account}
            bookingDate={line.booking_date}
            aiCategory={proposed && current[0]?.method === "llm" ? (current[index]?.category ?? null) : null}
            suggestedDocuments={proposedDocuments}
            details={details}
            errors={(field) => form.of(rowKey(index, field))}
            onChange={(patch) => update(row.key, patch)}
            onRemove={() => removeRow(row.key)}
          />
        ))}
      </div>
      {inbox && !detailsForced ? (
        <button
          type="button"
          className="link zp-fold"
          aria-expanded={detailsOpen}
          onClick={() => setDetailsOpen((open) => !open)}
        >
          {detailsOpen ? z.fewerDetails : z.moreDetails}
          <span aria-hidden="true">{detailsOpen ? " ▴" : " ▾"}</span>
        </button>
      ) : null}
      <div className={inbox ? "row zp-rest-row" : "row"}>
        <button type="button" className={inbox ? "link" : "secondary"} onClick={addRow}>
          {t.addRow}
        </button>
        <span className="spacer" />
        <p className={balanced ? "allocation-rest" : "allocation-rest open"} role="status" aria-live="polite">
          {t.rest(rest === null ? "–" : f.money(centsToString(rest)))}
        </p>
      </div>
      {rest === null ? <p className="muted">{t.amountsInvalid}</p> : null}
      {rest !== null && !balanced ? <p className="muted">{t.notBalanced(f.money(line.amount))}</p> : null}
      {payoutOffer !== null && !payoutOpen ? (
        <button type="button" className="link zp-payout-open" onClick={() => setPayoutOpen(true)}>
          {t.payoutOpen}
        </button>
      ) : null}
      </InboxCard>
      {payoutOffer !== null && payoutOpen ? (
        <DepotPayoutChooser
          inbox={inbox}
          transactionId={line.id}
          offer={payoutOffer}
          onCancel={() => setPayoutOpen(false)}
          onSaved={onSaved}
        />
      ) : null}
      {inbox ? kindSlot : null}

      <InboxCard inbox={inbox} title={z.rule} tone="accent" icon="link">
      {inbox && ruleOff ? (
        // §7.35 (b) 1, D463: the rule card stays, greyed out, with the reason; the typed start
        // one tap further wherever the field was offered before.
        <div className="field zp-rule-off">
          <label className="inline" htmlFor={learnId}>
            <input id={learnId} type="checkbox" checked={false} disabled />
            {t.learnRule}
          </label>
          {otherLoading ? null : <p className="muted hint">{offReason}</p>}
          <FieldErrors messages={[...form.of("learn_rule"), ...(otherStart ? [] : form.of("purpose_pattern"))]} />
          {noRule || blocked !== null ? null : otherStart ? (
            typedField
          ) : (
            <button type="button" className="link" onClick={() => setOtherStart(true)}>
              {z.otherStart}
            </button>
          )}
        </div>
      ) : inbox && useStarts ? (
        <div className={form.of("learn_rule").length > 0 ? "field field-invalid" : "field"}>
          <label className="inline" htmlFor={learnId}>
            <input
              id={learnId}
              type="checkbox"
              checked={learn && !otherStart}
              disabled={otherStart}
              onChange={(e) => setLearnChoice(e.target.checked)}
            />
            {t.learnRule}
          </label>
          <FieldErrors messages={form.of("learn_rule")} />
          {otherStart ? (
            typedField
          ) : (
            <>
              <fieldset className="zp-starts" disabled={!learn}>
                <legend className="muted">{z.startsLegend}</legend>
                {starts.map((offer, index) => (
                  <label key={offer.pattern} className="inline">
                    <input
                      type="radio"
                      name={`${learnId}-start`}
                      checked={offer.pattern === start.pattern}
                      onChange={() => setStartChoice(offer.pattern)}
                    />
                    „{offer.text} …“
                    {index === 0 ? <Chip nb>{z.recommended}</Chip> : null}
                  </label>
                ))}
              </fieldset>
              <FieldErrors messages={form.of("purpose_pattern")} />
              <button type="button" className="link" onClick={() => setOtherStart(true)}>
                {z.otherStart}
              </button>
            </>
          )}
        </div>
      ) : noRule || blocked !== null ? (
        // D160 amended (5): no rule can be learned here, so no box and no pattern field; a
        // refusal from the server (the backstop) still shows.
        <FieldErrors messages={[...form.of("learn_rule"), ...form.of("purpose_pattern")]} />
      ) : inbox && view.can_learn_rule ? (
        <div className={form.of("learn_rule").length > 0 ? "field field-invalid zp-rule" : "field zp-rule"}>
          <label className="inline zp-learn" htmlFor={learnId}>
            <input id={learnId} type="checkbox" checked={learn} onChange={(e) => setLearnChoice(e.target.checked)} />
            {t.learnRule}
          </label>
          <FieldErrors messages={form.of("learn_rule")} />
          {askedCategory !== "" ? (
            <fieldset className="zp-scope" disabled={!learn}>
              <legend className="visually-hidden">{z.scopeLegend}</legend>
              <label className={scopeOnly === true ? "zp-tick on" : "zp-tick"} htmlFor={onlyId}>
                <input
                  id={onlyId}
                  type="radio"
                  name={allId}
                  checked={learn && scopeOnly === true}
                  onChange={() => setSameAmount({ category: askedCategory, only: true })}
                />
                <span className="zp-tick-text">
                  <strong>{z.scopeAmount(payeeName, f.money(unsigned(line.amount)))}</strong>
                  <span className="muted">{z.scopeAmountLine}</span>
                  {others.length > 0 ? (
                    <span>
                      <Chip tone="up">{z.recommended}</Chip>
                    </span>
                  ) : null}
                </span>
              </label>
              <label className={scopeOnly === false ? "zp-tick on" : "zp-tick"} htmlFor={allId}>
                <input
                  id={allId}
                  type="radio"
                  name={allId}
                  checked={learn && scopeOnly === false}
                  onChange={() => setSameAmount({ category: askedCategory, only: false })}
                />
                <span className="zp-tick-text">
                  <strong>{z.scopeAll(payeeName)}</strong>
                  <span className="muted">{z.scopeAllLine}</span>
                  {others.length > 0 ? (
                    <span>
                      <Chip tone="warn">
                        {z.othersWaiting(
                          otherCount,
                          others.map((other) => (other.count > 1 ? `${f.money(unsigned(other.amount))} (${other.count}×)` : f.money(unsigned(other.amount)))).join(", "),
                        )}
                      </Chip>
                    </span>
                  ) : null}
                </span>
              </label>
            </fieldset>
          ) : null}
        </div>
      ) : view.can_learn_rule ? (
        <div className={form.of("learn_rule").length > 0 ? "field field-invalid" : "field"}>
          <label className="inline" htmlFor={learnId}>
            <input id={learnId} type="checkbox" checked={learn} onChange={(e) => setLearnChoice(e.target.checked)} />
            {t.learnRule}
          </label>
          <p className="muted hint">
            {payeeLabel ? t.learnHintMerchant(payeeLabel) : t.learnHint}
            {asked === null && sameCount > 0 ? ` ${waitingText(t, f, sameCount, line.amount)}` : null}
          </p>
          <FieldErrors messages={form.of("learn_rule")} />
          {inbox ? null : earlierBlock}
          {asked !== null ? (
            <fieldset className="allocation-same-amount">
              <legend>
                {t.sameAmountQuestion(
                  payeeLabel || line.counterparty_name?.trim() || t.thisBankAccount,
                  otherCount,
                  otherCount > listed,
                  others.map((other) => `${f.money(unsigned(other.amount))} (${other.count}×)`).join(", "),
                  ALLOCATION_CATEGORY[asked],
                )}
              </legend>
              <div className="row" role="radiogroup">
                <label className="inline" htmlFor={allId}>
                  <input
                    id={allId}
                    type="radio"
                    name={allId}
                    checked={sameAmountOnly === false}
                    onChange={() => setSameAmount({ category: asked, only: false })}
                  />
                  {t.yesAll(t.waitingCount(otherCount + sameCount))}
                </label>
                <label className="inline" htmlFor={onlyId}>
                  <input
                    id={onlyId}
                    type="radio"
                    name={allId}
                    checked={sameAmountOnly === true}
                    onChange={() => setSameAmount({ category: asked, only: true })}
                  />
                  {t.noOnly(f.money(unsigned(line.amount)))}
                  {sameCount > 0 ? t.alsoFor(t.waitingCount(sameCount)) : null}
                </label>
              </div>
            </fieldset>
          ) : null}
        </div>
      ) : narrow !== null ? (
        <div className={form.of("learn_rule").length > 0 ? "field field-invalid" : "field"}>
          <label className="inline" htmlFor={learnId}>
            <input
              id={learnId}
              type="checkbox"
              checked={narrowChoice}
              onChange={(e) => setNarrowChoice(e.target.checked)}
            />
            {t.learnRule}
          </label>
          <p>
            <strong>{t.narrowRule(narrow.payee, f.money(unsigned(narrow.amount)))}</strong>
          </p>
          <p className="muted hint">
            {t.narrowHint}
            {(narrow.waiting ?? 0) > 0 ? ` ${waitingText(t, f, narrow.waiting ?? 0, narrow.amount)}` : null}
          </p>
          <p className="muted hint">{t.narrowWhole(narrow.payee)}</p>
          <FieldErrors messages={form.of("learn_rule")} />
        </div>
      ) : suggestion !== null ? (
        <div className={form.of("learn_rule").length > 0 ? "field field-invalid" : "field"}>
          <label className="inline" htmlFor={learnId}>
            <input id={learnId} type="checkbox" checked={learn} onChange={(e) => setLearnChoice(e.target.checked)} />
            {t.learnRule}
          </label>
          <FieldErrors messages={form.of("learn_rule")} />
          <Field
            id={patternId}
            label={t.recognisedLabel}
            hint={suggestionHint(t, suggestedText, suggestion, view.suggested_pattern_waiting ?? 0)}
            description={t.recognisedDescription}
            errors={form.of("purpose_pattern")}
          >
            <input
              type="text"
              value={suggestedText}
              onChange={(e) => setSuggestedText(e.target.value)}
              disabled={!learn}
              autoComplete="off"
              maxLength={PATTERN_MAX_LENGTH - 1}
            />
          </Field>
        </div>
      ) : (
        <Field
          id={patternId}
          label={t.patternLabel}
          hint={t.patternHint}
          description={t.patternDescription}
          errors={form.of("purpose_pattern")}
        >
          <input
            type="text"
            value={pattern}
            onChange={(e) => setPattern(e.target.value)}
            autoComplete="off"
            maxLength={200}
          />
        </Field>
      )}

      {inbox && covers > 0 ? (
        <p className="notice notice-info zp-covers" role="status">
          {z.ruleCovers(covers)}
        </p>
      ) : null}
      {inbox && view.can_learn_rule && learn && !noRule && blocked === null ? (
        <p className="muted zp-line">
          {payeeLabel ? t.learnHintMerchant(payeeLabel) : t.learnHint} {z.savedOnConfirm}
        </p>
      ) : null}

      {showIbanBox && ibanOffer !== null ? (
        <div className="field">
          <label className="inline" htmlFor={ibanId}>
            <input id={ibanId} type="checkbox" checked={learnIban} onChange={(e) => setLearnIban(e.target.checked)} />
            {t.learnIban(ibanOffer.exchange_label)}
          </label>
          <p className="muted hint">{ibanOffer.text}</p>
        </div>
      ) : null}
      </InboxCard>
      {inbox && earlierBlock ? (
        <InboxCard inbox title={z.earlierPayments} tone="cve" icon="list">
          {earlierBlock}
        </InboxCard>
      ) : null}

      <div className={inbox ? "row zp-submit" : "row"}>
        <button type="submit" disabled={busy || !balanced || unanswered}>
          {busy ? t.confirming : c.confirm}
        </button>
        {!balanced ? <span className="muted">{t.restNotZero}</span> : null}
        {balanced && unanswered ? <span className="muted">{t.answerFirst}</span> : null}
      </div>
      <FormBanner errors={form.errors} />
    </form>
  );
}

/** Phase 10 §7.48 (D646): „Aus welchem Depot?“, the depots the server offers grouped by provider,
 * one button each; a tap books the payout from that depot (POST
 * /transactions/{id}/paid-out-from-depot) and hands the line's new panel to onSaved. */
function DepotPayoutChooser({
  inbox,
  transactionId,
  offer,
  onCancel,
  onSaved,
}: {
  inbox: boolean;
  transactionId: string;
  offer: DepotPayoutOffer;
  onCancel: () => void;
  onSaved: (result: TransactionAllocations) => void;
}) {
  const t = useT(allocationsText);
  const w = useT(inboxText);
  const c = useT(common);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function choose(accountId: string) {
    setBusy(true);
    setError(null);
    try {
      const result = await ok(
        api.POST("/api/transactions/{transaction_id}/paid-out-from-depot", {
          params: { path: { transaction_id: transactionId } },
          body: { account_id: accountId },
        }),
      );
      onSaved(result);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <InboxCard inbox={inbox} title={t.payoutTitle} tone="kf" icon="transfer">
      {inbox ? null : <h3 className="allocation-title">{t.payoutTitle}</h3>}
      <p className="muted zp-line">{busy ? t.payoutBusy : t.payoutLine}</p>
      <details className="inbox-why-fold zp-payout-why">
        <summary>{w.why}</summary>
        <p>{t.payoutWhy}</p>
      </details>
      {offer.providers.map((group) => (
        <div key={group.provider ?? ""} className="stack zp-payout-group">
          <p className="zp-payout-provider">{group.provider ?? t.payoutNoProvider}</p>
          <div className="row zp-payout-depots">
            {group.depots.map((depot) => (
              <button
                key={depot.account_id}
                type="button"
                className="secondary"
                disabled={busy}
                onClick={() => void choose(depot.account_id)}
              >
                {depot.label}
              </button>
            ))}
          </div>
        </div>
      ))}
      <button type="button" className="link" disabled={busy} onClick={onCancel}>
        {c.cancel}
      </button>
      <ErrorNotice error={error} />
    </InboxCard>
  );
}

/** §7.35 (c) 4, D469: in Zu prüfen the editor's parts are cards with a title, a coloured top
 * and an icon square (mockup 35a frames 4, 5); elsewhere as before. */
function InboxCard({
  inbox,
  title,
  tone,
  icon,
  children,
}: {
  inbox: boolean;
  title: string;
  tone: Tone;
  icon: ZpIconName;
  children: ReactNode;
}) {
  if (!inbox) return <>{children}</>;
  return (
    <Card variant="top" tone={tone} label={title} className="zp-card">
      <CardHead icon={<ZpIcon name={icon} />}>{title}</CardHead>
      {children}
    </Card>
  );
}

/** §7.35 (c) 4, D469: the amount in the main card with the day and the source; the text values
 * stacked (label above, value below, cut to one line with „…“, the reference to two); the IBAN
 * and the days label-left, value-right. */
function PaymentFacts({
  line,
  account,
  payeeLabel,
  source,
}: {
  line: TransactionAllocations["transaction"];
  account: Account;
  payeeLabel: string | null;
  source: string | null;
}) {
  const z = useT(zuPruefen);
  const t = useT(allocationsText);
  const f = useFormat();
  const credit = isCredit(line.amount);
  const primaryPayee = line.payee_name ?? payeeLabel ?? line.counterparty_name ?? null;
  const showRawBank = differsFromBank(line.payee_name ?? payeeLabel, line.counterparty_name);
  const payeeNode: ReactNode = primaryPayee ? (
    <>
      {primaryPayee}
      {showRawBank ? <div className="cell-detail">{line.counterparty_name}</div> : null}
    </>
  ) : null;
  const valueDay = line.value_date && line.value_date !== line.booking_date ? line.value_date : null;
  const facts: [string, ReactNode, "stacked" | "plain" | "two"][] = [
    [z.payee, payeeNode, "stacked"],
    [z.iban, line.counterparty_iban_masked, "plain"],
    [z.bookingDay, valueDay ? z.bookingAndValue(f.date(line.booking_date), f.date(valueDay)) : f.date(line.booking_date), "plain"],
    [z.purpose, line.purpose || t.noPurpose, "two"],
    [z.bookingText, line.booking_text, "stacked"],
  ];
  return (
    <>
      <PanelHead
        tone="cn"
        number={
          <span className={credit ? "amount-in" : undefined}>
            {credit ? "+" : ""}
            {f.money(line.amount)}
          </span>
        }
        chips={
          <>
            <Chip nb>{f.date(line.booking_date)}</Chip>
            {source ? <Chip nb>{source}</Chip> : null}
          </>
        }
      >
        <dl className="zp-facts zp-facts-main">
          <div className="zp-fact-stacked">
            <dt>{z.account}</dt>
            <dd>{account.label}</dd>
          </div>
        </dl>
      </PanelHead>
      <Card variant="top" tone="cve" label={z.thePayment} className="zp-card">
        <CardHead icon={<ZpIcon name="document" />}>{z.thePayment}</CardHead>
        <dl className="zp-facts">
          {facts
            .filter(([, value]) => value)
            .map(([label, value, kind]) => (
              <div key={label} className={kind === "plain" ? "zp-fact" : "zp-fact-stacked"}>
                <dt>{label}</dt>
                <dd className={kind === "two" ? "zp-two" : undefined}>{value}</dd>
              </div>
            ))}
        </dl>
      </Card>
    </>
  );
}

/** The longest pattern a rule may have (services.rules_learned.PATTERN_MAX_LENGTH). */
const PATTERN_MAX_LENGTH = 200;

/** Plain text as a regular expression matching it literally (an edited suggestion is text). */
function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** A suggested purpose pattern as the person reads it: `^Entgeltabrechnung` → „Entgeltabrechnung“.
 * Only a pattern of `^` and letters is shown as its word (the server's suggestion is one, and
 * escaping leaves letters alone, so the word converts back exactly); any other is shown as is. */
function readablePattern(pattern: string): string {
  return /^\^\p{L}+$/u.test(pattern) ? pattern.slice(1) : pattern;
}

/** The hint under the suggested pattern: which lines the rule books and, while the field still
 * shows the suggestion, how many of them wait. */
function suggestionHint(t: AllocationsText, text: string, suggestion: string, waiting: number): string {
  const kept = text.trim();
  if (kept === "") return t.noStartNoRule;
  const start = kept.replace(/^\^/, "");
  const unchanged = kept === readablePattern(suggestion);
  return t.suggestionHint(start, unchanged && waiting > 0 ? t.waitingCount(waiting) : null);
}

/** The hint's addition when the rule covers waiting lines of this line's amount only
 * („17 wartende Zahlungen“: how many waiting lines the rule learned with this answer covers). */
function waitingText(t: AllocationsText, f: Formatter, count: number, amount: string): string {
  return t.waitingSame(t.waitingCount(count), f.money(unsigned(amount)));
}

function FieldErrors({ messages }: { messages: string[] }) {
  if (messages.length === 0) return null;
  return (
    <ul className="field-errors">
      {messages.map((message, index) => (
        <li key={index}>{message}</li>
      ))}
    </ul>
  );
}

// --- one row ---------------------------------------------------------------------------------

function cx(...names: (string | false | null | undefined)[]): string {
  return names.filter(Boolean).join(" ");
}

function RowFields({
  row,
  index,
  split,
  directory,
  account,
  bookingDate,
  aiCategory,
  suggestedDocuments,
  details = true,
  errors,
  onChange,
  onRemove,
}: {
  row: Row;
  index: number;
  /** More than one row: „Zeile N“ shows inside the box with „Zeile entfernen“ (§7.57 1). */
  split: boolean;
  directory: Directory;
  account: Account;
  /** The line's booking day, for the period sheet's „Wie Buchungstag“. */
  bookingDate: string;
  /** The AI's proposed category for this row („KI-Vorschlag“ while unchanged). */
  aiCategory: AllocationCategory | null;
  /** Receipts the server proposed for this payment (a document match). */
  suggestedDocuments: string[];
  /** D485: false while „Weitere Angaben“ is folded: the category alone. */
  details?: boolean;
  errors: (field: (typeof ROW_FIELDS)[number]) => string[];
  onChange: (patch: Partial<Row>) => void;
  onRemove: () => void;
}) {
  const id = `allocation-${row.key}`;
  const t = useT(allocationsText);
  const sheetText = useT(paymentSheets);
  const f = useFormat();
  const units = directory.units.filter((unit) => unit.property_id === row.propertyId);
  const unitIds = new Set(units.map((unit) => unit.id));
  const tenancies = directory.tenancies.filter((tenancy) =>
    row.unitId ? tenancy.unit_id === row.unitId : unitIds.has(tenancy.unit_id),
  );
  const loans = directory.loans.filter((loan) => loan.property_id === row.propertyId);
  const unitLabel = new Map(directory.units.map((unit) => [unit.id, unit.label]));
  // A private line (phase 6 D159) takes the household codes in their groups and names no unit,
  // tenancy or loan; it may name the property (a bill of the flat paid privately).
  const rental = account.purpose === "rental";

  function setProperty(propertyId: string) {
    onChange({ propertyId, unitId: "", tenancyId: "", loanId: "" });
  }

  function setTenancy(tenancyId: string) {
    const tenancy = directory.tenancies.find((t) => t.id === tenancyId);
    onChange(tenancy ? { tenancyId, unitId: tenancy.unit_id } : { tenancyId });
  }

  // §7.57 3 (D663): the fields as rows, label left and value right; „›“ opens a sheet on top.
  // A rental line keeps its unit, tenancy and loan as rows with their lists (never hidden).
  function selectRow(field: "unit_id" | "tenancy_id" | "loan_id", label: string, control: ReactNode) {
    const messages = errors(field);
    return (
      <>
        <label className={messages.length > 0 ? "k-row k-two zp-select field-invalid" : "k-row k-two zp-select"}>
          <span className="k-label">
            <span>{label}</span>
          </span>
          {control}
        </label>
        <FieldErrors messages={messages} />
      </>
    );
  }

  return (
    <fieldset className={cx("allocation-row", details ? "zp-row-open" : "zp-row-compact", split && "zp-row-split")}>
      <legend className={split ? "zp-row-n" : "visually-hidden"}>{t.row(index + 1)}</legend>
      <div className="allocation-fields">
        <CategoryField
          id={`${id}-category`}
          value={row.category}
          purpose={account.purpose}
          kind={account.kind}
          aiCategory={aiCategory}
          errors={errors("category")}
          onChange={(category) => onChange({ category })}
        />
      </div>
      {details ? (
        <div className="zp-detail k-rows">
          <div className={errors("amount").length > 0 ? "k-row k-two zp-amount field-invalid" : "k-row k-two zp-amount"}>
            <span className="k-label">
              <span>{sheetText.amount}</span>
            </span>
            <input
              id={`${id}-amount`}
              type="text"
              inputMode="decimal"
              aria-label={t.amount}
              aria-invalid={errors("amount").length > 0 ? true : undefined}
              value={row.amount}
              onChange={(e) => onChange({ amount: e.target.value })}
              autoComplete="off"
              required
            />
          </div>
          <FieldErrors messages={errors("amount")} />
          <PropertyRow value={row.propertyId} properties={directory.properties} onChange={setProperty} />
          <FieldErrors messages={errors("property_id")} />
          {(rental && units.length > 0) || row.unitId
            ? selectRow(
                "unit_id",
                t.unit,
                <select value={row.unitId} aria-label={t.unit} onChange={(e) => onChange({ unitId: e.target.value, tenancyId: "" })}>
                  <option value="">{t.noneFeminine}</option>
                  {units.map((unit) => (
                    <option key={unit.id} value={unit.id}>
                      {unit.label}
                    </option>
                  ))}
                </select>,
              )
            : null}
          {(rental && tenancies.length > 0) || row.tenancyId
            ? selectRow(
                "tenancy_id",
                t.tenancy,
                <select value={row.tenancyId} aria-label={t.tenancy} onChange={(e) => setTenancy(e.target.value)}>
                  <option value="">{t.noneNeuter}</option>
                  {tenancies.map((tenancy) => (
                    <option key={tenancy.id} value={tenancy.id}>
                      {t.tenancyOption(unitLabel.get(tenancy.unit_id) ?? "?", partyNames(tenancy, directory.tenants), f.date(tenancy.start_date))}
                    </option>
                  ))}
                </select>,
              )
            : null}
          {(rental && loans.length > 0) || row.loanId
            ? selectRow(
                "loan_id",
                t.loan,
                <select value={row.loanId} aria-label={t.loan} onChange={(e) => onChange({ loanId: e.target.value })}>
                  <option value="">{t.noneNeuter}</option>
                  {loans.map((loan) => (
                    <option key={loan.id} value={loan.id}>
                      {loan.lender}
                      {loan.contract_number ? ` ${loan.contract_number}` : ""}
                    </option>
                  ))}
                </select>,
              )
            : null}
          <PeriodRow
            start={row.periodStart}
            end={row.periodEnd}
            bookingDate={bookingDate}
            errors={[...errors("service_period_start"), ...errors("service_period_end")]}
            onChange={(periodStart, periodEnd) => onChange({ periodStart, periodEnd })}
          />
          <div className="k-row k-two">
            <span className="k-label">
              <span>
                {sheetText.recurring}
                <span className="k-sub">{sheetText.recurringSub}</span>
              </span>
            </span>
            <Toggle on={row.recurring} label={sheetText.recurring} onChange={(recurring) => onChange({ recurring })} />
          </div>
          <FieldErrors messages={errors("recurring")} />
          <ReceiptRow
            value={row.documentId}
            suggestions={suggestedDocuments}
            errors={errors("document_id")}
            onChange={(documentId) => onChange({ documentId })}
          />
        </div>
      ) : null}
      {split ? (
        <div className="row">
          <button type="button" className="link" onClick={onRemove}>
            {t.removeRow}
          </button>
        </div>
      ) : null}
    </fieldset>
  );
}

/** D160: the payee's earlier payments „Diese auch auf … umbuchen“ cannot re-book, each with
 * its date, amount, why, and a link to open it; the box is not offered until they are changed. */
function RebookBlocked({ blockers, payee }: { blockers: RebookBlocker[]; payee: string }) {
  const shown = blockers.slice(0, REBOOK_BLOCKERS_SHOWN);
  const more = blockers.length - shown.length;
  const t = useT(allocationsText);
  const f = useFormat();
  // §7.58 (D664): an earlier payment opens on top of this panel, never on Zu prüfen.
  const recordLink = useRecordLink();
  return (
    <div className="stack">
      <p>{t.blocked(blockers.length, payee)}</p>
      <ul>
        {shown.map((blocker) => (
          <li key={blocker.transaction_id}>
            {t.blocker(f.date(blocker.booking_date), f.money(blocker.amount), REBOOK_BLOCK_TEXT[blocker.reason])}{" "}
            <a {...recordLink(PAYMENT, blocker.transaction_id, payee)}>{t.openPayment}</a>
          </li>
        ))}
      </ul>
      {more > 0 ? <p className="muted">{t.more(more)}</p> : null}
    </div>
  );
}

type PurposeStarts = components["schemas"]["PurposeStarts"];

/** §7.46 (3), D630: GET /transactions/{id}/purpose-starts for a picked category, 300 ms after
 * the last change (one read per change); an answer for another category than the one now picked
 * is never shown. `pending` while the picked category's answer has not come. */
function useCategoryStarts(transactionId: string, category: string | null): { answer: PurposeStarts | null; pending: boolean } {
  const [state, setState] = useState<{ key: string; answer: PurposeStarts | null } | null>(null);
  const key = category === null ? null : `${transactionId}:${category}`;
  useEffect(() => {
    if (key === null || category === null) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      ok(
        api.GET("/api/transactions/{transaction_id}/purpose-starts", {
          params: { path: { transaction_id: transactionId }, query: { category: category as AllocationCategory } },
        }),
      ).then(
        (answer) => !cancelled && setState({ key, answer }),
        () => !cancelled && setState({ key, answer: null }),
      );
    }, 300);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [key, transactionId, category]);
  const currentAnswer = state && state.key === key ? state : null;
  return { answer: currentAnswer?.answer ?? null, pending: key !== null && currentAnswer === null };
}
