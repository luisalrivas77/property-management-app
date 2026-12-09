"use client";

// Konto (phase-2.md §7; as cards since phase 10 §7.36, D475–D478, mockup 35b frames 10–18): the
// account's name and „‹ Konten“, then tabs as ?tab=… links. Kontoauszüge (the upload first, the
// balance, the facts as one card, the owners, the Bankabruf card, a waiting-duplicates notice and
// „Importierte Kontoauszüge“ as one card whose rows open the statement's panel), Umsätze (the
// month card and the bookings as cards, components/accountLines.tsx) and mögliche
// Doppelbuchungen (the same payment imported in two formats, D22; a card per pair). The facts,
// the owners, the Bankabruf card and a statement open as panels on top of the page (hash kinds
// `kontodaten`, `eigner`, `abruf`, `auszug`). Since phase 6 (D156) a private account imports like
// the rental one; its owners (D157) are a card with the to-do „Eigentümer festlegen“ while none
// is set. Any bank account can fetch over FinTS (phase-5.md §11): its card is the summary, its
// panel the whole connection; a run that imports reloads the imports below. A credit card
// (D176) takes its monthly PDF statements instead, shows its card's last four digits and masked
// customer number, and offers the payment IBAN its latest statement prints for confirmation (the
// card „Zahlungs-IBAN bestätigen“, principle 3). An exchange account (phase 6 step 5a, D166,
// D178) has no statements or bank lines: its page is the export upload, its to-dos, the coins
// it holds, the imports with „Bestand laut Börse eingeben“ and the movements with their answers
// (components/exchange.tsx). A wallet (phase 7 step 1, §4) has none either: its page is its
// addresses, masked, with „Adresse hinzufügen“, „kopieren“ and „Adresse stilllegen“
// (components/wallet.tsx).
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import type { Account, Owner } from "@/api/schemas";
import { AccountLinesView } from "@/components/accountLines";
import { BalanceHead, DepotParts, OwnersCard, UploadCard, useAccountSubDetails } from "@/components/accountPanels";
import type { Row } from "@/components/accountRows";
import { kindName } from "@/components/accountRows";
import { openDuplicateCount } from "@/components/accounts";
import { BankSyncCard } from "@/components/bankSync";
import { CardIcon } from "@/components/cardIcon";
import { DetailLayout, DetailPanel, useChildLink } from "@/components/DetailPanel";
import { ExchangePage, WalletPage } from "@/components/cryptoPages";
import { FactsCard, FactsPanelBody } from "@/components/accountFacts";
import { Button, Card, CardHead } from "@/components/kit";
import { DuplicateCards, DuplicatesNotice, StatementPanelBody, StatementsCard } from "@/components/statementCards";
import { Loading, TabBar, type Tab } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useT } from "@/i18n";
import { accountCards } from "@/i18n/accountCards";
import { accounts as accountsText } from "@/i18n/accounts";
import { accountForms } from "@/i18n/accountForms";
import { common } from "@/i18n/common";
import { shared } from "@/i18n/shared";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { AccountOwnership } from "./AccountOwnership";

import "@/components/accountScreens.css";

type TabKey = "kontoauszuege" | "umsaetze" | "doppelbuchungen";

function isTab(value: string | null): value is TabKey {
  return value === "kontoauszuege" || value === "umsaetze" || value === "doppelbuchungen";
}

export default function AccountPage() {
  const c = useT(common);
  return (
    <Suspense fallback={<p className="muted">{c.loading}</p>}>
      <AccountDetail />
    </Suspense>
  );
}

/** What the Kontoauszüge and Doppelbuchungen tabs show: the imports, every line of the account
 * (to show the two lines of a possible duplicate), the possible duplicates, and the vault's
 * documents (the file name of each import). */
async function loadStatements(accountId: string) {
  const path = { params: { path: { account_id: accountId } } };
  const [imports, transactions, duplicates, documents] = await Promise.all([
    ok(api.GET("/api/accounts/{account_id}/imports", path)),
    ok(api.GET("/api/accounts/{account_id}/transactions", path)),
    ok(api.GET("/api/possible-duplicates")),
    ok(api.GET("/api/documents")),
  ]);
  return {
    imports,
    importById: new Map(imports.map((imp) => [imp.id, imp])),
    transactionById: new Map(transactions.map((line) => [line.id, line])),
    duplicates,
    documentById: new Map(documents.map((document) => [document.id, document])),
  };
}

/** The account's share of today's net worth (the balance card's parts) and the owners the cards
 * name; the same answers the list reads (GET /net-worth/overview is a kept answer). */
async function loadBalanceSources() {
  const [owners, netWorth] = await Promise.all([ok(api.GET("/api/owners")), ok(api.GET("/api/net-worth/overview"))]);
  return { owners, accounts: netWorth.today_accounts ?? {} };
}

function AccountDetail() {
  const { id } = useParams<{ id: string }>();
  const t = useT(accountForms);
  const search = useSearchParams();
  const requested = search.get("tab");
  const tab: TabKey = isTab(requested) ? requested : "kontoauszuege";
  const loadAccount = useCallback(() => ok(api.GET("/api/accounts/{account_id}", { params: { path: { account_id: id } } })), [id]);
  const account = useLoad(loadAccount);
  const sources = useLoad(loadBalanceSources);
  // D176 (4): how many learned rules on the payment IBAN its confirmation switched off.
  const [rulesDisabled, setRulesDisabled] = useState(0);
  const load = useCallback(() => loadStatements(id), [id]);
  const statements = useLoad(load);
  const openCount = statements.data ? openDuplicateCount(statements.data.duplicates, statements.data.transactionById) : 0;

  const tabs: Tab<TabKey>[] = [
    { key: "umsaetze", label: t.tabLines },
    { key: "kontoauszuege", label: t.tabStatements },
    { key: "doppelbuchungen", label: openCount > 0 ? t.tabDuplicatesCount(openCount) : t.tabDuplicates },
  ];

  return (
    <section>
      <Loading state={account}>
        {(data) =>
          tab === "umsaetze" && data.kind !== "exchange" && data.kind !== "wallet" ? (
            // Konten › Umsätze (phase 10 D269, frame 11): the month card and the bookings.
            <AccountLinesView account={data} tabs={<TabBar className="account-tabs" tabs={tabs} current={tab} href={(key) => `/accounts/${id}?tab=${key}`} />} />
          ) : data.kind === "exchange" ? (
            <ExchangePage account={data} owners={sources.data?.owners ?? []} parts={sources.data?.accounts[data.id] ?? null} onReload={account.reload} />
          ) : data.kind === "wallet" ? (
            <WalletPage account={data} owners={sources.data?.owners ?? []} parts={sources.data?.accounts[data.id] ?? null} onReload={account.reload} />
          ) : (
            <AccountOverview
              account={data}
              owners={sources.data?.owners ?? []}
              parts={sources.data?.accounts[data.id] ?? null}
              tab={tab}
              tabs={tabs}
              statements={statements}
              openCount={openCount}
              rulesDisabled={rulesDisabled}
              onReload={account.reload}
              onRulesDisabled={(disabled) => {
                setRulesDisabled(disabled);
                account.reload();
              }}
            />
          )
        }
      </Loading>
    </section>
  );
}

type Statements = ReturnType<typeof useLoad<Awaited<ReturnType<typeof loadStatements>>>>;

function AccountOverview({
  account: data,
  owners,
  parts,
  tab,
  tabs,
  statements,
  openCount,
  rulesDisabled,
  onReload,
  onRulesDisabled,
}: {
  account: Account;
  owners: Owner[];
  parts: Row["parts"];
  tab: TabKey;
  tabs: Tab<TabKey>[];
  statements: Statements;
  openCount: number;
  rulesDisabled: number;
  onReload: () => void;
  onRulesDisabled: (rulesDisabled: number) => void;
}) {
  const t = useT(accountForms);
  const c = useT(accountCards);
  const a = useT(accountsText);
  const subs = useAccountSubDetails();
  const factsLink = useChildLink(subs.data)(data.id);
  const ownersLink = useChildLink(subs.owners)(data.id);
  const syncLink = useChildLink(subs.sync)(data.id);
  const id = data.id;
  const crypto = data.kind === "exchange" || data.kind === "wallet";
  const bank = data.kind === "bank_current" || data.kind === "bank_savings";
  const row: Row = { account: data, imports: statements.data?.imports ?? [], addresses: null, state: null, exchange: null, parts };

  const selectedImport = statements.data?.importById.get(subs.statement.id ?? "");
  const panel =
    subs.sync.id === id && bank ? (
      <DetailPanel title={c.syncTitle} backLabel={data.label} onClose={subs.sync.close}>
        <BankSyncCard account={data} onImported={statements.reload} />
      </DetailPanel>
    ) : subs.owners.id === id ? (
      <DetailPanel title={c.ownersPanelTitle} backLabel={data.label} onClose={subs.owners.close}>
        <AccountOwnership account={data} onSaved={onReload} />
      </DetailPanel>
    ) : subs.data.id === id ? (
      <DetailPanel title={c.dataPanelTitle} backLabel={data.label} onClose={subs.data.close}>
        <FactsPanelBody account={data} onChanged={onReload} />
      </DetailPanel>
    ) : selectedImport && statements.data ? (
      <DetailPanel title={c.statementPanelTitle} backLabel={data.label} onClose={subs.statement.close}>
        <StatementPanelBody
          statementImport={selectedImport}
          imports={statements.data.imports}
          document={statements.data.documentById.get(selectedImport.document_id)}
          accountId={id}
          onChanged={statements.reload}
        />
      </DetailPanel>
    ) : null;

  return (
    <DetailLayout panel={panel}>
      <div className="lines-head">
        <div className="page-head">
          <h1>{data.label}</h1>
        </div>
        <div className="lines-back-row">
          <Link href="/accounts" className="lines-back">
            ‹ {t.breadcrumbAccounts}
          </Link>
        </div>
      </div>
      {crypto ? null : <TabBar className="account-tabs" tabs={tabs} current={tab} href={(key) => `/accounts/${id}?tab=${key}`} />}
      <div className="k-stack account-page">
        {tab === "kontoauszuege" && !crypto ? (
          <UploadCard
            account={data}
            onImported={() => {
              statements.reload();
              if (data.kind === "credit_card" || data.kind === "depot") onReload();
            }}
          />
        ) : null}
        {crypto ? null : tab === "kontoauszuege" ? <BalanceHead row={row} owners={owners} kindLabel={kindName(data, a)} page /> : null}
        {tab === "kontoauszuege" && data.kind === "depot" ? <DepotParts row={row} /> : null}
        {data.kind === "credit_card" ? <PaymentIbanCard account={data} onSaved={onRulesDisabled} /> : null}
        {data.kind === "depot" ? <DepotIbanCard account={data} onSaved={onRulesDisabled} /> : null}
        {rulesDisabled > 0 ? (
          <div className="notice notice-warn">
            <p>
              {t.rulesOff(rulesDisabled)}
              {data.kind === "depot" ? t.rulesOffDepot : t.rulesOffCard}
            </p>
          </div>
        ) : null}
        {tab === "kontoauszuege" || crypto ? <FactsCard account={data} link={factsLink} /> : null}
        {tab === "kontoauszuege" || crypto ? <OwnersCard account={data} owners={owners} link={ownersLink} /> : null}
        {crypto ? null : tab === "kontoauszuege" ? (
          <>
            {/* Any bank account can fetch over FinTS; a private one only after its history is imported (D163, D173). */}
            {bank ? <BankSyncCard account={data} onImported={statements.reload} summary={syncLink} /> : null}
            {openCount > 0 ? <DuplicatesNotice count={openCount} href={`/accounts/${id}?tab=doppelbuchungen`} /> : null}
            <Loading state={statements}>
              {(loaded) => <StatementsCard imports={loaded.imports} documents={loaded.documentById} link={subs.statement.linkProps} />}
            </Loading>
          </>
        ) : null}
        {tab === "doppelbuchungen" && !crypto ? (
          <Loading state={statements}>
            {(loaded) => (
              <DuplicateCards
                duplicates={loaded.duplicates}
                transactions={loaded.transactionById}
                imports={loaded.importById}
                onDecided={statements.reload}
              />
            )}
          </Loading>
        ) : null}
      </div>
    </DetailLayout>
  );
}

/** Phase 6 step 4 (D156 amended): the IBAN the latest cash statement of a depot prints, masked,
 * until a person confirms it. Confirming reads it again from that statement (never from this
 * page); a transfer from an own bank account to that IBAN is then linked as a transfer (D162). */
function DepotIbanCard({ account, onSaved }: { account: Account; onSaved: (rulesDisabled: number) => void }) {
  const t = useT(accountForms);
  const s = useT(shared);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const proposal = account.iban_proposal;
  if (!proposal) return null;

  async function confirm() {
    if (!proposal) return;
    setBusy(true);
    setError(null);
    try {
      const result = await ok(
        api.POST("/api/accounts/{account_id}/iban", {
          params: { path: { account_id: account.id } },
          body: { import_id: proposal.import_id },
        }),
      );
      onSaved(result.rules_disabled);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card variant="top" tone="warn">
      <CardHead icon={<CardIcon name="shield" />}>{t.depotIbanTitle}</CardHead>
      <span className="k-one account-explain">
        {t.depotIbanBefore}
        <strong>{proposal.iban_masked}</strong>
        {t.depotIbanAfter}
        {account.iban_masked ? t.confirmedSoFar(account.iban_masked) : t.depotIbanExplain}
      </span>
      <div className="k-btns">
        <Button onClick={() => void confirm()} disabled={busy}>
          {busy ? s.saving : t.confirmIban}
        </Button>
      </div>
      <ErrorNotice error={error} />
    </Card>
  );
}

/** D176 (4): the IBAN the latest card statement prints for payments to the card, masked, until a
 * person confirms it. Confirming reads it again from that statement (never from this page) and
 * switches off the learned rules on that IBAN; onSaved gets how many. */
function PaymentIbanCard({ account, onSaved }: { account: Account; onSaved: (rulesDisabled: number) => void }) {
  const t = useT(accountForms);
  const s = useT(shared);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const proposal = account.payment_iban_proposal;
  if (!proposal) return null;

  async function confirm() {
    if (!proposal) return;
    setBusy(true);
    setError(null);
    try {
      const result = await ok(
        api.POST("/api/accounts/{account_id}/payment-iban", {
          params: { path: { account_id: account.id } },
          body: { import_id: proposal.import_id },
        }),
      );
      onSaved(result.rules_disabled);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card variant="top" tone="warn">
      <CardHead icon={<CardIcon name="shield" />}>{t.paymentIbanTitle}</CardHead>
      <span className="k-one account-explain">
        {t.paymentIbanBefore}
        <strong>{proposal.payment_iban_masked}</strong>
        {t.paymentIbanAfter}
        {account.payment_iban_masked ? t.confirmedSoFar(account.payment_iban_masked) : t.paymentIbanExplain}
      </span>
      <div className="k-btns">
        <Button onClick={() => void confirm()} disabled={busy}>
          {busy ? s.saving : t.confirmPaymentIban}
        </Button>
      </div>
      <ErrorNotice error={error} />
    </Card>
  );
}
