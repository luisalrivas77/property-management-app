"use client";

// „Bankverbindungen“ (phase 10 §7.40 D557, mockup 35f frames 1 and 9): every bank connection at a
// glance, from the one read GET /bank-connections (the banks, their accounts and the latest run's
// state). The card on the first page lists a row per bank (name, last fetch, state) and a broken
// one wears the warning edge with „Zum Konto“; the panel adds the accounts, the last fetch with its
// time and, for a refusal, its reason. The login and the PIN stay at each account (Konten); the
// bank's key, the FinTS product ID, is under „Zugangsschlüssel“.
import Link from "next/link";

import type { BankConnectionsOverview, BankOverviewAccount, BankOverviewBank } from "@/api/schemas";
import { Button, Chip, FigureRow, Fold, PanelBody, PanelHead, type CardLink } from "@/components/kit";
import { Loading } from "@/components/ui";
import type { Loaded } from "@/components/useLoad";
import { useFormat, useLocale, useT } from "@/i18n";
import { LOCALE_TAG } from "@/i18n/core";
import { settings as pageText } from "@/i18n/settings";
import { settingsForms } from "@/i18n/settingsForms";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { Letter, Panel } from "./parts";

type State = BankOverviewBank["state"];

const FOLD_OVER = 5; // lists over five rows fold („Cards, not text“)

/** The state's word on the first page and in the panel. */
function useStateWord(): (state: State) => string {
  const t = useT(pageText);
  return (state) =>
    ({
      ok: t.stateOk,
      refused: t.stateRefused,
      failed: t.stateFailed,
      running: t.stateRunning,
      waiting: t.stateWaiting,
      never: t.stateNever,
    })[state];
}

/** „08.12.“: the day of the last fetch on the first page's row. */
function useShortDate(): (iso: string | null | undefined) => string {
  const locale = useLocale();
  return (iso) =>
    iso ? new Intl.DateTimeFormat(LOCALE_TAG[locale], { day: "2-digit", month: "2-digit" }).format(new Date(iso)) : "";
}

const needsAttention = (state: State) => state === "refused" || state === "failed";

/** The account a „Zum Konto“ button leads to: the first one of the bank that needs attention. */
function brokenAccount(bank: BankOverviewBank): BankOverviewAccount | undefined {
  return bank.accounts.find((account) => needsAttention(account.state));
}

/** The card on the first page. `link` opens the panel. */
export function BanksCard({ banks, link }: { banks: Loaded<BankConnectionsOverview>; link: CardLink }) {
  const t = useT(pageText);
  const word = useStateWord();
  const shortDate = useShortDate();
  const list = banks.data?.banks;
  // §7.45 6: a failed read keeps the card and says so (the members card's pattern); nothing while
  // loading.
  if (list === undefined) {
    if (banks.error == null) return null;
    return (
      <Panel tone="cle" letter="B" title={t.banksTitle} link={link}>
        <ErrorNotice error={banks.error} />
      </Panel>
    );
  }
  const rows = list.map((bank) => {
    const broken = needsAttention(bank.state) ? brokenAccount(bank) : undefined;
    return (
      <div key={bank.bank_code} className={broken ? "st-row st-warn st-bank-row" : "st-row st-bank-row"}>
        <div className="k-row k-two st-bank">
          <span className="k-label">
            <Letter tone="cle" warn={!!broken}>
              {bank.bank_name.slice(0, 1).toUpperCase()}
            </Letter>
            <span>
              {bank.bank_name}
              {/* §7.47 5 (D638): the last successful fetch; a refused latest run apart */}
              <span className="k-sub">{bank.last_fetch_at ? t.lastFetchShort(shortDate(bank.last_fetch_at)) : t.noFetchShort}</span>
              {bank.refused_at ? <span className="k-sub st-refused-at">{t.refusedShort(shortDate(bank.refused_at))}</span> : null}
            </span>
          </span>
          {broken ? (
            <Link href={`/accounts/${broken.account_id}`} className="k-btn st-small">
              {t.toAccount}
            </Link>
          ) : (
            <span className="k-fig">{word(bank.state)}</span>
          )}
        </div>
        {broken ? <Chip tone="down">{word(bank.state)}</Chip> : null}
      </div>
    );
  });
  return (
    <Panel tone="cle" letter="B" title={t.banksTitle} link={link}>
      {rows.length === 0 ? (
        <p className="st-plain">{t.banksNone}</p>
      ) : rows.length > FOLD_OVER ? (
        <Fold more={rows.slice(FOLD_OVER)} openLabel={t.banksAll(rows.length)} closeLabel={t.banksFewer}>
          {rows.slice(0, FOLD_OVER)}
        </Fold>
      ) : (
        rows
      )}
    </Panel>
  );
}

/** The panel (frame 9). */
export function BanksPanel({ banks }: { banks: Loaded<BankConnectionsOverview> }) {
  const t = useT(settingsForms);
  const word = useStateWord();
  return (
    <Loading state={banks}>
      {({ banks: list }) => {
        const counts = (["ok", "refused", "failed", "running", "waiting", "never"] as const)
          .map((state) => ({ state, n: list.filter((bank) => bank.state === state).length }))
          .filter((entry) => entry.n > 0);
        const chipWord = (state: State) =>
          ({ ok: t.chipOk, refused: t.chipRefused, failed: t.chipFailed, running: t.chipRunning, waiting: t.chipWaiting, never: t.chipNever })[state];
        return (
          <>
            <PanelHead
              eyebrow={t.eyebrowBanks}
              tone="cle"
              number={t.banksCount(list.length)}
              chips={counts.map(({ state, n }) => (
                <Chip key={state} tone={state === "ok" ? "up" : needsAttention(state) ? "down" : undefined} nb={state !== "ok" && !needsAttention(state)}>
                  {n} {chipWord(state)}
                </Chip>
              ))}
              sub={t.banksNote}
            />
            <PanelBody>
              {list.map((bank) => (
                <BankCard key={bank.bank_code} bank={bank} stateWord={word} />
              ))}
            </PanelBody>
          </>
        );
      }}
    </Loading>
  );
}

function BankCard({ bank, stateWord }: { bank: BankOverviewBank; stateWord: (state: State) => string }) {
  const t = useT(settingsForms);
  const f = useFormat();
  const broken = bank.accounts.filter((account) => needsAttention(account.state));
  return (
    <>
      <Panel tone={broken.length > 0 ? "warn" : "cle"} letter={bank.bank_name.slice(0, 1).toUpperCase()} title={bank.bank_name}>
        <FigureRow label={t.accountLabel(bank.accounts.length)} figure={<span className="st-names">{bank.accounts.map((a) => a.account_name).join(", ")}</span>} />
        <FigureRow label={t.lastFetch} figure={bank.last_fetch_at ? f.dateTime(bank.last_fetch_at) : "–"} />
        {bank.refused_at ? <FigureRow label={t.refusedOn} figure={f.dateTime(bank.refused_at)} /> : null}
        {broken.length === 0 ? <FigureRow label={t.stateLabel} figure={stateWord(bank.state)} /> : null}
        {broken.map((account) => {
          const reason = account.reason ?? "";
          const reasonWord = t.reasonWord(reason);
          return (
            <div key={account.account_id} className="st-reason">
              <Chip tone="down">{reasonWord ? t.refusedWith(stateWord(account.state), reasonWord) : stateWord(account.state)}</Chip>
              <p className="st-text">{t.reasonText(reason) || account.reason_text}</p>
            </div>
          );
        })}
      </Panel>
      {broken.map((account) => (
        <div key={account.account_id} className="st-full">
          <Button link={{ href: `/accounts/${account.account_id}` }}>{t.toAccountNamed(account.account_name)}</Button>
        </div>
      ))}
    </>
  );
}

