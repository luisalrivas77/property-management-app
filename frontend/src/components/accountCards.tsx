"use client";

// Konten's cards (phase 10 §7.36, D470–D474, mockup 35b frames 1–6): the kind's main card and one
// card per account under it. A card is the title, the balance and one short line; no owner chip
// and no source chip (both are in the panel); a chip only for a verdict or a problem
// („abgestimmt“, „nicht abgestimmt“, „Eigentümer festlegen“, an exchange's „stimmt“ / „weicht ab“
// / „Abgleich fehlt“, a wallet's read, „Guthaben“). Every figure is the API's: the kind's total
// from GET /net-worth/overview (`by_account_tab`, the loans' `loan_balances`), an account's from
// its statements, its `today_accounts` parts or its schedule; nothing is added up here.
import type { ReactNode } from "react";

import type { Account } from "@/api/schemas";
import { Card, CardHead, Chip, type CardLink, type Tone } from "@/components/kit";
import { CHAIN } from "@/components/labels";
import { walletChains } from "@/components/wallet";
import { STATE_BADGE } from "@/components/wallet-cards";
import { useFormat, useT } from "@/i18n";
import { accountCards } from "@/i18n/accountCards";
import { wallet } from "@/i18n/wallet";
import { accounts as catalogue } from "@/i18n/accounts";

import {
  activeStates,
  bankFigure,
  isNegative,
  isPositive,
  loanBalance,
  type KindKey,
  type Loaded,
  type LoanRow,
  type Row,
  TAB_OF_KIND,
  unsigned,
} from "./accountRows";
import { CardIcon, type IconName } from "./cardIcon";
import "./accountCards.css";

/** The colour of a kind's cards (the mockup's tones: bank blue, card and rental pink, depot
 * purple, exchange green, wallet teal, loan slate). */
export function toneOf(account: Account): Tone {
  if (account.purpose === "rental") return "ckl";
  switch (account.kind) {
    case "credit_card":
      return "ckl";
    case "depot":
      return "cmo";
    case "exchange":
      return "cs";
    case "wallet":
      return "cre";
    default:
      return "cn";
  }
}

export function iconOf(account: Account): IconName {
  if (account.purpose === "rental" && account.kind !== "wallet" && account.kind !== "exchange") return "rental";
  switch (account.kind) {
    case "credit_card":
      return "card";
    case "depot":
      return "depot";
    case "exchange":
      return "exchange";
    case "wallet":
      return "wallet";
    default:
      return "bank";
  }
}

/** The chips under a card: a verdict or a problem, one row each so a growing amount sits on its
 * own line. */
function ChipRows({ rows }: { rows: ReactNode[] }) {
  return (
    <>
      {rows
        .filter((row) => row != null && row !== false)
        .map((row, index) => (
          <span key={index} className="k-chips">
            {row}
          </span>
        ))}
    </>
  );
}

/** The exchange's verdict as a chip: stimmt, weicht ab, or Abgleich fehlt while no balance of the
 * exchange is typed (D476). */
export function ExchangeVerdict({ reconciled }: { reconciled: boolean | null | undefined }) {
  const t = useT(accountCards);
  if (reconciled === true) return <Chip tone="up">{t.exchangeAgrees}</Chip>;
  if (reconciled === false) return <Chip tone="down">{t.exchangeDiffers}</Chip>;
  return <Chip tone="warn">{t.exchangeMissing}</Chip>;
}

/** One chip per distinct state of a wallet's active addresses, from the wallet page's own
 * verdicts (the same words as there). */
function WalletVerdicts({ row }: { row: Row }) {
  if (!row.state) return null;
  const states = [...new Set(activeStates(row.state).map((status) => status.state))];
  return (
    <>
      {states.map((state) => {
        const badge = STATE_BADGE[state];
        const tone: Tone | undefined = badge.className.includes("danger")
          ? "down"
          : badge.className.includes("warn")
            ? "warn"
            : state === "reconciled"
              ? "up"
              : undefined;
        return (
          <Chip key={state} tone={tone} neutral={tone === undefined}>
            {badge.label}
          </Chip>
        );
      })}
    </>
  );
}

function AccountCard({ row, link }: { row: Row; link: CardLink }) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const w = useT(wallet);
  const f = useFormat();
  const { account, parts } = row;
  const money = (value: string | null | undefined) => (value == null ? c.noFigure : f.money(value));
  const owner = account.ownership_missing ? <Chip tone="warn">{t.setOwners}</Chip> : null;
  const bankLine = [account.provider ?? account.bank, account.iban_masked].filter(Boolean).join(" · ");

  let figure = c.noFigure;
  let one: string | null = null;
  let rows: ReactNode[] = [];
  if (row.addresses !== null) {
    const chains = walletChains(row.addresses)
      .map((chain) => CHAIN[chain])
      .join(", ");
    figure = money(parts?.value_eur);
    one = c.walletSummary(row.addresses.some((address) => address.active) ? w.addressCount(row.addresses.filter((address) => address.active).length) : w.noAddressYet, chains);
    rows = [<WalletVerdicts key="v" row={row} />, owner];
  } else if (account.kind === "exchange") {
    figure = money(parts?.value_eur);
    rows = [<ExchangeVerdict key="v" reconciled={row.exchange?.reconciled} />, owner];
  } else if (account.kind === "depot") {
    figure = money(parts?.value_eur);
    one = bankLine;
    rows = [
      <Chip key="v" neutral>
        {t.depotToday}
      </Chip>,
      owner,
    ];
  } else if (account.kind === "credit_card") {
    const owed = parts ? isNegative(parts.balance_eur) : false;
    figure = parts ? f.money(unsigned(parts.balance_eur)) : c.noFigure;
    one = [account.provider ?? account.bank, account.card_last4 ? t.cardEnds(account.card_last4) : null].filter(Boolean).join(" · ");
    rows = [
      parts && isPositive(parts.in_transit_eur) ? <Chip tone="warn">{c.inTransit(f.money(parts.in_transit_eur))}</Chip> : null,
      parts && !owed && isPositive(parts.balance_eur) ? <Chip tone="up">{t.creditLabel}</Chip> : null,
      owner,
    ];
  } else {
    const bank = bankFigure(row);
    figure = money(bank.value);
    one = bankLine;
    rows = [
      parts && isPositive(parts.in_transit_eur) ? <Chip tone="warn">{c.inTransit(f.money(parts.in_transit_eur))}</Chip> : null,
      bank.reconciled ? <Chip tone="up">{c.verdictReconciled}</Chip> : <Chip tone="down">{c.verdictNotReconciled}</Chip>,
      owner,
    ];
  }

  return (
    <Card variant="top" tone={toneOf(account)} link={link} className="account-card">
      <CardHead icon={<CardIcon name={iconOf(account)} />} more>
        {account.label}
      </CardHead>
      <span className="k-big2 account-figure">{figure}</span>
      {one ? <span className="k-one">{one}</span> : null}
      <ChipRows rows={rows} />
    </Card>
  );
}

function LoanCard({ row, link }: { row: LoanRow; link: CardLink }) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const f = useFormat();
  const balance = loanBalance(row, t, f);
  return (
    <Card variant="top" tone="cfe" link={link} className="account-card">
      <CardHead icon={<CardIcon name="loan" />} more>
        {row.loan.lender}
      </CardHead>
      <span className="k-big2 account-figure">{balance.value}</span>
      <span className="k-one">{c.loanLine(row.loan.contract_number ?? null, balance.sub)}</span>
    </Card>
  );
}

/** The kind's total as GET /net-worth/overview states it today (`by_account_tab`, the loans'
 * `loan_balances`), the count under it, and what is on its way on its own line. The cards' tab
 * shows what is owed instead (`today_tabs`' balance without the money on its way, §7.13 (a)):
 * their net worth figure is 0 once a payment on its way meets the debt, which read as nothing
 * owed. Money sent to a bank account after its newest statement (phase 6 D292 (3)) is in the
 * total but on no card's balance, so it is named here. */
export function KindMainCard({
  kind,
  rows,
  loans,
  today,
  tabs,
  label,
}: {
  kind: KindKey;
  rows: Row[];
  loans: LoanRow[];
  today: Loaded["today"];
  tabs: Loaded["tabs"];
  label: string;
}) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const f = useFormat();
  const tab = TAB_OF_KIND[kind];
  const count = kind === "darlehen" ? t.loanCount(loans.length) : t.accountCount(rows.length);
  const card = tab === "card" ? tabs[tab] : undefined;
  const transit = card ? card.in_transit_eur : kind === "bank" ? tabs.bank?.in_transit_eur : undefined;
  const value = card ? unsigned(card.balance_eur) : tab === null ? today.loan_balances : today.by_account_tab?.[tab];
  const owed = card ? isNegative(card.balance_eur) : false;
  const counted = card ? (owed ? c.cardCountOwed(count) : c.cardCountCredit(count)) : t.countToday(count);
  const icon: IconName = kind === "karte" ? "card" : kind === "depot" ? "depot" : kind === "boerse" ? "exchange" : kind === "wallet" ? "wallet" : kind === "darlehen" ? "loan" : "bank";
  return (
    <Card variant="top" tone="accent" className="kind-main">
      <CardHead icon={<CardIcon name={icon} />}>{label}</CardHead>
      <span className="k-xl kind-total">{value != null ? f.money(value) : c.noFigure}</span>
      <ChipRows
        rows={[
          <Chip key="n" nb>
            {counted}
          </Chip>,
          transit && isPositive(transit) ? (
            <Chip key="t" tone="warn">
              {card ? c.inTransit(f.money(transit)) : c.ofWhichInTransit(f.money(transit))}
            </Chip>
          ) : null,
        ]}
      />
    </Card>
  );
}

export function AccountCards({
  members,
  loans,
  isLoans,
  panelLink,
}: {
  members: Row[];
  loans: LoanRow[];
  isLoans: boolean;
  /** An account's link: a panel's hash for a bank, card, depot or exchange, its page for a
   * wallet (D474). */
  panelLink: (row: Row) => CardLink;
}) {
  return (
    <div className="account-cards">
      {isLoans
        ? loans.map((row) => <LoanCard key={row.loan.id} row={row} link={{ href: `/loans/${row.loan.id}` }} />)
        : members.map((row) => <AccountCard key={row.account.id} row={row} link={panelLink(row)} />)}
    </div>
  );
}
