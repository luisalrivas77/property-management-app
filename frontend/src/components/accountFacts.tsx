"use client";

// The facts of an account (phase 10 §7.36, mockup 35b frame 12): what „Kontodaten“ lists, by
// the account's kind, as the page showed them before, and the panel that holds them with the
// note on private accounts and „Bearbeiten“.
import Link from "next/link";
import { useState } from "react";

import { api, ok } from "@/api/client";
import { ErrorNotice } from "@/lib/ErrorNotice";

import type { Account } from "@/api/schemas";
import { ACCOUNT_KIND, ACCOUNT_PURPOSE } from "@/components/labels";
import { Button, Card, CardHead, PanelBody, PanelHead, RowList } from "@/components/kit";
import { CardIcon } from "@/components/cardIcon";
import { useFormat, useT, type Formatter } from "@/i18n";
import { accountCards } from "@/i18n/accountCards";
import { accountForms } from "@/i18n/accountForms";

type Forms = (typeof accountForms)["de"];

/** The facts as label and value pairs: a bank account its bank, IBAN, opening balance, kind and
 * purpose; a card its bank, digits, customer number, payment IBAN, opening balance and kind; an
 * exchange or a wallet its provider and kind. */
export function factRows(account: Account, t: Forms, f: Formatter): [string, string][] {
  if (account.kind === "exchange") {
    return [
      [t.factExchange, account.provider ?? account.bank],
      [t.factKind, ACCOUNT_KIND[account.kind]],
    ];
  }
  if (account.kind === "wallet") {
    return [
      [t.factProvider, account.provider ?? account.bank],
      [t.factKind, ACCOUNT_KIND[account.kind]],
    ];
  }
  if (account.kind === "credit_card") {
    return [
      [t.factBank, account.provider ?? account.bank],
      [t.factCard, account.card_last4 ? t.cardEndsIn(account.card_last4) : t.comesWithFirstStatement],
      [t.factCustomerNumber, account.external_ref_masked ?? t.comesWithFirstStatement],
      [t.factPaymentIban, account.payment_iban_masked ?? "–"],
      [t.factOpening, t.openingOnDay(f.money(account.opening_balance), f.date(account.opening_balance_on))],
      [t.factKind, ACCOUNT_KIND[account.kind]],
    ];
  }
  return [
    [t.factBank, account.provider ?? account.bank],
    [t.factIban, account.iban_masked ?? "–"],
    [t.factOpening, t.openingOnDay(f.money(account.opening_balance), f.date(account.opening_balance_on))],
    [t.factKind, ACCOUNT_KIND[account.kind]],
    [t.factPurpose, ACCOUNT_PURPOSE[account.purpose]],
  ];
}

/** The one line of the „Kontodaten“ card: bank, masked IBAN or card digits, kind. */
export function factsLine(account: Account, t: Forms): string {
  const parts =
    account.kind === "credit_card"
      ? [account.provider ?? account.bank, account.card_last4 ? t.cardEndsIn(account.card_last4) : null]
      : [account.provider ?? account.bank, account.iban_masked];
  return [...parts, ACCOUNT_KIND[account.kind]].filter(Boolean).join(" · ");
}

/** The card on the account page that opens the facts panel (the head is its link). */
export function FactsCard({ account, link }: { account: Account; link: { href: string } }) {
  const t = useT(accountForms);
  const c = useT(accountCards);
  return (
    <Card variant="top" tone="cfe">
      <CardHead icon={<CardIcon name="file" />} link={link}>
        {account.kind === "credit_card" ? c.cardFactsTitle : account.kind === "depot" ? c.depotFactsTitle : c.dataCardTitle}
      </CardHead>
      <span className="k-one">{factsLine(account, t)}</span>
    </Card>
  );
}

/** The facts panel (frame 12): every fact as a row, the note on a private account, „Bearbeiten“.
 * Phase 10 §7.42 (D593): an IBAN learned from a transfer's tick says so, with „Gelernte IBAN
 * vergessen“. */
export function FactsPanelBody({ account, onChanged }: { account: Account; onChanged?: () => void }) {
  const t = useT(accountForms);
  const c = useT(accountCards);
  const f = useFormat();
  const crypto = account.kind === "exchange" || account.kind === "wallet";
  return (
    <>
      <PanelHead eyebrow={account.label} />
      <PanelBody>
        <Card variant="top" tone="cfe">
          <CardHead icon={<CardIcon name="file" />}>{c.dataCardTitle}</CardHead>
          <RowList>
            {factRows(account, t, f).map(([label, value]) => (
              <div key={label} className="k-row k-two">
                <span className="k-label">
                  <span>{label}</span>
                </span>
                <span className="k-fig">{value}</span>
              </div>
            ))}
          </RowList>
          {account.iban_learned ? <ForgetLearnedIban account={account} onForgotten={onChanged} /> : null}
          {(account.extra_ibans ?? []).map((extra) => (
            <ExtraIbanRow key={extra.id} account={account} extra={extra} onForgotten={onChanged} />
          ))}
        </Card>
        {account.purpose === "private" && !crypto ? <p className="account-private-note">{t.privateNote}</p> : null}
        <Button secondary link={{ href: `/accounts/${account.id}/edit` }}>
          {c.dataEdit}
        </Button>
      </PanelBody>
    </>
  );
}

/** D593: one line that the IBAN came from a transfer's tick, and the button that forgets it
 * (POST /accounts/{id}/learned-iban/forget); the account then holds none, as before. */
function ForgetLearnedIban({ account, onForgotten }: { account: Account; onForgotten?: () => void }) {
  const c = useT(accountCards);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function forget() {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/accounts/{account_id}/learned-iban/forget", { params: { path: { account_id: account.id } } }));
      onForgotten?.();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="stack">
      <span className="k-one">{c.ibanLearned}</span>
      <Button secondary onClick={() => void forget()} disabled={busy}>
        {busy ? c.ibanForgetting : c.ibanForget}
      </Button>
      <ErrorNotice error={error} />
    </div>
  );
}

/** Phase 10 §7.47 2 (D635): an extra (clearing) IBAN the transfer tick taught a depot, with
 * „Vergessen“ (POST /accounts/{id}/extra-ibans/{extra_id}/forget). */
function ExtraIbanRow({
  account,
  extra,
  onForgotten,
}: {
  account: Account;
  extra: { id: string; iban_masked: string };
  onForgotten?: () => void;
}) {
  const c = useT(accountCards);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function forget() {
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/accounts/{account_id}/extra-ibans/{extra_id}/forget", {
          params: { path: { account_id: account.id, extra_id: extra.id } },
        }),
      );
      onForgotten?.();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="stack" data-testid="extra-iban">
      <div className="k-row k-two">
        <span className="k-label">
          <span>{c.extraIban}</span>
        </span>
        <span className="k-fig">{extra.iban_masked}</span>
      </div>
      <Button secondary onClick={() => void forget()} disabled={busy}>
        {busy ? c.ibanForgetting : c.extraIbanForget}
      </Button>
      <ErrorNotice error={error} />
    </div>
  );
}

/** Kept for a plain link to the edit page. */
export function EditLink({ id, children }: { id: string; children: string }) {
  return (
    <Link href={`/accounts/${id}/edit`} className="button-link secondary">
      {children}
    </Link>
  );
}
