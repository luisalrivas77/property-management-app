// What Konten's cards and panels read per account (phase 10 §7.36; before it the Konten page,
// §7.13 (a)): one row per account with the reads its kind needs, and the small decisions about
// what a card shows. Display only: every euro figure is the API's, never summed here
// (principle 1). The sign tests only decide a word („offen“ or „Guthaben“) and drop a sign.
import { api, ok } from "@/api/client";
import type {
  Account,
  AccountParts,
  AccountTab,
  ExchangeOverview,
  Loan,
  LoanSchedule,
  StatementImport,
  WalletAddress,
  WalletState,
} from "@/api/schemas";
import type { Formatter } from "@/i18n";
import { accounts } from "@/i18n/accounts";

import { todayIso } from "./format";

type Messages = (typeof accounts)["de"];

/** `addresses` and `state` are set on a wallet's row only (its masked addresses from GET
 * /wallets/{id}, each address's verdict from GET /wallets/{id}/state); `exchange` on an
 * exchange's (GET /accounts/{id}/exchange); `parts` is the account's share of today's net
 * worth (GET /net-worth/overview `today_accounts`), null when it has no line there. */
export type Row = {
  account: Account;
  imports: StatementImport[];
  addresses: WalletAddress[] | null;
  state: WalletState | null;
  exchange: ExchangeOverview | null;
  parts: AccountParts | null;
};
export type LoanRow = { loan: Loan; schedule: LoanSchedule };

export type KindKey = "bank" | "karte" | "depot" | "boerse" | "wallet" | "darlehen";
export const KINDS: { key: KindKey; label: keyof Messages; kinds: Account["kind"][] }[] = [
  { key: "bank", label: "kindBank", kinds: ["bank_current", "bank_savings"] },
  { key: "karte", label: "kindCard", kinds: ["credit_card"] },
  { key: "depot", label: "kindDepot", kinds: ["depot"] },
  { key: "boerse", label: "kindExchange", kinds: ["exchange"] },
  { key: "wallet", label: "kindWallet", kinds: ["wallet"] },
  { key: "darlehen", label: "kindLoan", kinds: [] },
];

/** The tab's key in the net worth's `by_account_tab`; the loans read `loan_balances`. */
export const TAB_OF_KIND: Record<KindKey, AccountTab | null> = {
  bank: "bank",
  karte: "card",
  depot: "depot",
  boerse: "exchange",
  wallet: "wallet",
  darlehen: null,
};

/** A wallet has no statement imports: its row reads its addresses instead; an exchange its
 * page's overview, whose `reconciled` the row shows. */
async function loadRow(account: Account, parts: AccountParts | null): Promise<Row> {
  const params = { params: { path: { account_id: account.id } } };
  if (account.kind === "wallet") {
    const [page, state] = await Promise.all([
      ok(api.GET("/api/wallets/{account_id}", params)),
      ok(api.GET("/api/wallets/{account_id}/state", params)),
    ]);
    return { account, imports: [], addresses: page.addresses, state, exchange: null, parts };
  }
  if (account.kind === "exchange") {
    const exchange = await ok(api.GET("/api/accounts/{account_id}/exchange", params));
    return { account, imports: [], addresses: null, state: null, exchange, parts };
  }
  const imports = await ok(api.GET("/api/accounts/{account_id}/imports", params));
  return { account, imports, addresses: null, state: null, exchange: null, parts };
}

export async function loadAccounts() {
  const [accountList, owners, properties, netWorth] = await Promise.all([
    ok(api.GET("/api/accounts")),
    ok(api.GET("/api/owners")),
    ok(api.GET("/api/properties")),
    ok(api.GET("/api/net-worth/overview")),
  ]);
  // No workspace-wide loan list exists; the loans are read per property, as on Übersicht.
  const loans = (
    await Promise.all(
      properties.map((property) =>
        ok(api.GET("/api/properties/{property_id}/loans", { params: { path: { property_id: property.id } } })),
      ),
    )
  ).flat();
  const [rows, loanRows] = await Promise.all([
    Promise.all(accountList.map((account) => loadRow(account, netWorth.today_accounts?.[account.id] ?? null))),
    Promise.all(
      loans.map(
        async (loan): Promise<LoanRow> => ({
          loan,
          schedule: await ok(api.GET("/api/loans/{loan_id}/schedule", { params: { path: { loan_id: loan.id } } })),
        }),
      ),
    ),
  ]);
  return { rows, owners, loanRows, today: netWorth.today, tabs: netWorth.today_tabs ?? {} };
}

export type Loaded = Awaited<ReturnType<typeof loadAccounts>>;

/** Sign tests and the sign dropped on the server's decimal strings; display only, no sum. */
export function isNegative(value: string): boolean {
  return value.startsWith("-") && !/^-0*\.?0*$/.test(value);
}
export function isPositive(value: string): boolean {
  return !value.startsWith("-") && !/^0*\.?0*$/.test(value);
}
export function unsigned(value: string): string {
  return value.startsWith("-") ? value.slice(1) : value;
}

export function activeStates(state: WalletState) {
  return (state.statuses ?? []).filter((status) => status.state !== "retired");
}

/** The newest reconciled import's closing balance as stored (declared, which reconciliation
 * found equal to the computed one), on its last booking day; undefined without one. */
export function newestReconciled(imports: StatementImport[]) {
  return imports
    .filter((imp) => imp.status === "reconciled" && imp.last_booking_on != null)
    .sort((a, b) => (b.last_booking_on ?? "").localeCompare(a.last_booking_on ?? ""))[0];
}

/** The figure a bank account's card shows (D471): its newest reconciled statement's closing
 * balance; without one the balance the net worth counts for it (`parts`), so a card never has
 * a verdict without a figure. */
export function bankFigure(row: Row): { value: string | null; day: string | null; reconciled: boolean } {
  const reconciled = newestReconciled(row.imports);
  const closing = reconciled ? (reconciled.declared_closing ?? reconciled.computed_closing) : null;
  if (reconciled && closing != null) return { value: closing, day: reconciled.last_booking_on ?? null, reconciled: true };
  return { value: row.parts?.balance_eur ?? null, day: null, reconciled: false };
}

/** A loan's balance after the last instalment due by today, read from the schedule as the API
 * computed it; before the first instalment the amount lent. */
export function loanBalance(row: LoanRow, t: Messages, f: Formatter): { value: string; sub: string } {
  const today = todayIso();
  const due = row.schedule.entries.filter((entry) => entry.due_on <= today);
  const last = due[due.length - 1];
  return last
    ? { value: f.money(last.closing_balance), sub: t.afterInstalment(f.date(last.due_on)) }
    : { value: f.money(row.loan.terms.principal), sub: t.noInstalmentYet };
}

export function kindName(account: Account, t: Messages): string {
  switch (account.kind) {
    case "bank_current":
      return t.kindOneBank;
    case "bank_savings":
      return t.kindOneSavings;
    case "credit_card":
      return t.kindOneCard;
    case "depot":
      return t.kindOneDepot;
    case "exchange":
      return t.kindOneExchange;
    default:
      return t.kindOneWallet;
  }
}

/** The kind (the chip's key) a stored account belongs to. */
export function kindKeyOf(account: Account): KindKey {
  return KINDS.find((kind) => kind.kinds.includes(account.kind))?.key ?? "bank";
}
