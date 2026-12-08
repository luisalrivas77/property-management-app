"use client";

// Konten (phase 10 §7.36, mockup 35b; before it D279, mockup 21 and phase-6.md §4.3): one kind of
// account at a time. Chips at the top, one per kind the household holds, each with its count
// (Bank, Kreditkarten, Depots, Börsen, Wallets, Darlehen); Bank first and the default; the kind
// is in the URL (`/accounts?art=bank|karte|depot|boerse|wallet|darlehen`). Under them the
// kind's main card (its total as the net worth computes it today, the count, and what is on its
// way) and one card per account (components/accountCards.tsx): its balance and one line, a chip
// only for a verdict or a problem. A bank account, a credit card or a depot opens the detail
// panel (D267) with the statement upload first; an exchange opens a short panel with the verdict
// of the comparison with its own balance; a wallet and a loan go straight to their page, no
// panel (Luis, 8 Dec 2026). A panel link left in the URL for a wallet or a loan leads on to its
// page, so an old link opens nothing blank. The Bankabruf card and the owners open panels of
// their own on top of the account's.
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";

import { AccountOwnership } from "@/app/(app)/accounts/[id]/AccountOwnership";
import { AccountCards, KindMainCard } from "@/components/accountCards";
import { AccountPanelBody, ExchangePanelBody, useAccountSubDetails } from "@/components/accountPanels";
import { KINDS, kindKeyOf, kindName, loadAccounts, type Loaded } from "@/components/accountRows";
import { BankSyncCard } from "@/components/bankSync";
import { DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { accountCards } from "@/i18n/accountCards";
import { accounts as catalogue } from "@/i18n/accounts";

import "@/components/accountScreens.css";

export default function AccountsPage() {
  return (
    <Suspense>
      <Accounts />
    </Suspense>
  );
}

function Accounts() {
  const t = useT(catalogue);
  const loaded = useLoad(loadAccounts);
  return (
    <section>
      <div className="page-head">
        <h1>{t.title}</h1>
        <span className="spacer" />
        <Link href="/accounts/new" className="button-link">
          {t.newAccount}
        </Link>
      </div>
      <Loading state={loaded}>
        {(data) =>
          data.rows.length === 0 && data.loanRows.length === 0 ? (
            <p className="muted">{t.noAccounts}</p>
          ) : (
            <AccountKinds data={data} onChanged={loaded.reload} />
          )
        }
      </Loading>
    </section>
  );
}

function AccountKinds({ data, onChanged }: { data: Loaded; onChanged: () => void }) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const f = useFormat();
  const router = useRouter();
  const search = useSearchParams();
  const detail = useDetail("konto");
  const subs = useAccountSubDetails();
  const { rows, owners, loanRows, today, tabs } = data;

  const count = (key: (typeof KINDS)[number]["key"]) =>
    key === "darlehen" ? loanRows.length : rows.filter((row) => KINDS.find((kind) => kind.key === key)?.kinds.includes(row.account.kind)).length;
  const held = KINDS.filter((kind) => count(kind.key) > 0);
  const requested = search.get("art");
  const current = held.find((kind) => kind.key === requested) ?? held[0];

  const selectedRow = rows.find((row) => row.account.id === detail.id);
  const selectedLoan = loanRows.find((row) => row.loan.id === detail.id);
  const sync = rows.find((row) => row.account.id === subs.sync.id);
  const ownersRow = rows.find((row) => row.account.id === subs.owners.id);

  // A wallet and a loan have no panel (D474): an old link to one leads to its page.
  const goesToPage = selectedRow?.account.kind === "wallet" ? `/accounts/${selectedRow.account.id}` : selectedLoan ? `/loans/${selectedLoan.loan.id}` : null;
  useEffect(() => {
    if (goesToPage) router.replace(goesToPage);
  }, [goesToPage, router]);

  if (!current) return null;
  const members = rows.filter((row) => current.kinds.includes(row.account.kind));

  const panel = sync ? (
    <DetailPanel title={c.syncTitle} backLabel={sync.account.label} onClose={subs.sync.close}>
      <BankSyncCard account={sync.account} onImported={onChanged} />
    </DetailPanel>
  ) : ownersRow ? (
    <DetailPanel title={c.ownersPanelTitle} backLabel={ownersRow.account.label} onClose={subs.owners.close}>
      <AccountOwnership account={ownersRow.account} onSaved={onChanged} />
    </DetailPanel>
  ) : selectedRow && !goesToPage ? (
    <DetailPanel title={selectedRow.account.label} backLabel={t.title} onClose={detail.close}>
      {selectedRow.account.kind === "exchange" ? (
        <ExchangePanelBody row={selectedRow} owners={owners} kindLabel={kindName(selectedRow.account, t)} />
      ) : (
        <AccountPanelBody row={selectedRow} owners={owners} subs={subs} kindLabel={kindName(selectedRow.account, t)} onChanged={onChanged} />
      )}
    </DetailPanel>
  ) : null;

  return (
    <DetailLayout panel={panel}>
      <nav className="lines-chips account-kinds" aria-label={t.kindsLabel}>
        {held.map((kind) => (
          <Link
            key={kind.key}
            href={`/accounts?art=${kind.key}`}
            className="chip"
            aria-current={kind.key === current.key ? "page" : undefined}
            onClick={(event) => {
              event.preventDefault();
              router.replace(`/accounts?art=${kind.key}`, { scroll: false });
            }}
          >
            {t[kind.label] as string} <span className="chip-count">{f.count(count(kind.key))}</span>
          </Link>
        ))}
      </nav>
      <KindMainCard kind={current.key} rows={members} loans={loanRows} today={today} tabs={tabs} label={t[current.label] as string} />
      <AccountCards
        members={members}
        loans={loanRows}
        isLoans={current.key === "darlehen"}
        panelLink={(row) => (kindKeyOf(row.account) === "wallet" ? { href: `/accounts/${row.account.id}` } : detail.linkProps(row.account.id))}
      />
      {current.key === "depot" ? <p className="muted account-note">{t.depotNote}</p> : null}
      {current.key === "boerse" || current.key === "wallet" ? <p className="muted account-note">{t.cryptoNote}</p> : null}
    </DetailLayout>
  );
}
