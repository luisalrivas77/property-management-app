"use client";

// The pages of an exchange and of a wallet as cards (phase 10 §7.36 (d), D481, mockup 35b frames
// 19–23). Both are built from the cards of the kit and open their forms as panels on top of the
// page (hash kinds `bestand`, `adresse`, `adr`, with `eigner` and `kontodaten` as on the other
// account pages). Every figure is the API's: the value is the net worth's line of the account,
// the coins' units come from GET /accounts/{id}/exchange and the chain's from GET /wallets/{id}/
// state; nothing is added up here.
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { Account, ExchangeImport, ExchangeMovementRow, ExchangeOverview, Owner, WalletAddress, WalletAddressStatus } from "@/api/schemas";
import { AccountOwnership } from "@/app/(app)/accounts/[id]/AccountOwnership";
import { FactsCard, FactsPanelBody } from "@/components/accountFacts";
import { OwnersCard, useAccountSubDetails } from "@/components/accountPanels";
import type { Row } from "@/components/accountRows";
import { CardIcon } from "@/components/cardIcon";
import { DetailLayout, DetailPanel, useChildLink, useDetail } from "@/components/DetailPanel";
import {
  ConfirmWithdrawals,
  CorrectionForm,
  ExchangeExportUpload,
  HISTORY_MISSING,
  HISTORY_NO_MATCH,
  HoldingsForm,
  TIME_ZONE_UNKNOWN,
  MovementAnswers,
  ReleaseLearnedLink,
  UndoMovementAnswer,
  day,
  formatUnits,
  importPeriod,
  latestImportId,
  loadExchange,
  openWithdrawals,
  roundingText,
} from "@/components/exchange";
import { Button, Card, CardHead, Chip, Fold, LinkRow, PanelBody, PanelHead, RowList, TodoList, TodoRow } from "@/components/kit";
import { CHAIN, IMPORT_STATUS, MOVEMENT_KIND } from "@/components/labels";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { AddAddress, AddressManage } from "@/components/wallet";
import { HiddenTokens, AnsweredGroups, GroupCards, HoldingsCard, STATE_BADGE, SyncButton, useWalletState, useWalletSync } from "@/components/wallet-cards";
import { ruleCodeText } from "@/api/errors";
import { getLocale, LOCALE_TAG, useFormat, useT } from "@/i18n";
import { accountCards } from "@/i18n/accountCards";
import { accountForms } from "@/i18n/accountForms";
import { exchange as messages } from "@/i18n/exchange";
import { wallet as walletText } from "@/i18n/wallet";
import { ErrorNotice } from "@/lib/ErrorNotice";

import "./accountCards.css";

/** The page's head: the account's name and „‹ Konten“. */
function PageHead({ account }: { account: Account }) {
  const t = useT(accountForms);
  return (
    <div className="lines-head">
      <div className="page-head">
        <h1>{account.label}</h1>
      </div>
      <div className="lines-back-row">
        <Link href="/accounts" className="lines-back">
          ‹ {t.breadcrumbAccounts}
        </Link>
      </div>
    </div>
  );
}

/** The two panels every account page can open, owners and facts, or null. */
function useSharedPanel(account: Account, onReload: () => void): ReactNode {
  const c = useT(accountCards);
  const subs = useAccountSubDetails();
  if (subs.owners.id === account.id) {
    return (
      <DetailPanel title={c.ownersPanelTitle} backLabel={account.label} onClose={subs.owners.close}>
        <AccountOwnership account={account} onSaved={onReload} />
      </DetailPanel>
    );
  }
  if (subs.data.id === account.id) {
    return (
      <DetailPanel title={c.dataPanelTitle} backLabel={account.label} onClose={subs.data.close}>
        <FactsPanelBody account={account} onChanged={onReload} />
      </DetailPanel>
    );
  }
  return null;
}

// --- the exchange -----------------------------------------------------------------------------

/** The import that „Bestand laut Börse eingeben“ opens: the first one still waiting for it,
 * else the newest. */
function holdingsTarget(imports: ExchangeImport[]): ExchangeImport | undefined {
  return imports.find((imp) => imp.status === "imported") ?? imports[0];
}

export function ExchangePage({
  account,
  owners,
  parts,
  onReload,
}: {
  account: Account;
  owners: Owner[];
  parts: Row["parts"];
  onReload: () => void;
}) {
  const state = useLoad(useCallback(() => loadExchange(account.id), [account.id]));
  const subs = useAccountSubDetails();
  const hold = useDetail("bestand");
  const exp = useDetail("export");
  const c = useT(accountCards);
  const shared = useSharedPanel(account, onReload);
  const wanted = useSearchParams().get("bestand") === "1";
  const opened = useRef(false);
  const imports = state.data?.overview.imports ?? [];
  const target = holdingsTarget(imports);
  const { open } = hold;

  // „Bestand der Börse eintragen“ on the exchange's short panel (frame 30) comes here as
  // ?bestand=1 and opens the holdings panel of the import that waits for it.
  useEffect(() => {
    if (!wanted || opened.current || !target || shared) return;
    opened.current = true;
    open(target.id);
  }, [wanted, target, shared, open]);

  const holdImport = imports.find((imp) => imp.id === hold.id);
  const expImport = imports.find((imp) => imp.id === exp.id);
  const panel =
    shared ??
    (expImport && state.data ? (
      <DetailPanel title={c.exportPanelTitle} backLabel={account.label} onClose={exp.close}>
        <ExportPanelBody statementImport={expImport} movements={state.data.movements} onChanged={state.reload} />
      </DetailPanel>
    ) : holdImport && state.data ? (
      <DetailPanel title={c.holdingsPanelTitle} backLabel={account.label} onClose={hold.close}>
        <HoldingsPanelBody
          statementImport={holdImport}
          latest={latestImportId(imports) === holdImport.id}
          onDone={() => {
            hold.close();
            state.reload();
            onReload();
          }}
        />
      </DetailPanel>
    ) : null);
  const ownersLink = useChildLink(subs.owners)(account.id);
  const factsLink = useChildLink(subs.data)(account.id);

  return (
    <DetailLayout panel={panel}>
      <PageHead account={account} />
      <div className="k-stack account-page">
        <Loading state={state}>
          {({ overview, movements }) => (
            <>
              <UploadCards account={account} overview={overview} onImported={state.reload} />
              <ExchangeMain account={account} overview={overview} value={parts?.value_eur} />
              <ExchangeTodos overview={overview} hold={hold} />
              <PositionsCard overview={overview} target={target} hold={hold} />
              <OwnersCard account={account} owners={owners} link={ownersLink} />
              <MovementsCard movements={movements} onChanged={state.reload} />
              <ExportsCard overview={overview} exportDetail={exp} />
              <LearnedCard overview={overview} onChanged={state.reload} />
              <FactsCard account={account} link={factsLink} />
            </>
          )}
        </Loading>
      </div>
    </DetailLayout>
  );
}

/** „Hochladen“: the export first; Binance's two histories beside it (frame 19). */
function UploadCards({ account, overview, onImported }: { account: Account; overview: ExchangeOverview; onImported: () => void }) {
  const t = useT(messages);
  const c = useT(accountCards);
  const binance = overview.provider === "Binance";
  const hint = overview.provider === "Binance" ? t.binanceHint : overview.provider === "Kraken" ? t.krakenHint : t.bisonHint;
  return (
    <Card variant="top" tone="cs" className="upload-card">
      <CardHead icon={<CardIcon name="upload" />}>{c.exchangeUploadTitle}</CardHead>
      <ExchangeExportUpload
        accountId={account.id}
        provider={overview.provider}
        buttons={binance ? [t.uploadExport, t.uploadTransactions, t.uploadWithdrawals] : [t.uploadExport]}
        onImported={onImported}
      />
      <Fold openLabel={c.exchangeUploadHow} closeLabel={c.syncHowClose} more={<p className="k-one">{hint}</p>}>
        {null}
      </Fold>
    </Card>
  );
}

/** Every gap of the account as a to-do (principle 7): what to upload, what to answer. The upload
 * buttons are the ones of the card above. */
function ExchangeTodos({ overview, hold }: { overview: ExchangeOverview; hold: ReturnType<typeof useDetail> }) {
  const t = useT(messages);
  const c = useT(accountCards);
  const todos = overview.todos ?? [];
  const historyMissing = todos.includes(HISTORY_MISSING);
  const historyNoMatch = todos.includes(HISTORY_NO_MATCH);
  const zoneUnknown = todos.includes(TIME_ZONE_UNKNOWN);
  const waiting = (overview.imports ?? []).filter((imp) => imp.status === "imported");
  if (!zoneUnknown && !historyMissing && !historyNoMatch && waiting.length === 0 && overview.movements_to_answer === 0) return null;
  // Each item is its bold title and one short line; the long explanations (time zone, why the
  // history is needed) sit behind „Mehr dazu“.
  const more: ReactNode[] = [];
  if (zoneUnknown) more.push(`${ruleCodeText(TIME_ZONE_UNKNOWN) ?? ""}${t.zoneUnknown}`);
  if (historyMissing) more.push(t.historyWhy);
  if (historyNoMatch) more.push(`${ruleCodeText(HISTORY_NO_MATCH) ?? ""}${t.noMatchHint}`);
  for (const imp of waiting) more.push(t.holdingsWhy(day(imp.last_at)));
  if (overview.movements_to_answer > 0) more.push(t.toAnswer(overview.movements_to_answer));
  return (
    <Card variant="top" tone="warn">
      <CardHead icon={<CardIcon name="warn" />}>{c.todoTitle}</CardHead>
      <TodoList label={c.todoTitle}>
        {zoneUnknown ? <TodoRow title={t.reuploadTransactions} sub={c.todoZoneShort} /> : null}
        {historyMissing ? <TodoRow title={t.uploadWithdrawals} sub={t.withdrawalsOpen(overview.withdrawals_open)} /> : null}
        {historyNoMatch ? <TodoRow title={t.withdrawalNotFound} sub={t.withdrawalsOpen(overview.withdrawals_open)} /> : null}
        {waiting.map((imp) => (
          <TodoRow
            key={imp.id}
            title={`${t.enterHoldings}${t.exportUntil(day(imp.last_at))}`}
            sub={c.todoHoldingsShort(day(imp.last_at))}
            action={<Button link={hold.linkProps(imp.id)}>{t.enterHoldings}</Button>}
          />
        ))}
        {overview.movements_to_answer > 0 ? <TodoRow title={t.answerMovements} sub={c.todoAnswerShort(overview.movements_to_answer)} /> : null}
      </TodoList>
      {more.length > 0 ? (
        <Fold
          openLabel={c.todoMore}
          closeLabel={c.syncHowClose}
          more={
            <div className="sync-how">
              {more.map((text, i) => (
                <p key={i}>{text}</p>
              ))}
            </div>
          }
        >
          {null}
        </Fold>
      ) : null}
    </Card>
  );
}

function ExchangeMain({ account, overview, value }: { account: Account; overview: ExchangeOverview; value: string | null | undefined }) {
  const t = useT(messages);
  const c = useT(accountCards);
  const f = useFormat();
  const word = overview.reconciled === true ? t.agrees : overview.reconciled === false ? t.differs : t.notEntered;
  const tone = overview.reconciled === true ? "up" : overview.reconciled === false ? "down" : "warn";
  return (
    <PanelHead
      label={account.label}
      icon={<CardIcon name="exchange" />}
      number={value != null ? f.money(value) : c.noFigure}
      tone="cs"
      sub={c.exchangeMainLine}
      chips={(overview.positions ?? []).length > 0 ? <Chip tone={tone}>{c.compareChip(word)}</Chip> : null}
    />
  );
}

/** The coins: what the export gives beside what the exchange shows, each with its verdict. */
function PositionsCard({
  overview,
  target,
  hold,
}: {
  overview: ExchangeOverview;
  target: ExchangeImport | undefined;
  hold: ReturnType<typeof useDetail>;
}) {
  const t = useT(messages);
  const c = useT(accountCards);
  const f = useFormat();
  const positions = overview.positions ?? [];
  return (
    <Card variant="top" tone="cs">
      <CardHead icon={<CardIcon name="exchange" />}>{c.holdingsCardTitle}</CardHead>
      {positions.length === 0 ? (
        <span className="k-one">{t.noExport}</span>
      ) : (
        <RowList label={c.holdingsCardTitle}>
          {positions.map((position) => {
            const rounding = roundingText(position.reconciled, position.difference_units);
            return (
              <div key={position.asset_id} className="k-row k-two exchange-position">
                <span className="k-label">
                  <span>
                    {position.name} ({position.symbol})
                    <span className="k-sub">
                      {c.posLine(
                        formatUnits(position.units),
                        position.typed_units != null ? formatUnits(position.typed_units) : null,
                        position.typed_as_of ? f.date(position.typed_as_of) : null,
                      )}
                    </span>
                    {position.units.startsWith("-") ? <span className="k-sub">{t.belowZero}</span> : null}
                    {rounding ? <span className="k-sub">{rounding}</span> : null}
                    <span className="k-chips">
                      {position.reconciled === true ? (
                        <Chip tone="up">{t.agrees}</Chip>
                      ) : position.reconciled === false ? (
                        <Chip tone="down">{t.differs}</Chip>
                      ) : (
                        <Chip tone="warn">{c.posMissing}</Chip>
                      )}
                    </span>
                  </span>
                </span>
              </div>
            );
          })}
        </RowList>
      )}
      {target ? (
        <div className="k-btns">
          <Button secondary link={hold.linkProps(target.id)}>
            {t.enterHoldings}
          </Button>
        </div>
      ) : null}
    </Card>
  );
}

const VISIBLE_MOVES = 4;

/** The movements, newest first as the API sends them; the answers sit under a proposed one. */
function MovementsCard({ movements, onChanged }: { movements: ExchangeMovementRow[]; onChanged: () => void }) {
  const t = useT(messages);
  const c = useT(accountCards);
  const f = useFormat();
  const short = (iso: string) => new Intl.DateTimeFormat(LOCALE_TAG[getLocale()], { day: "2-digit", month: "2-digit" }).format(new Date(iso));
  const row = (movement: ExchangeMovementRow) => (
    <div key={movement.id} className="k-row k-two exchange-move">
      <span className="k-label">
        <span>
          {short(movement.occurred_at)} {MOVEMENT_KIND[movement.kind]}
          <span className="k-sub">
            {formatUnits(movement.quantity)} {movement.symbol}
            {movement.eur_amount != null ? ` · ${f.money(movement.eur_amount)}` : ""}
            {movement.fee_quantity && !/^0*\.?0*$/.test(movement.fee_quantity) ? ` · ${t.fee(formatUnits(movement.fee_quantity), movement.symbol)}` : ""}
            {movement.network ? ` · ${t.network(movement.network)}` : ""}{" "}
            {movement.status === "confirmed" ? null : <Chip tone="warn">{c.moveToAnswer}</Chip>}
            {movement.answered_by === "app" && movement.undoable ? <Chip neutral>{t.bookedByApp}</Chip> : null}
          </span>
          {movement.note ? <span className="k-sub">{t.noteReason(movement.note)}</span> : null}
          {movement.status === "confirmed" ? null : <MovementAnswers movement={movement} onDone={onChanged} />}
          {/* §7.43 (a): an answered movement (a person's or the app's) can be taken back */}
          <UndoMovementAnswer movement={movement} onDone={onChanged} />
          {movement.learned_link_id ? (
            <ReleaseLearnedLink linkId={movement.learned_link_id} deposit={!movement.quantity.startsWith("-")} onDone={onChanged} />
          ) : null}
        </span>
      </span>
    </div>
  );
  const first = movements.slice(0, VISIBLE_MOVES);
  const rest = movements.slice(VISIBLE_MOVES);
  return (
    <Card variant="top" tone="cfe">
      <CardHead icon={<CardIcon name="list" />}>{c.moveTitle}</CardHead>
      {movements.length === 0 ? (
        <span className="k-one">{t.noMovements}</span>
      ) : (
        <Fold
          openLabel={`${c.moveFoldMore(movements.length)} ▾`}
          closeLabel={`${c.foldLess} ▴`}
          more={rest.length > 0 ? <RowList>{rest.map(row)}</RowList> : undefined}
        >
          <RowList label={c.moveTitle}>{first.map(row)}</RowList>
        </Fold>
      )}
    </Card>
  );
}

/** The exports read, with the verdict of each and the buttons that settle what is open. */
function ExportsCard({ overview, exportDetail }: { overview: ExchangeOverview; exportDetail: ReturnType<typeof useDetail> }) {
  const t = useT(messages);
  const c = useT(accountCards);
  const f = useFormat();
  const imports = overview.imports ?? [];
  if (imports.length === 0) return null;
  return (
    <Card variant="top" tone="cfe">
      <CardHead icon={<CardIcon name="file" />}>{c.exportsTitle}</CardHead>
      <RowList label={c.exportsTitle}>
        {imports.map((imp) => (
          <LinkRow
            key={imp.id}
            link={exportDetail.linkProps(imp.id)}
            label={importPeriod(imp)}
            sub={
              <>
                {c.exportLine(imp.rows_new, imp.rows_skipped, f.dateTime(imp.created_at))}
                <span className="k-chips">
                  {imp.status === "reconciled" ? (
                    <Chip tone="up">{IMPORT_STATUS[imp.status]}</Chip>
                  ) : imp.status === "imported" ? (
                    <Chip tone="warn">{t.holdingsMissing}</Chip>
                  ) : (
                    <Chip tone="down">{IMPORT_STATUS[imp.status]}</Chip>
                  )}
                </span>
              </>
            }
          />
        ))}
      </RowList>
    </Card>
  );
}

/** One export's side panel: what differs per coin, and the withdrawals waiting for a word. */
function ExportPanelBody({ statementImport: imp, movements, onChanged }: { statementImport: ExchangeImport; movements: ExchangeMovementRow[]; onChanged: () => void }) {
  const t = useT(messages);
  const c = useT(accountCards);
  const f = useFormat();
  const withdrawals = openWithdrawals(imp, movements);
  const wrong = (imp.balances ?? []).filter((balance) => balance.reconciled === false);
  const rounded = (imp.balances ?? []).filter((balance) => roundingText(balance.reconciled, balance.difference_units));
  return (
    <PanelBody>
      <PanelHead
        label={importPeriod(imp)}
        icon={<CardIcon name="file" />}
        number={IMPORT_STATUS[imp.status]}
        tone="cfe"
        sub={c.exportLine(imp.rows_new, imp.rows_skipped, f.dateTime(imp.created_at))}
      />
      {rounded.length > 0 || wrong.length > 0 ? (
        <Card variant="top" tone="warn">
          <CardHead icon={<CardIcon name="warn" />}>{c.exportDiffTitle}</CardHead>
          {rounded.map((balance) => (
            <span key={balance.asset_id} className="k-one">
              {balance.symbol}: {roundingText(balance.reconciled, balance.difference_units)}
            </span>
          ))}
          {wrong.map((balance) => (
            <span key={balance.asset_id} className="k-one">
              {balance.symbol}
              {t.typedVsHeld(formatUnits(balance.typed), formatUnits(balance.held))}
            </span>
          ))}
          {wrong.length > 0 ? <span className="k-one">{t.wrongHint}</span> : null}
        </Card>
      ) : null}
      {withdrawals > 0 ? (
        <Card variant="top" tone="cfe">
          <CardHead icon={<CardIcon name="exchange" />}>{c.exportWithdrawalsTitle}</CardHead>
          <ConfirmWithdrawals importId={imp.id} count={withdrawals} onDone={onChanged} />
        </Card>
      ) : null}
    </PanelBody>
  );
}

/** What the app learned from the links, each with „Vergessen“ (D261). A deposit address is
 * masked with its chain, never in clear (D179). Nothing shows while nothing is learned. */
function LearnedCard({ overview, onChanged }: { overview: ExchangeOverview; onChanged: () => void }) {
  const t = useT(messages);
  const c = useT(accountCards);
  const f = useFormat();
  const rows = overview.learned ?? [];
  const forget = useCallback(
    async (learnedId: string) => {
      await ok(
        api.POST("/api/accounts/{account_id}/learned/{learned_id}/forget", {
          params: { path: { account_id: overview.account_id, learned_id: learnedId } },
        }),
      );
      onChanged();
    },
    [overview.account_id, onChanged],
  );
  if (rows.length === 0) return null;
  return (
    <Card variant="top" tone="cfe">
      <CardHead icon={<CardIcon name="key" />}>{c.learnedTitle}</CardHead>
      <RowList label={c.learnedTitle}>
        {rows.map((row) => (
          <LearnedRow
            key={row.id}
            title={row.kind === "deposit_address" ? t.depositAddress : t.withdrawalsTo(row.wallet_label)}
            sub={c.learnedLine(CHAIN[row.chain as keyof typeof CHAIN] ?? row.chain, row.address_masked, f.date(row.created_at))}
            onForget={() => forget(row.id)}
          />
        ))}
      </RowList>
      <span className="k-one">{t.learnedHint}</span>
    </Card>
  );
}

function LearnedRow({ title, sub, onForget }: { title: string; sub: string; onForget: () => Promise<void> }) {
  const t = useT(messages);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  return (
    <div className="k-row k-two">
      <span className="k-label">
        <span>
          {title}
          <span className="k-sub">{sub}</span>
          <button
            type="button"
            className="k-link-btn"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              setError(null);
              onForget()
                .catch(setError)
                .finally(() => setBusy(false));
            }}
          >
            {busy ? t.forgetting : t.forget}
          </button>
          <ErrorNotice error={error} />
        </span>
      </span>
    </div>
  );
}

/** The panel of „Bestand laut Börse eingeben“ (frame 21): the balances typed, then, on the
 * newest export only, one card per coin whose typed balance differs, to book it as a correction. */
function HoldingsPanelBody({
  statementImport,
  latest,
  onDone,
}: {
  statementImport: ExchangeImport;
  latest: boolean;
  onDone: () => void;
}) {
  const c = useT(accountCards);
  const wrong = (statementImport.balances ?? []).filter((balance) => balance.reconciled === false && balance.symbol !== "EUR");
  return (
    <PanelBody>
      <Card variant="top" tone="warn">
        <CardHead icon={<CardIcon name="pencil" />}>{c.holdingsPanelCard}</CardHead>
        <HoldingsForm key={statementImport.id} statementImport={statementImport} onDone={onDone} />
      </Card>
      {latest
        ? wrong.map((balance) => (
            <Card key={balance.asset_id} variant="top" tone="warn">
              <CardHead icon={<CardIcon name="warn" />}>{c.correctionCard}</CardHead>
              <CorrectionForm statementImport={statementImport} balance={balance} onDone={onDone} kit />
            </Card>
          ))
        : null}
    </PanelBody>
  );
}

// --- the wallet -------------------------------------------------------------------------------

export function WalletPage({
  account,
  owners,
  parts,
  onReload,
}: {
  account: Account;
  owners: Owner[];
  parts: Row["parts"];
  onReload: () => void;
}) {
  const t = useT(walletText);
  const c = useT(accountCards);
  const f = useFormat();
  const subs = useAccountSubDetails();
  const add = useDetail("adresse");
  const manage = useDetail("adr");
  const shared = useSharedPanel(account, onReload);
  const page = useLoad(useCallback(() => ok(api.GET("/api/wallets/{account_id}", { params: { path: { account_id: account.id } } })), [account.id]));
  const state = useWalletState(account.id);
  // Bumped after an answer or a sync, so the cards and the hidden tokens load again.
  const [version, setVersion] = useState(0);
  const changed = () => {
    page.reload();
    state.reload();
    setVersion((value) => value + 1);
    onReload();
  };
  const sync = useWalletSync({
    accountId: account.id,
    state: state.data ?? { statuses: [], holdings: [], open_groups: 0, open_questions: 0 },
    onPoll: state.reload,
    onSynced: changed,
  });
  const statuses = new Map((state.data?.statuses ?? []).map((status) => [status.address_id, status]));
  const ownersLink = useChildLink(subs.owners)(account.id);
  const factsLink = useChildLink(subs.data)(account.id);

  const addresses = page.data?.addresses ?? [];
  const managed = addresses.find((address) => address.id === manage.id);
  const panel =
    shared ??
    (add.id === account.id ? (
      <DetailPanel title={c.addAddressPanelTitle} backLabel={account.label} onClose={add.close}>
        <PanelBody>
          <AddAddress
            accountId={account.id}
            onAdded={() => {
              changed();
            }}
          />
        </PanelBody>
      </DetailPanel>
    ) : managed ? (
      <DetailPanel title={c.manageAddressTitle} backLabel={account.label} onClose={manage.close}>
        <PanelBody>
          <AddressManage accountId={account.id} address={managed} status={statuses.get(managed.id)} onChanged={changed} />
        </PanelBody>
      </DetailPanel>
    ) : null);

  // The last read: the newest finished run of any address (the API's own timestamps).
  const lastRead = (state.data?.statuses ?? [])
    .map((status) => status.finished_at)
    .filter((value): value is string => Boolean(value))
    .sort()
    .at(-1);
  // D185: a Bitcoin wallet sends change to new addresses; before the first sync, say that
  // Hausbuch will ask about them rather than leave the person wondering.
  const bitcoinUnsynced = addresses.some((address) => address.active && address.chain === "bitcoin" && !address.last_sync);

  return (
    <DetailLayout panel={panel}>
      <PageHead account={account} />
      <div className="k-stack account-page wallet-page">
        <Loading state={page}>
          {() => (
            <>
              <PanelHead
                label={account.label}
                icon={<CardIcon name="wallet" />}
                number={parts?.value_eur != null ? f.money(parts.value_eur) : c.noFigure}
                tone="cre"
                sub={lastRead ? c.walletLastRead(f.date(lastRead.slice(0, 10))) : c.walletNeverRead}
              />
              <div className="wallet-top">
                <Card variant="top" tone="cre">
                  <CardHead icon={<CardIcon name="key" />}>{c.walletAddressesTitle}</CardHead>
                  <span className="k-one">{c.walletAddressesLine}</span>
                  {addresses.length === 0 ? (
                    <span className="k-one">{t.noAddressAddBelow}</span>
                  ) : (
                    <RowList label={c.walletAddressesTitle}>
                      {addresses.map((address) => (
                        <AddressRowLink key={address.id} address={address} status={statuses.get(address.id)} link={manage.linkProps(address.id)} />
                      ))}
                    </RowList>
                  )}
                  {bitcoinUnsynced ? (
                    <Fold openLabel={c.explainOpen} closeLabel={c.syncHowClose} more={<p className="k-one">{t.bitcoinChange}</p>}>
                      {null}
                    </Fold>
                  ) : null}
                  <div className="k-btns">
                    <SyncButton sync={sync} />
                    <Button secondary link={add.linkProps(account.id)}>
                      <CardIcon name="plus" /> {t.addAddress}
                    </Button>
                  </div>
                  <ErrorNotice error={state.error} />
                </Card>
                {state.data ? <HoldingsCard state={state.data} /> : null}
              </div>
              <GroupCards accountId={account.id} version={version} onChanged={changed} />
              <OwnersCard account={account} owners={owners} link={ownersLink} />
              <HiddenTokens accountId={account.id} version={version} onChanged={changed} />
              <AnsweredGroups accountId={account.id} version={version} onChanged={changed} />
              <AnsweredGroups accountId={account.id} version={version} onChanged={changed} byApp />
              <FactsCard account={account} link={factsLink} />
            </>
          )}
        </Loading>
      </div>
    </DetailLayout>
  );
}

/** One address as a row: chain and masked address, its label and the verdict of the last read;
 * a tap opens the address's panel (the details of the read and the actions). */
function AddressRowLink({
  address,
  status,
  link,
}: {
  address: WalletAddress;
  status: WalletAddressStatus | undefined;
  link: { href: string };
}) {
  const t = useT(walletText);
  const badge = status ? STATE_BADGE[status.state] : null;
  const tone = badge?.className.includes("danger") ? "down" : badge?.className.includes("warn") ? "warn" : badge && status?.state === "reconciled" ? "up" : undefined;
  return (
    <LinkRow
      link={link}
      label={`${CHAIN[address.chain]} · ${address.address_masked}`}
      sub={
        <>
          {address.label ?? ""}{" "}
          {address.active ? (
            badge ? (
              <Chip tone={tone} neutral={tone === undefined}>
                {badge.label}
              </Chip>
            ) : null
          ) : (
            <Chip neutral>{t.retiredTag}</Chip>
          )}
        </>
      }
    />
  );
}
