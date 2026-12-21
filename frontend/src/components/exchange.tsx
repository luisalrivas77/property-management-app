"use client";

// An exchange account (phase 6 step 5a, D166 as amended, D178): the export upload, the to-dos,
// the coins it holds, the imports with „Bestand laut Börse eingeben“, and the movements with
// their answers. Every figure is shown as the API returns it (principle 1): the positions are
// the API's sums of the movements, nothing is added up here. No page shows a withdrawal's
// address or transaction hash, and none is stored for the address (D178 (2)).
import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState, type ChangeEvent, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import { ruleCodeText } from "@/api/errors";
import type {
  ExchangeImport,
  ExchangeMovementRow,
  ExchangeOverview,
  ExchangeUpload,
  ImportBalance,
  MovementImportBody,
  MovementKind,
} from "@/api/schemas";
import { formatter, translate, useT } from "@/i18n";
import { exchange as messages } from "@/i18n/exchange";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { notifyInboxChanged } from "@/lib/inboxCount";

import { statementMediaType } from "./accounts";
import { storeAsDocument, StoredAsDocument, UPLOAD_ACCEPT, type Uploaded as StoredUpload } from "./documents";
import { collector, Field, FormBanner, Submit, useFormErrors } from "./form";
import { linkedLine } from "./exchangeLinked";
import { formatDecimal } from "./format";
import { toDecimalString } from "./input";
import { MOVEMENT_KIND } from "./labels";
import { Button, Fold } from "./kit";
import { isPdfFile, usePdfPasswordPrompt } from "./PdfPasswordDialog";
import { ActionDialog } from "./ui";
import { useLoad } from "./useLoad";

// Shown amounts and dates follow the chosen language (German unchanged); read at call time.
const formatDate = (value: string | null | undefined) => formatter().date(value);

/** BISON's export is a CSV; Binance's and Kraken's come as a ZIP holding the CSV, or the CSV itself. */
export const EXCHANGE_EXPORT_ACCEPT = ".csv,.zip,text/csv,application/zip,application/x-zip-compressed";

export const HISTORY_MISSING = "exchange.withdrawal_history_missing";
// A history was checked after every open withdrawal and fits none: say why, not "upload it".
export const HISTORY_NO_MATCH = "exchange.withdrawal_history_no_match";
// D178 amended (4): a Binance export whose file name named no time zone, read as UTC.
export const TIME_ZONE_UNKNOWN = "exchange.time_zone_unknown";

/** A quantity as the API sends it ("0.0000996500") without its trailing zeros, in German:
 * "0,00009965". */
export function formatUnits(value: string | null | undefined): string {
  if (value == null || value === "") return "–";
  const plain = plainDecimal(value);
  const trimmed = plain.includes(".") ? plain.replace(/0+$/, "").replace(/\.$/, "") : plain;
  return formatDecimal(trimmed === "-0" ? "0" : trimmed);
}

/** A decimal string in plain notation: "0E-10" → "0.0000000000", "1E+2" → "100". The API
 * writes plain notation since 13 Nov 2026; this only guards against an exponent string, by
 * moving the decimal point in the text (never through a float). Anything else is returned as
 * it is. */
export function plainDecimal(value: string): string {
  const match = /^(-?)(\d*)(?:\.(\d*))?[eE]([+-]?\d+)$/.exec(value.trim());
  if (!match) return value;
  const [, sign = "", whole = "", fraction = "", exponent = "0"] = match;
  const digits = whole + fraction;
  const point = whole.length + Number(exponent);
  let text: string;
  if (point <= 0) text = `0.${"0".repeat(-point)}${digits}`;
  else if (point >= digits.length) text = digits + "0".repeat(point - digits.length);
  else text = `${digits.slice(0, point)}.${digits.slice(point)}`;
  const [integer = "", rest] = text.split(".");
  const cleaned = (integer.replace(/^0+(?=\d)/, "") || "0") + (rest !== undefined ? `.${rest}` : "");
  return sign + cleaned;
}

/** The UTC day of a timestamp the API sends ("2026-03-04T10:00:00Z" → "04.03.2026"), as the
 * API's own texts name it. */
export function day(value: string | null | undefined): string {
  return value ? formatDate(value.slice(0, 10)) : "–";
}

export function importPeriod(imp: ExchangeImport): string {
  if (!imp.first_at) return "–";
  const first = day(imp.first_at);
  const last = day(imp.last_at);
  return first === last ? first : `${first} – ${last}`;
}

interface Uploaded {
  upload: ExchangeUpload;
  /** The same bytes were imported before (200 for a transaction export): nothing was added. */
  existed: boolean;
  fileName: string;
}

/** POST /accounts/{id}/movement-imports as multipart, typed by its extension as a bank
 * statement is (a .csv from Windows would otherwise be sent as Excel). */
async function uploadExport(accountId: string, file: File): Promise<Uploaded> {
  const form = new FormData();
  form.append("file", new Blob([file], { type: statementMediaType(file) }), file.name);
  const { data, response } = await api.POST("/api/accounts/{account_id}/movement-imports", {
    params: { path: { account_id: accountId } },
    body: form as unknown as MovementImportBody,
  });
  const upload = data as ExchangeUpload;
  return { upload, existed: response.status === 200 && upload.movement_import != null, fileName: file.name };
}

/** An exchange export is a CSV or a ZIP (Binance, Kraken); a PDF, image or anything else is a document. */
function isExportFile(file: File): boolean {
  return /\.(csv|zip)$/i.test(file.name) || /csv|zip/.test(file.type);
}

/** The drop zone for an exchange's export; one notice per file afterwards. */
export function ExchangeExportUpload({
  accountId,
  provider,
  label,
  buttons,
  onImported,
}: {
  accountId: string;
  provider: string;
  label?: string;
  /** The exchange page's upload card (phase 10 §7.36, mockup 35b frame 19): one button per name,
   * the first filled, each opening the same file chooser, and no drop zone. */
  buttons?: string[];
  onImported: () => void;
}) {
  const t = useT(messages);
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [results, setResults] = useState<Uploaded[]>([]);
  const [stored, setStored] = useState<StoredUpload[]>([]);
  const pdfPassword = usePdfPasswordPrompt();
  const mountedRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  async function upload(files: FileList | null) {
    if (!files || files.length === 0) return;
    setBusy(true);
    setError(null);
    setResults([]);
    setStored([]);
    const list = Array.from(files);
    const batch = pdfPassword.createBatch();
    try {
      // One at a time, in the order chosen: Binance's transaction history must come before its
      // withdrawal history (exchange.transactions_first).
      for (const [index, file] of list.entries()) {
        if (!mountedRef.current) break;
        if (!isExportFile(file)) {
          // Not a CSV or ZIP export: any other document of the exchange is kept and read by the AI.
          const outcome = await batch.upload({
            fileName: file.name,
            remainingCount: list.length - index - 1,
            isPdf: isPdfFile(file),
            run: (password) => storeAsDocument(file, password),
          });
          if (!mountedRef.current) break;
          if (!outcome.skipped) setStored((previous) => [...previous, outcome.value]);
          continue;
        }
        const result = await uploadExport(accountId, file);
        if (!mountedRef.current) break;
        setResults((previous) => [...previous, result]);
      }
    } catch (caught) {
      if (mountedRef.current) setError(caught);
    } finally {
      batch.clear();
      if (mountedRef.current) {
        setBusy(false);
        if (input.current) input.current.value = "";
        onImported();
      }
    }
  }

  if (buttons) {
    return (
      <div className="exchange-upload">
        <input
          ref={input}
          id={inputId}
          type="file"
          accept={`${EXCHANGE_EXPORT_ACCEPT},${UPLOAD_ACCEPT}`}
          multiple
          hidden
          aria-label={label ?? t.uploadExport}
          disabled={busy}
          onChange={(event: ChangeEvent<HTMLInputElement>) => void upload(event.target.files)}
        />
        <div className="exchange-upload-buttons">
          {buttons.map((name, index) => (
            <Button key={name} secondary={index > 0} disabled={busy} onClick={() => input.current?.click()}>
              {busy ? t.readingIn : name}
            </Button>
          ))}
        </div>
        {results.map((result, index) => (
          <UploadResult key={index} result={result} />
        ))}
        {stored.map((result, index) => (
          <StoredAsDocument key={index} result={result} what={t.notAnExport} />
        ))}
        <ErrorNotice error={error} />
        {pdfPassword.dialog}
      </div>
    );
  }

  return (
    <div className="stack">
      <div
        className={over ? "dropzone over" : "dropzone"}
        onDragOver={(event) => {
          event.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setOver(false);
          void upload(event.dataTransfer.files);
        }}
      >
        <label htmlFor={inputId}>{busy ? t.readingIn : (label ?? t.uploadExport)}</label>
        <input
          ref={input}
          id={inputId}
          type="file"
          accept={`${EXCHANGE_EXPORT_ACCEPT},${UPLOAD_ACCEPT}`}
          multiple
          disabled={busy}
          onChange={(event: ChangeEvent<HTMLInputElement>) => void upload(event.target.files)}
        />
        <p className="muted hint">
          {provider === "Binance" ? t.binanceHint : provider === "Kraken" ? t.krakenHint : t.bisonHint}
        </p>
      </div>
      {results.map((result, index) => (
        <UploadResult key={index} result={result} />
      ))}
      {stored.map((result, index) => (
        <StoredAsDocument key={index} result={result} what={t.notAnExport} />
      ))}
      <ErrorNotice error={error} />
      {pdfPassword.dialog}
    </div>
  );
}

function UploadResult({ result }: { result: Uploaded }) {
  const t = useT(messages);
  const { upload, existed, fileName } = result;
  const imp = upload.movement_import;
  if (!imp) {
    // Binance's withdrawal history: it completes the withdrawals already read, no import.
    const done = upload.withdrawals_completed;
    return (
      <div className={`notice ${upload.withdrawals_open > 0 ? "notice-warn" : "notice-ok"}`} role="status">
        <p>
          {t.historyDone(fileName, done)}
          {upload.withdrawals_open > 0
            ? t.historyOpen(upload.withdrawals_open, ruleCodeText(upload.withdrawals_reason ?? HISTORY_NO_MATCH))
            : null}
        </p>
      </div>
    );
  }
  if (existed) {
    return (
      <div className="notice notice-info" role="status">
        <p>{t.alreadyRead(fileName)}</p>
      </div>
    );
  }
  return (
    <div className="notice notice-ok" role="status">
      <p>{t.readIn(fileName, imp.rows_new, imp.rows_skipped)}</p>
    </div>
  );
}

/** What GET /accounts/{id}/exchange and /movements return, loaded together. */
export async function loadExchange(accountId: string): Promise<{ overview: ExchangeOverview; movements: ExchangeMovementRow[] }> {
  const path = { params: { path: { account_id: accountId } } };
  const [overview, movements] = await Promise.all([
    ok(api.GET("/api/accounts/{account_id}/exchange", path)),
    ok(api.GET("/api/accounts/{account_id}/movements", path)),
  ]);
  return { overview, movements };
}

export function reconciledPill(reconciled: boolean | null | undefined) {
  const t = translate(messages);
  if (reconciled === true) return <span className="badge">{t.agrees}</span>;
  if (reconciled === false) return <span className="badge badge-danger">{t.differs}</span>;
  return <span className="badge badge-warn">{t.notEntered}</span>;
}

/** D178 (6) as amended: a EUR balance that agrees only within the rounding of the EUR legs
 * keeps its difference; say so instead of a bare "stimmt". */
export function roundingText(reconciled: boolean | null | undefined, difference: string | null | undefined): string | null {
  if (reconciled !== true || difference == null || /^-?0*\.?0*$/.test(difference)) return null;
  // Display only: the check itself is the backend's Decimal rule.
  const cents = Math.abs(Number(difference)) * 100;
  return translate(messages).withinRounding(cents);
}

/** The proposed coin withdrawals an import read (they carry its document). */
export function openWithdrawals(imp: ExchangeImport, movements: ExchangeMovementRow[]): number {
  return movements.filter(
    (movement) =>
      movement.document_id === imp.document_id && movement.kind === "internal_transfer_out" && movement.status === "proposed",
  ).length;
}

/** No body path maps to one coin's field (the API names a coin by its index), so every API
 * error is shown in the banner below the form. */
const HOLDINGS_KEYS: readonly string[] = [];

/** One field per coin the export holds or touched; POST /movement-imports/{id}/holdings. A
 * coin the export leaves at zero is pre-filled with 0; one typed before shows its value. */
export function HoldingsForm({ statementImport: imp, onDone }: { statementImport: ExchangeImport; onDone: () => void }) {
  const t = useT(messages);
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      (imp.balances ?? []).map((balance) => [
        balance.asset_id,
        balance.typed != null ? formatUnits(balance.typed).replace(/\./g, "") : /^-?0*\.?0*$/.test(plainDecimal(balance.held)) ? "0" : "",
      ]),
    ),
  );
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(HOLDINGS_KEYS);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    event.stopPropagation();
    const collected = collector();
    const balances: { asset_id: string; units: string }[] = [];
    for (const balance of imp.balances ?? []) {
      const raw = (values[balance.asset_id] ?? "").trim();
      if (raw === "") {
        collected.messages[balance.asset_id] = [t.enterHolding(balance.symbol)];
        continue;
      }
      const units = collected.take(balance.asset_id, toDecimalString(raw, 10));
      if (units !== undefined) balances.push({ asset_id: balance.asset_id, units });
    }
    if (!collected.ok) return form.invalid(collected.messages);
    setBusy(true);
    form.clear();
    try {
      await ok(
        api.POST("/api/movement-imports/{import_id}/holdings", {
          params: { path: { import_id: imp.id } },
          body: { balances },
        }),
      );
      onDone();
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <span className="k-one">{t.holdingsIntro(day(imp.last_at))}</span>
      {(imp.balances ?? []).map((balance) => (
        <Field
          key={balance.asset_id}
          id={`holding-${imp.id}-${balance.asset_id}`}
          label={t.symbolPerExchange(balance.symbol)}
          hint={t.heldPerExport(formatUnits(balance.held))}
          description={t.unitsHint}
          errors={form.of(balance.asset_id)}
        >
          <input
            type="text"
            inputMode="decimal"
            value={values[balance.asset_id] ?? ""}
            onChange={(e) => setValues((current) => ({ ...current, [balance.asset_id]: e.target.value }))}
            autoComplete="off"
          />
        </Field>
      ))}
      <Submit busy={busy} className="k-btn">
        {t.reconcile}
      </Submit>
      <FormBanner errors={form.errors} />
    </form>
  );
}

// --- „Differenz als Korrektur buchen“ (D178 amended, migration 0030) --------------------------

/** The account's newest import (by its last row): only there may a correction be booked
 * (exchange.correction_not_latest). The API sends the imports newest first. */
export function latestImportId(imports: ExchangeImport[]): string | undefined {
  return imports[0]?.id;
}

/** A signed quantity in German, "+" on an increase. */
function signedUnits(value: string | null | undefined): string {
  const text = formatUnits(value);
  return value != null && !value.startsWith("-") && text !== "0" ? `+${text}` : text;
}

/** „Differenz als Korrektur buchen“ in a dialog, for one coin whose typed balance differs. */
export function CorrectionDialog({
  statementImport,
  balance,
  onDone,
  label,
  buttonClass = "secondary",
}: {
  statementImport: ExchangeImport;
  balance: ImportBalance;
  onDone: () => void;
  label?: string;
  buttonClass?: string;
}) {
  const t = useT(messages);
  return (
    <ActionDialog label={label ?? t.bookCorrection} title={t.symbolCorrection(balance.symbol)} buttonClass={buttonClass}>
      {(close) => (
        <CorrectionForm
          statementImport={statementImport}
          balance={balance}
          onDone={() => {
            close();
            onDone();
          }}
        />
      )}
    </ActionDialog>
  );
}

const CORRECTION_KEYS: readonly string[] = ["reason"];

/** POST /movement-imports/{id}/corrections. The person writes only the reason: the amount is
 * the difference the API computed when the balance was typed (principle 1), shown here as
 * the API sent it. */
export function CorrectionForm({
  statementImport: imp,
  balance,
  onDone,
  kit = false,
}: {
  statementImport: ExchangeImport;
  balance: ImportBalance;
  onDone: () => void;
  /** Konten's card style (mockup 35b frame 21): the kit's button, the sentences as card lines. */
  kit?: boolean;
}) {
  const t = useT(messages);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(CORRECTION_KEYS);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    event.stopPropagation();
    const text = reason.trim();
    if (text.length < 3) return form.invalid({ reason: [t.reasonTooShort] });
    setBusy(true);
    form.clear();
    try {
      await ok(
        api.POST("/api/movement-imports/{import_id}/corrections", {
          params: { path: { import_id: imp.id } },
          body: { asset_id: balance.asset_id, reason: text },
        }),
      );
      onDone();
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  const difference = signedUnits(balance.difference_units);
  return (
    <form className="stack" onSubmit={submit} noValidate>
      <p>
        <strong>{balance.symbol}</strong>
        {t.correctionFigures(formatUnits(balance.typed), formatUnits(balance.held), difference, balance.symbol)}
      </p>
      {kit ? (
        <Fold openLabel={t.correctionMore} closeLabel={t.correctionLess} more={<p className="k-one">{t.correctionWhen} {t.correctionHow(difference, balance.symbol, day(imp.last_at))}</p>}>
          {null}
        </Fold>
      ) : (
        <>
          <p className="muted">{t.correctionWhen}</p>
          <p className="muted">{t.correctionHow(difference, balance.symbol, day(imp.last_at))}</p>
        </>
      )}
      <Field
        id={`correction-${imp.id}-${balance.asset_id}`}
        label={t.reason}
        hint={t.reasonHint}
        errors={form.of("reason")}
      >
        <textarea rows={2} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} autoComplete="off" />
      </Field>
      {kit ? (
        <Submit busy={busy} className="k-btn k-sec">
          {t.bookCorrectionButton}
        </Submit>
      ) : (
        <div className="row">
          <Submit busy={busy}>{t.bookCorrectionButton}</Submit>
        </div>
      )}
      <FormBanner errors={form.errors} />
    </form>
  );
}

/** The Zu prüfen card's action for an unreconciled export: the same dialog when exactly one
 * coin (not EUR) differs on the account's newest import, always the link to the account. */
export function ExchangeUnreconciledActions({
  accountId,
  importId,
  onDone,
}: {
  accountId: string;
  importId: string | null | undefined;
  onDone: () => void;
}) {
  const t = useT(messages);
  const load = useCallback(
    () => ok(api.GET("/api/accounts/{account_id}/exchange", { params: { path: { account_id: accountId } } })),
    [accountId],
  );
  const state = useLoad(load);
  const imports = state.data?.imports ?? [];
  const imp = imports.find((candidate) => candidate.id === importId);
  const wrong = (imp?.balances ?? []).filter((balance) => balance.reconciled === false);
  const [first] = wrong;
  const only = imp && imp.id === latestImportId(imports) && wrong.length === 1 && first && first.symbol !== "EUR" ? first : null;
  return (
    <>
      {imp && only ? <CorrectionDialog statementImport={imp} balance={only} onDone={onDone} buttonClass="" /> : null}
      <Link href={`/accounts/${accountId}`}>{t.checkExport}</Link>
    </>
  );
}

/** „Alle Auszahlungen gingen an eigene Wallets“ (D178 (4)): every proposed withdrawal of one
 * import confirmed as a transfer to an own wallet. */
export function ConfirmWithdrawals({ importId, count, onDone }: { importId: string; count?: number; onDone: () => void }) {
  const t = useT(messages);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/movement-imports/{import_id}/withdrawals/confirm", { params: { path: { import_id: importId } } }));
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button type="button" onClick={() => void confirm()} disabled={busy}>
        {busy
          ? t.saving
          : count != null && count > 1
            ? t.allWithdrawalsN(count)
            : count === 1
              ? t.oneWithdrawal
              : t.allWithdrawals}
      </button>
      <ErrorNotice error={error} />
    </>
  );
}

/** The answers to one proposed movement: „Stimmt“ keeps its kind, every other allowed kind
 * replaces it (POST /movements/{id}/confirm or /answer). An answer never teaches a deposit
 * address (D261, review fixes 16 Nov 2026): the answer does not show which wallet send it would
 * come from. A deposit answered „Übertrag von eigenem Konto“ waits on a transfer card in Zu
 * prüfen with its fitting send, whose pick carries the box „Adresse … merken“. */
export function MovementAnswers({ movement, onDone }: { movement: ExchangeMovementRow; onDone: () => void }) {
  const t = useT(messages);
  const [busy, setBusy] = useState<MovementKind | null>(null);
  const [error, setError] = useState<unknown>(null);
  if (movement.status !== "proposed") return null;

  async function answer(kind: MovementKind) {
    setBusy(kind);
    setError(null);
    try {
      if (kind === movement.kind) {
        await ok(api.POST("/api/movements/{movement_id}/confirm", { params: { path: { movement_id: movement.id } } }));
      } else {
        await ok(
          api.POST("/api/movements/{movement_id}/answer", {
            params: { path: { movement_id: movement.id } },
            body: { kind },
          }),
        );
      }
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  const answers = movement.answers ?? [];
  const kinds = answers.includes(movement.kind) ? answers : [movement.kind, ...answers];
  return (
    <div className="stack">
      {movement.question ? <p className="cell-detail">{ruleCodeText(movement.question) ?? movement.question}</p> : null}
      <div className="row">
        {kinds.map((kind) => (
          <button
            key={kind}
            type="button"
            className={kind === movement.kind ? "" : "secondary"}
            onClick={() => void answer(kind)}
            disabled={busy !== null}
          >
            {busy === kind ? t.saving : MOVEMENT_KIND[kind]}
          </button>
        ))}
      </div>
      <ErrorNotice error={error} />
    </div>
  );
}

/** „Antwort zurücknehmen“ (phase 10 §7.43 (a), D606) on an answered movement, a person's
 * answer or the app's booking of an entry under a cent: the movement is asked in Zu prüfen
 * again as it was proposed, the answer stays in the history, and the app does not book it again
 * (POST /movements/{id}/undo). No confirm dialog, as the wallet's button has none. A movement
 * a transfer link holds (the matcher confirmed most of those by linking them) shows nothing:
 * the list would repeat one line on every linked row; the API refuses it with its reason. */
export function UndoMovementAnswer({ movement, onDone }: { movement: ExchangeMovementRow; onDone: () => void }) {
  const t = useT(messages);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (!movement.answered_by) return null;
  // D606 amended (§7.43 review): an answer a current link holds says so in one quiet line, and
  // points to „Verknüpfung lösen“ where this row offers it (link_releasable); §7.46 (4), D631:
  // a link nothing here can end says why, naming the other side with a link to it, and gives
  // no instruction; never silence (principle 7).
  const held = linkedLine(movement);
  if (held?.kind === "release") return <span className="k-sub">{t.linkedReleaseBelow}</span>;
  if (held?.kind === "fixed") {
    return (
      <span className="k-sub" data-testid="linked-fixed">
        {held.name && held.href ? (
          <>
            {t.linkedWith} <Link href={held.href}>{held.name}</Link>
          </>
        ) : (
          t.linked
        )}
        {` – ${t.linkedFixed}`}
      </span>
    );
  }
  if (!movement.undoable) return null;

  async function undo() {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/movements/{movement_id}/undo", { params: { path: { movement_id: movement.id } } }));
      onDone();
      notifyInboxChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <div className="row">
        <button type="button" className="secondary" onClick={() => void undo()} disabled={busy}>
          {busy ? t.undoing : t.undoAnswer}
        </button>
      </div>
      <ErrorNotice error={error} />
    </div>
  );
}

/** „Verknüpfung lösen“ (D261, review fixes 16 Nov 2026) on a movement the app linked by
 * itself from a learned deposit address or withdrawal pair: the link ends, both sides wait in
 * Zu prüfen again, and what the app had learned is forgotten, so it does not link them again.
 * A correct link by hand (with its box) teaches it anew. */
export function ReleaseLearnedLink({ linkId, deposit, onDone }: { linkId: string; deposit: boolean; onDone: () => void }) {
  const t = useT(messages);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const learned = deposit ? t.learnedDeposit : t.learnedWithdrawal;

  async function release() {
    if (!window.confirm(t.releaseQuestion(learned))) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/transfers/{link_id}/release", { params: { path: { link_id: linkId } } }));
      onDone();
    } catch (caught) {
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <p className="cell-detail">{t.linkedAutomatically}</p>
      <button type="button" className="secondary" onClick={() => void release()} disabled={busy}>
        {busy ? t.releasing : t.release}
      </button>
      <ErrorNotice error={error} />
    </div>
  );
}

export type LearnedRow = NonNullable<ExchangeOverview["learned"]>[number];
