"use client";

// The review queue of the review page, "Zu prüfen" (docs/phases/phase-2.md §8.3,
// docs/mockups/03-inbox.png), grouped by what needs deciding (SECTIONS), each group newest
// first as GET /inbox returns it. Each item shows its kind, the one-line reasoning and the
// question the API wrote, and acts through its own endpoint:
//
// - a bank line (allocation_proposed, unmatched): selecting it opens the allocation panel
//   (components/allocations.tsx);
// - a document proposal, a failed or blocked reading: a link to the document page, where the
//   Vorschlag is reviewed;
// - an import waiting for its balance: the Konten balance form; one that does not reconcile: a
//   link to the account's Kontoauszüge, which show both balances;
// - a possible duplicate: the Konten card with Zusammenführen / Beide behalten;
// - last year's open Jahresfragen (questionnaire_open, phase 4b D110): a link into the flow
//   at /tax/<year>/fragen;
// - a forwarded mail's attachment (email_received, phase 5 D121): a link to the document, or
//   to the account's Kontoauszüge when it was imported; a mail that failed three times
//   (email_failed) has no action, its question says to upload the attachments directly. A
//   poll that cannot log in, find its label or reach Gmail (email_inbox_failed) has none
//   either: its question says what to fix, and the card goes once a poll completes.
// - a daily bank sync the bank asked to approve (bank_approval_needed, phase 5 D120):
//   „Jetzt abrufen“ starts a manual sync and opens the account's Bankabruf card, where the
//   approval wait is shown; a failed sync or a balance drift links to that card.
// - a deadline reminder (reminder, phase 5 §6, §11) visible today: its label, the link to its
//   scope (the Grundsteuer card to the schedule row on Steuern) and "Erledigt", which posts
//   the acknowledgement. GET /inbox names the reminder's id only; the label comes from
//   GET /reminders, loaded alongside.
// - a transfer between own accounts that waits for a person (transfer_link, transfer_unmatched,
//   phase 6 D162): the counterparts to pick and „Verknüpfen“ (POST /transfers); one without a
//   counterpart links to Konten, to import the other account. A chosen counterpart that is a
//   bank line also gets „Keine Überweisung – Zahlung anders zuordnen“, which opens that line in
//   the allocation panel beside the list (?umsatz=…). A private line holding only the model's
//   proposal that the card's button books is listed on the card only, not under Zahlungen
//   zuordnen (GET /inbox leaves it out, D162 amended (5)), so its decision is counted once.
// - a property cost paid from a private account (phase 6 D161): „Übernehmen“ records the
//   proposed privately paid costs (property_cost_row, POST /transactions/{id}/private-costs);
//   „Beleg hochladen“ uploads the missing bill and saves it on the line (property_cost_bill);
//   „In <Jahr> zählen“ moves the bill's costs to the year the line paid them
//   (property_cost_year, POST /transactions/{id}/private-costs/year); an attached bill that
//   yields no costs links to its document page (property_cost_document).
// - an exchange account (phase 6 step 5a, D166, D178): an import waiting for its balances or
//   disagreeing with them links to the account's page, where „Bestand laut Börse eingeben“
//   sits; an import's proposed coin withdrawals get the one answer for all, „Alle Auszahlungen
//   gingen an eigene Wallets“ (POST /movement-imports/{id}/withdrawals/confirm), and a link to
//   answer them one by one; any other proposed movement (a crypto deposit) gets its answers
//   (POST /movements/{id}/confirm or /answer), from GET /accounts/{id}/movements.
// - a key, address or mail setting typed under Einstellungen › Zugangsschlüssel that no longer
//   decrypts (app_secret_unreadable, phase 6 D260 amended (9)): the reasoning names the groups
//   and what does not run; „Zugangsschlüssel öffnen“ leads to that card, where it is typed
//   again or deleted, and the card goes.
// - a returned payment on a private account (returned_payment, phase 6 D162 amended (7)): a
//   credit whose purpose says the money came back (a recall, „Rücküberweisung“) and the equal
//   debit it returns, both named; „Als Rücküberweisung verbuchen“ (POST /returns) books the two
//   as one returned payment that counts as nothing. Several debits that fit are listed to pick
//   one, never guessed. „Keine Rücküberweisung – Zahlung anders zuordnen“ opens the credit in
//   the allocation panel (?umsatz=…). The card's own lines are not listed again under
//   Zahlungen zuordnen or as „Überweisung ohne Gegenstück“ (GET /inbox leaves them out).
//
// GET /inbox names ids only, so the lines, imports, accounts, duplicates and documents are
// loaded alongside to show what each item is about. Amounts are shown as the API returns them.
//
// "KI-Vorschläge holen" (D50) sits under the Zahlungen zuordnen heading while a line there has
// no rows: it sends those lines to the model again (POST /inbox/ai-retry) and reloads the list
// once the jobs have had time to run; each reload updates the sidebar count (the page's own
// notifyInboxChanged). It is outside the list, so the list holds only the lines.
//
// „Empfänger suchen“ (14 Nov 2026) sits under the same heading: it narrows the section's lines,
// and the „Alle N bestätigen“ groups with them, to those whose payee, booking text or purpose
// contains the typed text (case ignored), shows „N von M“ while it filters and says so when
// nothing fits. The text lives in this component only. A group's tick list only ever holds the
// lines shown, so „Ausgewählte bestätigen“ sends exactly the lines shown and ticked. In a
// group's list („Zahlungen ansehen“ or the dialog), the payee is a button that opens that line
// in the allocation panel, like a click on the line itself; the dialog closes first.
//
// Each section folds from its heading row (14 Nov 2026, Luis: "so I don't have to scroll all
// the way down for the next section"): the heading is one button (aria-expanded) with the
// title, the count and a chevron; „Alle aufklappen“ / „Alle zuklappen“ sit above the sections
// when there are two or more. The first section with items is open, the others closed, until
// the person chooses: each choice is remembered in this browser (localStorage, SECTIONS_KEY),
// and the page works the same without it. A folded section's body stays mounted (hidden), so
// a group's ticks and a pending KI reload survive folding. While „Empfänger suchen“ holds
// text, Zahlungen zuordnen stays open (folding it clears the search), and a selected line
// (?umsatz=…, a deep link or a click) opens its section once. A section without items is not
// shown, as before.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { createContext, Fragment, useContext, useEffect, useId, useLayoutEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { api, ok } from "@/api/client";
import { ruleCodeText } from "@/api/errors";
import type { Account, Document, ExchangeMovementRow, PossibleDuplicate, StatementImport, Transaction } from "@/api/schemas";
import type { components } from "@/api/types";
import { formatter, translate, useT, type Translation } from "@/i18n";
import { inbox } from "@/i18n/inbox";
import { zuPruefen } from "@/i18n/zuPruefen";
import { todosText } from "@/i18n/todos";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { differsFromBank } from "@/lib/payee";
import { notifyInboxChanged, withBudgetCards } from "@/lib/inboxCount";

import { DeductionsOpenLink } from "./deductions";
import { BalanceForm, OpeningFromClosing } from "./accounts";
import { DuplicateCard } from "./statementCards";
import { documentLabel, ImportStoredExchangeExport, ImportStoredStatement, UploadControl } from "./documents";
import { ConfirmWithdrawals, ExchangeUnreconciledActions, formatUnits, MovementAnswers } from "./exchange";
import { ALLOCATION_CATEGORY, APP_SECRETS_ANCHOR, CHAIN, INBOX_ITEM_KIND, STATEMENT_FORMAT } from "./labels";
import { ReminderDone, reminderLabel, reminderLink, type Reminder } from "./reminders";
import { reminderTodo } from "./todos";
import { Card, CardHead, Chip, MainCard, PanelHead, type Tone } from "./kit";
import { toneClass } from "./kit/tone";
import { useDetail } from "./DetailPanel";
import { ActionDialog, Notice } from "./ui";
import { ChangeAnswers } from "./wallet-cards";
import { ZpIcon, type ZpIconName } from "./zuPruefenIcons";
import { OnTopLink } from "./RecordPanels";
import { rememberOrigin } from "@/lib/backTrail";

// Shown amounts and dates follow the chosen language (German unchanged); read at call time.
const formatDate = (value: string | null | undefined) => formatter().date(value);
const formatDateTime = (value: string | null | undefined) => formatter().dateTime(value);
/** §7.35 „Left-outs“ 7 (D493): a row's day as a full date, never its time; a timestamp's day is
 * Berlin's. */
const formatDay = (timestamp: string | null | undefined) =>
  timestamp ? formatDate(new Date(timestamp).toLocaleDateString("sv-SE", { timeZone: "Europe/Berlin" })) : "–";
const formatMoney = (value: string | null | undefined) => formatter().money(value);

// Step 4's schemas have no alias in schemas.ts yet.
export type InboxItem = components["schemas"]["InboxItem"];
type InboxItemKind = components["schemas"]["InboxItemKind"];

/** The kinds whose item is a bank line to allocate in the panel. */
// Phase 10 §7.18 (e) 5: „Einmalig?“ / „Ein Abo?“ opens the payment, whose panel answers it.
const LINE_KINDS: readonly InboxItemKind[] = ["allocation_proposed", "unmatched", "spending_kind"];

export function isLineItem(item: InboxItem): boolean {
  return LINE_KINDS.includes(item.kind) && !!item.transaction_id;
}

/** The groups of the queue, in this order; a group without items is not shown. Each card has
 * its colour and icon (§7.35 (c) 2, mockup 35a frames 1–3). */
const SECTIONS = [
  { key: "lines", title: "sectionLines", tone: "cn", icon: "list" },
  { key: "proposals", title: "sectionProposals", tone: "cmo", icon: "sparkle" },
  { key: "unread", title: "sectionUnread", tone: "down", icon: "document" },
  { key: "imports", title: "sectionImports", tone: "cw", icon: "statement" },
  { key: "duplicates", title: "sectionDuplicates", tone: "cw", icon: "copy" },
  { key: "automatic", title: "sectionAutomatic", tone: "cre", icon: "sync" },
  { key: "transfers", title: "sectionTransfers", tone: "kf", icon: "transfer" },
  { key: "property_costs", title: "sectionPropertyCosts", tone: "kc", icon: "home" },
  { key: "exchanges", title: "sectionExchanges", tone: "cmo", icon: "coins" },
  { key: "wallets", title: "sectionWallets", tone: "cve", icon: "wallet" },
  // Phase 11 step 4 (mockup 35a frame 20): one row per tax year with open deduction proposals.
  { key: "tax", title: "sectionTax", tone: "cmo", icon: "document" },
  { key: "other", title: "sectionOther", tone: "cve", icon: "bell" },
] as const satisfies readonly { key: string; title: keyof (typeof inbox)["de"]; tone: Tone; icon: ZpIconName }[];

type SectionKey = (typeof SECTIONS)[number]["key"];
type Section = (typeof SECTIONS)[number];

const SECTION_BY_KEY = Object.fromEntries(SECTIONS.map((section) => [section.key, section])) as Record<SectionKey, Section>;

/** §7.42 (b), D599: the panel every kind opens, after mockup 35a's „Nothing lost“ table. `row`: one
 * button in the list row, no panel (frame 15, IN_ROW); `payment`: the payment panel (frames 4–11);
 * `statement`: frame 12 (a figure to reconcile); `answers`: frame 13 (what was it, answers as
 * buttons); `pick`: frame 14 (a counterpart, what the app books); `duplicate`: two lines side by
 * side. A Record over the API's union: a new kind does not compile until it is placed here. */
type PanelPattern = "row" | "payment" | "statement" | "answers" | "pick" | "duplicate";
export const PANEL_PATTERN: Record<InboxItemKind, PanelPattern> = {
  proposal: "row",
  read_failed: "row",
  blocked_tenant_data: "row",
  statement_no_bookings: "row",
  email_received: "row",
  email_failed: "row",
  email_inbox_failed: "row",
  reminder: "row",
  questionnaire_open: "row",
  deduction_candidates: "row",
  budget_check: "row",
  app_secret_unreadable: "row",
  bank_approval_needed: "row",
  bank_sync_failed: "row",
  bank_balance_drift: "row",
  bank_statements_refused: "row",
  wallet_sync: "row",
  price_source_failed: "row",
  allocation_proposed: "payment",
  unmatched: "payment",
  spending_kind: "payment",
  import_pending_balance: "statement",
  import_unreconciled: "statement",
  exchange_pending_balance: "statement",
  exchange_unreconciled: "statement",
  wallet_unreconciled: "statement",
  wallet_coins_left: "statement",
  holdings_mismatch: "statement",
  depot_iban_check: "row",
  payout_portfolio: "row",
  exchange_movement: "answers",
  exchange_withdrawals: "answers",
  wallet_groups: "answers",
  wallet_change: "answers",
  wallet_question: "answers",
  depot_trade_without_units: "answers",
  depot_statement_trade_differs: "answers",
  transfer_link: "pick",
  transfer_unmatched: "pick",
  returned_payment: "pick",
  property_cost_row: "pick",
  property_cost_bill: "pick",
  property_cost_year: "pick",
  property_cost_document: "pick",
  price_no_source: "pick",
  price_report_differs: "pick",
  possible_duplicate: "duplicate",
};

/** §7.35 (c) 1, D466: the kinds whose one button stays in the list row (mockup 35a frame 15 and
 * its „Nothing lost“ table): the document kinds, the mail and bank cards, a reminder, the
 * Jahresfragen, „Budget prüfen“, the keys, a wallet's failed read and a fund's missing price.
 * Every other kind opens its panel on „›“ (`#d-punkt-<item>`), the payments their own. Read from
 * PANEL_PATTERN (§7.42 (b)), the one list. */
const IN_ROW: ReadonlySet<InboxItemKind> = new Set<InboxItemKind>(
  (Object.keys(PANEL_PATTERN) as InboxItemKind[]).filter((kind) => PANEL_PATTERN[kind] === "row"),
);

/** The action card's title and icon per kind of the patterns (frames 12–14), so a kind takes its
 * frame's words, not its section's: a held balance „Bestand abstimmen“, a property cost „Was die
 * App bucht“, a price „Kurs“. */
type ActionTitle =
  | "panelReconcile"
  | "panelHoldings"
  | "panelDuplicate"
  | "panelCounterpart"
  | "panelWhatWasIt"
  | "panelWhichIsRight"
  | "whatAppBooks"
  | "panelPrice";
const KIND_ACTION: Partial<Record<InboxItemKind, { title: ActionTitle; icon: ZpIconName }>> = {
  import_pending_balance: { title: "panelReconcile", icon: "statement" },
  import_unreconciled: { title: "panelReconcile", icon: "statement" },
  exchange_pending_balance: { title: "panelHoldings", icon: "coins" },
  exchange_unreconciled: { title: "panelHoldings", icon: "coins" },
  wallet_unreconciled: { title: "panelHoldings", icon: "wallet" },
  wallet_coins_left: { title: "panelHoldings", icon: "wallet" },
  holdings_mismatch: { title: "panelHoldings", icon: "statement" },
  exchange_movement: { title: "panelWhatWasIt", icon: "coins" },
  exchange_withdrawals: { title: "panelWhatWasIt", icon: "coins" },
  wallet_groups: { title: "panelWhatWasIt", icon: "wallet" },
  wallet_change: { title: "panelWhatWasIt", icon: "wallet" },
  wallet_question: { title: "panelWhatWasIt", icon: "wallet" },
  depot_trade_without_units: { title: "panelWhatWasIt", icon: "swap" },
  depot_statement_trade_differs: { title: "panelWhichIsRight", icon: "swap" },
  transfer_link: { title: "panelCounterpart", icon: "transfer" },
  transfer_unmatched: { title: "panelCounterpart", icon: "transfer" },
  returned_payment: { title: "panelCounterpart", icon: "transfer" },
  property_cost_row: { title: "whatAppBooks", icon: "home" },
  property_cost_bill: { title: "whatAppBooks", icon: "home" },
  property_cost_year: { title: "whatAppBooks", icon: "home" },
  property_cost_document: { title: "whatAppBooks", icon: "home" },
  price_no_source: { title: "panelPrice", icon: "tag" },
  price_report_differs: { title: "panelPrice", icon: "tag" },
  possible_duplicate: { title: "panelDuplicate", icon: "copy" },
};

/** Whether the item opens a panel of its own (D466); a payment opens the payment panel. */
export function opensPanel(item: InboxItem): boolean {
  return !isLineItem(item) && !IN_ROW.has(item.kind);
}

/** The item's id in the panel's hash (`#d-punkt-<id>`): its kind and what it is about. */
export function itemId(item: InboxItem): string {
  const about =
    item.transfer?.leg.id ??
    item.returned?.leg.id ??
    item.possible_duplicate_id ??
    item.proposal_id ??
    item.import_id ??
    item.movement_id ??
    item.group_id ??
    item.transaction_id ??
    item.document_id ??
    item.reminder_id ??
    item.asset_id ??
    item.account_id ??
    item.tax_year ??
    "";
  return `${item.kind}-${about}`;
}

/** Every kind has its group, so the compiler proves none is dropped. */
const SECTION_OF: Record<InboxItemKind, SectionKey> = {
  allocation_proposed: "lines",
  unmatched: "lines",
  proposal: "proposals",
  read_failed: "unread",
  blocked_tenant_data: "unread",
  import_pending_balance: "imports",
  import_unreconciled: "imports",
  possible_duplicate: "duplicates",
  questionnaire_open: "other",
  deduction_candidates: "tax",
  // Phase 5's card kinds (§11's six, and email_inbox_failed) share "Automatisch"; the API
  // returns each only once its step is built.
  bank_approval_needed: "automatic",
  bank_sync_failed: "automatic",
  bank_balance_drift: "automatic",
  bank_statements_refused: "automatic",
  email_received: "automatic",
  email_failed: "automatic",
  email_inbox_failed: "automatic",
  reminder: "automatic",
  // Phase 6: a transfer between own accounts (D162) and a property cost paid privately (D161).
  transfer_link: "transfers",
  transfer_unmatched: "transfers",
  property_cost_row: "property_costs",
  property_cost_bill: "property_costs",
  property_cost_year: "property_costs",
  property_cost_document: "property_costs",
  // Phase 6 step 4: a depot report that disagrees with the booked trades.
  holdings_mismatch: "other",
  // Phase 10 §7.47 9 (D642): a depot whose statement prints another IBAN than the tick taught.
  depot_iban_check: "other",
  // Phase 10 §7.47 12 (D645): a payout naming a clearing IBAN several portfolios share.
  payout_portfolio: "transfers",
  statement_no_bookings: "unread",
  // Phase 6 D292: a trade line of a depot's cash statement without ISIN or units.
  depot_trade_without_units: "other",
  // D292 amended (b): a statement line whose confirmation or report reads other units.
  depot_statement_trade_differs: "other",
  // Phase 6 step 5b: a fund's daily price missing seven runs (D174 (4)), an asset no source
  // prices (D167).
  price_source_failed: "automatic",
  price_no_source: "other",
  // Phase 6 D264 (7): a fund's daily price more than 2 % from its newest report's.
  price_report_differs: "other",
  // Phase 6 step 5a: an exchange's imports and movements.
  exchange_pending_balance: "exchanges",
  exchange_unreconciled: "exchanges",
  exchange_withdrawals: "exchanges",
  exchange_movement: "exchanges",
  // Phase 6 D162 amended (7): a returned payment, beside the transfers it was shown as before.
  returned_payment: "transfers",
  // Phase 7 wallet screens: a wallet's transactions, change and questions, and its reads.
  wallet_groups: "wallets",
  wallet_change: "wallets",
  wallet_question: "wallets",
  wallet_sync: "wallets",
  wallet_unreconciled: "wallets",
  wallet_coins_left: "wallets",
  // Phase 6 D260 amended (9): a key typed in the app that no longer decrypts stops a daily job.
  app_secret_unreadable: "automatic",
  // Phase 10 §7.15 (f), D325: „Budget prüfen“, something the saved budget relied on moved.
  budget_check: "other",
  // Phase 10 §7.18 (e) 5: the AI's kind of a payment below its threshold, a question.
  spending_kind: "lines",
};

/** §7.35 (c) 2, D467, Q-O301: the main card „Offene Punkte“ with its count and three chips:
 * the payments to allocate, the accounts' items (statements, duplicates, transfers, exchanges,
 * wallets) and the rest. */
const ACCOUNT_SECTIONS: readonly SectionKey[] = ["imports", "duplicates", "transfers", "exchanges", "wallets"];

export function OpenItems({ data }: { data: InboxData }) {
  const z = useT(zuPruefen);
  const sections = data.items.map(sectionOf);
  const payments = sections.filter((section) => section === "lines").length;
  const accounts = sections.filter((section) => ACCOUNT_SECTIONS.includes(section)).length;
  return (
    <MainCard
      title={<h2 id="inbox-queue-title">{z.openItems}</h2>}
      icon={<ZpIcon name="inbox" />}
      tone="accent"
      variant="top"
      number={data.items.length}
      size="big"
      chips={
        <>
          <Chip nb>{z.chipPayments(payments)}</Chip>
          <Chip nb>{z.chipAccounts(accounts)}</Chip>
          <Chip nb>{z.chipOther(data.items.length - payments - accounts)}</Chip>
        </>
      }
    />
  );
}

/** §7.35 (c) 2, D467: Zahlungen zuordnen shows its first four plain rows; a row asking a question
 * („Ein Abo?“, „Nicht zugeordnet“) and the selected one never fold. */
const PLAIN_SHOWN = 4;

function asks(item: InboxItem): boolean {
  return item.kind !== "allocation_proposed" || !!item.question;
}

/** A line kind without a line id cannot open the panel: it is listed under Weitere Punkte,
 * with its kind and reasoning, rather than dropped. */
function sectionOf(item: InboxItem): SectionKey {
  const section = SECTION_OF[item.kind];
  return section === "lines" && !isLineItem(item) ? "other" : section;
}

const PILL_CLASS: Record<InboxItemKind, string> = {
  proposal: "badge badge-info",
  read_failed: "badge badge-danger",
  blocked_tenant_data: "badge badge-warn",
  import_unreconciled: "badge badge-danger",
  import_pending_balance: "badge badge-warn",
  possible_duplicate: "badge badge-warn",
  allocation_proposed: "badge badge-info",
  unmatched: "badge badge-warn",
  questionnaire_open: "badge badge-info",
  deduction_candidates: "badge badge-info",
  bank_approval_needed: "badge badge-warn",
  bank_sync_failed: "badge badge-danger",
  bank_balance_drift: "badge badge-warn",
  bank_statements_refused: "badge badge-warn",
  email_received: "badge badge-info",
  email_failed: "badge badge-danger",
  email_inbox_failed: "badge badge-danger",
  reminder: "badge badge-info",
  transfer_link: "badge badge-info",
  transfer_unmatched: "badge badge-warn",
  property_cost_row: "badge badge-info",
  property_cost_bill: "badge badge-warn",
  property_cost_year: "badge badge-info",
  property_cost_document: "badge badge-warn",
  holdings_mismatch: "badge badge-warn",
  depot_iban_check: "badge badge-warn",
  payout_portfolio: "badge badge-warn",
  statement_no_bookings: "badge badge-warn",
  depot_trade_without_units: "badge badge-warn",
  depot_statement_trade_differs: "badge badge-warn",
  price_source_failed: "badge badge-danger",
  price_no_source: "badge badge-warn",
  price_report_differs: "badge badge-warn",
  exchange_pending_balance: "badge badge-warn",
  exchange_unreconciled: "badge badge-danger",
  exchange_withdrawals: "badge badge-info",
  exchange_movement: "badge badge-info",
  returned_payment: "badge badge-info",
  wallet_groups: "badge badge-info",
  wallet_change: "badge badge-warn",
  wallet_question: "badge badge-warn",
  wallet_sync: "badge badge-danger",
  wallet_unreconciled: "badge badge-danger",
  wallet_coins_left: "badge badge-danger",
  app_secret_unreadable: "badge badge-danger",
  budget_check: "badge badge-warn",
  spending_kind: "badge badge-info",
};

export interface InboxData {
  items: InboxItem[];
  transactions: Map<string, Transaction>;
  imports: Map<string, StatementImport>;
  accounts: Map<string, Account>;
  duplicates: Map<string, PossibleDuplicate>;
  documents: Map<string, Document>;
  reminders: Map<string, Reminder>;
  /** The exchange accounts' movements (phase 6 step 5a), for an exchange_movement card. */
  movements: Map<string, ExchangeMovementRow>;
}

/** GET /inbox plus what its items point at: the bank lines and statement imports its cards look
 * up (GET /inbox/lines, phase 10 §7.3 (5)), the possible duplicates and the vault's documents.
 * A card whose line or import that answer lacks (the inbox changed between the two reads) gets
 * them from every account's lines and imports, read once, rather than a blank card. */
export async function loadInbox(): Promise<InboxData> {
  const [listed, budget, accounts, duplicates, documents, reminders, lines] = await Promise.all([
    ok(api.GET("/api/inbox")),
    // §7.23 (d): the „Budget prüfen“ card, its own read; the list shows without it when it fails
    ok(api.GET("/api/inbox/budget")).catch(() => [] as InboxItem[]),
    ok(api.GET("/api/accounts")),
    ok(api.GET("/api/possible-duplicates")),
    ok(api.GET("/api/documents")),
    ok(api.GET("/api/reminders")),
    ok(api.GET("/api/inbox/lines")),
  ]);
  const items = withBudgetCards(listed, budget);
  let transactions = new Map(lines.transactions.map((line) => [line.id, line]));
  let imports = new Map(lines.imports.map((imp) => [imp.id, imp]));
  const pairs = new Map(duplicates.map((pair) => [pair.id, pair]));
  if (lacksLines(items, pairs, transactions, imports)) {
    const perAccount = await linesPerAccount(accounts);
    transactions = new Map(perAccount.flatMap((entry) => entry.transactions).map((line) => [line.id, line]));
    imports = new Map(perAccount.flatMap((entry) => entry.imports).map((imp) => [imp.id, imp]));
  }
  // Only while a card names a movement: the exchange accounts' movements, for its answers.
  const exchangeIds = new Set(
    items.flatMap((item) => (item.kind === "exchange_movement" && item.account_id ? [item.account_id] : [])),
  );
  const movements = (
    await Promise.all(
      [...exchangeIds].map((accountId) =>
        ok(api.GET("/api/accounts/{account_id}/movements", { params: { path: { account_id: accountId } } })),
      ),
    )
  ).flat();
  return {
    items,
    transactions,
    imports,
    accounts: new Map(accounts.map((account) => [account.id, account])),
    duplicates: pairs,
    documents: new Map(documents.map((document) => [document.id, document])),
    reminders: new Map(reminders.map((reminder) => [reminder.id, reminder])),
    movements: new Map(movements.map((movement) => [movement.id, movement])),
  };
}


/** Whether a card would miss a line or a statement import it looks up: an item's line, an
 * import card's import, a duplicate card's two lines and their imports. An exchange card's
 * import is a movement import that neither read holds, and a mail card without its import
 * links its document, so neither is checked. */
function lacksLines(
  items: InboxItem[],
  pairs: Map<string, PossibleDuplicate>,
  transactions: Map<string, Transaction>,
  imports: Map<string, StatementImport>,
): boolean {
  return items.some((item) => {
    if (item.transaction_id && !transactions.has(item.transaction_id)) return true;
    if (
      (item.kind === "import_unreconciled" || item.kind === "import_pending_balance") &&
      item.import_id &&
      !imports.has(item.import_id)
    )
      return true;
    const pair = item.possible_duplicate_id ? pairs.get(item.possible_duplicate_id) : undefined;
    if (!pair) return false;
    return [pair.transaction_id, pair.other_transaction_id].some((id) => {
      const line = transactions.get(id);
      return !line || !imports.has(line.import_id);
    });
  });
}

/** Every account's lines and imports, the way Zu prüfen read them before GET /inbox/lines:
 * bank accounts, the credit card and the depot's cash (phase 6 D176, D165); an exchange or
 * wallet holds movements, not lines. */
async function linesPerAccount(
  accounts: Account[],
): Promise<{ imports: StatementImport[]; transactions: Transaction[] }[]> {
  return Promise.all(
    accounts
      .filter((account) => account.kind !== "exchange" && account.kind !== "wallet")
      .map(async (account) => {
        const path = { params: { path: { account_id: account.id } } };
        const [imports, transactions] = await Promise.all([
          ok(api.GET("/api/accounts/{account_id}/imports", path)),
          ok(api.GET("/api/accounts/{account_id}/transactions", path)),
        ]);
        return { imports, transactions };
      }),
  );
}


function isCredit(amount: string): boolean {
  return !amount.startsWith("-") && !/^0+(\.0+)?$/.test(amount);
}

function signedMoney(amount: string): string {
  return `${isCredit(amount) ? "+" : ""}${formatMoney(amount)}`;
}

/** „Empfänger suchen“: whether a line's payee, booking text or purpose contains the typed text,
 * case ignored. A line not loaded alongside has no text to search, so it never matches. */
function lineMatches(line: Transaction | undefined, query: string): boolean {
  if (!line) return false;
  const needle = query.toLocaleLowerCase("de");
  return [line.payee_name, line.counterparty_name, line.booking_text, line.purpose].some((text) => !!text && text.toLocaleLowerCase("de").includes(needle));
}

/** The sections' open/closed choices in this browser; a section without one follows the
 * default (the first section with items open). */
const SECTIONS_KEY = "hausbuch.inbox.sections";

type SectionChoices = Partial<Record<SectionKey, boolean>>;

function rememberedSections(): SectionChoices {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(SECTIONS_KEY) ?? "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const choices: SectionChoices = {};
    for (const { key } of SECTIONS) {
      const value = (parsed as Record<string, unknown>)[key];
      if (typeof value === "boolean") choices[key] = value;
    }
    return choices;
  } catch {
    return {};
  }
}

function rememberSections(choices: SectionChoices): void {
  try {
    window.localStorage.setItem(SECTIONS_KEY, JSON.stringify(choices));
  } catch {
    // Storage blocked (private window, site data off): the choice holds until the page reloads.
  }
}

/** §7.35 „Left-outs“ 8, D494 (frame D1, Q-O325): from this width of the list, two columns. */
const TWO_COLUMNS_FROM = 640;

/** Whether the element is at least `width` wide, measured before the browser paints and again
 * whenever it changes (the panel beside the list narrows it from 1100 px). */
function useWide(width: number): [(element: HTMLDivElement | null) => void, boolean] {
  const [element, setElement] = useState<HTMLDivElement | null>(null);
  const [wide, setWide] = useState(false);
  useLayoutEffect(() => {
    if (!element) return;
    const measure = () => setWide(element.getBoundingClientRect().width >= width);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element, width]);
  return [setElement, wide];
}

export function InboxList({
  data,
  selected,
  onSelect,
  onChanged,
  head,
}: {
  data: InboxData;
  selected: string | null;
  onSelect: (transactionId: string) => void;
  onChanged: () => void;
  /** The main card „Offene Punkte“: above the sections, or on top of the left column (D494). */
  head?: ReactNode;
}) {
  const [measured, wide] = useWide(TWO_COLUMNS_FROM);
  const t = useT(inbox);
  const z = useT(zuPruefen);
  const punkt = useDetail("punkt");
  // „Suchen“: narrows the Zahlungen zuordnen section only; kept in this component.
  const [query, setQuery] = useState("");
  // §7.35 (c) 2: the plain payments past the first four, unfolded.
  const [allLines, setAllLines] = useState(false);
  const searchId = useId();
  const needle = query.trim();
  // Folding: the person's choices (remembered), else the first section with items open.
  // InboxList mounts only once the queue has loaded in the browser, so the initial read never
  // runs on the server.
  const [choices, setChoices] = useState<SectionChoices>(() => (typeof window === "undefined" ? {} : rememberedSections()));
  const shown = SECTIONS.filter(({ key }) => data.items.some((item) => sectionOf(item) === key));
  const first = shown[0]?.key;
  const isOpen = (section: SectionKey) => choices[section] ?? section === first;

  function choose(next: SectionChoices) {
    const merged = { ...choices, ...next };
    setChoices(merged);
    rememberSections(merged);
  }

  function setAll(open: boolean) {
    choose(Object.fromEntries(shown.map(({ key }) => [key, open])));
  }

  // A selected line (a click, or a deep link ?umsatz=…) opens its section once; the person may
  // fold it again. Not remembered: it was not the person's choice of how the list looks. Set
  // while rendering, when the selection changes (React's pattern for state that follows a prop).
  const selectedItem = selected ? data.items.find((item) => isLineItem(item) && item.transaction_id === selected) : undefined;
  const selectedSection = selectedItem ? sectionOf(selectedItem) : undefined;
  const [openedFor, setOpenedFor] = useState<string | null>(null);
  if (selected && selectedSection && openedFor !== selected) {
    setOpenedFor(selected);
    if (!choices[selectedSection]) setChoices({ ...choices, [selectedSection]: true });
  }

  const foldAll =
    shown.length > 1 ? (
      <div className="inbox-fold-all">
        <button type="button" className="link" onClick={() => setAll(true)}>
          {t.openAll}
        </button>
        <button type="button" className="link" onClick={() => setAll(false)}>
          {t.closeAll}
        </button>
      </div>
    ) : null;
  const cards = shown.map(({ key: section, title: titleKey, tone, icon }) => {
        const title = t[titleKey];
        const all = data.items.filter((item) => sectionOf(item) === section);
        const filtering = section === "lines" && needle !== "";
        const items = filtering ? all.filter((item) => lineMatches(data.transactions.get(item.transaction_id ?? ""), needle)) : all;
        const headingId = `inbox-section-${section}`;
        const bodyId = `inbox-section-${section}-body`;
        // While the search holds text its section stays open; folding it clears the search.
        const open = filtering || isOpen(section);
        let plain = 0;
        const visible =
          section !== "lines" || filtering || allLines
            ? items
            : items.filter((item) => {
                if (asks(item) || item.transaction_id === selected) return true;
                plain += 1;
                return plain <= PLAIN_SHOWN;
              });
        const folded = items.length - visible.length;
        function toggle() {
          if (open && filtering) setQuery("");
          choose({ [section]: !open });
        }
        const groups = section === "lines" ? bulkGroups(items) : [];
        return (
          <Fragment key={section}>
          <section className={`inbox-section k-card k-top zp-section ${toneClass(tone)}`} aria-labelledby={headingId}>
            <h3 className="inbox-section-head">
              <button type="button" className="inbox-section-toggle" aria-expanded={open} aria-controls={bodyId} onClick={toggle}>
                <span id={headingId}>
                  <span className="zp-ic" aria-hidden="true">
                    <ZpIcon name={icon} />
                  </span>
                  {title}
                </span>{" "}
                <span className="inbox-section-count zp-count">{all.length}</span>
                <span className="inbox-section-chevron" aria-hidden="true" />
              </button>
            </h3>
            <div id={bodyId} hidden={!open}>
              {section === "lines" ? (
                <div className="inbox-section-action inbox-search">
                  {/* D492, frame 1: the icon and „Suchen“ inside the field; the label stays for
                      screen readers (and the e2e find the field by it). */}
                  <label htmlFor={searchId} className="visually-hidden">
                    {t.searchPayee}
                  </label>
                  <span className="zp-search">
                    <ZpIcon name="search" />
                    <input
                      id={searchId}
                      type="search"
                      value={query}
                      autoComplete="off"
                      placeholder={t.searchPayee}
                      title={t.searchPlaceholder}
                      onChange={(e) => setQuery(e.target.value)}
                    />
                  </span>
                  {filtering ? (
                    <p className="muted" role="status">
                      {t.matchCount(items.length, all.length)}
                    </p>
                  ) : null}
                </div>
              ) : null}
              {section === "lines" && all.some((item) => item.kind === "unmatched") ? <AiSuggestions onChanged={onChanged} /> : null}
              {filtering && items.length === 0 ? (
                <p className="muted inbox-empty">{t.noMatch(needle)}</p>
              ) : (
                <ul className="inbox-list" aria-label={title}>
                  {visible.map((item) => {
                    // A possible duplicate also names its later line, which may sit in two pairs: its own id first.
                    // A forwarded document can arrive in two mails, and a failed mail names no id: the time tells them apart.
                    // A transfer card is keyed by its leg: two exchange deposits of one import share the import id and time.
                    const key = `${item.kind}:${item.transfer?.leg.id ?? item.possible_duplicate_id ?? item.proposal_id ?? item.import_id ?? item.transaction_id ?? item.document_id ?? item.reminder_id ?? item.movement_id}:${item.created_at}`;
                    return (
                      <li key={key}>
                        {isLineItem(item) ? (
                          <LineEntry
                            item={item}
                            line={data.transactions.get(item.transaction_id ?? "")}
                            pressed={selected === item.transaction_id}
                            onSelect={onSelect}
                          />
                        ) : opensPanel(item) ? (
                          <PanelEntry item={item} data={data} pressed={punkt.id === itemId(item)} onOpen={() => punkt.open(itemId(item))} />
                        ) : (
                          <OtherEntry item={item} data={data} onChanged={onChanged} />
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}
              {folded > 0 ? (
                <button type="button" className="link inbox-more" onClick={() => setAllLines(true)}>
                  {z.allPayments(items.length)}
                </button>
              ) : section === "lines" && allLines && !filtering && items.length > PLAIN_SHOWN ? (
                <button type="button" className="link inbox-more" onClick={() => setAllLines(false)}>
                  {z.fewerPayments}
                </button>
              ) : null}
            </div>
          </section>
          {/* D468, frame 3: „Nach Kategorie bestätigen“ as its own card after the payments */}
          {groups.length > 0 ? <BulkCard groups={groups} /> : null}
          </Fragment>
        );
      });
  // D494 (frame D1): on a wide list the main card and every other section on the left,
  // „Zahlungen zuordnen“ with „Nach Kategorie bestätigen“ on the right; each column in reading
  // order, so the page reads as it shows. One column while either side would be empty.
  const linesAt = shown.findIndex(({ key }) => key === "lines");
  const columns = wide && linesAt >= 0 && shown.length > 1;
  return (
    <div ref={measured} className={columns ? "inbox-sections zp-cols" : "inbox-sections"}>
      {columns ? (
        <>
          <div className="zp-col">
            {head}
            {foldAll}
            {cards.filter((_, index) => index !== linesAt)}
          </div>
          <div className="zp-col">{cards[linesAt]}</div>
        </>
      ) : (
        <>
          {head}
          {foldAll}
          {cards}
        </>
      )}
    </div>
  );
}

/** How long the jobs get before the list is reloaded: a categorize call takes a few seconds per
 * line, and the worker runs several at once. */
const AI_RELOAD_MS = 30_000;

/** "KI-Vorschläge holen": sends every unmatched line to the model again (D50). */
function AiSuggestions({ onChanged }: { onChanged: () => void }) {
  const t = useT(inbox);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [queued, setQueued] = useState<number | null>(null);
  const [heldBack, setHeldBack] = useState(0);

  useEffect(() => {
    if (queued === null) return;
    const timer = window.setTimeout(onChanged, AI_RELOAD_MS);
    return () => window.clearTimeout(timer);
  }, [queued, onChanged]);

  async function request() {
    setBusy(true);
    setError(null);
    setQueued(null);
    try {
      const result = await ok(api.POST("/api/inbox/ai-retry"));
      setQueued(result.queued);
      setHeldBack(result.private_held_back);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="inbox-section-action stack">
      <div>
        <button type="button" className="secondary zp-icon-button" disabled={busy} onClick={() => void request()}>
          <ZpIcon name="sparkle" />
          {t.aiFetch}
        </button>
      </div>
      {queued !== null ? (
        <Notice>
          {t.aiSent(queued)}
          {queued > 0 ? t.aiSoon : null}
        </Notice>
      ) : null}
      {queued !== null && heldBack > 0 ? (
        <Notice>
          {t.aiHeldBack(heldBack)}
          <Link href="/settings">{t.settings}</Link>
          {t.aiHeldBackAfter}
        </Notice>
      ) : null}
      <ErrorNotice error={error} />
    </div>
  );
}

type AllocationCategory = components["schemas"]["AllocationCategory"];
/** The API's fallback question for a proposal without a model question (review.py's
 * "proposed.question", German or English by the request's language); the bulk list shows a
 * line's question only when it is the model's own. */
const GENERIC_PROPOSED_QUESTIONS: ReadonlySet<string> = new Set(["Stimmt diese Zuordnung?", "Is this categorisation right?"]);
export type ConfirmCategoryResult = components["schemas"]["ConfirmCategoryResult"];

/** „Nach Kategorie bestätigen“ (phase 6 D159 amended 13 Nov 2026; §7.35 (c) 3, D468): the
 * private lines' plain proposals (one part, a household code that is not tax-relevant; the
 * API's bulk_confirmable) grouped by category, a group of two or more. Under „Suchen“ the groups
 * hold the matching lines only. */
export function bulkGroups(items: InboxItem[]): [AllocationCategory, InboxItem[]][] {
  const groups = new Map<AllocationCategory, InboxItem[]>();
  for (const item of items) {
    if (item.kind !== "allocation_proposed" || !item.bulk_confirmable || !item.category || !item.transaction_id) continue;
    groups.set(item.category, [...(groups.get(item.category) ?? []), item]);
  }
  return [...groups.entries()]
    .filter(([, group]) => group.length >= 2)
    .sort(([a, x], [b, y]) => y.length - x.length || ALLOCATION_CATEGORY[a].localeCompare(ALLOCATION_CATEGORY[b], "de"));
}

/** D468, frame 3: the card of groups, one row per category with its count and „›“; a tap opens
 * the group's panel (`#d-kategorie-<category>`). */
function BulkCard({ groups }: { groups: [AllocationCategory, InboxItem[]][] }) {
  const t = useT(inbox);
  const z = useT(zuPruefen);
  const kategorie = useDetail("kategorie");
  if (groups.length === 0) return null;
  return (
    <Card variant="top" tone="up" label={t.bulkHeading} className="zp-card zp-bulk">
      <CardHead icon={<ZpIcon name="check" />}>{t.bulkHeading}</CardHead>
      <ul className="inbox-list" aria-label={t.bulkListLabel}>
        {groups.map(([category, group]) => (
          <li key={category}>
            <button
              type="button"
              className="inbox-entry zp-row"
              aria-pressed={kategorie.id === category}
              onClick={() => kategorie.open(category)}
            >
              <span className="zp-row-text">
                <strong className="zp-row-title">{ALLOCATION_CATEGORY[category]}</strong>
                <span className="zp-row-sub">
                  <span>{group.every((item) => !ownQuestion(item)) ? z.groupAllProposed(group.length) : z.groupCount(group.length)}</span>
                </span>
              </span>
              <span />
              <span className="zp-more" aria-hidden="true">
                ›
              </span>
            </button>
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** D468, frame 11: a group's panel. Its payments with a tick each, a payment with a question of
 * the AI unticked; „Ausgewählte bestätigen (N)“ sends the ticked ids only, never the category
 * alone (POST /inbox/confirm-category), learning no rule. An unticked line keeps waiting; a line
 * that changed meanwhile is skipped by the API. A payee opens the payment's own panel. */
export function BulkPanel({
  category,
  data,
  onDone,
  onOpen,
}: {
  category: AllocationCategory;
  data: InboxData;
  onDone: (result: ConfirmCategoryResult) => void;
  onOpen: (transactionId: string) => void;
}) {
  const t = useT(inbox);
  const z = useT(zuPruefen);
  const [choices, setChoices] = useState<ReadonlyMap<string, boolean>>(new Map());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const items = bulkGroups(data.items).find(([c]) => c === category)?.[1] ?? [];
  const ids = items.flatMap((item) => (item.transaction_id ? [item.transaction_id] : []));
  const isTicked = (item: InboxItem) => choices.get(item.transaction_id ?? "") ?? !ownQuestion(item);
  const ticked = items.filter(isTicked).flatMap((item) => (item.transaction_id ? [item.transaction_id] : []));
  const label = ALLOCATION_CATEGORY[category];
  const tick = (which: string[], value: boolean) =>
    setChoices((current) => {
      const next = new Map(current);
      for (const id of which) next.set(id, value);
      return next;
    });

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      onDone(await ok(api.POST("/api/inbox/confirm-category", { body: { category, transaction_ids: ticked } })));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PanelHead
        eyebrow={z.sectionEyebrow(t.bulkHeading)}
        tone="up"
        number={items.length}
        sub={t.bulkListLabel}
        chips={
          <>
            <Chip nb>{label}</Chip>
            <Chip tone="up">{z.ticked(ticked.length)}</Chip>
          </>
        }
      />
      <Card variant="top" tone="up" label={t.paymentsAs(label)} className="zp-card zp-bulk-list">
        <CardHead icon={<ZpIcon name="check" />}>{t.paymentsAs(label)}</CardHead>
        <div className="zp-bulk-all">
          <label className="inline">
            <input type="checkbox" checked={ticked.length === ids.length && ids.length > 0} onChange={(e) => tick(ids, e.target.checked)} />
            {t.selectAll}
          </label>
          <span className="muted">{z.ofTicked(ticked.length, ids.length)}</span>
        </div>
        <ul className="inbox-list" aria-label={t.paymentsAs(label)}>
          {items.map((item) => {
            const id = item.transaction_id;
            if (!id) return null;
            const line = data.transactions.get(id);
            const question = ownQuestion(item);
            const payee = line?.payee_name ?? line?.counterparty_name ?? line?.booking_text ?? t.noCounterparty;
            const rawBank = differsFromBank(line?.payee_name, line?.counterparty_name) ? line?.counterparty_name : null;
            const amount = line ? signedMoney(line.amount) : "–";
            const day = line ? formatDate(line.booking_date) : "";
            return (
              <li key={id} className="zp-bulk-row">
                <input
                  type="checkbox"
                  aria-label={t.selectLine(day, payee, amount)}
                  checked={isTicked(item)}
                  onChange={(e) => tick([id], e.target.checked)}
                />
                <button type="button" className="zp-row zp-bulk-open" onClick={() => onOpen(id)}>
                  <span className="zp-row-text">
                    <strong className="zp-row-title">{payee}</strong>
                    <span className="zp-row-sub zp-bulk-sub">
                      {day}
                      {rawBank ? ` · ${rawBank}` : ""}
                      {question ? ` · ${question}` : ""}
                    </span>
                  </span>
                  <span className="inbox-amount">{amount}</span>
                  <span className="zp-more" aria-hidden="true">
                    ›
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
        <p className="muted zp-line">{z.bulkLine}</p>
      </Card>
      <div className="row zp-submit">
        <button type="button" disabled={busy || ticked.length === 0} onClick={() => void confirm()}>
          {t.confirmSelected(ticked.length)}
        </button>
      </div>
      <ErrorNotice error={error} />
    </>
  );
}

/** Where a card's explanations go: the body of its „Warum?“ fold (phase 10 §7.6). Undefined
 * outside a card, null until the fold is mounted. */
const WhySlot = createContext<HTMLElement | null | undefined>(undefined);

/** „Warum?“, closed by default: an explanation is read on a tap, never as a paragraph on the
 * page (phase 10 §7.6, the second rule for the whole app). */
function WhyFold({ children }: { children: ReactNode }) {
  const t = useT(inbox);
  return (
    <details className="inbox-why-fold">
      <summary>{t.why}</summary>
      {children}
    </details>
  );
}

/** An explanation inside a card's action (what a re-booking does, why a pair waits): it is
 * placed in the card's „Warum?“ fold, so the card shows its title and its action only. Outside
 * a card it gets a fold of its own. */
function WhyNote({ children }: { children: ReactNode }) {
  const slot = useContext(WhySlot);
  if (slot === undefined) return <WhyFold>{children}</WhyFold>;
  return slot ? createPortal(children, slot) : null;
}

/** The cards whose action can add an explanation of its own (WhyNote). */
const NOTE_KINDS: ReadonlySet<InboxItemKind> = new Set<InboxItemKind>([
  "transfer_link",
  "transfer_unmatched",
  "returned_payment",
  "property_cost_year",
]);

/** The line's account when it is a private one (phase 6 D158); its detail panel names it. */
export function privateAccount(accounts: Map<string, Account>, accountId: string | null | undefined): Account | undefined {
  const account = accountId ? accounts.get(accountId) : undefined;
  return account?.purpose === "private" ? account : undefined;
}

/** The model's own question, or null for the API's fallback „Stimmt diese Zuordnung?“. */
function ownQuestion(item: InboxItem): string | null {
  return item.question && !GENERIC_PROPOSED_QUESTIONS.has(item.question) ? item.question : null;
}

/** A bank line (§7.35 (c) 2, mockup 35a frame 1): the payee bold, then the date with
 * „Vorschlag: <Kategorie>“ or the kind's chip; the amount on the right and „›“. The whole row is
 * the button that opens the payment's panel, which holds the purpose, the account, the
 * reasoning and the model's question. */
function LineEntry({
  item,
  line,
  pressed,
  onSelect,
}: {
  item: InboxItem;
  line: Transaction | undefined;
  pressed: boolean;
  onSelect: (transactionId: string) => void;
}) {
  const t = useT(inbox);
  const id = item.transaction_id ?? "";
  return (
    <button type="button" className="inbox-entry inbox-line zp-row" aria-pressed={pressed} onClick={() => onSelect(id)}>
      <span className="zp-row-text">
        <strong className="zp-row-title">{line?.payee_name ?? line?.counterparty_name ?? line?.booking_text ?? t.noCounterparty}</strong>
        <span className="zp-row-sub">
          <span>{line ? formatDate(line.booking_date) : formatDay(item.created_at)}</span>
          {differsFromBank(line?.payee_name, line?.counterparty_name) ? (
            <span className="zp-row-bank">· {line?.counterparty_name}</span>
          ) : null}
          {item.category ? (
            <span className="inbox-suggestion">· {t.suggestion(ALLOCATION_CATEGORY[item.category])}</span>
          ) : (
            <span className={PILL_CLASS[item.kind]}>{INBOX_ITEM_KIND[item.kind]}</span>
          )}
        </span>
      </span>
      <span className={line && isCredit(line.amount) ? "inbox-amount amount-in" : "inbox-amount"}>
        {line ? signedMoney(line.amount) : "–"}
      </span>
      <span className="zp-more" aria-hidden="true">
        ›
      </span>
    </button>
  );
}

/** An item with more to show (D466): its title, then its detail or date with the kind's chip,
 * and „›“; the row opens its panel (`#d-punkt-<item>`). */
function PanelEntry({ item, data, pressed, onOpen }: { item: InboxItem; data: InboxData; pressed: boolean; onOpen: () => void }) {
  const t = useT(inbox);
  const text = entryText(item, data, t);
  return (
    <button type="button" className="inbox-entry zp-row" aria-pressed={pressed} onClick={onOpen}>
      <span className="zp-row-text">
        <strong className="zp-row-title">{text.title}</strong>
        <span className="zp-row-sub">
          <span>{text.details[0] ?? formatDay(item.created_at)}</span>
          <span className={PILL_CLASS[item.kind]}>{INBOX_ITEM_KIND[item.kind]}</span>
        </span>
      </span>
      <span />
      <span className="zp-more" aria-hidden="true">
        ›
      </span>
    </button>
  );
}

/** Phase 10 §7.47 12 (D645): kinds whose one reasoning line is a detail of the card itself (what
 * holds until the answer), not behind „Warum?“. */
const REASON_ON_CARD: ReadonlySet<InboxItemKind> = new Set<InboxItemKind>(["payout_portfolio", "deduction_candidates"]);
/** Items whose title says it all (35a frame 20): no date and no kind chip under it. */
const NO_SUB: ReadonlySet<InboxItemKind> = new Set<InboxItemKind>(["deduction_candidates"]);

/** An item with one button (D466, frame 15): stacked, its title, then its detail or date with
 * the kind's chip and question, then its button on its own line; „Warum?“, closed, holds the
 * reasoning, a reminder's „Was tun“ and the action's own explanations (WhyNote). */
function OtherEntry({ item, data, onChanged }: { item: InboxItem; data: InboxData; onChanged: () => void }) {
  const t = useT(inbox);
  const [slot, setSlot] = useState<HTMLDivElement | null>(null);
  const reminder = item.kind === "reminder" && item.reminder_id ? data.reminders.get(item.reminder_id) : undefined;
  const todo = reminder ? reminderTodo(reminder) : null;
  const why = (!!item.reasoning && !REASON_ON_CARD.has(item.kind)) || !!todo || NOTE_KINDS.has(item.kind);
  const text = entryText(item, data, t);
  return (
    <div className="inbox-entry zp-row zp-row-stacked">
      <span className="zp-row-text">
        <strong className="zp-row-title">{text.title}</strong>
        {text.details.slice(1).map((detail, index) => (
          <span key={index} className="inbox-detail">
            {detail}
          </span>
        ))}
        {NO_SUB.has(item.kind) ? null : (
          <span className="zp-row-sub">
            <span>{text.details[0] ?? formatDay(item.created_at)}</span>
            <span className={PILL_CLASS[item.kind]}>{INBOX_ITEM_KIND[item.kind]}</span>
          </span>
        )}
        {item.question ? <span className="inbox-question">{item.question}</span> : null}
      </span>
      <div className="inbox-actions zp-row-actions">
        <WhySlot.Provider value={why ? slot : undefined}>
          <EntryAction item={item} data={data} onChanged={onChanged} />
        </WhySlot.Provider>
      </div>
      {why ? (
        <WhyFold>
          {item.reasoning ? <p className="muted">{item.reasoning}</p> : null}
          {todo ? (
            <p className="muted todo-text">
              {translate(todosText).whatToDo} {todo}
            </p>
          ) : null}
          <div ref={setSlot} />
        </WhyFold>
      ) : null}
    </div>
  );
}

/** An item's panel (`#d-punkt-<item>`). §7.35 „Left-outs“ 5 (D491): the kinds mockup 35a draws
 * have their own layout, frame 12 a statement's balance (StatementPanel), frame 13 an exchange's
 * movement (MovementPanel), frame 14 a transfer to link (TransferPanel); §7.42 (b), D599: every
 * other kind takes its frame's pattern (KindPanel, PANEL_PATTERN). */
export function ItemPanel({ item, data, onChanged }: { item: InboxItem; data: InboxData; onChanged: () => void }) {
  const imp =
    (item.kind === "import_pending_balance" || item.kind === "import_unreconciled") && item.import_id
      ? data.imports.get(item.import_id)
      : undefined;
  if (imp) return <StatementPanel item={item} statementImport={imp} data={data} onChanged={onChanged} />;
  const movement = item.kind === "exchange_movement" && item.movement_id ? data.movements.get(item.movement_id) : undefined;
  if (movement) return <MovementPanel item={item} movement={movement} onChanged={onChanged} />;
  const open = item.kind === "transfer_link" || item.kind === "transfer_unmatched" ? item.transfer : undefined;
  if (open && open.code !== "transfer.partial" && open.candidates.length > 0) {
    return <TransferPanel item={item} open={open} accounts={data.accounts} onChanged={onChanged} />;
  }
  return <KindPanel item={item} data={data} onChanged={onChanged} />;
}

/** §7.42 (b), D599 (after §7.35 (c) 1, D466): the panel of a kind mockup 35a does not draw, in its
 * frame's card style (PANEL_PATTERN). What it is: the main card in its section's colour, the figure
 * (an amount or units) or the kind, the day and the kind as chips, the details. The one question
 * and today's buttons and fields in the action card, titled by the kind's frame (KIND_ACTION);
 * „Warum fragt die App?“ its own card: the reasoning, a reminder's „Was tun“ and the action's
 * explanations. The buttons are EntryAction's, unchanged: what they do and save stays. */
function KindPanel({ item, data, onChanged }: { item: InboxItem; data: InboxData; onChanged: () => void }) {
  const t = useT(inbox);
  const z = useT(zuPruefen);
  const [slot, setSlot] = useState<HTMLDivElement | null>(null);
  const section = SECTION_BY_KEY[sectionOf(item)];
  const text = entryText(item, data, t);
  const reminder = item.kind === "reminder" && item.reminder_id ? data.reminders.get(item.reminder_id) : undefined;
  const todo = reminder ? reminderTodo(reminder) : null;
  const why = !!item.reasoning || !!todo;
  const action = KIND_ACTION[item.kind];
  const actionTitle = action ? z[action.title] : z.panelWhatToDo;
  return (
    <div className={`stack zp-editor zp-kind-panel zp-pattern-${PANEL_PATTERN[item.kind]}`}>
      <PanelHead
        eyebrow={z.sectionEyebrow(t[section.title])}
        tone={section.tone}
        number={text.figure}
        label={text.figure ? undefined : INBOX_ITEM_KIND[item.kind]}
        icon={text.figure ? undefined : <ZpIcon name={section.icon} />}
        chips={
          <>
            {text.figure ? <span className={PILL_CLASS[item.kind]}>{INBOX_ITEM_KIND[item.kind]}</span> : null}
            <Chip nb>{formatDay(item.created_at)}</Chip>
          </>
        }
      >
        {text.details.length > 0 ? (
          <dl className="zp-facts zp-facts-main">
            {text.details.map((detail, index) => (
              <div key={index} className="zp-fact-stacked">
                <dd>{detail}</dd>
              </div>
            ))}
          </dl>
        ) : null}
      </PanelHead>
      <Card variant="top" tone={section.tone} label={actionTitle} className="zp-card zp-action">
        <CardHead icon={<ZpIcon name={action?.icon ?? section.icon} />}>{actionTitle}</CardHead>
        {/* An exchange movement's answers ask the movement's own question (MovementAnswers). */}
        {item.question && !(item.kind === "exchange_movement" && item.movement_id && data.movements.has(item.movement_id)) ? (
          <p className="zp-question">{item.question}</p>
        ) : null}
        <div className="inbox-actions zp-panel-actions">
          <WhySlot.Provider value={why ? slot : undefined}>
            <EntryAction item={item} data={data} onChanged={onChanged} inPanel />
          </WhySlot.Provider>
        </div>
      </Card>
      {why ? (
        <Card variant="top" tone="cve" label={z.panelWhy} className="zp-card">
          <CardHead icon={<ZpIcon name="sparkle" />}>{z.panelWhy}</CardHead>
          {item.reasoning ? <p className="zp-line">{item.reasoning}</p> : null}
          {todo ? (
            <p className="zp-line todo-text">
              {translate(todosText).whatToDo} {todo}
            </p>
          ) : null}
          <div ref={setSlot} />
        </Card>
      ) : null}
    </div>
  );
}

/** „Warum fragt die App?“ with the item's reasoning (frames 12–14), when it has one. */
function WhyCard({ item }: { item: InboxItem }) {
  const z = useT(zuPruefen);
  if (!item.reasoning) return null;
  return (
    <Card variant="top" tone="cve" label={z.panelWhy} className="zp-card">
      <CardHead icon={<ZpIcon name="sparkle" />}>{z.panelWhy}</CardHead>
      <p className="zp-line">{item.reasoning}</p>
    </Card>
  );
}

/** §7.35 „Left-outs“ 2, D488 (frame 12): a statement's balance. The balance the file names in the
 * main card with its day, the account stacked; „Endsaldo eingeben“ with the field prefilled (as
 * BalanceForm does); „Der Kontoauszug“ with the file, the period, the lines and the source; then
 * „Abstimmen“ and „Kontoauszug prüfen“ (the statement's panel in Konten). „Nicht abgestimmt“
 * follows the same layout with its own action („Anfangssaldo daraus übernehmen“). No request: the
 * list's own answer (GET /inbox/lines) carries `stated_closing`. */
function StatementPanel({
  item,
  statementImport: imp,
  data,
  onChanged,
}: {
  item: InboxItem;
  statementImport: StatementImport;
  data: InboxData;
  onChanged: () => void;
}) {
  const t = useT(inbox);
  const z = useT(zuPruefen);
  const account = data.accounts.get(imp.account_id);
  const document = data.documents.get(imp.document_id);
  const stated = imp.stated_closing ?? null;
  const check = (
    <Link className="button-link secondary" href={`/accounts/${imp.account_id}?tab=kontoauszuege#d-auszug-${imp.id}`}>
      {t.checkStatement}
    </Link>
  );
  const facts = (
    <Card variant="top" tone="cve" label={z.theStatement} className="zp-card">
      <CardHead icon={<ZpIcon name="document" />}>{z.theStatement}</CardHead>
      <dl className="zp-facts">
        <div className="zp-fact-stacked">
          <dt>{z.fileLabel}</dt>
          <dd>{document ? documentLabel(document) : t.statement}</dd>
        </div>
        {imp.first_booking_on ? (
          <div className="zp-fact">
            <dt>{z.periodLabel}</dt>
            <dd>{importPeriod(imp)}</dd>
          </div>
        ) : null}
        <div className="zp-fact">
          <dt>{z.linesLabel}</dt>
          <dd>{imp.lines_total}</dd>
        </div>
        <div className="zp-fact-stacked">
          <dt>{z.sourceLabel}</dt>
          <dd>{document?.source === "bank_sync" ? z.bankSyncSource : STATEMENT_FORMAT[imp.format]}</dd>
        </div>
      </dl>
    </Card>
  );
  return (
    <div className="stack zp-editor zp-kind-panel">
      <PanelHead
        eyebrow={z.sectionEyebrow(t.sectionImports)}
        tone="cw"
        number={stated != null ? formatMoney(stated) : undefined}
        label={stated != null ? undefined : INBOX_ITEM_KIND[item.kind]}
        icon={stated != null ? undefined : <ZpIcon name="statement" />}
        sub={stated != null && imp.stated_closing_on ? z.statedBalance(formatDate(imp.stated_closing_on)) : undefined}
        chips={
          <>
            {stated != null ? <span className={PILL_CLASS[item.kind]}>{INBOX_ITEM_KIND[item.kind]}</span> : null}
            {imp.last_booking_on ? <Chip nb>{formatter().month(imp.last_booking_on)}</Chip> : null}
          </>
        }
      >
        {account ? (
          <dl className="zp-facts zp-facts-main">
            <div className="zp-fact-stacked">
              <dt>{z.account}</dt>
              <dd>{account.label}</dd>
            </div>
          </dl>
        ) : null}
      </PanelHead>
      {item.kind === "import_pending_balance" ? (
        <BalanceForm
          statementImport={imp}
          onDone={onChanged}
          layout={({ field, actions }) => (
            <>
              <Card variant="top" tone="cw" label={t.enterClosing} className="zp-card zp-action">
                <CardHead icon={<ZpIcon name="pencil" />}>{t.enterClosing}</CardHead>
                {field}
              </Card>
              {facts}
              <WhyCard item={item} />
              <div className="row zp-submit zp-two-buttons">
                {actions}
                {check}
              </div>
            </>
          )}
        />
      ) : (
        <>
          <Card variant="top" tone="cw" label={z.panelReconcile} className="zp-card zp-action">
            <CardHead icon={<ZpIcon name="statement" />}>{z.panelReconcile}</CardHead>
            {item.question ? <p className="zp-question">{item.question}</p> : null}
            <OpeningFromClosing statementImport={imp} onDone={onChanged} />
          </Card>
          {facts}
          <WhyCard item={item} />
          <div className="row zp-submit">{check}</div>
        </>
      )}
    </div>
  );
}

/** §7.35 „Left-outs“ 4, D490 (frame 13): an exchange's movement. The units in the main card, the
 * day and time and the kind as chips; „Was war das?“ with today's answers; „Warum fragt die
 * App?“; „Zum Börsenkonto“ last. */
function MovementPanel({ item, movement, onChanged }: { item: InboxItem; movement: ExchangeMovementRow; onChanged: () => void }) {
  const t = useT(inbox);
  const z = useT(zuPruefen);
  return (
    <div className="stack zp-editor zp-kind-panel">
      <PanelHead
        eyebrow={z.sectionEyebrow(t.sectionExchanges)}
        tone="cmo"
        number={`${formatUnits(movement.quantity)} ${movement.symbol}`}
        chips={
          <>
            <Chip nb>{formatDateTime(movement.occurred_at)}</Chip>
            <span className={PILL_CLASS[item.kind]}>{INBOX_ITEM_KIND[item.kind]}</span>
          </>
        }
      />
      <Card variant="top" tone="cmo" label={z.panelWhatWasIt} className="zp-card zp-action">
        <CardHead icon={<ZpIcon name="coins" />}>{z.panelWhatWasIt}</CardHead>
        <div className="inbox-actions zp-panel-actions">
          <MovementAnswers movement={movement} onDone={onChanged} />
        </div>
      </Card>
      <WhyCard item={item} />
      {item.account_id ? (
        <div className="row zp-submit">
          <Link className="button-link secondary" href={`/accounts/${item.account_id}`}>
            {t.toExchange}
          </Link>
        </div>
      ) : null}
    </div>
  );
}

/** §7.35 „Left-outs“ 3, D489 (frame 14): a transfer to link. The leg's figure in the main card with
 * its counterparty, day and account; the candidates as tick cards in „Gegenbuchung“; „Was die
 * App bucht“; the two buttons full width (TransferPick in its panel form). */
function TransferPanel({
  item,
  open,
  accounts,
  onChanged,
}: {
  item: InboxItem;
  open: OpenTransfer;
  accounts: Map<string, Account>;
  onChanged: () => void;
}) {
  const t = useT(inbox);
  const z = useT(zuPruefen);
  const leg = open.leg;
  return (
    <div className="stack zp-editor zp-kind-panel">
      <PanelHead
        eyebrow={z.sectionEyebrow(t.sectionTransfers)}
        tone="kf"
        number={legFigure(leg)}
        sub={leg.counterparty_name ?? undefined}
        chips={
          <>
            <Chip nb>{formatDate(leg.booked_on)}</Chip>
            <span className={PILL_CLASS[item.kind]}>{INBOX_ITEM_KIND[item.kind]}</span>
          </>
        }
      >
        <dl className="zp-facts zp-facts-main">
          <div className="zp-fact-stacked">
            <dt>{z.fromAccount}</dt>
            <dd>{leg.account_label}</dd>
          </div>
        </dl>
      </PanelHead>
      <TransferPick open={open} accounts={accounts} onLinked={onChanged} panel beforeButtons={<WhyCard item={item} />} />
    </div>
  );
}

/** The item whose panel the hash names, from the list already loaded (no request). */
export function panelItem(data: InboxData | undefined, id: string | null): InboxItem | undefined {
  return id && data ? data.items.find((item) => opensPanel(item) && itemId(item) === id) : undefined;
}

/** The title of an item's panel. */
export function useItemTitle(): (item: InboxItem, data: InboxData) => string {
  const t = useT(inbox);
  return (item, data) => entryText(item, data, t).title;
}

function importPeriod(imp: StatementImport): string {
  if (!imp.first_booking_on) return "";
  return imp.first_booking_on === imp.last_booking_on
    ? formatDate(imp.first_booking_on)
    : `${formatDate(imp.first_booking_on)} – ${formatDate(imp.last_booking_on)}`;
}

type InboxText = Translation<(typeof inbox)["de"]>;

/** What an item is about (§7.35 (c)): its title (the row's first line and its panel's title)
 * and its detail lines; `figure` the amount or units its panel's main card shows, if any. */
interface EntryText {
  title: string;
  details: string[];
  figure?: string;
}

function entryText(item: InboxItem, data: InboxData, t: InboxText): EntryText {
  const document = item.document_id ? data.documents.get(item.document_id) : undefined;
  const account = item.account_id ? data.accounts.get(item.account_id) : undefined;
  const named = (head: string) => (account ? `${head} · ${account.label}` : head);
  if (item.kind === "questionnaire_open") return { title: t.questionnaire(item.tax_year), details: [] };
  if (item.kind === "deduction_candidates") return { title: item.reasoning ?? "", details: [] };
  if (item.kind === "email_failed") return { title: t.forwardedMail, details: [] };
  if (item.kind === "email_inbox_failed") return { title: t.emailInbox, details: [] };
  if (item.kind === "app_secret_unreadable") return { title: t.secretsUnreadable, details: [] };
  if (item.kind === "budget_check") return { title: t.budgetCheck, details: [] };
  if (item.kind.startsWith("exchange_")) {
    const movement = item.movement_id ? data.movements.get(item.movement_id) : undefined;
    return {
      title: named(t.exchange),
      details: movement ? [formatDay(movement.occurred_at)] : [],
      figure: movement ? `${formatUnits(movement.quantity)} ${movement.symbol}` : undefined,
    };
  }
  if (item.kind.startsWith("wallet_")) return { title: named(t.wallet), details: [] };
  if (
    item.kind === "holdings_mismatch" ||
    item.kind === "depot_trade_without_units" ||
    item.kind === "depot_statement_trade_differs"
  ) {
    return { title: named(t.depotHoldings), details: [] };
  }
  if (item.kind === "depot_iban_check") return { title: named(t.depotAccount), details: [] };
  if (item.kind === "price_source_failed" || item.kind === "price_no_source" || item.kind === "price_report_differs") {
    return { title: t.assetPrice, details: [] };
  }
  if (
    item.kind === "bank_sync_failed" ||
    item.kind === "bank_balance_drift" ||
    item.kind === "bank_approval_needed" ||
    item.kind === "bank_statements_refused"
  ) {
    return { title: named(t.bankSync), details: [] };
  }
  if (item.kind === "reminder") {
    const reminder = item.reminder_id ? data.reminders.get(item.reminder_id) : undefined;
    return reminder ? { title: reminderLabel(reminder), details: [t.dueOn(formatDate(reminder.due_on))] } : { title: t.deadline, details: [] };
  }
  const leg = (item.kind === "transfer_link" || item.kind === "transfer_unmatched" ? item.transfer?.leg : undefined) ??
    (item.kind === "returned_payment" ? item.returned?.leg : undefined);
  if (leg) {
    return {
      title: `${leg.account_label} · ${legFigure(leg)}`,
      details: [[formatDate(leg.booked_on), leg.counterparty_name ?? ""].filter(Boolean).join(" · ")],
      figure: legFigure(leg),
    };
  }
  if (item.kind === "payout_portfolio") {
    // Phase 10 §7.47 12 (D645): the payout's line, and what holds until the answer.
    const line = item.transaction_id ? data.transactions.get(item.transaction_id) : undefined;
    const lineAccount = line ? data.accounts.get(line.account_id) : undefined;
    return {
      title: line ? `${line.payee_name ?? line.counterparty_name ?? t.transaction} · ${signedMoney(line.amount)}` : t.transaction,
      details: [
        line
          ? [
              formatDate(line.booking_date),
              lineAccount?.label ?? "",
              differsFromBank(line.payee_name, line.counterparty_name) ? (line.counterparty_name ?? "") : "",
            ]
              .filter(Boolean)
              .join(" · ")
          : formatDay(item.created_at),
        ...(item.reasoning ? [item.reasoning] : []),
      ],
      figure: line ? signedMoney(line.amount) : undefined,
    };
  }
  if (item.kind.startsWith("property_cost_")) {
    const line = item.transaction_id ? data.transactions.get(item.transaction_id) : undefined;
    const lineAccount = line ? data.accounts.get(line.account_id) : undefined;
    return {
      title: document ? documentLabel(document) : (line?.payee_name ?? line?.counterparty_name ?? t.privateBill),
      details: [
        ...(line
          ? [
              [
                formatDate(line.booking_date),
                formatMoney(line.amount.replace(/^-/, "")),
                lineAccount?.label ?? "",
                !document && differsFromBank(line.payee_name, line.counterparty_name) ? (line.counterparty_name ?? "") : "",
              ]
                .filter(Boolean)
                .join(" · "),
            ]
          : []),
        ...(item.private_costs ?? []).map(privateCostText),
      ],
      figure: line ? signedMoney(line.amount) : undefined,
    };
  }
  if (item.import_id) {
    const imp = data.imports.get(item.import_id);
    const impAccount = imp ? data.accounts.get(imp.account_id) : undefined;
    const detail = [imp ? importPeriod(imp) : "", document ? documentLabel(document) : ""].filter(Boolean).join(" · ");
    // Frame 12: the balance the file names, when it names one, is the panel's figure.
    return {
      title: impAccount ? `${t.statement} · ${impAccount.label}` : t.statement,
      details: detail ? [detail] : [],
      figure: imp?.stated_closing ? formatMoney(imp.stated_closing) : undefined,
    };
  }
  if (item.possible_duplicate_id) {
    const line = item.transaction_id ? data.transactions.get(item.transaction_id) : undefined;
    return {
      title: line?.payee_name ?? line?.counterparty_name ?? t.transaction,
      details: line
        ? [
            [
              formatDate(line.booking_date),
              differsFromBank(line.payee_name, line.counterparty_name) ? (line.counterparty_name ?? "") : "",
            ]
              .filter(Boolean)
              .join(" · "),
          ]
        : [],
      figure: line ? signedMoney(line.amount) : undefined,
    };
  }
  return { title: document ? documentLabel(document) : t.document, details: [] };
}

/** A daily sync the bank asked to approve (D120): „Jetzt abrufen“ starts a manual sync
 * (POST /accounts/{id}/syncs restarts the waiting row) and opens the account's Bankabruf
 * card, which shows the five-minute wait for the approval in the S-pushTAN app. */
function BankApprovalStart({ accountId }: { accountId: string }) {
  const t = useT(inbox);
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function start() {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/accounts/{account_id}/syncs", { params: { path: { account_id: accountId } } }));
      notifyInboxChanged();
      // Phase 10 §7.58: the page changes after the save, with the bar back to Zu prüfen.
      rememberOrigin();
      router.push(`/accounts/${accountId}?tab=kontoauszuege`);
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" onClick={() => void start()} disabled={busy}>
        {busy ? t.starting : t.fetchNow}
      </button>
      <ErrorNotice error={error} />
    </>
  );
}

function EntryAction({
  item,
  data,
  onChanged,
  inPanel = false,
}: {
  item: InboxItem;
  data: InboxData;
  onChanged: () => void;
  /** In the item's panel (D466): a form inline, not behind a dialog. */
  inPanel?: boolean;
}) {
  const t = useT(inbox);
  switch (item.kind) {
    case "read_failed":
      // Phase 6 D176 (3), step 4: a card or depot statement uploaded through Dokumente goes onto
      // its account from the stored file. The card stays with „Importiert auf <Konto>“ until
      // the list is next loaded; the sidebar count drops at once.
      if (item.error_code === "proposal.bank_file_not_read" && item.document_id) {
        return (
          <>
            <ImportStoredStatement documentId={item.document_id} onImported={() => notifyInboxChanged()} />
            <OnTopLink href={`/documents/${item.document_id}`}>{t.openDocument}</OnTopLink>
          </>
        );
      }
      // Phase 6 D166, step 5a: an exchange export goes onto its exchange account, never to the model;
      // since §19 (D428) from here, straight from the stored file.
      if (item.error_code === "proposal.exchange_export_not_read" && item.document_id) {
        return (
          <>
            <ImportStoredExchangeExport documentId={item.document_id} onImported={() => notifyInboxChanged()} />
            <OnTopLink href={`/documents/${item.document_id}`}>{t.openDocument}</OnTopLink>
          </>
        );
      }
      return item.document_id ? <OnTopLink href={`/documents/${item.document_id}`}>{t.openDocument}</OnTopLink> : null;
    case "statement_no_bookings":
      // Phase 6 §19 (D434): the statement gave no bookings; a file Hausbuch reads itself goes onto its
      // account from here, any other needs the bank's CSV export (the card's question says so).
      return item.document_id ? (
        <>
          <ImportStoredStatement documentId={item.document_id} onImported={() => notifyInboxChanged()} />
          <OnTopLink href={`/documents/${item.document_id}`}>{t.openDocument}</OnTopLink>
        </>
      ) : null;
    case "proposal":
    case "blocked_tenant_data":
      return item.document_id ? (
        <OnTopLink href={`/documents/${item.document_id}`}>{item.kind === "proposal" ? t.reviewProposal : t.openDocument}</OnTopLink>
      ) : null;
    case "import_pending_balance": {
      const imp = item.import_id ? data.imports.get(item.import_id) : undefined;
      if (!imp) return null;
      if (inPanel) return <BalanceForm statementImport={imp} onDone={onChanged} />;
      return (
        <ActionDialog label={t.enterClosing} title={t.closingTitle} buttonClass="">
          {(close) => (
            <BalanceForm
              statementImport={imp}
              onDone={() => {
                close();
                onChanged();
              }}
            />
          )}
        </ActionDialog>
      );
    }
    case "import_unreconciled": {
      const imp = item.import_id ? data.imports.get(item.import_id) : undefined;
      if (!imp) return null;
      return (
        <>
          <OpeningFromClosing statementImport={imp} onDone={onChanged} />
          <Link href={`/accounts/${imp.account_id}?tab=kontoauszuege`}>{t.checkStatement}</Link>
        </>
      );
    }
    case "possible_duplicate": {
      const pair = item.possible_duplicate_id ? data.duplicates.get(item.possible_duplicate_id) : undefined;
      const first = pair ? data.transactions.get(pair.transaction_id) : undefined;
      const later = pair ? data.transactions.get(pair.other_transaction_id) : undefined;
      if (!pair || !first || !later) return null;
      return <DuplicateCard pair={pair} first={first} later={later} imports={data.imports} onDecided={onChanged} bare />;
    }
    case "deduction_candidates":
      // phase 11 step 4: the panel „Absetzbares <year>“ opens on top of Zu prüfen.
      return item.tax_year != null ? <DeductionsOpenLink year={item.tax_year}>{t.openDeductions}</DeductionsOpenLink> : null;
    case "questionnaire_open":
      // phase 4b D110: the one card for last year's open Jahresfragen leads into the flow.
      return item.tax_year != null ? (
        <Link href={`/tax/${item.tax_year}/fragen`}>{t.answerQuestions(item.tax_year)}</Link>
      ) : null;
    case "email_received": {
      const imp = item.import_id ? data.imports.get(item.import_id) : undefined;
      if (imp) return <Link href={`/accounts/${imp.account_id}?tab=kontoauszuege`}>{t.viewStatement}</Link>;
      return item.document_id ? <OnTopLink href={`/documents/${item.document_id}`}>{t.openDocument}</OnTopLink> : null;
    }
    case "bank_sync_failed":
    case "bank_balance_drift":
    case "bank_statements_refused":
      return item.account_id ? <Link href={`/accounts/${item.account_id}?tab=kontoauszuege`}>{t.toBankSync}</Link> : null;
    case "bank_approval_needed":
      return item.account_id ? <BankApprovalStart accountId={item.account_id} /> : null;
    case "reminder": {
      const reminder = item.reminder_id ? data.reminders.get(item.reminder_id) : undefined;
      if (!reminder) return null;
      const link = reminderLink(reminder);
      return (
        <>
          {link ? <Link href={link.href}>{link.label}</Link> : null}
          <ReminderDone reminder={reminder} onDone={onChanged} />
        </>
      );
    }
    case "transfer_link":
    case "transfer_unmatched": {
      const open = item.transfer;
      if (!open) return null;
      if (open.code === "transfer.partial") {
        // Phase 7 step 5, review of PR #396: the transaction's own legs of other units are
        // shown, never offered as a pick (no link of them is right); it is answered on the
        // wallet's page.
        return (
          <span className="stack">
            {open.candidates.map((candidate) => (
              <span key={candidate.id}>{legText(candidate)}</span>
            ))}
            <Link href={`/accounts/${open.leg.account_id}`}>{t.openAccount}</Link>
          </span>
        );
      }
      if (open.candidates.length > 0) return <TransferPick open={open} accounts={data.accounts} onLinked={onChanged} />;
      if ((open.own_wallets ?? []).length > 0) return <OwnWalletPick open={open} onLinked={onChanged} />;
      if (open.history_todo) {
        // D181 (c) amended, review of 16 Nov 2026: Binance's export lists a withdrawal before
        // its fee, network and hash; its withdrawal history completes it, on the exchange's page.
        return (
          <span className="stack">
            <span>{ruleCodeText(open.history_todo)}</span>
            {/* a history already checked against it cannot help again: the page says why */}
            <Link href={`/accounts/${open.leg.account_id}`}>
              {open.history_todo === "exchange.withdrawal_history_no_match" ? t.openAccount : t.uploadWithdrawals}
            </Link>
          </span>
        );
      }
      if (open.leg.amount == null) {
        // Phase 7 step 5: a coin leg's other side is a wallet (added and fetched under Konten)
        // or the exchange's movement, answered on its account's page.
        return (
          <span className="inbox-links">
            <Link href="/accounts">{t.addOrFetchWallet}</Link>
            <Link href={`/accounts/${open.leg.account_id}`}>{t.openAccount}</Link>
          </span>
        );
      }
      return (
        <span className="inbox-links">
          <Link href="/accounts">{t.importOtherAccount}</Link>
          {open.leg.source === "transaction" ? <Link href={`/inbox?umsatz=${open.leg.id}`}>{t.openLine}</Link> : null}
        </span>
      );
    }
    case "returned_payment":
      return item.returned ? <ReturnBook open={item.returned} onBooked={onChanged} /> : null;
    case "property_cost_row":
      return item.transaction_id && (item.private_costs ?? []).length > 0 ? (
        <PrivateCostApply transactionId={item.transaction_id} onApplied={onChanged} />
      ) : null;
    case "property_cost_bill":
      return item.transaction_id ? <BillUpload transactionId={item.transaction_id} onAttached={onChanged} /> : null;
    case "property_cost_year":
      return item.transaction_id && item.tax_year != null ? (
        <YearPaidApply transactionId={item.transaction_id} year={item.tax_year} onApplied={onChanged} />
      ) : null;
    case "property_cost_document":
      return item.document_id ? <OnTopLink href={`/documents/${item.document_id}`}>{t.openReceipt}</OnTopLink> : null;
    case "exchange_pending_balance":
      return item.account_id ? <Link href={`/accounts/${item.account_id}?bestand=1`}>{t.enterHoldings}</Link> : null;
    case "exchange_unreconciled":
      return item.account_id ? (
        <ExchangeUnreconciledActions accountId={item.account_id} importId={item.import_id} onDone={onChanged} />
      ) : null;
    case "exchange_withdrawals":
      return item.import_id ? (
        <>
          <ConfirmWithdrawals importId={item.import_id} onDone={onChanged} />
          {item.account_id ? <Link href={`/accounts/${item.account_id}`}>{t.answerSingly}</Link> : null}
        </>
      ) : null;
    case "exchange_movement": {
      const movement = item.movement_id ? data.movements.get(item.movement_id) : undefined;
      if (movement) return <MovementAnswers movement={movement} onDone={onChanged} />;
      return item.account_id ? <Link href={`/accounts/${item.account_id}`}>{t.toExchange}</Link> : null;
    }
    case "wallet_change":
      return (
        <>
          {item.group_id ? <ChangeAnswers groupId={item.group_id} onDone={onChanged} /> : null}
          {item.account_id ? <Link href={`/accounts/${item.account_id}`}>{t.toWallet}</Link> : null}
        </>
      );
    case "wallet_groups":
      return item.account_id ? <Link href={`/accounts/${item.account_id}`}>{t.answerOnWallet}</Link> : null;
    case "wallet_question":
    case "wallet_sync":
    case "wallet_unreconciled":
    case "wallet_coins_left":
      return item.account_id ? <Link href={`/accounts/${item.account_id}`}>{t.toWallet}</Link> : null;
    case "payout_portfolio":
      // Phase 10 §7.47 12 (D645): one button per portfolio sharing the clearing IBAN.
      return item.transaction_id ? (
        <PortfolioAnswers transactionId={item.transaction_id} portfolios={item.portfolios ?? []} onDone={onChanged} />
      ) : null;
    case "depot_iban_check":
      // Phase 10 §7.47 9 (D642): keep the learned IBAN as the clearing account, or forget it.
      return item.account_id ? (
        <>
          <DepotIbanAnswers accountId={item.account_id} onDone={onChanged} />
          <Link href={`/accounts/${item.account_id}`}>{t.toDepot}</Link>
        </>
      ) : null;
    case "holdings_mismatch":
      return (
        <>
          {item.account_id ? (
            <ReportTradesButton accountId={item.account_id} count={item.report_trades ?? 0} onDone={onChanged} />
          ) : null}
          <Link href="/documents#d-hochladen-neu">{t.uploadSettlement}</Link>
          {item.document_id ? <OnTopLink href={`/documents/${item.document_id}`}>{t.openReport}</OnTopLink> : null}
          {item.account_id ? <Link href={`/accounts/${item.account_id}`}>{t.toDepot}</Link> : null}
        </>
      );
    case "depot_trade_without_units":
      // D292: no „Abrechnung hochladen“; the app keeps no flag of which provider issues trade
      // confirmations. The next quarterly report's „Umsätze aus dem Bericht buchen“ books it.
      return (
        <>
          {item.document_id ? <OnTopLink href={`/documents/${item.document_id}`}>{t.openDocument}</OnTopLink> : null}
          {item.account_id ? <Link href={`/accounts/${item.account_id}`}>{t.toDepot}</Link> : null}
        </>
      );
    case "depot_statement_trade_differs":
      // D292 amended (b): the person says which reading is right; the server finds the pair
      // again (POST /depot/statement-trades/{id}/resolve).
      return (
        <>
          {item.transaction_id ? <StatementTradeButtons transactionId={item.transaction_id} onDone={onChanged} /> : null}
          {item.document_id ? <OnTopLink href={`/documents/${item.document_id}`}>{t.openDocument}</OnTopLink> : null}
          {item.account_id ? <Link href={`/accounts/${item.account_id}`}>{t.toDepot}</Link> : null}
        </>
      );
    case "price_source_failed":
      return item.asset_id ? <Link href={`/assets?kurs=${item.asset_id}`}>{t.enterPrice}</Link> : null;
    case "price_no_source":
      return item.asset_id ? <Link href={`/assets?kurs=${item.asset_id}`}>{t.choosePriceSource}</Link> : null;
    case "price_report_differs":
      return (
        <>
          {item.asset_id ? <Link href={`/assets?kurs=${item.asset_id}`}>{t.enterPrice}</Link> : null}
          {item.document_id ? <OnTopLink href={`/documents/${item.document_id}`}>{t.openReport}</OnTopLink> : null}
        </>
      );
    case "app_secret_unreadable":
      return <Link href={`/settings#${APP_SECRETS_ANCHOR}`}>{t.openSecrets}</Link>;
    case "budget_check":
      return <Link href="/household">{t.openBudget}</Link>;
    default:
      return null;
  }
}

/** „Kontoauszug übernehmen“ and „Abrechnung behalten“ on the card „Kontoauszug und Abrechnung
 * weichen ab“ (phase 6 D292 amended (b), 23 Nov 2026): either links the cash line to one
 * trade, superseding the other reading; the card goes. */
function StatementTradeButtons({ transactionId, onDone }: { transactionId: string; onDone: () => void }) {
  const t = useT(inbox);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function resolve(keep: "statement" | "document") {
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/depot/statement-trades/{transaction_id}/resolve", {
          params: { path: { transaction_id: transactionId } },
          body: { keep },
        }),
      );
      notifyInboxChanged();
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" onClick={() => void resolve("statement")} disabled={busy}>
        {t.useStatement}
      </button>
      <button type="button" className="secondary" onClick={() => void resolve("document")} disabled={busy}>
        {t.keepDocument}
      </button>
      <ErrorNotice error={error} />
    </>
  );
}

/** „Umsätze aus dem Bericht buchen“ on the depot's holdings card (phase 6 D165 amended,
 * 15 Nov 2026): books the trades the depot's reports list and nothing carries, from the
 * reports themselves (POST /accounts/{id}/report-trades); the server finds them again. It
 * stays mounted when nothing is left to book, so the sentence naming the funds it left out
 * (review of 15 Nov 2026: their holdings would not match the report) survives the reload. */
/** Phase 10 §7.47 9 (D642): „Verrechnungskonto behalten“ (POST /accounts/{id}/learned-iban/keep)
 * or „Vergessen“ (POST /accounts/{id}/learned-iban/forget); either answer ends the card. */
/** Phase 10 §7.47 12 (D645): „Aus welchem Portfolio?“, one button per depot holding the clearing
 * IBAN; the answer is stored on the line (POST /transactions/{id}/portfolio). */
function PortfolioAnswers({
  transactionId,
  portfolios,
  onDone,
}: {
  transactionId: string;
  portfolios: { account_id: string; label: string }[];
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function choose(accountId: string) {
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/transactions/{transaction_id}/portfolio", {
          params: { path: { transaction_id: transactionId } },
          body: { account_id: accountId },
        }),
      );
      notifyInboxChanged();
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {portfolios.map((p, index) => (
        <button
          key={p.account_id}
          type="button"
          className={index === 0 ? undefined : "secondary"}
          onClick={() => void choose(p.account_id)}
          disabled={busy}
        >
          {p.label}
        </button>
      ))}
      <ErrorNotice error={error} />
    </>
  );
}

function DepotIbanAnswers({ accountId, onDone }: { accountId: string; onDone: () => void }) {
  const t = useT(inbox);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function answer(keep: boolean) {
    setBusy(true);
    setError(null);
    try {
      const path = { params: { path: { account_id: accountId } } };
      if (keep) await ok(api.POST("/api/accounts/{account_id}/learned-iban/keep", path));
      else await ok(api.POST("/api/accounts/{account_id}/learned-iban/forget", path));
      notifyInboxChanged();
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" onClick={() => void answer(true)} disabled={busy}>
        {t.keepAsClearing}
      </button>
      <button type="button" className="secondary" onClick={() => void answer(false)} disabled={busy}>
        {t.forgetLearnedIban}
      </button>
      <ErrorNotice error={error} />
    </>
  );
}

function ReportTradesButton({ accountId, count, onDone }: { accountId: string; count: number; onDone: () => void }) {
  const t = useT(inbox);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [leftOut, setLeftOut] = useState<string[]>([]);

  async function book() {
    setBusy(true);
    setError(null);
    try {
      const result = await ok(api.POST("/api/accounts/{account_id}/report-trades", { params: { path: { account_id: accountId } } }));
      setLeftOut(result.left_out ?? []);
      notifyInboxChanged();
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {count > 0 ? (
        <button type="button" onClick={() => void book()} disabled={busy}>
          {busy ? t.bookingTrades : t.bookFromReport(count)}
        </button>
      ) : null}
      {leftOut.length > 0 ? (
        <p className="muted">{t.notFromReport(joinNames(leftOut))}</p>
      ) : null}
      <ErrorNotice error={error} />
    </>
  );
}

/** ["A"] -> "A"; ["A", "B", "C"] -> "A, B und C". */
function joinNames(names: string[]): string {
  const last = names.at(-1) ?? "";
  return names.length === 1 ? last : `${names.slice(0, -1).join(", ")} ${translate(inbox).and} ${last}`;
}

// --- Phase 6: transfers between own accounts (D162) and privately paid property costs (D161)

type OpenTransfer = components["schemas"]["OpenTransfer"];
type OpenReturn = components["schemas"]["OpenReturn"];
type TransferLegView = components["schemas"]["TransferLegView"];
type TransferLinkRequest = components["schemas"]["TransferLinkRequest"];
type TransferLinkKind = components["schemas"]["TransferLinkKind"];
type TransferIbanOutcome = components["schemas"]["TransferIbanOutcome"];
type TaxInputCreate = components["schemas"]["TaxInputCreate"];
type PrivateCostValue = components["schemas"]["PrivateCostValue"];

/** The link's kind from its two accounts, as backend rules/matching.transfer_link_kind. */
function linkKind(accounts: Map<string, Account>, a: TransferLegView, b: TransferLegView): TransferLinkKind {
  const kinds = [accounts.get(a.account_id)?.kind, accounts.get(b.account_id)?.kind];
  if (kinds.includes("exchange")) return "exchange_eur";
  if (kinds.includes("depot")) return "depot_cash";
  return "bank";
}

/** Whether a leg pays out: its EUR amount, or a coin leg's quantity (phase 7 step 5). */
function legSends(leg: TransferLegView): boolean {
  return (leg.amount ?? leg.quantity ?? "").startsWith("-");
}

/** A leg's figure: its signed EUR amount, or a coin leg's signed quantity and symbol (phase 7
 * step 5, D184: a coin leg has no EUR amount, and no screen shows an invented 0 €). */
function legFigure(leg: TransferLegView): string {
  if (leg.amount != null) return signedMoney(leg.amount);
  const units = formatUnits(leg.quantity);
  const sign = leg.quantity != null && isCredit(leg.quantity) ? "+" : "";
  return [`${sign}${units}`, leg.asset_symbol ?? ""].filter(Boolean).join(" ");
}

/** POST /transfers' body: the leg paid out is the out leg, each by its table (D162). A coin
 * candidate carries the kind its link takes (chain, bridge or wrap, from the API), which the
 * accounts alone cannot tell. */
function linkBody(
  accounts: Map<string, Account>,
  leg: TransferLegView,
  other: TransferLegView,
  remember = false,
  rememberIban = false,
): TransferLinkRequest {
  const [out, in_] = legSends(leg) ? [leg, other] : [other, leg];
  const learn = learnBox(leg, other);
  return {
    remember_deposit_address: remember && learn?.kind === "deposit",
    remember_withdrawal_pair: remember && learn?.kind === "withdrawal",
    // §7.42 (D590): the tick, sent only where the server offers it (the IBAN is read from the
    // stored line, never sent).
    remember_iban: rememberIban && other.link_tick === "learned",
    rebook: other.rebook_on_link,
    kind: other.link_kind ?? linkKind(accounts, out, in_),
    out_transaction_id: out.source === "transaction" ? out.id : null,
    out_movement_id: out.source === "movement" ? out.id : null,
    in_transaction_id: in_.source === "transaction" ? in_.id : null,
    in_movement_id: in_.source === "movement" ? in_.id : null,
  };
}

/** D261: the box a coin link between an own wallet and an exchange offers, ticked by default.
 * A wallet's send to the exchange's deposit teaches its deposit address, an exchange's
 * withdrawal to a wallet address teaches that pair; from then on code links the next ones. The
 * box names both sides, the wallet's send or receipt with its date and units included (review
 * fixes 16 Nov 2026: the person sees which send the address is taken from), never the address
 * (D179). */
function learnBox(leg: TransferLegView, other: TransferLegView): { kind: "deposit" | "withdrawal"; text: string } | null {
  if (leg.source !== "movement" || other.source !== "movement") return null;
  const [out, in_] = legSends(leg) ? [leg, other] : [other, leg];
  if (out.account_kind === "wallet" && in_.account_kind === "exchange") {
    return {
      kind: "deposit",
      text: translate(inbox).learnDeposit(
        out.account_label,
        formatDate(out.booked_on),
        legFigure(out),
        in_.account_label,
        formatDate(in_.booked_on),
        legFigure(in_),
      ),
    };
  }
  if (out.account_kind === "exchange" && in_.account_kind === "wallet") {
    return {
      kind: "withdrawal",
      text: translate(inbox).learnWithdrawal(
        out.account_label,
        in_.account_label,
        formatDate(out.booked_on),
        legFigure(out),
        formatDate(in_.booked_on),
        legFigure(in_),
      ),
    };
  }
  return null;
}

function legText(leg: TransferLegView): string {
  return [leg.account_label, formatDate(leg.booked_on), legFigure(leg), leg.counterparty_name ?? ""].filter(Boolean).join(" · ");
}

/** D176 (4), review of step 2b: why a candidate booked as something else (a card bill answered
 * „Kreditkarte“ before the card account existed) is booked as a transfer when it is linked. */
function rebookText(candidate: TransferLegView, leg: TransferLegView): string {
  return translate(inbox).rebook(
    legSends(candidate),
    formatDate(candidate.booked_on),
    candidate.booked_category ? ALLOCATION_CATEGORY[candidate.booked_category] : null,
    leg.account_kind === "credit_card" || candidate.account_kind === "credit_card",
  );
}

/** The counterpart's picker of a transfer card: one candidate is pre-selected, several are
 * listed for the person to choose; „Verknüpfen“ posts the link (matched_by user). A candidate
 * booked otherwise but tied to the leg by an own IBAN (rebook_on_link) is re-booked as a
 * transfer first: the button says so, with one line why. A bank line an exchange credited up
 * to 2 € short (D162 amended 15 Nov 2026) names the gap it keeps as a deposit fee; linking
 * books that gap as bank fees, split by the API. Its text (deposit_fee_text, from the API)
 * says what the link books and, before the exchange's deposit IBAN is known, that later
 * payments to the line's IBAN then count as deposits; its button reads „Als Einzahlung
 * verknüpfen“, never a plain „Verknüpfen“ (review, 15 Nov 2026). A chosen bank line that is
 * not the transfer is answered in the allocation panel: „Keine Überweisung – Zahlung anders
 * zuordnen“ selects it (?umsatz=…; the panel opens a line that is not in the list, D162
 * amended (5)); once a person answers it, it is no longer the model's proposal, and the card
 * offers it as PR #321 built (an untied short deposit not at all, a tied one with re-booking). */
function TransferPick({
  open,
  accounts,
  onLinked,
  panel = false,
  beforeButtons,
}: {
  open: OpenTransfer;
  accounts: Map<string, Account>;
  onLinked: () => void;
  /** §7.35 „Left-outs“ 3, D489 (frame 14): the candidates as tick cards, „Was die App bucht“,
   * the buttons full width. */
  panel?: boolean;
  /** In the panel: a card between „Was die App bucht“ and the buttons (the item's reason, as
   * frame 12 places it). */
  beforeButtons?: ReactNode;
}) {
  const t = useT(inbox);
  const z = useT(zuPruefen);
  const [choice, setChoice] = useState(open.candidates.length === 1 ? (open.candidates[0]?.id ?? "") : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const name = `transfer-${open.leg.id}`;
  const chosen = open.candidates.find((candidate) => candidate.id === choice);
  const rebook = chosen?.rebook_on_link === true;
  const learn = chosen ? learnBox(open.leg, chosen) : null;
  const [remember, setRemember] = useState(true);
  // §7.42 (D590, Q-O385): the IBAN tick starts unticked; only the person's tick learns.
  const [rememberIban, setRememberIban] = useState(false);
  const ibanTick = chosen?.link_tick ?? null;

  async function link() {
    const other = open.candidates.find((candidate) => candidate.id === choice);
    if (!other) return;
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/transfers", { body: linkBody(accounts, open.leg, other, remember, rememberIban) }));
      onLinked();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  const button = (
    <button type="button" onClick={() => void link()} disabled={busy || choice === ""}>
      {busy ? t.linking : chosen?.deposit_fee != null ? t.linkDeposit : rebook ? t.linkRebook : t.link}
    </button>
  );
  const notTransfer =
    chosen?.source === "transaction" ? (
      <Link href={`/inbox?umsatz=${chosen.id}`} scroll={false} className={panel ? "button-link secondary" : undefined}>
        {t.notTransfer}
      </Link>
    ) : null;
  if (panel) {
    // The app's pick: the one candidate it preselects (with several the person picks, D162).
    const picked = open.candidates.length === 1 ? open.candidates[0]?.id : undefined;
    return (
      <>
        <Card variant="top" tone="kf" label={t.counterpart} className="zp-card">
          <CardHead icon={<ZpIcon name="transfer" />}>{t.counterpart}</CardHead>
          <fieldset className="zp-rule">
            <legend className="visually-hidden">{t.counterpart}</legend>
            {open.candidates.map((candidate) => (
              <label key={candidate.id} className={choice === candidate.id ? "zp-tick on" : "zp-tick"}>
                <input type="radio" name={name} value={candidate.id} checked={choice === candidate.id} onChange={() => setChoice(candidate.id)} />
                <span className="zp-tick-text">
                  <strong>{`${candidate.account_label} · ${legFigure(candidate)}`}</strong>
                  <span className="muted">{[formatDate(candidate.booked_on), candidate.counterparty_name ?? ""].filter(Boolean).join(" · ")}</span>
                  {candidate.id === picked ? (
                    <span>
                      <Chip tone="up">{z.recommended}</Chip>
                    </span>
                  ) : null}
                </span>
              </label>
            ))}
          </fieldset>
        </Card>
        <Card variant="top" tone="cve" label={z.whatAppBooks} className="zp-card">
          <CardHead icon={<ZpIcon name="link" />}>{z.whatAppBooks}</CardHead>
          <p className="zp-line">
            {rebook && chosen ? rebookText(chosen, open.leg) : (chosen?.deposit_fee_text ?? z.transferBooks)}
          </p>
          {learn ? (
            <label className="inline">
              <input type="checkbox" checked={remember} onChange={(event) => setRemember(event.target.checked)} /> {learn.text}
            </label>
          ) : null}
          {ibanTick ? <IbanTick outcome={ibanTick} checked={rememberIban} onChange={setRememberIban} /> : null}
        </Card>
        {beforeButtons}
        <div className="row zp-submit zp-two-buttons">
          {button}
          {notTransfer}
        </div>
        <ErrorNotice error={error} />
      </>
    );
  }

  return (
    <fieldset className="stack">
      <legend className="visually-hidden">{t.counterpart}</legend>
      {open.candidates.map((candidate) => (
        <label key={candidate.id}>
          <input type="radio" name={name} value={candidate.id} checked={choice === candidate.id} onChange={() => setChoice(candidate.id)} />{" "}
          {legText(candidate)}
          {candidate.deposit_fee_text ? <span className="muted"> {candidate.deposit_fee_text}</span> : null}
        </label>
      ))}
      {rebook && chosen ? (
        <WhyNote>
          <p className="muted">{rebookText(chosen, open.leg)}</p>
        </WhyNote>
      ) : null}
      {learn ? (
        <label>
          <input type="checkbox" checked={remember} onChange={(event) => setRemember(event.target.checked)} /> {learn.text}
        </label>
      ) : null}
      {ibanTick ? <IbanTick outcome={ibanTick} checked={rememberIban} onChange={setRememberIban} /> : null}
      {button}
      {notTransfer}
      <ErrorNotice error={error} />
    </fieldset>
  );
}

/** §7.42 (D590–D592, mockup 35a frame 14): the tick „Künftig solche Überträge automatisch
 * verknüpfen“ under „Was die App bucht“. Offered where the server says the IBAN can be learned
 * (`link_tick` learned); otherwise shown greyed out with one short reason, as the rule card
 * (D463). */
function IbanTick({
  outcome,
  checked,
  onChange,
}: {
  outcome: TransferIbanOutcome;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  const z = useT(zuPruefen);
  const id = useId();
  if (outcome === "learned") {
    return (
      <label className="inline zp-iban-tick" htmlFor={id}>
        <input id={id} type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} /> {z.ibanTick}
      </label>
    );
  }
  return (
    <div className="zp-rule-off zp-iban-tick">
      <label className="inline" htmlFor={id}>
        <input id={id} type="checkbox" checked={false} disabled /> {z.ibanTick}
      </label>
      <p className="muted hint">{z.ibanTickOff(outcome)}</p>
    </div>
  );
}

/** Phase 7 D181 (c) amended 16 Nov 2026: „An eigene Wallet“. An exchange's withdrawal to BNB
 * Smart Chain that no hash proves (BISON names none): the node there reports a balance, not a
 * history, so the person says which own address got it. The app then writes the deposit (the
 * withdrawal less its fee) and links it (POST /transfers/own-wallet-deposit); the box, ticked by
 * default, lets the app link the exchange's next such withdrawals itself while the wallet's
 * read balance covers them. Only the wallet's name and its masked address are shown. */
function OwnWalletPick({ open, onLinked }: { open: OpenTransfer; onLinked: () => void }) {
  const t = useT(inbox);
  const wallets = open.own_wallets ?? [];
  const [choice, setChoice] = useState(wallets.length === 1 ? (wallets[0]?.address_id ?? "") : "");
  const [remember, setRemember] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const name = `own-wallet-${open.leg.id}`;
  const chainName = (chain: string) => (CHAIN as Record<string, string>)[chain] ?? chain;
  const paired = wallets.find((wallet) => wallet.address_id === open.paired_address_id);

  async function book() {
    if (choice === "") return;
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/transfers/own-wallet-deposit", {
          body: { withdrawal_movement_id: open.leg.id, address_id: choice, remember_withdrawal_pair: remember },
        }),
      );
      onLinked();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <fieldset className="stack">
      <legend className="visually-hidden">{t.ownWallet}</legend>
      <WhyNote>
        {paired ? <p className="muted">{t.pairedWaits(open.leg.account_label, paired.account_label)}</p> : null}
        {(open.paired_addresses ?? 0) > 1 ? <p className="muted">{t.pairedMany(open.leg.account_label, open.paired_addresses ?? 0)}</p> : null}
        <p className="muted">{t.walletBooks}</p>
      </WhyNote>
      {wallets.map((wallet) => (
        <label key={wallet.address_id}>
          <input type="radio" name={name} value={wallet.address_id} checked={choice === wallet.address_id} onChange={() => setChoice(wallet.address_id)} />{" "}
          {t.toOwnWallet(wallet.account_label, chainName(wallet.chain), wallet.address_masked)}
        </label>
      ))}
      <label>
        <input type="checkbox" checked={remember} onChange={(event) => setRemember(event.target.checked)} />{" "}
        {t.rememberPair(open.leg.account_label)}
      </label>
      <button type="button" onClick={() => void book()} disabled={busy || choice === ""}>
        {busy ? t.booking : t.bookToWallet}
      </button>
      <Link href={`/accounts/${open.leg.account_id}`}>{t.openAccount}</Link>
      <ErrorNotice error={error} />
    </fieldset>
  );
}

/** D162 amended (7): „Rücküberweisung erkannt“. The credit came back from the debit it names
 * (one is pre-selected; several that fit are listed to pick one, never guessed), and the text
 * says the two together count as nothing. „Als Rücküberweisung verbuchen“ posts both lines
 * (POST /returns), which books them through the person's answer and links them; a debit a
 * person already booked otherwise is re-booked with it. A credit that is no return is answered
 * in the allocation panel: „Keine Rücküberweisung – Zahlung anders zuordnen“ selects it. */
function ReturnBook({ open, onBooked }: { open: OpenReturn; onBooked: () => void }) {
  const t = useT(inbox);
  const [choice, setChoice] = useState(open.candidates.length === 1 ? (open.candidates[0]?.id ?? "") : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const name = `return-${open.leg.id}`;
  const chosen = open.candidates.find((candidate) => candidate.id === choice);

  async function book() {
    if (!chosen) return;
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/returns", { body: { out_transaction_id: chosen.id, in_transaction_id: open.leg.id } }));
      onBooked();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <fieldset className="stack">
      <legend className="visually-hidden">{t.returnedDebit}</legend>
      {open.candidates.length === 1 && chosen ? (
        <p>{t.cameBack(legText(chosen))}</p>
      ) : (
        open.candidates.map((candidate) => (
          <label key={candidate.id}>
            <input type="radio" name={name} value={candidate.id} checked={choice === candidate.id} onChange={() => setChoice(candidate.id)} />{" "}
            {legText(candidate)}
          </label>
        ))
      )}
      <WhyNote>
        <p className="muted">
          {t.returnCancels}
          {chosen?.booked_category && !chosen.booked_as_transfer ? t.returnRebooked(ALLOCATION_CATEGORY[chosen.booked_category]) : ""}
        </p>
      </WhyNote>
      <button type="button" onClick={() => void book()} disabled={busy || !chosen}>
        {busy ? t.booking : t.bookReturn}
      </button>
      <Link href={`/inbox?umsatz=${open.leg.id}`} scroll={false}>
        {t.notReturn}
      </Link>
      <ErrorNotice error={error} />
    </fieldset>
  );
}

/** One proposed private_cost row as the card lists it: label and amount, before „Übernehmen“. */
function privateCostText(row: TaxInputCreate): string {
  const value = row.value as PrivateCostValue;
  const year = row.tax_year != null ? translate(inbox).taxYear(row.tax_year) : "";
  return `${value.label}: ${formatMoney(value.amount)}${year}`;
}

/** D161 path 2: the bill's rows as privately paid costs (tax_input private_cost), recorded as
 * the card proposed them by POST /transactions/{id}/private-costs in one step; a bill whose
 * rows exist already is left as it is (no cost counted twice). */
function PrivateCostApply({ transactionId, onApplied }: { transactionId: string; onApplied: () => void }) {
  const t = useT(inbox);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function apply() {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/transactions/{transaction_id}/private-costs", { params: { path: { transaction_id: transactionId } } }));
      onApplied();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" onClick={() => void apply()} disabled={busy}>
        {busy ? t.applying : t.apply}
      </button>
      <ErrorNotice error={error} />
    </>
  );
}

/** D161 (1) with D143's rule: the bill's privately paid costs count in the year the private
 * line paid them; „In <Jahr> zählen“ moves them (POST /transactions/{id}/private-costs/year).
 * Until then they stay in their year. */
function YearPaidApply({ transactionId, year, onApplied }: { transactionId: string; year: number; onApplied: () => void }) {
  const t = useT(inbox);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function apply() {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/transactions/{transaction_id}/private-costs/year", { params: { path: { transaction_id: transactionId } } }));
      onApplied();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" onClick={() => void apply()} disabled={busy}>
        {busy ? t.moving : t.countIn(year)}
      </button>
      <WhyNote>
        <p className="muted">{t.yearPaid}</p>
      </WhyNote>
      <ErrorNotice error={error} />
    </>
  );
}

/** D161 path 3: the bill of a private line booked as a property cost. The upload is read like
 * any other; then the line's current rows are saved again with the bill on its property-cost
 * row(s), which brings it to path 1 or 2. */
function BillUpload({ transactionId, onAttached }: { transactionId: string; onAttached: () => void }) {
  const t = useT(inbox);
  const [error, setError] = useState<unknown>(null);

  async function attach(documentId: string) {
    setError(null);
    try {
      const path = { params: { path: { transaction_id: transactionId } } };
      const view = await ok(api.GET("/api/transactions/{transaction_id}/allocations", path));
      const allocations = view.allocations.map((row) => ({
        amount: row.amount,
        category: row.category,
        property_id: row.property_id ?? null,
        unit_id: row.unit_id ?? null,
        tenancy_id: row.tenancy_id ?? null,
        loan_id: row.loan_id ?? null,
        service_period_start: row.service_period_start ?? null,
        service_period_end: row.service_period_end ?? null,
        recurring: row.recurring,
        document_id: row.category === "hh_property_cost" && !row.document_id ? documentId : (row.document_id ?? null),
      }));
      await ok(
        api.PUT("/api/transactions/{transaction_id}/allocations", {
          ...path,
          body: {
            allocation_set: { transaction_id: transactionId, allocations, method: "user", confidence: "1" },
            learn_rule: false,
            purpose_pattern: null,
            same_amount_only: false,
            rebook_earlier: false,
            learn_deposit_iban: false,
          },
        }),
      );
      onAttached();
    } catch (caught) {
      setError(caught);
    }
  }

  return (
    <>
      <UploadControl label={t.uploadReceipt} prefill onUploaded={(result) => void attach(result.document.id)} />
      <ErrorNotice error={error} />
    </>
  );
}
