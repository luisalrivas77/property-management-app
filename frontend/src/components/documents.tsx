"use client";

// Documents shared by several screens (§9.1): upload, the document picker (Nebenkosten,
// Kaufpreisaufteilung, Mietstaffel; one component over GET /documents with an inline upload),
// and the "linked documents" panel of an entity page (on a property or unit page it also lists
// the documents of its units, tenancies and loans).
import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState, type ChangeEvent, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import { ApiError, ruleCodeText } from "@/api/errors";
import type {
  AccountKind,
  AccountPurpose,
  Document,
  DocumentDetail,
  DocumentExplanation,
  DocumentSubtype,
  DocumentUploadResult,
  ErrorResponse,
  LinkTarget,
  LinkTargetRef,
  Owner,
  ProposalStatus,
  RelatedDocument,
  StatementFileImport,
  StatementNewAccount,
  StatementRefusal,
  UploadBody,
} from "@/api/schemas";
import { formatter, translate, useFormat, useT } from "@/i18n";
import { common } from "@/i18n/common";
import { getLocale } from "@/i18n/locale";
import { linkedDocumentsText } from "@/i18n/linkedDocuments";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { CardIcon } from "./cardIcon";
import { collector, Field, FormBanner, Submit, useFormErrors } from "./form";
import { shortId } from "./format";
import { Card, CardHead } from "./kit";
import { ACCOUNT_KIND, ACCOUNT_PURPOSE, DOCUMENT_TYPE, LINK_TARGET } from "./labels";
import { collectShares, initialShares, OwnerShareInputs } from "./ownershipShares";
import { isPdfFile, usePdfPasswordPrompt } from "./PdfPasswordDialog";
import { Loading, Notice } from "./ui";
import { useLoad } from "./useLoad";
import { OnTopLink } from "./RecordPanels";

// Subtypes whose retention runs from ownership or tenancy end dates, not a tax year
// (backend rules/retention.py _CLASS_BY_SUBTYPE), and whose checklist items ignore the tax
// year: the Steuerjahr field is hidden for them while it is empty (Luis, 7 Nov 2026), on the
// typing form and on the proposal's typing card. A stored year stays visible so it can be
// seen and cleared.
const NO_TAX_YEAR_SUBTYPES: readonly DocumentSubtype[] = [
  "purchase_contract",
  "price_split_evidence",
  "appraisal",
  "loan_contract",
  "lease",
  "handover_protocol",
  "deposit_record",
  // the document catalogue's O and M subtypes (phase-2.md §6.2.1, D130, D131)
  "land_register_extract",
  "declaration_of_division",
  "land_charge_deed",
  "energy_certificate",
  "building_records",
  "insurance_policy",
  "management_contract",
  "service_contract",
  "weg_minutes",
  "repayment_schedule",
  "loan_terms_change",
  "lease_amendment",
  "rent_increase",
  "termination_notice",
  "tenant_self_disclosure",
  "landlord_confirmation",
  "operating_costs_statement",
  "tenant_correspondence",
];
export const NO_TAX_YEAR: ReadonlySet<string> = new Set<string>(
  NO_TAX_YEAR_SUBTYPES,
);

/** Accepted by POST /documents (§4.7, Q8); the API decides, this only filters the picker. */
export const UPLOAD_ACCEPT =
  "application/pdf,image/jpeg,image/png,image/heic,image/webp,text/csv,text/plain,application/xml,text/xml,message/rfc822,.pdf,.jpg,.jpeg,.png,.heic,.webp,.csv,.txt,.xml,.eml";

export interface Uploaded {
  document: Document;
  /** The same bytes were already in the vault (200 instead of 201, D9). */
  existed: boolean;
  /** The pre-fill proposal the server queued, or the pending one for bytes already in the
   * vault; the document page polls it (phase-2.md §6.1). Null without one. */
  proposalId: string | null;
  proposalStatus: ProposalStatus | null;
  /** The upload asked for automatic reading but the server answered without a proposal: its
   * AI is switched off (HAUSBUCH_AI_ENABLED), so the document is typed by hand. */
  aiUnavailable: boolean;
}

export interface UploadOptions {
  /** Read the document with the AI (pre-fill, §6.1). True leaves the form field `ai` out, so
   * the server's default (on when its AI is enabled) decides, and a server without AI never
   * queues a read that could only fail; false sends `ai=false` (phase 1's upload). */
  autoRead: boolean;
  /** The uploader says the document holds tenant data: the privacy gate (D16) blocks the
   * read until the workspace allows tenant documents. */
  containsTenantData: boolean;
  /** Phase 3 D143: the upload is the payment proof of this bill (a document id); the server
   * types it „Zahlungsnachweis“, links it to the bill and its property, and reads it without
   * the classifier. */
  proofFor?: string;
  /** Optional one-time open password for a password-protected PDF. */
  pdfPassword?: string;
}

const MANUAL_UPLOAD: UploadOptions = {
  autoRead: false,
  containsTenantData: false,
};

/** POST /documents answers with the Document, or with a DocumentUploadResult (the document
 * plus the proposal to poll) when it read the upload with AI; a Document has no `document`. */
function isUploadResult(
  data: Document | DocumentUploadResult,
): data is DocumentUploadResult {
  return "document" in data;
}

function uploadForm(file: File, options: UploadOptions): FormData {
  const form = new FormData();
  form.append("file", file, file.name);
  form.append("source", "upload");
  if (!options.autoRead) form.append("ai", "false");
  if (options.containsTenantData) form.append("contains_tenant_data", "true");
  if (options.proofFor) form.append("proof_for", options.proofFor);
  if (options.pdfPassword) form.append("pdf_password", options.pdfPassword);
  return form;
}

function uploadedOf(data: Document | DocumentUploadResult, existed: boolean, options: UploadOptions): Uploaded {
  if (isUploadResult(data)) {
    return {
      document: data.document,
      existed,
      proposalId: data.proposal_id ?? null,
      proposalStatus: data.proposal_status ?? null,
      aiUnavailable: options.autoRead && !data.proposal_id,
    };
  }
  return { document: data, existed, proposalId: null, proposalStatus: null, aiUnavailable: options.autoRead };
}

/** POST /documents as multipart. The generated body type names `file` a string (OpenAPI's
 * `format: binary`); openapi-fetch sends a FormData body as is, so the FormData is passed
 * under that type. Without options the upload is phase 1's: no automatic reading. */
export async function uploadDocument(
  file: File,
  options: UploadOptions = MANUAL_UPLOAD,
): Promise<Uploaded> {
  const { data, response } = await api.POST("/api/documents", {
    body: uploadForm(file, options) as unknown as UploadBody,
  });
  if (!data) throw new Error("POST /documents answered without a body");
  return uploadedOf(data, response.status === 200, options);
}

/** The same upload with its progress (phase 10 §7.57 5, D663: the payment panel's Beleg row shows
 * „wird hochgeladen N %“ and „×“ cancels). fetch reports no upload progress, so this one call
 * goes through XMLHttpRequest, with the API client's headers and its errors: a refusal throws
 * the ApiError the client would have thrown (the upload limit's 413 included), a cancel an
 * AbortError. */
export function uploadDocumentWithProgress(
  file: File,
  options: UploadOptions,
  onProgress: (percent: number) => void,
  signal: AbortSignal,
): Promise<Uploaded> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    const requestId = crypto.randomUUID();
    request.open("POST", "/api/documents");
    request.setRequestHeader("X-Request-Id", requestId);
    request.setRequestHeader("Accept-Language", getLocale());
    request.responseType = "text";
    request.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress(Math.min(100, Math.floor((event.loaded / event.total) * 100)));
    };
    request.onload = () => {
      let body: unknown = null;
      try {
        body = request.responseText ? JSON.parse(request.responseText) : null;
      } catch {
        body = null;
      }
      if (request.status >= 200 && request.status < 300 && body !== null) {
        resolve(uploadedOf(body as Document | DocumentUploadResult, request.status === 200, options));
        return;
      }
      const error = body !== null && typeof body === "object" && "error" in body ? (body as ErrorResponse) : null;
      reject(new ApiError(request.status, error, request.getResponseHeader("X-Request-Id") ?? requestId));
    };
    request.onerror = () => reject(new TypeError("Failed to fetch"));
    request.onabort = () => reject(new DOMException("The upload was cancelled.", "AbortError"));
    if (signal.aborted) {
      reject(new DOMException("The upload was cancelled.", "AbortError"));
      return;
    }
    signal.addEventListener("abort", () => request.abort(), { once: true });
    request.send(uploadForm(file, options));
  });
}

/** Every upload box takes any document (Luis, 14 Nov 2026: "I don't want to need to go somewhere
 * else to upload something if there's already an upload button"): a file the box's own reader
 * does not know is stored as an ordinary document and read by the AI, as „Dokumente hochladen“
 * does. The classifier's tenant gate applies as for any upload. */
export function storeAsDocument(file: File, pdfPassword?: string): Promise<Uploaded> {
  return uploadDocument(file, {
    autoRead: true,
    containsTenantData: false,
    ...(pdfPassword ? { pdfPassword } : {}),
  });
}

/** The notice after storeAsDocument: where the document went and that the AI reads it. */
export function StoredAsDocument({ result, what }: { result: Uploaded; what: string }) {
  const t = useT(linkedDocumentsText);
  const name = result.document.original_filename ?? documentLabel(result.document);
  return (
    <div className="notice notice-info" role="status">
      <p>
        {name}: {what}{" "}
        {result.existed ? t.storedExisted : result.aiUnavailable ? t.storedSaved : t.storedReading}{" "}
        <OnTopLink href={`/documents/${result.document.id}`}>{t.openDocument}</OnTopLink>
      </p>
    </div>
  );
}

/** What a person recognises a document by: its title, file name, or hash prefix. */
export function documentLabel(document: Document): string {
  return (
    document.typing?.title ||
    document.original_filename ||
    translate(linkedDocumentsText).documentFallback(shortId(document.file_sha256, 12))
  );
}

/** "Rechnung · 12.03.2024" or "nicht typisiert". */
export function documentKind(document: Document): string {
  if (!document.typing) return translate(linkedDocumentsText).untyped;
  const date = document.typing.document_date
    ? ` · ${formatter().date(document.typing.document_date)}`
    : "";
  return `${DOCUMENT_TYPE[document.typing.type]}${date}`;
}

/**
 * File input (plus drag and drop) that uploads each chosen file. With `prefill` it offers
 * "Automatisch auslesen" (on by default) and "Enthält Mieterdaten" (phase-2.md §6.1, D16);
 * without it (the inline upload of a form typed by hand) nothing is read automatically.
 */
export function UploadControl({
  onUploaded,
  label,
  prefill = false,
  proofFor,
  card = false,
  button = false,
}: {
  onUploaded: (result: Uploaded) => void;
  label?: string;
  prefill?: boolean;
  /** Phase 10 §7.39 third pass (mockup 35e frame 4): one button that opens the file chooser;
   * with `prefill` the file is read automatically (the box's default ticks). */
  button?: boolean;
  /** Phase 10 §7.37 (mockup 35c frame 3): the box as a card, its dashed area the whole click
   * target and each tick with its explanation; the upload still starts when files are chosen. */
  card?: boolean;
  /** Phase 3 D143: upload the payment proof of this bill (UploadOptions.proofFor). */
  proofFor?: string;
}) {
  const t = useT(linkedDocumentsText);
  const inputId = useId();
  const autoReadId = useId();
  const tenantDataId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [autoRead, setAutoRead] = useState(true);
  const [containsTenantData, setContainsTenantData] = useState(false);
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
    const options: UploadOptions = prefill
      ? {
          autoRead,
          containsTenantData: autoRead && containsTenantData,
          proofFor,
        }
      : { ...MANUAL_UPLOAD, proofFor };
    const list = Array.from(files);
    const batch = pdfPassword.createBatch();
    try {
      for (const [index, file] of list.entries()) {
        if (!mountedRef.current) break;
        const outcome = await batch.upload({
          fileName: file.name,
          remainingCount: list.length - index - 1,
          isPdf: isPdfFile(file),
          run: (password) => uploadDocument(file, password ? { ...options, pdfPassword: password } : options),
        });
        if (!mountedRef.current) break;
        if (!outcome.skipped) onUploaded(outcome.value);
      }
    } catch (caught) {
      if (mountedRef.current) setError(caught);
    } finally {
      batch.clear();
      if (mountedRef.current) {
        setBusy(false);
        if (input.current) input.current.value = "";
      }
    }
  }

  if (button) {
    const title = label ?? t.upload;
    return (
      <>
        <label className={busy ? "k-btn upload-button is-busy" : "k-btn upload-button"}>
          {busy ? t.uploading : title}
          <input
            ref={input}
            type="file"
            className="visually-hidden"
            aria-label={title}
            accept={UPLOAD_ACCEPT}
            disabled={busy}
            onChange={(event: ChangeEvent<HTMLInputElement>) => void upload(event.target.files)}
          />
        </label>
        <ErrorNotice error={error} />
        {pdfPassword.dialog}
      </>
    );
  }

  if (card) {
    const title = label ?? t.upload;
    return (
      <>
        <Card variant="top" tone="cs" className="upload-card">
          <CardHead icon={<CardIcon name="upload" />}>{title}</CardHead>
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
              <label htmlFor={inputId}>{busy ? t.uploading : t.dropHere}</label>
              <span className="drop-sub">{t.formats}</span>
              <input
                ref={input}
                id={inputId}
                className="drop-input"
                type="file"
                aria-label={title}
                accept={UPLOAD_ACCEPT}
                multiple
                disabled={busy}
                onChange={(event: ChangeEvent<HTMLInputElement>) => void upload(event.target.files)}
              />
            </div>
            {prefill ? (
              <div className="stack upload-ticks">
                <label className="inline" htmlFor={autoReadId}>
                  <input id={autoReadId} type="checkbox" checked={autoRead} disabled={busy} onChange={(e) => setAutoRead(e.target.checked)} />
                  <span>
                    <strong>{t.autoRead}</strong>
                    <span className="muted tick-hint">{t.autoReadHint}</span>
                  </span>
                </label>
                <label className="inline" htmlFor={tenantDataId}>
                  <input
                    id={tenantDataId}
                    type="checkbox"
                    checked={containsTenantData}
                    disabled={busy || !autoRead}
                    onChange={(e) => setContainsTenantData(e.target.checked)}
                  />
                  <span>
                    <strong>{t.tenantData}</strong>
                    <span className="muted tick-hint">{t.tenantDataHint}</span>
                  </span>
                </label>
              </div>
            ) : null}
            <ErrorNotice error={error} />
          </div>
        </Card>
        {pdfPassword.dialog}
      </>
    );
  }

  return (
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
      <label htmlFor={inputId}>{busy ? t.uploading : (label ?? t.upload)}</label>
      <input
        ref={input}
        id={inputId}
        type="file"
        accept={UPLOAD_ACCEPT}
        multiple
        disabled={busy}
        onChange={(event: ChangeEvent<HTMLInputElement>) =>
          void upload(event.target.files)
        }
      />
      <p className="muted hint">{t.uploadHint}</p>
      {prefill ? (
        <div className="row upload-options">
          <label className="inline" htmlFor={autoReadId}>
            <input
              id={autoReadId}
              type="checkbox"
              checked={autoRead}
              disabled={busy}
              onChange={(e) => setAutoRead(e.target.checked)}
            />
            {t.autoRead}
          </label>
          <label className="inline" htmlFor={tenantDataId}>
            <input
              id={tenantDataId}
              type="checkbox"
              checked={containsTenantData}
              disabled={busy || !autoRead}
              onChange={(e) => setContainsTenantData(e.target.checked)}
            />
            {t.tenantData}
          </label>
        </div>
      ) : null}
      <ErrorNotice error={error} />
      {pdfPassword.dialog}
    </div>
  );
}

/**
 * Upload documents to be read automatically from a page that uses their figures (phase-4b.md
 * §10, D129): the Dokumente upload with "Automatisch auslesen" on, behind a button; each result
 * links to its document page, where the suggestion is checked, and to Zu prüfen.
 */
export function ReadUpload({
  label,
  onUploaded,
  proofFor,
}: {
  label: string;
  onUploaded?: () => void;
  /** Phase 3 D143: the upload is the payment proof of this bill (a document id). */
  proofFor?: string;
}) {
  const t = useT(linkedDocumentsText);
  const [open, setOpen] = useState(false);
  const [uploads, setUploads] = useState<Uploaded[]>([]);
  return (
    <div className="stack">
      <div className="row">
        <button
          type="button"
          className="link"
          onClick={() => setOpen((current) => !current)}
          aria-expanded={open}
        >
          {open ? t.closeUpload : label}
        </button>
      </div>
      {open ? (
        <UploadControl
          label={label}
          prefill
          proofFor={proofFor}
          onUploaded={(result) => {
            setUploads((current) => [result, ...current].slice(0, 5));
            onUploaded?.();
          }}
        />
      ) : null}
      {uploads.map(({ document, existed, proposalId, aiUnavailable }) => (
        <Notice key={`${document.id}-${existed}-${proposalId ?? ""}`}>
          {existed ? t.existedPrefix : t.uploadedPrefix}
          <OnTopLink href={`/documents/${document.id}`}>
            {documentLabel(document)}
          </OnTopLink>
          {proposalId ? (
            <>
              {t.readingBefore}
              <Link href="/inbox">{t.toReview}</Link>
              {t.readingAfter}
            </>
          ) : null}
          {aiUnavailable ? t.aiOff : null}
        </Notice>
      ))}
    </div>
  );
}

const loadDocuments = () => ok(api.GET("/api/documents"));

/**
 * Choose one document from the vault, or upload a new one inline (§9.1). Controlled: `value`
 * is a document id or null. Accepts the id / aria props a <Field> passes to its input.
 */
export function DocumentPicker({
  value,
  onChange,
  id,
  ...aria
}: {
  value: string | null;
  onChange: (documentId: string | null) => void;
  id?: string;
  "aria-invalid"?: boolean;
  "aria-describedby"?: string;
}) {
  const t = useT(linkedDocumentsText);
  const documents = useLoad(loadDocuments);
  const [uploading, setUploading] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  return (
    <div className="stack">
      <Loading state={documents}>
        {(list) => (
          <select
            id={id}
            value={value ?? ""}
            onChange={(event) => onChange(event.target.value || null)}
            {...aria}
          >
            <option value="">{t.noDocument}</option>
            {list.map((document) => (
              <option key={document.id} value={document.id}>
                {documentLabel(document)} ({documentKind(document)})
              </option>
            ))}
          </select>
        )}
      </Loading>
      <div className="row">
        <button
          type="button"
          className="link"
          onClick={() => setUploading((open) => !open)}
          aria-expanded={uploading}
        >
          {uploading ? t.closeUpload : t.uploadNew}
        </button>
        {note ? <span className="muted">{note}</span> : null}
      </div>
      {uploading ? (
        <UploadControl
          onUploaded={({ document, existed }) => {
            documents.reload();
            onChange(document.id);
            setNote(existed ? t.pickedExisting : t.pickedUploaded);
            setUploading(false);
          }}
        />
      ) : null}
    </div>
  );
}

/** The documents of one target: rolled up from its children for a property or a unit,
 * otherwise only those linked directly (each then has the one direct link as its `via`). */
async function loadLinked(
  targetType: LinkTarget,
  targetId: string,
): Promise<RelatedDocument[]> {
  if (targetType === "property") {
    return ok(
      api.GET("/api/properties/{property_id}/documents", {
        params: { path: { property_id: targetId } },
      }),
    );
  }
  if (targetType === "unit") {
    return ok(
      api.GET("/api/units/{unit_id}/documents", {
        params: { path: { unit_id: targetId } },
      }),
    );
  }
  const documents = await ok(
    api.GET("/api/documents", {
      params: { query: { target_type: targetType, target_id: targetId } },
    }),
  );
  return documents.map((document) => ({
    document,
    via: [{ target_type: targetType, target_id: targetId }],
  }));
}

/** The pages of the children a document can be rolled up through. */
const VIA_HREF: Partial<Record<LinkTarget, (id: string) => string>> = {
  unit: (id) => `/units/${id}`,
  tenancy: (id) => `/tenancies/${id}`,
  loan: (id) => `/loans/${id}`,
};

function isDirect(
  ref: LinkTargetRef,
  targetType: LinkTarget,
  targetId: string,
): boolean {
  return ref.target_type === targetType && ref.target_id === targetId;
}

/** "direkt" for the page's own link, else the child's kind, linking to its page. */
function ViaLinks({
  via,
  targetType,
  targetId,
}: {
  via: LinkTargetRef[];
  targetType: LinkTarget;
  targetId: string;
}) {
  const t = useT(linkedDocumentsText);
  return (
    <>
      {via.map((ref, index) => {
        const separator = index > 0 ? ", " : null;
        const key = `${ref.target_type}:${ref.target_id}`;
        if (isDirect(ref, targetType, targetId)) {
          return (
            <span key={key}>
              {separator}
              {t.direct}
            </span>
          );
        }
        const href = VIA_HREF[ref.target_type];
        return (
          <span key={key}>
            {separator}
            {href ? (
              <Link href={href(ref.target_id)}>
                {LINK_TARGET[ref.target_type]}
              </Link>
            ) : (
              LINK_TARGET[ref.target_type]
            )}
          </span>
        );
      })}
    </>
  );
}

/**
 * The documents linked to one entity, with link (pick or upload) and unlink (§4.7). On a
 * property or unit page the list also holds the documents of its children, with a "Verknüpft
 * über" column; only a direct link can be removed here, the others on the child's page.
 */
export function LinkedDocuments({
  targetType,
  targetId,
  onChanged,
}: {
  targetType: LinkTarget;
  targetId: string;
  /** Called after a link or an unlink went through, for a page that shows the same
   * documents elsewhere (a count, a list of rows). */
  onChanged?: () => void;
}) {
  const t = useT(linkedDocumentsText);
  const c = useT(common);
  const f = useFormat();
  const load = useCallback(
    () => loadLinked(targetType, targetId),
    [targetType, targetId],
  );
  const rollsUp = targetType === "property" || targetType === "unit";
  const linked = useLoad(load);
  const pickerId = useId();
  const [picked, setPicked] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function link() {
    if (!picked) return;
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/documents/{document_id}/links", {
          params: { path: { document_id: picked } },
          body: { target_type: targetType, target_id: targetId },
        }),
      );
      setPicked(null);
      linked.reload();
      onChanged?.();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function unlink(document: Document) {
    if (
      !window.confirm(t.unlinkConfirm(documentLabel(document)))
    )
      return;
    setError(null);
    try {
      await ok(
        api.DELETE(
          "/api/documents/{document_id}/links/{target_type}/{target_id}",
          {
            params: {
              path: {
                document_id: document.id,
                target_type: targetType,
                target_id: targetId,
              },
            },
          },
        ),
      );
      linked.reload();
      onChanged?.();
    } catch (caught) {
      setError(caught);
    }
  }

  return (
    <div className="stack">
      <Loading state={linked}>
        {(list) =>
          list.length === 0 ? (
            <p className="muted">{t.noneLinked}</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>{t.colDocument}</th>
                    <th>{t.colKind}</th>
                    <th>{t.colReceived}</th>
                    {rollsUp ? <th>{t.colVia}</th> : null}
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {list.map(({ document, via }) => (
                    <tr key={document.id}>
                      <td>
                        <OnTopLink href={`/documents/${document.id}`}>
                          {documentLabel(document)}
                        </OnTopLink>
                      </td>
                      <td>
                        <span className="tag">{documentKind(document)}</span>
                      </td>
                      <td>{f.date(document.received_at)}</td>
                      {rollsUp ? (
                        <td>
                          <ViaLinks
                            via={via}
                            targetType={targetType}
                            targetId={targetId}
                          />
                        </td>
                      ) : null}
                      <td className="actions">
                        <a
                          href={`/api/documents/${document.id}/original?disposition=inline`}
                          target="_blank"
                          rel="noopener"
                        >
                          {c.open}
                        </a>
                        {via.some((ref) =>
                          isDirect(ref, targetType, targetId),
                        ) ? (
                          <>
                            {" "}
                            <button
                              type="button"
                              className="link"
                              onClick={() => void unlink(document)}
                            >
                              {t.unlink}
                            </button>
                          </>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        }
      </Loading>
      <fieldset className="stack">
        <legend>{t.linkLegend}</legend>
        <label htmlFor={pickerId}>{t.document}</label>
        <DocumentPicker id={pickerId} value={picked} onChange={setPicked} />
        <div>
          <button
            type="button"
            onClick={() => void link()}
            disabled={!picked || busy}
          >
            {busy ? t.linking : t.link}
          </button>
        </div>
        <ErrorNotice error={error} />
      </fieldset>
    </div>
  );
}

// A depot document in plain words (phase-6.md D177): what it is, what it means for the
// account (filled by code from the document's own figures), and what the app does with it.
// The same box on the document page and on its suggestion card, never both at once.
export function DocumentExplanationBox({ explanation }: { explanation: DocumentExplanation | null | undefined }) {
  const t = useT(linkedDocumentsText);
  if (!explanation) return null;
  return (
    <aside className="notice notice-info explanation" aria-label={t.explanationAria}>
      <p>
        <strong>{t.whatIsIt}</strong> {explanation.was}
      </p>
      {explanation.bedeutung ? (
        <p>
          <strong>{t.forTheAccount}</strong> {explanation.bedeutung}
        </p>
      ) : null}
      <p>
        <strong>{t.whatTheAppDoes}</strong> {explanation.aktion}
      </p>
    </aside>
  );
}

/** Where a stored statement went (phase 6 D176 (3), step 4): „Importiert auf <Konto>“, linked to
 * the account's Kontoauszüge, where the import's status and „Anfangssaldo daraus übernehmen“
 * live. Nothing for a document that is no statement's original. */
export function StatementImportsNotice({
  imports,
  followed,
}: {
  imports: StatementFileImport[] | undefined;
  followed?: FollowedStatements;
}) {
  const t = useT(linkedDocumentsText);
  if (!imports?.length) return null;
  const others = followed?.imported ?? 0;
  const refused = followed?.refused ?? [];
  return (
    <div className="notice notice-ok" role="status">
      {imports.map((imp) => (
        <p key={imp.import_id}>
          {t.importedOn}
          <Link href={`/accounts/${imp.account_id}?tab=kontoauszuege`}>{imp.account_label}</Link>
          {imp.status === "reconciled" ? t.importedReconciled : t.importedCheck}
        </p>
      ))}
      {others > 0 ? (
        <p>{t.othersImported(others)}</p>
      ) : null}
      {refused.length > 0 ? (
        <div>
          <p>
            {t.othersRefused(refused.length)}
            {t.refusedStay}
            <Link href="/documents">{t.documents}</Link>
            {t.refusedHow}
          </p>
          <ul>
            {refused.map((r) => (
              <li key={r.document_id}>
                <OnTopLink href={`/documents/${r.document_id}`}>{t.openStatement}</OnTopLink>: {ruleCodeText(r.code) ?? t.unreadable}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

/** The other waiting files of the same account that „Konto anlegen und einlesen“ imported with
 * the clicked one (14 Nov 2026, D176 (3) amended), and those whose import refused. */
type FollowedStatements = { imported: number; refused: StatementRefusal[] };

/** What the file is (with its article), the kind of account it goes to, and the name of the
 * number that tells its account apart, in the chosen language (i18n/linkedDocuments.ts). */
function statementWords(t: typeof linkedDocumentsText.de, kind: AccountKind): { file: string; account: string; number: string } {
  return { file: t.statementFile(kind), account: t.statementAccount(kind), number: t.statementNumber(kind) };
}

/** „Auf Konto importieren“ (phase 6 D176 (3), step 4): a bank's export (camt, CSV), a card
 * statement or a depot's cash statement uploaded through Dokumente is never read by the model;
 * it is imported onto its account from the stored file, with no second upload. The accounts it
 * can go to come from GET /documents/{id} (`statement_offer`): the one whose IBAN or number the
 * file prints, else the only one, is pre-selected. When no account holds the file's IBAN or
 * number, „Konto anlegen und einlesen“ creates the account from the file and imports it in one
 * step (13 Nov 2026); „Konto von Hand anlegen“ stays as the fallback. Pass `detail` when the
 * page has it already; without it the detail is loaded. */
export function ImportStoredStatement({
  documentId,
  detail,
  onImported,
}: {
  documentId: string;
  detail?: DocumentDetail;
  onImported?: () => void;
}) {
  const load = useCallback(
    async () => detail ?? ok(api.GET("/api/documents/{document_id}", { params: { path: { document_id: documentId } } })),
    [detail, documentId],
  );
  const state = useLoad(load);
  return <Loading state={state}>{(data) => <StatementImportForm key={documentId} detail={data} onImported={onImported} />}</Loading>;
}

function StatementImportForm({ detail, onImported }: { detail: DocumentDetail; onImported?: () => void }) {
  const t = useT(linkedDocumentsText);
  const offer = detail.statement_offer ?? null;
  const candidates = offer?.candidates ?? [];
  const [accountId, setAccountId] = useState(offer?.suggested_account_id ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [imported, setImported] = useState<StatementFileImport | null>(null);
  const [followed, setFollowed] = useState<FollowedStatements | undefined>(undefined);
  const [creating, setCreating] = useState(false);
  const selectId = useId();

  if (imported) return <StatementImportsNotice imports={[imported]} followed={followed} />;
  if (detail.statement_imports?.length) return <StatementImportsNotice imports={detail.statement_imports} />;
  if (!offer) {
    // Phase 6 §19 (D431 amended): why no „Auf Konto importieren“ (a DKB PDF that disagrees with
    // its own balances is refused; the text points to the CSV export).
    const refused = detail.statement_file_error ? ruleCodeText(detail.statement_file_error) : null;
    return refused ? (
      <div className="notice notice-warn" role="status">
        <p>{refused}</p>
      </div>
    ) : null;
  }
  const words = statementWords(t, offer.account_kind);
  const only = candidates.length === 1 ? candidates[0] : undefined;
  const created = (result: StatementFileImport, others?: FollowedStatements) => {
    setFollowed(others);
    setImported(result);
    onImported?.();
  };
  const byHand = (
    <p className="muted">
      {t.byHandBefore}
      <Link href={`/accounts/new?kind=${offer.account_kind}`}>{t.byHandLink}</Link>
      {t.thenImport}
    </p>
  );

  if (candidates.length === 0) {
    if (offer.new_account) {
      return (
        <div className="stack">
          <p>{t.newAccountIntro(words.file)}</p>
          <CreateStatementAccount documentId={detail.document.id} newAccount={offer.new_account} words={words} onCreated={created} />
          {byHand}
        </div>
      );
    }
    return (
      <div className="notice notice-info" role="status">
        <p>{t.noAccountIntro(words.file, words.account)}</p>
        <p>
          <Link href={`/accounts/new?kind=${offer.account_kind}`}>{t.createAccount}</Link>
          {t.thenImport}
        </p>
      </div>
    );
  }

  async function submit() {
    if (!accountId) return;
    setBusy(true);
    setError(null);
    try {
      const result = await ok(
        api.POST("/api/documents/{document_id}/import-statement", {
          params: { path: { document_id: detail.document.id } },
          body: { account_id: accountId },
        }),
      );
      const account = candidates.find((c) => c.account_id === accountId);
      created({ import_id: result.id, account_id: result.account_id, account_label: account?.label ?? t.account, status: result.status });
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <p>{t.importIntro(words.file)}</p>
      <div className="row">
        {only ? (
          <span>
            {t.accountColon}
            <strong>{only.label}</strong> ({only.bank})
          </span>
        ) : (
          <label htmlFor={selectId}>
            {t.account}{" "}
            <select id={selectId} value={accountId} onChange={(e) => setAccountId(e.target.value)} disabled={busy}>
              {offer.suggested_account_id ? null : <option value="">{t.chooseAccount}</option>}
              {candidates.map((c) => (
                <option key={c.account_id} value={c.account_id}>
                  {c.label} ({c.bank}
                  {c.external_ref_masked ? `, ${c.external_ref_masked}` : ""})
                </option>
              ))}
            </select>
          </label>
        )}
        <button type="button" onClick={() => void submit()} disabled={busy || !accountId}>
          {busy ? t.importing : t.importToAccount}
        </button>
      </div>
      <ErrorNotice error={error} />
      {offer.new_account ? (
        creating ? (
          <div className="stack">
            <p>{t.notOnTheseIntro(words.number)}</p>
            <CreateStatementAccount documentId={detail.document.id} newAccount={offer.new_account} words={words} onCreated={created} />
          </div>
        ) : (
          <p>
            <button type="button" className="secondary" onClick={() => setCreating(true)} disabled={busy}>
              {t.newInstead}
            </button>
          </p>
        )
      ) : null}
    </div>
  );
}

const CREATE_KEYS = ["label", "bank", "provider", "purpose", "shares"] as const;
const CREATE_CODE_FIELDS = { "ownership.": "shares" };
const loadOwners = () => ok(api.GET("/api/owners"));

/** „Konto anlegen und einlesen“ (13 Nov 2026, amends D176 (3) and D165 (b)): no account holds
 * the file's IBAN or number, so the account is created from the file and the file imported onto
 * it in one step (POST /documents/{id}/statement-account). The kind, the IBAN or number and the
 * starting balance come from the stored file on the server and are shown read-only (D132: every
 * value the button saves is shown first; a CSV's 0,00 is named as a placeholder until its
 * closing balance is typed and „Anfangssaldo daraus übernehmen“ sets it); the person checks the name and the
 * bank, says what the account is for and whose it is. The number is shown masked only. */
function CreateStatementAccount({
  documentId,
  newAccount,
  words,
  onCreated,
}: {
  documentId: string;
  newAccount: StatementNewAccount;
  words: { account: string; number: string };
  onCreated: (result: StatementFileImport, followed: FollowedStatements) => void;
}) {
  const owners = useLoad(loadOwners);
  return (
    <Loading state={owners}>
      {(list) => <CreateStatementAccountForm documentId={documentId} newAccount={newAccount} words={words} owners={list} onCreated={onCreated} />}
    </Loading>
  );
}

function CreateStatementAccountForm({
  documentId,
  newAccount,
  words,
  owners,
  onCreated,
}: {
  documentId: string;
  newAccount: StatementNewAccount;
  words: { account: string; number: string };
  owners: Owner[];
  onCreated: (result: StatementFileImport, followed: FollowedStatements) => void;
}) {
  const t = useT(linkedDocumentsText);
  const f = useFormat();
  const [label, setLabel] = useState(newAccount.label);
  const [bank, setBank] = useState(newAccount.bank ?? "");
  const [provider, setProvider] = useState(newAccount.provider ?? "");
  const [purpose, setPurpose] = useState<AccountPurpose>("private");
  const [shares, setShares] = useState<Record<string, string>>(() => initialShares(null, owners));
  const [busy, setBusy] = useState(false);
  const [taken, setTaken] = useState(false);
  const form = useFormErrors(CREATE_KEYS, CREATE_CODE_FIELDS);
  const id = useId();
  const bankKind = newAccount.kind === "bank_current" || newAccount.kind === "bank_savings";
  const number = newAccount.iban_masked ?? newAccount.external_ref_masked;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = collector();
    const body = collectShares(values, owners, shares, { required: false });
    if (!label.trim()) values.messages.label = [t.labelRequired];
    if (!bank.trim()) values.messages.bank = [t.bankRequired];
    if (!values.ok) return form.invalid(values.messages);
    setBusy(true);
    setTaken(false);
    form.clear();
    try {
      const result = await ok(
        api.POST("/api/documents/{document_id}/statement-account", {
          params: { path: { document_id: documentId } },
          body: {
            label: label.trim(),
            bank: bank.trim(),
            provider: provider.trim() || null,
            purpose: bankKind ? purpose : "private",
            shares: body,
          },
        }),
      );
      onCreated(
        {
          import_id: result.statement_import.id,
          account_id: result.account.id,
          account_label: result.account.label,
          status: result.statement_import.status,
        },
        { imported: result.other_imported, refused: result.other_refused ?? [] },
      );
    } catch (caught) {
      // 409: meanwhile an account with this IBAN or number was created (another tab, or the
      // account page); the file then goes onto it with „Auf Konto importieren“.
      if (caught instanceof ApiError && caught.status === 409) setTaken(true);
      else form.fail(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack card" onSubmit={submit} noValidate>
      <h3>{t.createAndImport}</h3>
      <p>
        {t.kindColon}
        <strong>{ACCOUNT_KIND[newAccount.kind]}</strong>
        {number ? (
          <>
            {" "}
            · {words.number}: <strong>{number}</strong>
            {t.fromFile}
          </>
        ) : null}{" "}
        · {t.openingBalance}: <strong>{f.money(newAccount.opening_balance)}</strong>
        {t.onDate(f.date(newAccount.opening_balance_on))}
        {newAccount.opening_from_file ? t.fromFile : null}
      </p>
      {newAccount.other_statements > 0 ? <p>{t.otherStatements(newAccount.other_statements, words.number)}</p> : null}
      {newAccount.opening_from_file ? null : <p className="muted">{t.placeholderOpening}</p>}
      <div className="grid">
        <Field
          id={`${id}-label`}
          label={t.label}
          description={t.labelDescription}
          errors={form.of("label")}
        >
          <input type="text" value={label} onChange={(e) => setLabel(e.target.value)} required maxLength={100} autoComplete="off" />
        </Field>
        <Field
          id={`${id}-bank`}
          label={t.bank}
          description={t.bankDescription}
          errors={form.of("bank")}
        >
          <input type="text" value={bank} onChange={(e) => setBank(e.target.value)} required autoComplete="off" />
        </Field>
        <Field
          id={`${id}-provider`}
          label={t.provider}
          description={t.providerDescription}
          errors={form.of("provider")}
        >
          <input type="text" value={provider} onChange={(e) => setProvider(e.target.value)} maxLength={100} autoComplete="off" />
        </Field>
        {bankKind ? (
          <Field
            id={`${id}-purpose`}
            label={t.purpose}
            description={t.purposeDescription}
            errors={form.of("purpose")}
          >
            <select value={purpose} onChange={(e) => setPurpose(e.target.value as AccountPurpose)}>
              {(Object.keys(ACCOUNT_PURPOSE) as AccountPurpose[]).map((value) => (
                <option key={value} value={value}>
                  {ACCOUNT_PURPOSE[value]}
                </option>
              ))}
            </select>
          </Field>
        ) : null}
      </div>
      {owners.length > 0 ? (
        <OwnerShareInputs owners={owners} shares={shares} onChange={setShares} form={form} errorId={`${id}-shares-error`} idPrefix={`${id}-`} />
      ) : (
        <p className="muted">{t.noOwners}</p>
      )}
      {taken ? (
        <div className="notice notice-warn" role="alert">
          <p>{t.taken(words.number)}</p>
        </div>
      ) : null}
      <div className="row">
        <Submit busy={busy} busyLabel={t.creating}>
          {t.createAndImport}
        </Submit>
      </div>
      <FormBanner errors={form.errors} />
    </form>
  );
}

/** „Auf Konto importieren“ for an exchange's export stored through Dokumente (phase-6.md §19,
 * D428–D430): Hausbuch reads it itself, without AI, onto the exchange's account, straight from the
 * stored file; never "upload it again on the account page". The exchange and its accounts come
 * from GET /documents/{id} (`exchange_offer`): the only account is pre-selected, several are a
 * choice, none gives „Konto anlegen und einlesen“ for a transaction export. Pass `detail` when the
 * page has it already; without it the detail is loaded. */
export function ImportStoredExchangeExport({
  documentId,
  detail,
  onImported,
}: {
  documentId: string;
  detail?: DocumentDetail;
  onImported?: () => void;
}) {
  const load = useCallback(
    async () => detail ?? ok(api.GET("/api/documents/{document_id}", { params: { path: { document_id: documentId } } })),
    [detail, documentId],
  );
  const state = useLoad(load);
  return <Loading state={state}>{(data) => <ExchangeImportForm key={documentId} detail={data} onImported={onImported} />}</Loading>;
}

function ExchangeImportForm({ detail, onImported }: { detail: DocumentDetail; onImported?: () => void }) {
  const t = useT(linkedDocumentsText);
  const offer = detail.exchange_offer ?? null;
  const candidates = offer?.candidates ?? [];
  const [accountId, setAccountId] = useState(offer?.suggested_account_id ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<{ id: string; label: string } | null>(null);
  const selectId = useId();

  if (done) {
    return (
      <div className="notice notice-ok" role="status">
        <p>
          {t.exchangeReadOnto}
          <Link href={`/accounts/${done.id}`}>{done.label}</Link>.
        </p>
      </div>
    );
  }
  if (!offer) return null;
  const read = (id: string, label: string) => {
    setDone({ id, label });
    onImported?.();
  };
  if (offer.kind === "spot_history") {
    return (
      <div className="notice notice-info" role="status">
        <p>{t.exchangeSpotHistory}</p>
      </div>
    );
  }
  if (candidates.length === 0) {
    if (offer.can_create) {
      return (
        <div className="stack">
          <p>{t.exchangeNoAccount(offer.provider)}</p>
          <CreateExchangeAccount documentId={detail.document.id} provider={offer.provider} onCreated={read} />
        </div>
      );
    }
    return (
      <div className="notice notice-info" role="status">
        <p>{offer.kind === "withdrawals" ? t.exchangeWithdrawalsFirst : t.exchangeNoAccount(offer.provider)}</p>
      </div>
    );
  }

  async function submit() {
    if (!accountId) return;
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/documents/{document_id}/import-exchange", {
          params: { path: { document_id: detail.document.id } },
          body: { account_id: accountId },
        }),
      );
      read(accountId, candidates.find((c) => c.account_id === accountId)?.label ?? t.account);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const only = candidates.length === 1 ? candidates[0] : undefined;
  return (
    <div className="stack">
      <p>{t.exchangeIntro(offer.provider)}</p>
      <div className="row">
        {only ? (
          <span>
            {t.accountColon}
            <strong>{only.label}</strong>
          </span>
        ) : (
          <label htmlFor={selectId}>
            {t.account}{" "}
            <select id={selectId} value={accountId} onChange={(e) => setAccountId(e.target.value)} disabled={busy}>
              {offer.suggested_account_id ? null : <option value="">{t.chooseAccount}</option>}
              {candidates.map((c) => (
                <option key={c.account_id} value={c.account_id}>
                  {c.label}
                </option>
              ))}
            </select>
          </label>
        )}
        <button type="button" onClick={() => void submit()} disabled={busy || !accountId}>
          {busy ? t.importing : t.importToAccount}
        </button>
      </div>
      <ErrorNotice error={error} />
    </div>
  );
}

const EXCHANGE_CREATE_KEYS = ["label", "shares"] as const;

/** „Konto anlegen und einlesen“ for an exchange's export (D428): the exchange comes from the stored
 * file on the server and is shown read-only; the person checks the name and says whose it is. */
function CreateExchangeAccount({
  documentId,
  provider,
  onCreated,
}: {
  documentId: string;
  provider: string;
  onCreated: (id: string, label: string) => void;
}) {
  const owners = useLoad(loadOwners);
  return (
    <Loading state={owners}>
      {(list) => <CreateExchangeAccountForm documentId={documentId} provider={provider} owners={list} onCreated={onCreated} />}
    </Loading>
  );
}

function CreateExchangeAccountForm({
  documentId,
  provider,
  owners,
  onCreated,
}: {
  documentId: string;
  provider: string;
  owners: Owner[];
  onCreated: (id: string, label: string) => void;
}) {
  const t = useT(linkedDocumentsText);
  const [label, setLabel] = useState(provider);
  const [shares, setShares] = useState<Record<string, string>>(() => initialShares(null, owners));
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(EXCHANGE_CREATE_KEYS, CREATE_CODE_FIELDS);
  const id = useId();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = collector();
    const body = collectShares(values, owners, shares, { required: false });
    if (!label.trim()) values.messages.label = [t.labelRequired];
    if (!values.ok) return form.invalid(values.messages);
    setBusy(true);
    form.clear();
    try {
      const result = await ok(
        api.POST("/api/documents/{document_id}/exchange-account", {
          params: { path: { document_id: documentId } },
          body: { label: label.trim(), shares: body },
        }),
      );
      onCreated(result.account.id, result.account.label);
    } catch (caught) {
      form.fail(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack card" onSubmit={submit} noValidate>
      <h3>{t.createAndImport}</h3>
      <p>
        {t.kindColon}
        <strong>{ACCOUNT_KIND.exchange}</strong> · {t.exchangeName}: <strong>{provider}</strong>
        {t.fromFile}
      </p>
      <div className="grid">
        <Field id={`${id}-label`} label={t.label} description={t.labelDescription} errors={form.of("label")}>
          <input type="text" value={label} onChange={(e) => setLabel(e.target.value)} required maxLength={100} autoComplete="off" />
        </Field>
      </div>
      {owners.length > 0 ? (
        <OwnerShareInputs owners={owners} shares={shares} onChange={setShares} form={form} errorId={`${id}-shares-error`} idPrefix={`${id}-`} />
      ) : (
        <p className="muted">{t.noOwners}</p>
      )}
      <div className="row">
        <Submit busy={busy} busyLabel={t.creating}>
          {t.createAndImport}
        </Submit>
      </div>
      <FormBanner errors={form.errors} />
    </form>
  );
}
