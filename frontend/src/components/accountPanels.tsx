"use client";

// The panels of an account (phase 10 §7.36, D475–D477, mockup 35b frames 7–9 and 30): a bank
// account, a credit card or a depot opens the panel of cards, the statement upload first; an
// exchange opens a short one (its value, the verdict of the comparison with the exchange's own
// balance, the last export, a button to its page). Every figure comes from the rows the page
// loaded: nothing is added up and nothing is read again here.
import type { ReactNode } from "react";

import type { Account, Owner } from "@/api/schemas";
import { ownersText } from "@/components/accountLines";
import { ExchangeVerdict, iconOf, toneOf } from "@/components/accountCards";
import { StatementUpload } from "@/components/accounts";
import { BankSyncCard } from "@/components/bankSync";
import { CardIcon } from "@/components/cardIcon";
import { useDetail, useChildLink } from "@/components/DetailPanel";
import { formatShare } from "@/components/format";
import { Button, Card, CardHead, Chip, LinkRow, PanelBody, PanelHead, RowList, type CardLink } from "@/components/kit";
import { useFormat, useT } from "@/i18n";
import { accountCards } from "@/i18n/accountCards";
import { accounts as catalogue } from "@/i18n/accounts";
import { accountForms } from "@/i18n/accountForms";

import "./accountCards.css";
import { bankFigure, isNegative, isPositive, kindName, unsigned, type Row } from "./accountRows";

/** The panels an account's panel opens on top of itself (frames 12, 15, 28): the Bankabruf card
 * (`abruf`), the owners (`eigner`), the facts (`kontodaten`). Each is keyed by the account's id,
 * a statement (`auszug`) by the import's. */
export function useAccountSubDetails() {
  return {
    sync: useDetail("abruf"),
    owners: useDetail("eigner"),
    data: useDetail("kontodaten"),
    statement: useDetail("auszug"),
  };
}
export type AccountSubDetails = ReturnType<typeof useAccountSubDetails>;

/** The card that holds the statement upload, the first card of the panel and of the page
 * (Luis, 8 Dec 2026). */
export function UploadCard({ account, onImported }: { account: Account; onImported: () => void }) {
  const t = useT(catalogue);
  return (
    <Card variant="top" tone="cs" className="upload-card">
      <CardHead icon={<CardIcon name="upload" />}>{t.panelRead}</CardHead>
      <StatementUpload accountId={account.id} card={account.kind === "credit_card"} depot={account.kind === "depot"} onImported={onImported} />
    </Card>
  );
}

/** „Ansehen“: the ways into the account's lines and statements and its facts. */
export function SeeCard({ account, statementCount }: { account: Account; statementCount: number }) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const base = `/accounts/${account.id}`;
  return (
    <Card variant="top" tone="cfe">
      <CardHead icon={<CardIcon name="list" />}>{c.seeTitle}</CardHead>
      <RowList>
        <LinkRow link={{ href: `${base}?tab=umsaetze` }} label={t.panelLines} sub={t.panelLinesSub} />
        <LinkRow
          link={{ href: `${base}?tab=kontoauszuege` }}
          label={t.panelStatements}
          sub={statementCount > 0 ? t.panelStatementsSub(statementCount) : t.panelNoStatements}
        />
        <LinkRow link={{ href: `${base}?tab=doppelbuchungen` }} label={t.panelDuplicates} sub={t.panelDuplicatesSub} />
        <LinkRow link={{ href: `${base}/edit` }} label={t.panelEdit} sub={t.panelEditSub} />
      </RowList>
    </Card>
  );
}

/** The owners as a card: each owner with their share, „Anteile ändern“ opens the owners panel
 * (frame 28); the to-do „Eigentümer festlegen“ while none is set. */
export function OwnersCard({ account, owners, link }: { account: Account; owners: Owner[]; link: CardLink }) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const forms = useT(accountForms);
  const shares = account.ownership ?? [];
  const nameOf = (ownerId: string) => owners.find((owner) => owner.id === ownerId)?.full_name ?? "?";
  return (
    <Card variant="top" tone="cs">
      <CardHead icon={<CardIcon name="people" />} link={link}>
        {forms.owners}
      </CardHead>
      {account.ownership_missing || shares.length === 0 ? (
        <span className="k-chips">
          <Chip tone="warn">{t.setOwners}</Chip>
        </span>
      ) : (
        <div className="account-owner-lines">
          {shares.map((share) => (
            <div key={share.owner_id} className="account-owner-line">
              <strong>{nameOf(share.owner_id)}</strong>
              <span className="k-one">{c.shareLine(formatShare({ numerator: share.share_numerator, denominator: share.share_denominator }))}</span>
            </div>
          ))}
        </div>
      )}
      <a {...link} className="account-card-action">
        {account.ownership_missing ? t.setOwners : c.changeShares}
      </a>
    </Card>
  );
}

/** What a panel's balance card shows for the account's kind (D471). */
function panelFigure(row: Row, f: ReturnType<typeof useFormat>, empty: string) {
  const { account, parts } = row;
  if (account.kind === "depot" || account.kind === "exchange") return parts ? f.money(parts.value_eur) : empty;
  if (account.kind === "credit_card") return parts ? f.money(unsigned(parts.balance_eur)) : empty;
  const bank = bankFigure(row);
  return bank.value != null ? f.money(bank.value) : empty;
}

/** The balance in a main card, as chips: the kind with the owners (panel only), then the verdict.
 * In the panel it is the head under the title with its eyebrow; on the account page (`page`) a
 * card titled „Kontostand“ (frame 10), the kind's own word for a card or a depot. */
export function BalanceHead({
  row,
  owners,
  kindLabel,
  page = false,
}: {
  row: Row;
  owners: Owner[];
  kindLabel: string;
  page?: boolean;
}) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const f = useFormat();
  const { account, parts } = row;
  const owner = account.ownership_missing ? t.setOwners : ownersText(account.ownership, owners, t);
  const bank = account.kind === "bank_current" || account.kind === "bank_savings" ? bankFigure(row) : null;
  const reconciledDay = bank?.reconciled && bank.day ? f.date(bank.day) : null;
  const owed = account.kind === "credit_card" && parts ? isNegative(parts.balance_eur) : false;
  return (
    <PanelHead
      eyebrow={page ? undefined : c.panelEyebrow(kindLabel)}
      label={page ? (account.kind === "credit_card" ? account.label : c.balanceCardTitle) : undefined}
      icon={page ? <CardIcon name={iconOf(account)} /> : undefined}
      number={panelFigure(row, f, c.noFigure)}
      tone={toneOf(account)}
      chips={
        <>
          {page ? null : (
            <Chip nb>
              {kindName(account, t)} · {owner}
            </Chip>
          )}
          {account.kind === "depot" ? (
            <Chip neutral>{t.depotToday}</Chip>
          ) : account.kind === "credit_card" ? (
            <>
              {parts && !owed && isPositive(parts.balance_eur) ? <Chip tone="up">{t.creditLabel}</Chip> : owed ? <Chip nb>{t.owedLabel}</Chip> : null}
              {parts && isPositive(parts.in_transit_eur) ? <Chip tone="warn">{c.inTransit(f.money(parts.in_transit_eur))}</Chip> : null}
            </>
          ) : account.kind === "exchange" ? (
            <ExchangeVerdict reconciled={row.exchange?.reconciled} />
          ) : (
            <>
              {reconciledDay ? <Chip tone="up">{c.reconciledOn(reconciledDay)}</Chip> : <Chip tone="down">{c.verdictNotReconciled}</Chip>}
              {parts && isPositive(parts.in_transit_eur) ? <Chip tone="warn">{c.inTransit(f.money(parts.in_transit_eur))}</Chip> : null}
            </>
          )}
        </>
      }
    />
  );
}

/** A depot's value in its three parts, each as the net worth counts it (frame 9). */
export function DepotParts({ row }: { row: Row }) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const f = useFormat();
  const { parts } = row;
  if (!parts) return null;
  const items: [string, string][] = [
    [t.partFunds, parts.positions_eur],
    [t.partCash, parts.balance_eur],
    [t.partInTransit, parts.in_transit_eur],
  ];
  return (
    <Card variant="top" tone="cmo">
      <CardHead icon={<CardIcon name="depot" />}>{c.compositionTitle}</CardHead>
      <RowList>
        {items.map(([label, value]) => (
          <div key={label} className="k-row k-two">
            <span className="k-label">
              <span>{label}</span>
            </span>
            <span className="k-fig">{f.money(value)}</span>
          </div>
        ))}
      </RowList>
    </Card>
  );
}

/** A bank account's, credit card's or depot's panel: the upload first, the balance, the
 * composition of a depot, the ways in, the Bankabruf card of a bank account and the owners. */
export function AccountPanelBody({
  row,
  owners,
  subs,
  kindLabel,
  onChanged,
}: {
  row: Row;
  owners: Owner[];
  subs: AccountSubDetails;
  kindLabel: string;
  onChanged: () => void;
}) {
  const t = useT(catalogue);
  const { account } = row;
  const syncLink = useChildLink(subs.sync)(account.id);
  const ownersLink = useChildLink(subs.owners)(account.id);
  const bank = account.kind === "bank_current" || account.kind === "bank_savings";
  return (
    <PanelBody>
      <UploadCard account={account} onImported={onChanged} />
      <BalanceHead row={row} owners={owners} kindLabel={kindLabel} />
      {account.kind === "depot" ? <DepotParts row={row} /> : null}
      <SeeCard account={account} statementCount={row.imports.length} />
      {bank ? <BankSyncCard account={account} onImported={onChanged} summary={syncLink} /> : null}
      <OwnersCard account={account} owners={owners} link={ownersLink} />
      <Button secondary link={{ href: `/accounts/${account.id}` }}>
        {t.panelOpenPage}
      </Button>
    </PanelBody>
  );
}

/** The exchange's short panel (frame 30): its value, the verdict of the comparison, the last
 * export and the button to its page. Everything is read from the row's overview the list
 * loaded; the whole page is one tap away (D476). */
export function ExchangePanelBody({ row, owners, kindLabel }: { row: Row; owners: Owner[]; kindLabel: string }) {
  const c = useT(accountCards);
  const f = useFormat();
  const { account, exchange } = row;
  const reconciled = exchange?.reconciled;
  const imports = [...(exchange?.imports ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const last = imports[0];
  const base = `/accounts/${account.id}`;
  const body: ReactNode =
    reconciled === true ? c.exchangeAgreesText : reconciled === false ? c.exchangeDiffersText : c.exchangeMissingText;
  return (
    <>
      <BalanceHead row={row} owners={owners} kindLabel={kindLabel} />
      <PanelBody>
        <Card variant="top" tone="cs">
          <CardHead icon={<CardIcon name="exchange" />}>{c.exchangeCheckTitle}</CardHead>
          <span className="k-one account-explain">{body}</span>
          {reconciled === null || reconciled === undefined ? (
            <div className="k-btns">
              <Button link={{ href: `${base}?bestand=1` }}>{c.enterHoldings}</Button>
            </div>
          ) : null}
        </Card>
        <Card variant="top" tone="cs">
          <CardHead icon={<CardIcon name="exchange" />}>{c.lastExportTitle}</CardHead>
          <span className="k-one account-explain">
            {last ? c.lastExportLine(f.date(last.created_at.slice(0, 10)), last.rows_total) : c.noExportYet}
          </span>
        </Card>
        <Button secondary link={{ href: base }}>
          {c.openExchangePage}
        </Button>
      </PanelBody>
    </>
  );
}
