"use client";

// The account page's statements and duplicates as cards (phase 10 §7.36 (c), D477, mockup 35b
// frames 10, 13 and 14): „Importierte Kontoauszüge“ as one card (the flagged ones first, the
// plain ones folded), a statement's panel (its balance, the field to correct it, why it does not
// add up, the file, „Anfangssaldo daraus übernehmen“), and the possible duplicates as a card per
// pair. The figures are the API's (principle 1); the balance form and the opening button are the
// ones of accounts.tsx.
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import { ruleCodeText } from "@/api/errors";
import type { Document, PossibleDuplicate, StatementImport, Transaction } from "@/api/schemas";
import { BalanceForm, canDeclareBalance, OpeningFromClosing, period, previousReconciled } from "@/components/accounts";
import { CardIcon } from "@/components/cardIcon";
import { documentLabel } from "@/components/documents";
import { Button, Card, CardHead, Chip, Fold, LinkRow, PanelBody, PanelHead, RowList, type CardLink, type Tone } from "@/components/kit";
import { BALANCE_SOURCE, DUPLICATE_STATUS, IMPORT_STATUS, STATEMENT_FORMAT } from "@/components/labels";
import { OnTopLink } from "./RecordPanels";
import { useFormat, useT } from "@/i18n";
import { accountCards } from "@/i18n/accountCards";
import { accountForms } from "@/i18n/accountForms";
import { statements } from "@/i18n/accounts";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { differsFromBank } from "@/lib/payee";

import "./accountCards.css";

const STATUS_TONE: Record<StatementImport["status"], Tone> = { reconciled: "up", imported: "warn", unreconciled: "down", failed: "down" };

/** The status of an import as a chip: „abgestimmt“, „Saldo fehlt“, „nicht abgestimmt“. */
export function StatusChip({ statementImport }: { statementImport: StatementImport }) {
  return <Chip tone={STATUS_TONE[statementImport.status]}>{IMPORT_STATUS[statementImport.status]}</Chip>;
}

const VISIBLE_STATEMENTS = 4;

/** „Importierte Kontoauszüge“: one row per import (period, file and lines, the closing balance,
 * its status), the flagged ones first, then the newest; a tap opens the statement's panel. */
export function StatementsCard({
  imports,
  documents,
  link,
}: {
  imports: StatementImport[];
  documents: Map<string, Document>;
  link: (id: string) => CardLink;
}) {
  const c = useT(accountCards);
  const t = useT(statements);
  const f = useFormat();
  if (imports.length === 0) {
    return (
      <Card variant="top" tone="cfe">
        <CardHead icon={<CardIcon name="list" />}>{c.statementsCardTitle}</CardHead>
        <span className="k-one">{t.noImports}</span>
      </Card>
    );
  }
  const flagged = (imp: StatementImport) => imp.status !== "reconciled";
  const sorted = [...imports].sort(
    (a, b) => Number(flagged(b)) - Number(flagged(a)) || (b.last_booking_on ?? "").localeCompare(a.last_booking_on ?? "") || b.created_at.localeCompare(a.created_at),
  );
  const row = (imp: StatementImport) => {
    const document = documents.get(imp.document_id);
    const file = document ? documentLabel(document) : t.file;
    return (
      <LinkRow
        key={imp.id}
        link={link(imp.id)}
        label={period(imp, f)}
        sub={
          <>
            {c.statementFile(`${document?.source === "bank_sync" ? t.viaBankSync : ""}${file}`, c.statementLines(imp.lines_total))}
            <span className="k-chips statement-status">
              <StatusChip statementImport={imp} />
            </span>
          </>
        }
        figure={imp.declared_closing != null ? f.money(imp.declared_closing) : "–"}
      />
    );
  };
  return (
    <Card variant="top" tone="cfe">
      <CardHead icon={<CardIcon name="list" />}>{c.statementsCardTitle}</CardHead>
      <Fold
        openLabel={`${c.foldStatements(sorted.length)} ▾`}
        closeLabel={`${c.foldLess} ▴`}
        more={sorted.length > VISIBLE_STATEMENTS ? <RowList>{sorted.slice(VISIBLE_STATEMENTS).map(row)}</RowList> : undefined}
      >
        <RowList label={c.statementsCardTitle}>{sorted.slice(0, VISIBLE_STATEMENTS).map(row)}</RowList>
      </Fold>
    </Card>
  );
}

function FigureLine({ label, value }: { label: ReactNode; value: ReactNode }) {
  return (
    <div className="k-row k-two">
      <span className="k-label">
        <span>{label}</span>
      </span>
      <span className="k-fig">{value}</span>
    </div>
  );
}

/** A statement's panel (frame 13). */
export function StatementPanelBody({
  statementImport: imp,
  imports,
  document,
  accountId,
  onChanged,
}: {
  statementImport: StatementImport;
  imports: StatementImport[];
  document: Document | undefined;
  accountId: string;
  onChanged: () => void;
}) {
  const c = useT(accountCards);
  const t = useT(statements);
  const f = useFormat();
  const code = imp.error_code;
  const wrong = imp.status === "unreconciled" || imp.status === "failed";
  const gapAfter = code === "statement.opening_mismatch" && imp.derived_opening_balance == null ? previousReconciled(imp, imports) : null;
  const tone: Tone = STATUS_TONE[imp.status];
  return (
    <>
      <PanelHead
        eyebrow={c.statementEyebrow(period(imp, f))}
        number={imp.declared_closing != null ? f.money(imp.declared_closing) : "–"}
        tone={tone === "up" ? "cfe" : tone}
        chips={
          <>
            <StatusChip statementImport={imp} />
            <Chip nb>{c.statementLines(imp.lines_total)}</Chip>
          </>
        }
        sub={c.closingFromFile(BALANCE_SOURCE[imp.balance_source])}
      />
      <PanelBody>
        {canDeclareBalance(imp) ? (
          <Card variant="top" tone="cw">
            <CardHead icon={<CardIcon name="pencil" />}>{imp.declared_closing == null ? t.enterClosing : t.correctClosing}</CardHead>
            <BalanceForm statementImport={imp} onDone={onChanged} />
          </Card>
        ) : null}
        {wrong ? (
          <Card variant="top" tone="co">
            <CardHead icon={<CardIcon name="list" />}>{c.whyNotTitle}</CardHead>
            {code ? (
              <span className="k-one">
                {ruleCodeText(code) ?? t.error} <code className="error-code">{code}</code>
              </span>
            ) : null}
            <RowList>
              {code === "statement.opening_mismatch" ? (
                <>
                  <FigureLine label={c.openingInFile} value={f.money(imp.declared_opening)} />
                  <FigureLine label={c.computed} value={f.money(imp.computed_opening)} />
                </>
              ) : null}
              {code === "statement.unreconciled" || code === "statement.opening_mismatch" ? (
                <>
                  <FigureLine label={c.closingAtBank} value={f.money(imp.declared_closing)} />
                  <FigureLine label={c.computed} value={f.money(imp.computed_closing)} />
                </>
              ) : null}
            </RowList>
            {gapAfter?.last_booking_on && imp.first_booking_on ? (
              <p className="notice notice-warn">{t.missingStatement(f.date(gapAfter.last_booking_on), f.date(imp.first_booking_on))}</p>
            ) : null}
          </Card>
        ) : null}
        <Card variant="top" tone="cfe">
          <CardHead icon={<CardIcon name="file" />}>{c.theFileTitle}</CardHead>
          <RowList>
            <FigureLine
              label={c.fileLabel}
              value={<OnTopLink href={`/documents/${imp.document_id}`}>{document ? documentLabel(document) : t.file}</OnTopLink>}
            />
            <FigureLine
              label={c.importedLabel}
              value={`${f.date(imp.created_at.slice(0, 10))} · ${document?.source === "bank_sync" ? t.viaBankSync.replace(/ · $/, "") : STATEMENT_FORMAT[imp.format]}`}
            />
          </RowList>
          {imp.lines_new > 0 ? (
            <Link className="account-card-action" href={`/accounts/${accountId}?tab=umsaetze&import=${imp.id}`}>
              {t.showNewLines(imp.lines_new)}
            </Link>
          ) : null}
        </Card>
        <OpeningFromClosing statementImport={imp} onDone={onChanged} />
      </PanelBody>
    </>
  );
}

// --- possible duplicates ------------------------------------------------------------------

function DuplicateLine({ caption, line, imp }: { caption: string; line: Transaction; imp: StatementImport | undefined }) {
  const t = useT(statements);
  const f = useFormat();
  return (
    <div className={line.excluded_as_duplicate_of ? "dup-line excluded" : "dup-line"}>
      <span className="dup-caption">{caption}</span>
      <span className="dup-text">
        <strong>
          {f.date(line.booking_date)} {line.payee_name ?? line.counterparty_name ?? "–"}
        </strong>
        {differsFromBank(line.payee_name, line.counterparty_name) ? (
          <span className="k-sub">{line.counterparty_name}</span>
        ) : null}
        <span>{f.money(line.amount)}</span>
        {line.purpose ? <span>{line.purpose}</span> : null}
        <span className="k-sub">{imp ? t.importedVia(STATEMENT_FORMAT[imp.format], f.dateTime(imp.created_at)) : "–"}</span>
      </span>
    </div>
  );
}

/** The two lines and „Zusammenführen“ / „Beide behalten“. `bare` (phase 10 §7.42 (b)): without
 * its own card, inside Zu prüfen's action card, whose title already asks (no table to scroll
 * sideways on a phone). */
export function DuplicateCard({
  pair,
  first,
  later,
  imports,
  onDecided,
  bare = false,
}: {
  pair: PossibleDuplicate;
  first: Transaction;
  later: Transaction;
  imports: Map<string, StatementImport>;
  onDecided: () => void;
  bare?: boolean;
}) {
  const t = useT(statements);
  const c = useT(accountCards);
  const f = useFormat();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function decide(status: "merged" | "kept_both") {
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/possible-duplicates/{possible_duplicate_id}", {
          params: { path: { possible_duplicate_id: pair.id } },
          body: { status },
        }),
      );
      onDecided();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const body = (
    <>
      <DuplicateLine caption={t.firstImported} line={first} imp={imports.get(first.import_id)} />
      <DuplicateLine caption={t.laterImported} line={later} imp={imports.get(later.import_id)} />
      {pair.status === "open" ? (
        <div className="k-btns dup-buttons">
          <Button disabled={busy} onClick={() => void decide("merged")}>
            {t.merge}
          </Button>
          <Button secondary disabled={busy} onClick={() => void decide("kept_both")}>
            {t.keepBoth}
          </Button>
        </div>
      ) : (
        <span className="k-chips">
          <Chip neutral>{DUPLICATE_STATUS[pair.status]}</Chip>
          {pair.decided_at ? <span className="k-one">{t.decidedOn(f.dateTime(pair.decided_at))}</span> : null}
        </span>
      )}
      <ErrorNotice error={error} />
    </>
  );
  if (bare) return <div className="stack">{body}</div>;
  return (
    <Card variant="top" tone="cw">
      <CardHead icon={<CardIcon name="copy" />}>{c.duplicateTitle}</CardHead>
      {body}
    </Card>
  );
}

/** The possible duplicates whose lines are on this account (GET /possible-duplicates is per
 * workspace and names transaction ids only, so they are matched against the account's
 * transactions): the open ones to decide as a card each, the explanation as one fold, the decided
 * ones counted and folded away (frame 14). */
export function DuplicateCards({
  duplicates,
  transactions,
  imports,
  onDecided,
}: {
  duplicates: PossibleDuplicate[];
  transactions: Map<string, Transaction>;
  imports: Map<string, StatementImport>;
  onDecided: () => void;
}) {
  const t = useT(statements);
  const c = useT(accountCards);
  const shown = duplicates.flatMap((pair) => {
    const first = transactions.get(pair.transaction_id);
    const later = transactions.get(pair.other_transaction_id);
    return first && later ? [{ pair, first, later }] : [];
  });
  const open = shown.filter((entry) => entry.pair.status === "open");
  const decided = shown.filter((entry) => entry.pair.status !== "open");
  const card = ({ pair, first, later }: (typeof shown)[number]) => (
    <DuplicateCard key={pair.id} pair={pair} first={first} later={later} imports={imports} onDecided={onDecided} />
  );
  return (
    <div className="k-stack">
      {open.length === 0 ? <p className="muted">{t.noOpenDuplicates}</p> : open.map(card)}
      {open.length > 0 ? (
        <Card variant="top" tone="cfe">
          <CardHead icon={<CardIcon name="info" />}>{c.explainTitle}</CardHead>
          <details className="dup-explain">
            <summary>{c.duplicatesQuestion}</summary>
            <p className="muted">{t.duplicatesExplain}</p>
          </details>
        </Card>
      ) : null}
      {decided.length > 0 ? (
        <details>
          <summary>{t.alreadyDecided(decided.length)}</summary>
          <div className="k-stack">{decided.map(card)}</div>
        </details>
      ) : null}
    </div>
  );
}

/** The account page's check of a flagged statement or a waiting duplicate, as the notice that
 * leads to the tab (the card „Mögliche Doppelbuchungen wartet“). */
export function DuplicatesNotice({ count, href }: { count: number; href: string }) {
  const t = useT(accountForms);
  return (
    <div className="notice notice-warn">
      <p>
        {t.duplicatesWaiting(count)}
        <Link href={href} data-back="none">{t.duplicatesCheck}</Link>.
      </p>
    </div>
  );
}
