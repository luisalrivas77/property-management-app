"use client";

// A wallet's sync state, holdings and cards (phase 7 §13, §14, D183, D185, D186, D187).
// Every address is shown masked; no full address, transaction hash, URL or key reaches this
// page. A missing key is named by its Scaleway container variable only (principle 7), beside
// Einstellungen › Zugangsschlüssel, where it can be typed instead (phase 6 D260).
//
// - SyncPanel: „Jetzt abrufen“ and, per asset, the chain's balance at the last read beside what
//   Hausbuch books for it (D186 (2)).
// - GroupCards: each transaction Hausbuch proposes or asks about, with „Bestätigen“ and the
//   answers that fit its legs (D183 (5)); a Bitcoin change card asks per output (D185 (2)).
// - HiddenTokens: tokens hidden as spam, with „Kein Spam“ (D187 (3)).
// - AnsweredGroups: the transactions a person answered, with „Antwort zurücknehmen“.
import { useCallback, useEffect, useId, useState } from "react";

import { api, ok } from "@/api/client";
import type { WalletAddressState, WalletAnswer, WalletAnsweredGroup, WalletGroup, WalletState } from "@/api/schemas";
import { formatter, localized, useT } from "@/i18n";
import { accountCards } from "@/i18n/accountCards";
import { wallet } from "@/i18n/wallet";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { notifyInboxChanged } from "@/lib/inboxCount";

import { CardIcon } from "./cardIcon";
import { formatUnits } from "./exchange";
import { Button, Card, CardHead, Chip, Fold } from "./kit";
import { toMoneyString } from "./input";
import { CHAIN, MOVEMENT_KIND } from "./labels";
import { Loading, Notice } from "./ui";
import { useLoad } from "./useLoad";
import { coinRows } from "./walletHoldings";

// Shown dates and amounts follow the chosen language, read at call time (phase 10 D284).
const formatDateTime = (v: string | null | undefined) => formatter().dateTime(v);

type Badge = { label: string; className: string };

function stateBadges(t: typeof wallet.de): Record<WalletAddressState, Badge> {
  return {
    retired: { label: t.stateRetired, className: "badge" },
    key_missing: { label: t.stateKeyMissing, className: "badge badge-danger" },
    key_unreadable: { label: t.stateKeyUnreadable, className: "badge badge-danger" },
    source_unavailable: {
      label: t.stateSourceUnavailable,
      className: "badge badge-warn",
    },
    not_synced: { label: t.stateNotSynced, className: "badge badge-info" },
    failed: { label: t.stateFailed, className: "badge badge-danger" },
    throttled: { label: t.stateThrottled, className: "badge badge-warn" },
    refused: { label: t.stateRefused, className: "badge badge-danger" },
    deferred: { label: t.stateDeferred, className: "badge badge-info" },
    reconciled: { label: t.stateReconciled, className: "badge" },
    waiting: { label: t.stateWaiting, className: "badge badge-warn" },
    pending: { label: t.statePending, className: "badge badge-info" },
    unreconciled: { label: t.stateUnreconciled, className: "badge badge-danger" },
    coins_left: { label: t.stateCoinsLeft, className: "badge badge-danger" },
  };
}

/** The badge of an address's or a holding's state, read in the chosen language. */
export const STATE_BADGE: Record<WalletAddressState, Badge> = localized(stateBadges(wallet.de), stateBadges(wallet.en));

function answerLabels(t: typeof wallet.de): Record<WalletAnswer, string> {
  return {
    payment: t.answerPayment,
    gift: t.answerGift,
    reward: t.answerReward,
    spam: t.answerSpam,
  };
}

const ANSWER_LABEL: Record<WalletAnswer, string> = localized(answerLabels(wallet.de), answerLabels(wallet.en));

export function useWalletState(accountId: string) {
  const load = useCallback(
    () =>
      ok(
        api.GET("/api/wallets/{account_id}/state", {
          params: { path: { account_id: accountId } },
        }),
      ),
    [accountId],
  );
  return useLoad(load);
}

/** How often and how long the page re-reads the state after „Jetzt abrufen“. */
const POLL_MS = 4000;
const POLL_TICKS = 45;

type Poll = {
  queued: number;
  /** Each address's last finished run when the sync was started. */
  before: Record<string, string | null>;
  ticks: number;
  done: boolean;
};

/** The sync of a wallet: „Jetzt abrufen“ and the polling after it. After a queued sync the state
 * is re-read every few seconds (`onPoll`) until every queued address has a newer run, then the
 * page's cards load again (`onSynced`), so nobody has to reload the page. */
export function useWalletSync({
  accountId,
  state,
  onPoll,
  onSynced,
}: {
  accountId: string;
  state: WalletState;
  onPoll: () => void;
  onSynced: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [queued, setQueued] = useState<number | null>(null);
  const [poll, setPoll] = useState<Poll | null>(null);
  const statuses = state.statuses ?? [];
  const finished = poll ? statuses.filter((status) => (status.finished_at ?? null) !== (poll.before[status.address_id] ?? null)).length : 0;
  const running = poll !== null && !poll.done && finished < poll.queued && poll.ticks < POLL_TICKS;

  useEffect(() => {
    if (!poll || poll.done) return;
    const timer = setTimeout(
      () => {
        if (running) {
          setPoll((current) => current && { ...current, ticks: current.ticks + 1 });
          onPoll();
        } else {
          setPoll((current) => current && { ...current, done: true });
          onSynced();
        }
      },
      running ? POLL_MS : 0,
    );
    return () => clearTimeout(timer);
  });

  async function sync() {
    setBusy(true);
    setError(null);
    setQueued(null);
    setPoll(null);
    try {
      const answer = await ok(
        api.POST("/api/wallets/{account_id}/sync", {
          params: { path: { account_id: accountId } },
        }),
      );
      setQueued(answer.addresses);
      if (answer.addresses > 0) {
        const before = Object.fromEntries(statuses.map((status) => [status.address_id, status.finished_at ?? null]));
        setPoll({ queued: answer.addresses, before, ticks: 0, done: false });
      }
      onSynced();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  const late = poll !== null && poll.done && finished < poll.queued;
  return { busy, running, sync, queued, late, done: poll?.done ?? false, error };
}

export type WalletSync = ReturnType<typeof useWalletSync>;

/** „Jetzt abrufen“ (the kit's button) and what the sync says, under the addresses. */
export function SyncButton({ sync }: { sync: WalletSync }) {
  const t = useT(wallet);
  return (
    <>
      <Button onClick={() => void sync.sync()} disabled={sync.busy || sync.running}>
        <CardIcon name="sync" /> {sync.busy ? t.starting : sync.running ? t.syncRunning : t.syncNow}
      </Button>
      {sync.queued === 0 ? <Notice>{t.nothingToSync}</Notice> : null}
      {sync.queued !== null && sync.queued > 0 && !sync.late ? <Notice>{sync.done ? t.syncDone : t.syncQueued(sync.queued)}</Notice> : null}
      {sync.late ? <Notice>{t.syncLate}</Notice> : null}
      <ErrorNotice error={sync.error} />
    </>
  );
}

/** The id of „Transaktionen prüfen“, which the „Abgleich“ tile scrolls to. */
const REVIEW_ID = "wallet-review";

/** The chain's balance beside the booked one, one row per coin and chain without its address
 * (mockup 35b frames 22 and 22b, D500–D502). From a wide page the rows are tiles, three across,
 * with a last „Abgleich“ tile that says how many agree (CSS in accountCards.css). */
export function HoldingsCard({ state }: { state: WalletState }) {
  const t = useT(wallet);
  const c = useT(accountCards);
  const rows = coinRows(state.holdings ?? []);
  const matching = rows.filter((row) => row.matches).length;
  // Who the „Abgleich“ names: the coins that differ and those that wait for an answer, both
  // settled on „Transaktionen prüfen“ (Q-O336); the link only while that card is there.
  const links = [...new Set(rows.filter((row) => !row.matches).map((row) => row.symbol))];
  return (
    <Card variant="top" tone="cre" className="wallet-holdings">
      <CardHead icon={<CardIcon name="exchange" />}>{c.walletHoldingsTitle}</CardHead>
      {rows.length === 0 ? (
        <span className="k-one">{t.noHoldingsYet}</span>
      ) : (
        <div className="coins">
          {rows.map((row) => {
            const badge = STATE_BADGE[row.state as WalletAddressState];
            const differs = row.bookedUnits !== null && row.difference !== null;
            return (
              <div key={row.key} className={`coin${differs ? " coin-bad" : ""}`}>
                <div className="coin-name">
                  <span className="coin-sym">{row.symbol}</span>
                  {row.name ? <span className="coin-full">{row.name}</span> : null}
                </div>
                <span className="coin-units">{formatUnits(row.chainUnits)}</span>
                <div className="coin-foot">
                  <Chip nb tone="cre">
                    {CHAIN[row.chain as keyof typeof CHAIN] ?? row.chain}
                  </Chip>
                  {row.bookedUnits === null ? (
                    <span className="coin-status">
                      <span className={badge.className}>{badge.label}</span>
                    </span>
                  ) : differs ? (
                    <span className="coin-status coin-diff">
                      {c.holdingDifference(formatUnits(row.bookedUnits), formatUnits(row.difference), row.symbol)}
                    </span>
                  ) : (
                    <span className="coin-status">
                      {c.holdingBooked(formatUnits(row.bookedUnits))}
                      <Chip tone="up">{t.stateReconciled}</Chip>
                    </span>
                  )}
                </div>
              </div>
            );
          })}
          <div className="coin coin-sum">
            <span className="coin-sym">{c.reconcileTitle}</span>
            <span className="coin-full">{c.reconcileLine(matching, rows.length)}</span>
            {state.open_groups > 0
              ? links.map((symbol) => (
                  <button
                    key={symbol}
                    type="button"
                    className="coin-link"
                    onClick={() => document.getElementById(REVIEW_ID)?.scrollIntoView({ behavior: "smooth", block: "start" })}
                  >
                    {c.reconcileLink(symbol)}
                  </button>
                ))
              : null}
          </div>
        </div>
      )}
    </Card>
  );
}

/** The wallet's transactions that wait for a person: questions first, then the newest. */
export function GroupCards({ accountId, version, onChanged }: { accountId: string; version: number; onChanged: () => void }) {
  const load = useCallback(
    () =>
      ok(
        api.GET("/api/wallets/{account_id}/groups", {
          params: { path: { account_id: accountId } },
        }),
      ),
    // version re-runs the load after an answer elsewhere on the page
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [accountId, version],
  );
  const groups = useLoad(load);
  const t = useT(wallet);
  const c = useT(accountCards);
  return (
    <Loading state={groups}>
      {(list) =>
        list.length === 0 ? null : (
          <Card variant="top" tone="warn" className="wallet-review" id={REVIEW_ID}>
            <CardHead icon={<CardIcon name="bell" />}>{t.reviewTransactions}</CardHead>
            <ul className="checklist-items">
              {list.map((group) => (
                <GroupCard
                  key={group.id}
                  group={group}
                  onDone={() => {
                    groups.reload();
                    onChanged();
                    notifyInboxChanged();
                  }}
                />
              ))}
            </ul>
            <Fold openLabel={c.explainOpen} closeLabel={c.syncHowClose} more={<p className="k-one">{t.reviewIntro}</p>}>
              {null}
            </Fold>
          </Card>
        )
      }
    </Loading>
  );
}

function GroupCard({ group, onDone }: { group: WalletGroup; onDone: () => void }) {
  const t = useT(wallet);
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [cost, setCost] = useState("");
  const [costError, setCostError] = useState<string | null>(null);
  const path = { params: { path: { group_id: group.id } } };
  const legs = group.legs ?? [];
  const answers = group.answers ?? [];
  // A later sync can add a leg to a transaction already answered: the answer is about the
  // proposed legs only, the confirmed ones stay as they are.
  const proposed = legs.filter((leg) => leg.status === "proposed");
  const moving = (proposed.length > 0 ? proposed : legs).filter((leg) => leg.kind !== "fee");
  const transferHint = answers.includes("payment") || answers.includes("gift") || answers.includes("reward");

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const confirm = () => run(() => ok(api.POST("/api/groups/{group_id}/confirm", path)));
  const answer = (value: WalletAnswer) => {
    // The cost goes only with „Geschenk oder Zahlung erhalten“; German input („1.234,56“).
    let costEur: string | null = null;
    if (value === "gift" && cost.trim() !== "") {
      const parsed = toMoneyString(cost);
      if (!parsed.ok) {
        setCostError(parsed.message);
        return;
      }
      costEur = parsed.value;
    }
    setCostError(null);
    return run(() => ok(api.POST("/api/groups/{group_id}/answer", { ...path, body: { answer: value, cost_eur: costEur } })));
  };

  return (
    <li className="checklist-item">
      <div className="stack">
        <div>
          <strong>
            {CHAIN[group.chain]} · {formatDateTime(group.occurred_at)}
          </strong>
          <p>{group.text}</p>
          {group.question && group.card !== "proposed" ? <p className="inbox-question">{group.question}</p> : null}
        </div>
        {legs.length > 0 ? (
          <ul>
            {legs.map((leg) => (
              <li key={leg.movement_id}>
                {formatUnits(leg.quantity)} {leg.symbol} · {MOVEMENT_KIND[leg.kind]}
                {proposed.length > 0 && leg.status === "confirmed" ? t.alreadyConfirmed : null}
                {leg.address_masked ? (
                  <>
                    {" "}
                    · <code>{leg.address_masked}</code>
                  </>
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}
        {group.card === "change" ? <ChangeAnswers groupId={group.id} onDone={onDone} /> : null}
        {group.card === "unreadable" ? (
          <p className="muted">{t.unreadable}</p>
        ) : null}
        {group.card === "unstorable" ? (
          <p className="muted">{t.unstorable}</p>
        ) : null}
        {group.confirmable || answers.length > 0 ? (
          <div className="k-btns">
            {group.confirmable ? (
              <Button onClick={() => void confirm()} disabled={busy}>
                {t.confirm}
              </Button>
            ) : null}
            {answers.map((value) => (
              <Button key={value} secondary onClick={() => void answer(value)} disabled={busy}>
                {ANSWER_LABEL[value]}
              </Button>
            ))}
          </div>
        ) : null}
        {transferHint ? (
          <p className="muted hint">{t.transferHint}</p>
        ) : null}
        {answers.includes("gift") && moving.length === 1 ? (
          <div className="field">
            <label htmlFor={`${id}-cost`}>{t.costLabel}</label>
            <input
              id={`${id}-cost`}
              type="text"
              inputMode="decimal"
              value={cost}
              onChange={(e) => setCost(e.target.value)}
              autoComplete="off"
              placeholder="0,00"
            />
            <p className="muted hint">{t.costHint}</p>
            {costError ? (
              <ul className="field-errors">
                <li>{costError}</li>
              </ul>
            ) : null}
          </div>
        ) : null}
        <ErrorNotice error={error} />
      </div>
    </li>
  );
}

/** A Bitcoin change card (D185 (2)): per output „Ja, eigene Adresse“ (registers it as this
 * wallet's change address) or „Nein, Empfänger“ (a payment to someone else). */
export function ChangeAnswers({ groupId, onDone }: { groupId: string; onDone: () => void }) {
  const load = useCallback(
    () =>
      ok(
        api.GET("/api/groups/{group_id}/change", {
          params: { path: { group_id: groupId } },
        }),
      ),
    [groupId],
  );
  const card = useLoad(load);
  const t = useT(wallet);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function answer(vout: number, own: boolean) {
    setBusy(true);
    setError(null);
    try {
      const options = {
        params: { path: { group_id: groupId } },
        body: { vout },
      };
      if (own) await ok(api.POST("/api/groups/{group_id}/change/own", options));
      else await ok(api.POST("/api/groups/{group_id}/change/payee", options));
      notifyInboxChanged();
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Loading state={card}>
      {(data) =>
        data.original_missing ? (
          <p className="muted">{t.changeOriginalMissing}</p>
        ) : (
          <div className="stack">
            <p className="muted">{t.changeQuestion}</p>
            {(data.candidates ?? []).map((candidate) => (
              <div key={candidate.vout} className="row">
                <span>
                  {formatUnits(candidate.amount_btc)} BTC {t.btcTo} <code>{candidate.address_masked}</code>
                </span>
                <button type="button" onClick={() => void answer(candidate.vout, true)} disabled={busy}>
                  {t.changeOwn}
                </button>
                <button type="button" className="secondary" onClick={() => void answer(candidate.vout, false)} disabled={busy}>
                  {t.changePayee}
                </button>
              </div>
            ))}
            <ErrorNotice error={error} />
          </div>
        )
      }
    </Loading>
  );
}

/** Tokens hidden as spam (D187): never priced, never in the net worth. „Kein Spam“ shows one
 * again and proposes its transactions for confirmation. */
export function HiddenTokens({ accountId, version, onChanged }: { accountId: string; version: number; onChanged: () => void }) {
  const load = useCallback(
    () =>
      ok(
        api.GET("/api/wallets/{account_id}/hidden-tokens", {
          params: { path: { account_id: accountId } },
        }),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [accountId, version],
  );
  const tokens = useLoad(load);
  const t = useT(wallet);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function promote(assetId: string) {
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/assets/{asset_id}/promote", {
          params: { path: { asset_id: assetId } },
        }),
      );
      tokens.reload();
      onChanged();
      notifyInboxChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Loading state={tokens}>
      {(list) =>
        list.length === 0 ? null : (
          <details className="k-card k-top k-tone-cn wallet-fold">
            <summary>
              <strong>{t.hiddenTokens(list.length)}</strong>
            </summary>
            <p className="muted">{t.hiddenIntro}</p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>{t.colChain}</th>
                    <th>{t.colToken}</th>
                    <th className="num">{t.colQuantity}</th>
                    <th aria-label={t.colActions} />
                  </tr>
                </thead>
                <tbody>
                  {list.map((token) => (
                    <tr key={token.asset_id}>
                      <td>{CHAIN[token.chain]}</td>
                      <td>{token.name}</td>
                      <td className="num">{formatUnits(token.units)}</td>
                      <td>
                        <button type="button" className="secondary" onClick={() => void promote(token.asset_id)} disabled={busy}>
                          {t.notSpam}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <ErrorNotice error={error} />
          </details>
        )
      }
    </Loading>
  );
}

/** The transactions a person answered or confirmed (newest first). „Antwort zurücknehmen“
 * keeps the answer in the history and proposes the transaction again as the sync first read
 * it, so the card shows above once more; not while a transfer link uses its legs. `byApp`
 * (phase 10 §7.42 (c), D598 amended): the transactions under a cent the app booked, in their
 * own fold „Von der App gebucht“ with the same button. */
export function AnsweredGroups({
  accountId,
  version,
  onChanged,
  byApp = false,
}: {
  accountId: string;
  version: number;
  onChanged: () => void;
  byApp?: boolean;
}) {
  const load = useCallback(
    () =>
      ok(
        api.GET("/api/wallets/{account_id}/answered", {
          params: { path: { account_id: accountId }, query: { by: byApp ? "app" : "person" } },
        }),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [accountId, version, byApp],
  );
  const groups = useLoad(load);
  const t = useT(wallet);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function undo(group: WalletAnsweredGroup) {
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/groups/{group_id}/undo", {
          params: { path: { group_id: group.id } },
        }),
      );
      groups.reload();
      onChanged();
      notifyInboxChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Loading state={groups}>
      {(list) =>
        list.length === 0 ? null : (
          <details className="k-card k-top k-tone-cn wallet-fold">
            <summary>
              <strong>{byApp ? t.appBookedTransactions(list.length) : t.answeredTransactions(list.length)}</strong>
            </summary>
            <p className="muted">{byApp ? t.appBookedIntro : t.answeredIntro}</p>
            <ul className="checklist-items">
              {list.map((group) => (
                <li key={group.id} className="checklist-item">
                  <div className="row">
                    <span>
                      <strong>
                        {CHAIN[group.chain]} · {formatDateTime(group.occurred_at)}
                      </strong>{" "}
                      {group.text}
                    </span>
                    {group.undoable ? (
                      <button type="button" className="secondary" onClick={() => void undo(group)} disabled={busy}>
                        {t.undoAnswer}
                      </button>
                    ) : (
                      <span className="muted">{t.linkedNotUndoable}</span>
                    )}
                  </div>
                </li>
              ))}
            </ul>
            <ErrorNotice error={error} />
          </details>
        )
      }
    </Loading>
  );
}
