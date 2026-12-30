"use client";

// Konten › Umsätze (phase 10 D269, mockup 16-C2): the account's month card on top, its figures
// from GET /accounts/{id}/month (the closing balance, Eingänge and Ausgänge without the
// transfers between own accounts, the transfers in and out, the lines not booked yet), never
// summed here (principle 1); below it the month's lines from GET /accounts/{id}/transactions,
// grouped by booking day (grouping, not a sum), each with its status in words („Gebucht“,
// „Offen“, „Vorschlag prüfen“, never a dot). A tapped line opens in the detail panel (D267)
// with what Zu prüfen offers for it: the allocation editor (AllocationPanel) for a line that
// can be booked, the link to its possible duplicate or its statement otherwise.
//
// The month is ?monat=YYYY-MM, by default the month of the newest line (an account whose last
// statement is months old opens on it, not on an empty running month). Two older entries keep
// working: ?import=<id> (the lines one statement stored, from an import row and the Bankabruf
// card) and ?von=…&bis=… (a booking-date range, from Planung's months); both list the lines
// without the month card.
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo, useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import { ApiError, ruleCodes } from "@/api/errors";
import type { Account, Owner, OwnershipShare, Transaction } from "@/api/schemas";
import { AllocationPanel } from "@/components/allocations";
import { CardIcon } from "@/components/cardIcon";
import { DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
import { Card, CardHead, Chip, Fold, LinkRow, RowList } from "@/components/kit";
import { formatSharePercent, todayIso } from "@/components/format";
import { ALLOCATION_CATEGORY } from "@/components/labels";
import { applyHeldKind, PaymentKindCard, type PaymentKind } from "@/components/paymentKind";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { LOCALE_TAG, useFormat, useLocale, useT, type Formatter } from "@/i18n";
import { accountCards } from "@/i18n/accountCards";
import { accounts as catalogue } from "@/i18n/accounts";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { notifyInboxChanged } from "@/lib/inboxCount";
import { differsFromBank } from "@/lib/payee";
import { zuPruefen } from "@/i18n/zuPruefen";

import "./accountScreens.css";

type Messages = (typeof catalogue)["de"];
type LineFilter = "all" | "open" | "assigned";

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** The owners of an account in a few words: a name, „gemeinsam 50/50“, or names with shares. */
export function ownersText(shares: OwnershipShare[] | null | undefined, owners: Owner[], t: Messages): string {
  const list = shares ?? [];
  if (list.length === 0) return t.ownersMissing;
  const name = (ownerId: string) => owners.find((owner) => owner.id === ownerId)?.full_name ?? "?";
  const half = (share: OwnershipShare) => share.share_numerator * 2 === share.share_denominator;
  if (list.length === 2 && list.every(half)) return t.together;
  const [only] = list;
  if (list.length === 1 && only && only.share_numerator === only.share_denominator) return name(only.owner_id);
  return list
    .map((share) => `${name(share.owner_id)} ${formatSharePercent({ numerator: share.share_numerator, denominator: share.share_denominator })}`)
    .join(", ");
}

function isCredit(amount: string): boolean {
  return !amount.startsWith("-") && !/^0+(\.0+)?$/.test(amount);
}

/** „+1.400,00 €“ for a credit, the minus sign the amount carries otherwise. */
export function signed(f: Formatter, amount: string): string {
  return `${isCredit(amount) ? "+" : ""}${f.money(amount)}`;
}

/** A positive figure the API sends as an outflow („614.79“ for Ausgänge) with its minus. */
function outflow(f: Formatter, amount: string): string {
  return /^0+(\.0+)?$/.test(amount) ? f.money(amount) : f.money(`-${amount}`);
}

function matches(line: Transaction, filter: LineFilter): boolean {
  switch (filter) {
    case "open":
      // A proposal that waits is still open to decide (Q-O310); it keeps its own word in its row.
      return ["open", "proposed", "duplicate_open", "not_reconciled"].includes(line.allocation_status);
    case "assigned":
      return line.allocation_status === "confirmed";
    default:
      return true;
  }
}

/** A day as the list's heading: „Donnerstag, 19. November“ / „Thursday, 19 November“. */
function useDayHeading(): (iso: string) => string {
  const locale = useLocale();
  return useMemo(() => {
    const format = new Intl.DateTimeFormat(LOCALE_TAG[locale], { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
    return (iso: string) => format.format(new Date(`${iso}T00:00:00Z`));
  }, [locale]);
}

function currentMonth(): string {
  return todayIso().slice(0, 7);
}

function categoriesOf(line: Transaction): string {
  return line.allocation_categories.map((category) => ALLOCATION_CATEGORY[category]).join(" + ");
}

/** What a line's category column says. */
function categoryText(line: Transaction, t: Messages): string {
  if (line.returned_with) return t.returned;
  const categories = categoriesOf(line);
  if (line.allocation_status === "confirmed") return categories || t.statusBooked;
  if (line.allocation_status === "proposed") return categories ? t.proposal(categories) : t.statusReview;
  if (line.allocation_status === "excluded") return "";
  return t.noCategory;
}

interface LinesData {
  lines: Transaction[];
  /** The waiting inbox items' reasoning and question per line, for the panel. */
  asked: Map<string, { reasoning: string | null; question: string | null }>;
  owners: Owner[];
  allAccounts: Account[];
}

async function loadLines(accountId: string, importId: string | null, from: string | null, to: string | null): Promise<LinesData> {
  const [lines, items, owners, allAccounts] = await Promise.all([
    ok(
      api.GET("/api/accounts/{account_id}/transactions", {
        params: { path: { account_id: accountId }, query: { import_id: importId, booked_from: from, booked_to: to } },
      }),
    ),
    ok(api.GET("/api/inbox")),
    ok(api.GET("/api/owners")),
    ok(api.GET("/api/accounts")),
  ]);
  const asked = new Map<string, { reasoning: string | null; question: string | null }>();
  for (const item of items) {
    if (item.transaction_id) asked.set(item.transaction_id, { reasoning: item.ai_off ? null : (item.reasoning ?? null), question: item.question ?? null });
  }
  return { lines, asked, owners, allAccounts };
}

export function AccountLinesView({
  account,
  tabs,
}: {
  account: Account;
  /** The account page's tab bar, shown under the heading. */
  tabs: ReactNode;
}) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const f = useFormat();
  const router = useRouter();
  const search = useSearchParams();
  const importId = search.get("import");
  const fromParam = search.get("von");
  const toParam = search.get("bis");
  const from = fromParam && DAY.test(fromParam) ? fromParam : null;
  const to = toParam && DAY.test(toParam) ? toParam : null;
  const ranged = !importId && (from !== null || to !== null);
  const requested = search.get("monat");

  const load = useCallback(() => loadLines(account.id, importId, ranged ? from : null, ranged ? to : null), [account.id, importId, ranged, from, to]);
  const loaded = useLoad(load);
  const switcher = useDetail("konto");
  const lineDetail = useDetail("umsatz");
  const dayHeading = useDayHeading();

  const href = (params: Record<string, string>) => `/accounts/${account.id}?${new URLSearchParams({ tab: "umsaetze", ...params }).toString()}`;

  const switchPanelFor = (allAccounts: Account[]) =>
    switcher.id === "wechseln" ? (
      <DetailPanel title={t.switchTitle} backLabel={t.lines} onClose={switcher.close}>
        <div className="detail-rows">
          {allAccounts
            .filter((other) => other.kind !== "exchange" && other.kind !== "wallet")
            .map((other) => (
              <Link
                key={other.id}
                href={`/accounts/${other.id}?tab=umsaetze`}
                className="detail-row"
                aria-current={other.id === account.id ? "true" : undefined}
              >
                <span className="detail-row-text">
                  <span className="detail-row-title">{other.label}</span>
                  <span className="detail-row-sub">
                    {[other.provider ?? other.bank, other.iban_masked].filter(Boolean).join(" · ")}
                    {other.id === account.id ? ` · ${t.currentAccount}` : ""}
                  </span>
                </span>
              </Link>
            ))}
        </div>
      </DetailPanel>
    ) : null;

  return (
    <Loading state={loaded}>
      {({ lines, asked, allAccounts }) => {
        const switchPanel = switchPanelFor(allAccounts);
        // The months on offer: each month with a line, and the running one; never a later one.
        const running = currentMonth();
        const months = [...new Set([running, ...lines.map((line) => line.booking_date.slice(0, 7))])]
          .filter((month) => month <= running)
          .sort()
          .reverse();
        const newest = lines.length > 0 ? lines.map((line) => line.booking_date.slice(0, 7)).sort().reverse()[0] : running;
        const fallback = newest && newest <= running ? newest : running;
        const month = requested && MONTH.test(requested) && requested <= running ? requested : fallback;
        const monthMode = !importId && !ranged;
        const shown = monthMode ? lines.filter((line) => line.booking_date.startsWith(month)) : lines;
        const selected = lines.find((line) => line.id === lineDetail.id);
        const linePanel = selected ? (
          <DetailPanel title={selected.payee_name ?? selected.counterparty_name ?? selected.booking_text ?? t.noPayee} backLabel={t.lines} onClose={lineDetail.close}>
            <LinePanel
              line={selected}
              account={account}
              asked={asked.get(selected.id)}
              dayHeading={dayHeading}
              onSaved={() => {
                notifyInboxChanged();
                loaded.reload();
              }}
            />
          </DetailPanel>
        ) : null;
        return (
          <DetailLayout panel={switchPanel ?? linePanel}>
            <div className="lines-head">
              <div className="page-head">
                <h1>{account.label}</h1>
              </div>
              <div className="lines-back-row">
                <Link href="/accounts" className="lines-back">
                  ‹ {t.backToAccounts}
                </Link>
                <span className="spacer" />
                <a {...switcher.linkProps("wechseln")} className="lines-back">
                  {c.changeAccount}
                </a>
              </div>
            </div>
            {tabs}
            {monthMode ? (
              <MonthCard
                account={account}
                month={month}
                monthSelect={
                  <label className="lines-month">
                    <span className="visually-hidden">{t.month}</span>
                    <select
                      aria-label={t.month}
                      value={month}
                      onChange={(event) => router.replace(href({ monat: event.target.value }), { scroll: false })}
                    >
                      {months.map((value) => (
                        <option key={value} value={value}>
                          {f.month(value)}
                          {value === running ? ` (${t.runningMonth})` : ""}
                        </option>
                      ))}
                    </select>
                  </label>
                }
              />
            ) : null}
            {importId ? (
              <div className="notice notice-info">
                <p>
                  {t.onlyImport} <Link href={href({})}>{t.showAll}</Link>
                </p>
              </div>
            ) : null}
            {ranged ? (
              <div className="notice notice-info">
                <p>
                  {t.rangeOnly(f.date(from), f.date(to))} <Link href={href({})}>{t.showAll}</Link>
                </p>
              </div>
            ) : null}
            <LineList
              key={`${account.id}-${monthMode ? month : "all"}`}
              lines={shown}
              linkProps={lineDetail.linkProps}
              emptyText={monthMode ? t.noLines : t.noLinesRange}
            />
          </DetailLayout>
        );
      }}
    </Loading>
  );
}

/** The month card (frame 11): the month's net as the API computes it (`net`, Eingänge minus
 * Ausgänge without the transfers between own accounts), what came in and went out under it, the
 * balance and the transfers as grey lines; its head holds the month switch. */
function MonthCard({ account, month, monthSelect }: { account: Account; month: string; monthSelect: ReactNode }) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const f = useFormat();
  const load = useCallback(
    () => ok(api.GET("/api/accounts/{account_id}/month", { params: { path: { account_id: account.id }, query: { month } } })),
    [account.id, month],
  );
  const state = useLoad(load);
  const inFuture = (error: unknown) =>
    error instanceof ApiError && error.body !== null && ruleCodes(error.body).includes("account.month_in_future") ? t.monthInFuture : null;
  if (state.error && !state.data) return <ErrorNotice error={state.error} text={inFuture} />;
  const data = state.data;
  const name = f.month(month);
  const hasTransfers = data ? !/^0+(\.0+)?$/.test(data.transfers_in) || !/^0+(\.0+)?$/.test(data.transfers_out) : false;
  return (
    <Card variant="top" tone="cfe" label={name} className="month-main">
      <div className="month-head">
        <CardHead icon={<CardIcon name="list" />}>{monthSelect}</CardHead>
      </div>
      {data ? (
        <>
          <span className="k-xl month-net">{signed(f, data.net)}</span>
          <span className="k-one">
            {c.monthIn(signed(f, data.incoming))} · {c.monthOut(outflow(f, data.outgoing))}
          </span>
          <span className="k-chips">
            {data.closing_balance != null && data.closing_as_of ? (
              <Chip nb>{c.monthBalance(f.date(data.closing_as_of), f.money(data.closing_balance))}</Chip>
            ) : (
              <Chip neutral>{t.noBalance}</Chip>
            )}
            {data.open_lines > 0 ? <Chip tone="warn">{c.openChip(data.open_lines)}</Chip> : null}
          </span>
          {hasTransfers ? <span className="k-one">{c.monthTransfers(signed(f, data.transfers_in), outflow(f, data.transfers_out))}</span> : null}
        </>
      ) : (
        <span className="k-one">…</span>
      )}
    </Card>
  );
}

/** The day as „04.12.“ for a row's grey line. */
function useShortDay(): (iso: string) => string {
  const locale = useLocale();
  return useMemo(() => {
    const format = new Intl.DateTimeFormat(LOCALE_TAG[locale], { day: "2-digit", month: "2-digit", timeZone: "UTC" });
    return (iso: string) => format.format(new Date(`${iso}T00:00:00Z`));
  }, [locale]);
}

const VISIBLE_ROWS = 4;

/** The bookings as a card (frame 11): a search, the chips „alle“, „offen“, „zugeordnet“ and one
 * row per booking: payee, its day and category as one short line, the amount, „›“; four rows
 * show, the rest folds. A tap opens the payment panel. */
function LineList({
  lines,
  linkProps,
  emptyText,
}: {
  lines: Transaction[];
  linkProps: ReturnType<typeof useDetail>["linkProps"];
  emptyText: string;
}) {
  const t = useT(catalogue);
  const c = useT(accountCards);
  const f = useFormat();
  const shortDay = useShortDay();
  const [filter, setFilter] = useState<LineFilter>("all");
  const [query, setQuery] = useState("");
  const needle = query.trim().toLocaleLowerCase();
  const found = (line: Transaction) =>
    needle === "" ||
    [line.payee_name, line.counterparty_name, line.purpose, line.booking_text, categoriesOf(line)].some((text) => text?.toLocaleLowerCase().includes(needle));
  const shown = lines.filter((line) => matches(line, filter) && found(line));
  const filters: { key: LineFilter; label: string }[] = [
    { key: "all", label: c.chipAll },
    { key: "open", label: c.chipOpen },
    { key: "assigned", label: c.chipAssigned },
  ];
  const row = (line: Transaction) => {
    const payee = line.payee_name ?? line.counterparty_name ?? line.booking_text ?? t.noPayee;
    const rawBank = differsFromBank(line.payee_name, line.counterparty_name) ? line.counterparty_name : null;
    // A line that is not booked says why in one chip: open, a proposal to check, a possible
    // duplicate, not reconciled, or merged into its twin (nothing the old list said is lost).
    const chip: { text: string; tone: "warn" | "neutral" } | null = {
      proposed: { text: c.rowReview, tone: "warn" as const },
      open: { text: c.rowOpen, tone: "warn" as const },
      duplicate_open: { text: t.statusDuplicate, tone: "warn" as const },
      not_reconciled: { text: t.statusNotReconciled, tone: "neutral" as const },
      excluded: { text: t.statusExcluded, tone: "neutral" as const },
    }[line.allocation_status as string] ?? null;
    const sub: ReactNode = chip ? (
      <>
        <span className="row-day">{shortDay(line.booking_date)}</span> · {chip.tone === "warn" ? <Chip tone="warn">{chip.text}</Chip> : <Chip neutral>{chip.text}</Chip>}
        {rawBank ? <span className="row-bank"> · {rawBank}</span> : null}
      </>
    ) : rawBank ? (
      <>
        {`${shortDay(line.booking_date)} · ${categoryText(line, t)}`}
        <span className="row-bank"> · {rawBank}</span>
      </>
    ) : (
      `${shortDay(line.booking_date)} · ${categoryText(line, t)}`
    );
    return (
      <LinkRow
        key={line.id}
        link={linkProps(line.id)}
        label={payee}
        sub={sub}
        figure={<span className={isCredit(line.amount) ? "amount-in" : undefined}>{signed(f, line.amount)}</span>}
      />
    );
  };
  const first = shown.slice(0, VISIBLE_ROWS);
  const rest = shown.slice(VISIBLE_ROWS);

  return (
    <>
      <label className="lines-search">
        <CardIcon name="search" />
        <span className="visually-hidden">{c.searchLines}</span>
        <input type="search" value={query} placeholder={c.searchLines} onChange={(event) => setQuery(event.target.value)} autoComplete="off" />
      </label>
      <div className="lines-chips" role="group" aria-label={t.filterLabel}>
        {filters.map(({ key, label }) => (
          <button key={key} type="button" className={key === filter ? "chip chip-on" : "chip"} aria-pressed={key === filter} onClick={() => setFilter(key)}>
            {label} <span className="chip-count">{f.count(lines.filter((line) => matches(line, key)).length)}</span>
          </button>
        ))}
      </div>
      {lines.length === 0 ? (
        <p className="muted">{emptyText}</p>
      ) : shown.length === 0 ? (
        <p className="muted">{t.noLinesFilter}</p>
      ) : (
        <Card variant="top" tone="cfe">
          <CardHead icon={<CardIcon name="list" />}>{c.linesCardTitle}</CardHead>
          <Fold
            openLabel={`${c.foldMore(shown.length)} ▾`}
            closeLabel={`${c.foldLess} ▴`}
            more={rest.length > 0 ? <RowList>{rest.map(row)}</RowList> : undefined}
          >
            <RowList label={c.linesCardTitle}>{first.map(row)}</RowList>
          </Fold>
        </Card>
      )}
    </>
  );
}

function LinePanel({
  line,
  account,
  asked,
  onSaved,
  dayHeading,
}: {
  line: Transaction;
  account: Account;
  asked: { reasoning: string | null; question: string | null } | undefined;
  onSaved: () => void;
  dayHeading: (iso: string) => string;
}) {
  const t = useT(catalogue);
  const f = useFormat();
  // Each save of the booking reads the payment's one-off parts again: a new category can make a
  // part markable or take its button away (phase 10 §7.12 (b)).
  const [saves, setSaves] = useState(0);
  // §7.55 4 (D661): „So zählt die Zahlung“ as in Zu prüfen; a payment not confirmed yet holds the
  // choice and writes it after „Bestätigen“ (applyHeldKind), as the inbox page does.
  const z = useT(zuPruefen);
  const [held, setHeld] = useState<PaymentKind>("normal");
  const [kindError, setKindError] = useState<unknown>(null);
  const [kindLost, setKindLost] = useState(false);
  const privatePayment = account.purpose !== "rental" && line.amount.startsWith("-");
  const meta = <p className="muted">{t.linePanelMeta(dayHeading(line.booking_date), account.label)}</p>;
  const facts = (
    <dl className="line-facts">
      <div>
        <dt>{t.payee}</dt>
        <dd>
          {line.payee_name ?? line.counterparty_name ?? t.noPayee}
          {line.counterparty_iban_masked ? <span className="cell-detail"> {line.counterparty_iban_masked}</span> : null}
          {differsFromBank(line.payee_name, line.counterparty_name) ? (
            <div className="cell-detail">{line.counterparty_name}</div>
          ) : null}
        </dd>
      </div>
      <div>
        <dt>{t.purpose}</dt>
        <dd>{line.purpose || t.noPurpose}</dd>
      </div>
      {line.booking_text ? (
        <div>
          <dt>{t.bookingText}</dt>
          <dd>{line.booking_text}</dd>
        </div>
      ) : null}
      {line.value_date && line.value_date !== line.booking_date ? (
        <div>
          <dt>{t.valueDate}</dt>
          <dd>{f.date(line.value_date)}</dd>
        </div>
      ) : null}
    </dl>
  );
  switch (line.allocation_status) {
    case "duplicate_open":
      return (
        <div className="stack">
          {meta}
          <p className={isCredit(line.amount) ? "line-panel-amount amount-in" : "line-panel-amount"}>{signed(f, line.amount)}</p>
          {facts}
          <p>{t.duplicateText}</p>
          <Link href={`/accounts/${line.account_id}?tab=doppelbuchungen`} className="button-link">
            {t.duplicateLink}
          </Link>
        </div>
      );
    case "not_reconciled":
      return (
        <div className="stack">
          {meta}
          <p className={isCredit(line.amount) ? "line-panel-amount amount-in" : "line-panel-amount"}>{signed(f, line.amount)}</p>
          {facts}
          <p>{t.notReconciledText}</p>
          <Link href={`/accounts/${line.account_id}?tab=kontoauszuege`} className="button-link">
            {t.notReconciledLink}
          </Link>
        </div>
      );
    case "excluded":
      return (
        <div className="stack">
          {meta}
          <p className="line-panel-amount">{signed(f, line.amount)}</p>
          {facts}
          <p className="muted">{t.excludedText}</p>
        </div>
      );
    default:
      return (
        <div className="stack">
          {meta}
          {line.returned_with ? <p className="muted">{t.returnedText(f.date(line.returned_with.booking_date))}</p> : null}
          {/* Zu prüfen's payment panel as built (§7.35, D463–D469: the stacked facts, the cards,
              the rule card), as mockup 35b draws a booking's panel; since §7.55 4 (D661, frame
              17.6k) with „So zählt die Zahlung“ in place of the plain one-off mark. */}
          <AllocationPanel
            key={line.id}
            transactionId={line.id}
            reasoning={asked?.reasoning}
            question={asked?.question}
            inbox
            kindSlot={
              /* Only a private payment can be one-off; the server names its parts (D307) and lists
                 none for a rental line. Read again after each save: a new category can make a part
                 markable or take it away (§7.12 (b)). */
              account.purpose === "rental" ? null : (
                <PaymentKindCard
                  key={`kind-${line.id}-${saves}`}
                  transactionId={line.id}
                  privatePayment={privatePayment}
                  held={held}
                  onHold={setHeld}
                  onChanged={onSaved}
                />
              )
            }
            onSaved={() => {
              const kind = held;
              setHeld("normal");
              setKindError(null);
              setKindLost(false);
              const written =
                kind === "normal"
                  ? Promise.resolve()
                  : applyHeldKind(line.id, kind).then(
                      (taken) => setKindLost(!taken),
                      (caught: unknown) => setKindError(caught),
                    );
              void written.then(() => {
                setSaves((n) => n + 1);
                onSaved();
              });
            }}
          />
          {kindLost ? <p className="muted">{z.heldNotSaved}</p> : null}
          <ErrorNotice error={kindError} />
        </div>
      );
  }
}
