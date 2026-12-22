"use client";

// The Nebenkostenpauschale rise test (phase-4.md D155) outside Planung: the to-dos „… kann
// steigen“ / „… senken“ (Übersicht's „Was noch fehlt“ and the tenancy page), the link that opens
// the tenancy's „Mietänderung“ pre-filled, and the letter to a tenant (D155 (7)).
//
// Every figure here is one GET /properties/{id}/flat-rate-check or GET /tenancies/{id}/
// flat-rate-letter returned (principle 1): the screen formats and links, it computes nothing.
// The letter is rendered by the backend and downloaded, never stored; the sender's address is
// typed here and remembered only in this browser if the user wants (never in the database).
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import type { FlatRateCheck, FlatRateLetterFigures, FlatRatePlan, RentChangeReason, TenancyFlatRate } from "@/api/schemas";

import { useFormat, useT, translate } from "@/i18n";
import { flatRateText } from "@/i18n/flatRate";
import { formatter } from "@/i18n/format";

import { collector, Field, FormBanner, Submit, useFormErrors } from "./form";
import { buildFlatRateEmailDraft, selectShareableFiles } from "./flatRateEmail";
import { Button, Buttons, Card } from "./kit";
import { todayIso } from "./format";
import { decimalInput, toMoneyString } from "./input";
import { ALLOCATION_CATEGORY } from "./labels";
import { areaHref } from "./propertyAreas";
import type { TodoEntry } from "./todos";
import { ActionDialog, Loading } from "./ui";
import { useLoad } from "./useLoad";
import { OnTopLink } from "./RecordPanels";

/** The section id of the card on Planung. */
export const FLAT_RATE_CARD_ID = "nebenkostenpauschalen";

/** `?mietaenderung=pauschale` on a tenancy page opens its „Mietänderung“ pre-filled. */
export const RENT_CHANGE_PARAM = "mietaenderung";
export const RENT_CHANGE_PAUSCHALE = "pauschale";

const ZERO = /^-?0*(\.0*)?$/;

function isZero(value: string): boolean {
  return ZERO.test(value);
}

/** "+12,34 €", "-12,34 €", "0,00 €": the sign of a backend figure, formatted. */
function signed(value: string): string {
  const f = formatter();
  if (isZero(value)) return f.money(value.replace(/^-/, ""));
  return value.startsWith("-") ? f.money(value) : `+${f.money(value)}`;
}

/** A fall as the amount it falls by ("-12.34" → "12,34 €"), formatting only. */
function unsigned(value: string): string {
  return formatter().money(value.replace(/^-/, ""));
}

export function flatRateCardHref(propertyId: string): string {
  // The Nebenkostenpauschalen panel on the Immobilien list since phase 10 §7.38 (D523; on the
  // property page since §7.6, on Planung before that).
  return areaHref(propertyId, "pauschalen");
}

export function rentChangeHref(tenancyId: string): string {
  return `/tenancies/${tenancyId}?${RENT_CHANGE_PARAM}=${RENT_CHANGE_PAUSCHALE}`;
}

/** „Hausgeld, umlagefähig +18,00 €, Versicherung +4,50 €“: the BetrKV categories that changed
 * for the whole flat since the Pauschale was set (electricity never counts, D155 (3)). */
function reasonText(tenancy: TenancyFlatRate): string {
  return tenancy.changes
    .filter((change) => change.category !== "electricity" && change.change != null && !isZero(change.change))
    .map((change) => `${ALLOCATION_CATEGORY[change.category]} ${signed(change.change ?? "0")}`)
    .join(", ");
}

/** The start of today's level when a Wirtschaftsplan decided it for later (D155 (g5)): the
 * date the check's own level names, never computed here. */
function laterPlan(check: FlatRateCheck): string | null {
  const now = (check.levels ?? []).find((level) => level.as_of === check.as_of);
  const later = (now?.rates ?? [])
    .map((rate) => rate.applies_from)
    .filter((date): date is string => !!date && date > check.as_of)
    .sort();
  return later.at(-1) ?? null;
}

/** A plan's name for the screens: its title, else „Wirtschaftsplan ab <date>“. */
export function planName(plan: FlatRatePlan): string {
  const t = translate(flatRateText);
  return plan.title?.trim() || t.planFallback(formatter().date(plan.valid_from));
}

/** The plans a comparison needs whose passable part is unknown or disagrees with another plan
 * of the same start (D155 (g4)), one group per start: one to-do and one form for the group. */
export function blockingGroups(check: FlatRateCheck | null): FlatRatePlan[][] {
  const groups = new Map<string, FlatRatePlan[]>();
  for (const plan of check?.plans ?? []) {
    if (!plan.blocking) continue;
    groups.set(plan.valid_from, [...(groups.get(plan.valid_from) ?? []), plan]);
  }
  return [...groups.values()];
}

/** „Wirtschaftsplan 2028“, „Wirtschaftsplan 2028 und Wirtschaftsplan 2028 (Neufassung)“. */
export function groupName(plans: FlatRatePlan[]): string {
  return translate(flatRateText).joined(plans.map(planName));
}

/** The plans of a group that give different parts: their names and parts, for the to-do. */
function conflictText(plans: FlatRatePlan[]): string | null {
  const known = plans.filter((plan) => plan.conflicting && plan.passable_monthly != null);
  if (known.length < 2) return null;
  const f = formatter();
  return known.map((plan) => `${planName(plan)}: ${f.money(plan.passable_monthly ?? "0")}`).join(", ");
}

/** The to-dos of one property's check: one per tenancy whose verdict is raise or lower, and
 * one per Wirtschaftsplan whose passable part is missing (D155 (g4)). `onlyTenancyId` keeps the
 * ones of a tenancy page (a plan's only when it leaves that tenancy's rise unknown). */
export function flatRateTodos(
  check: FlatRateCheck | null,
  { propertyId, context, onlyTenancyId }: { propertyId: string; context?: string; onlyTenancyId?: string },
): TodoEntry[] {
  if (!check) return [];
  const t = translate(flatRateText);
  const f = formatter();
  const entries: TodoEntry[] = [];
  const unknownHere = (check.tenancies ?? []).some(
    (tenancy) => tenancy.verdict === "unknown" && (!onlyTenancyId || tenancy.tenancy_id === onlyTenancyId),
  );
  if (unknownHere) {
    for (const plans of blockingGroups(check)) {
      const [first] = plans;
      if (!first) continue;
      const conflict = conflictText(plans);
      entries.push({
        key: `flat-rate-plan-${first.valid_from}`,
        title: conflict ? t.conflictTodoTitle(groupName(plans)) : t.passableTodoTitle(groupName(plans)),
        text: conflict ? t.conflictTodoText(f.date(first.valid_from), conflict) : t.passableTodoText(f.date(first.valid_from)),
        action: <PassableButton plans={plans} />,
        context,
      });
    }
  }
  for (const tenancy of check.tenancies ?? []) {
    if (tenancy.verdict !== "raise" && tenancy.verdict !== "lower") continue;
    if (onlyTenancyId && tenancy.tenancy_id !== onlyTenancyId) continue;
    const reasons = reasonText(tenancy);
    const since = t.since(f.date(tenancy.set_on));
    const rise = tenancy.rise ?? "0";
    const plan = laterPlan(check);
    const text =
      tenancy.verdict === "raise"
        ? t.raiseText(since, reasons, signed(rise), f.date(tenancy.earliest_start), plan ? t.planStart(f.date(plan)) : "", t.notAdvice)
        : t.lowerText(since, reasons, unsigned(rise), f.date(tenancy.fell_on), t.notAdvice);
    entries.push({
      key: `flat-rate-${tenancy.tenancy_id}`,
      title: t.todoTitle(tenancy.unit_label, tenancy.verdict === "raise"),
      text,
      action: <FlatRateActions tenancyId={tenancy.tenancy_id} propertyId={propertyId} />,
      context,
    });
  }
  return entries;
}

/** The to-do's buttons: the pre-filled „Mietänderung“, the letter and the card with sources. */
export function FlatRateActions({ tenancyId, propertyId, withCard = true }: { tenancyId: string; propertyId: string; withCard?: boolean }) {
  const t = useT(flatRateText);
  return (
    <>
      <Link href={rentChangeHref(tenancyId)}>{t.rentChange}</Link>
      <FlatRateLetterButton tenancyId={tenancyId} />
      {withCard ? <Link href={flatRateCardHref(propertyId)}>{t.costsAndSources}</Link> : null}
    </>
  );
}

/** The values that pre-fill „Mietänderung“ from the letter's figures of today (the backend's
 * new Pauschale and start, never computed here); null when there is nothing to change. */
export interface PauschaleChange {
  effectiveFrom: string;
  prepayment: string;
  reason: RentChangeReason;
}

export function loadPauschaleChange(tenancyId: string): Promise<PauschaleChange | null> {
  return ok(api.GET("/api/tenancies/{tenancy_id}/flat-rate-letter", { params: { path: { tenancy_id: tenancyId } } })).then(
    (figures): PauschaleChange => ({
      effectiveFrom: figures.starts_on,
      prepayment: decimalInput(figures.new_pauschale),
      // A fall is not a Mieterhöhung; of the reasons a rent row knows, „Vereinbarung“ fits best.
      reason: figures.kind === "raise" ? "rent_increase" : "agreement",
    }),
    () => null,
  );
}

// --- A Wirtschaftsplan's passable part, typed by hand (D155 (g4)) ------------------------------

/** „Umlagefähigen Anteil eintragen“: one field, saved as a new reading of each plan of the
 * group (PUT /documents/{id}/hausgeld-passable), so plans of one start agree. After saving,
 * `onSaved` (default: the page reloads, so every to-do and the card read the check again). */
export function PassableButton({
  plans,
  onSaved,
  label,
  withPlanLinks = true,
}: {
  plans: FlatRatePlan[];
  onSaved?: () => void;
  /** The button's own words (12a: „Anteil von Hand eintragen“, §7.38 D530). */
  label?: string;
  /** false: the plan is linked elsewhere on the screen (12a's plan row). */
  withPlanLinks?: boolean;
}) {
  const t = useT(flatRateText);
  return (
    <>
      <ActionDialog label={label ?? t.passableButton} title={t.passableTitle(groupName(plans))} buttonClass="secondary">
        {(close) => (
          <PassableForm
            plans={plans}
            onSaved={() => {
              close();
              if (onSaved) onSaved();
              else window.location.reload();
            }}
          />
        )}
      </ActionDialog>
      {withPlanLinks
        ? plans.map((plan) => (
            <OnTopLink key={plan.document_id} href={`/documents/${plan.document_id}`}>
              {plans.length > 1 ? t.openNamedPlan(planName(plan)) : t.openPlan}
            </OnTopLink>
          ))
        : null}
    </>
  );
}

const PASSABLE_KEYS = ["passable_monthly"] as const;

function PassableForm({ plans, onSaved }: { plans: FlatRatePlan[]; onSaved: () => void }) {
  const t = useT(flatRateText);
  const f = useFormat();
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(PASSABLE_KEYS);
  const first = plans[0];
  if (!first) return null;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    event.stopPropagation();
    const parsed = toMoneyString(value);
    if (!parsed.ok) return form.invalid({ passable_monthly: [parsed.message] });
    setBusy(true);
    form.clear();
    try {
      // one after the other: a refusal stops before the next plan, and the reload shows what is left
      for (const plan of plans) {
        await ok(
          api.PUT("/api/documents/{document_id}/hausgeld-passable", {
            params: { path: { document_id: plan.document_id } },
            body: { passable_monthly: parsed.value, shown_version: plan.extraction_version },
          }),
        );
      }
      onSaved();
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <Card variant="top">
        <p>{t.passableIntro(groupName(plans), f.date(first.valid_from), first.total_monthly ? f.money(first.total_monthly) : null)}</p>
        {plans.length > 1 ? <p className="muted">{t.passableIntoEach}</p> : null}
        <ul className="muted">
          <li>{t.passableWhere1}</li>
          <li>{t.passableWhere2}</li>
          <li>{t.passableWhere3}</li>
          <li>{t.passableWhere4}</li>
        </ul>
        <Field
          id={`passable-${first.document_id}`}
          label={t.passableLabel}
          description={t.passableDescription}
          errors={form.of("passable_monthly")}
        >
          <input type="text" inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} required />
        </Field>
      </Card>
      <Buttons>
        <Submit busy={busy} busyLabel={t.saving}>
          {t.save}
        </Submit>
      </Buttons>
      <FormBanner errors={form.errors} />
    </form>
  );
}

// --- The letter (D155 (7)) --------------------------------------------------------------------

const ADDRESS_KEY = "hausbuch.flatRateLetter.senderAddress";
const MAX_LINE = 120;
const MAX_ADDRESS_LINES = 4;

/** The sender's address remembered in this browser; empty when storage is unavailable. */
function rememberedAddress(): string {
  try {
    return window.localStorage.getItem(ADDRESS_KEY) ?? "";
  } catch {
    return "";
  }
}

function rememberAddress(value: string | null): void {
  try {
    if (value) window.localStorage.setItem(ADDRESS_KEY, value);
    else window.localStorage.removeItem(ADDRESS_KEY);
  } catch {
    // Storage blocked (private window, site data off): nothing is remembered, nothing breaks.
  }
}

/** `attachment; filename="…"; filename*=UTF-8''…` → the name. */
function fileName(disposition: string | null): string {
  const encoded = disposition ? /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1] : undefined;
  if (encoded) {
    try {
      return decodeURIComponent(encoded);
    } catch {
      // fall through to the ASCII name
    }
  }
  const plain = disposition ? /filename="([^"]+)"/i.exec(disposition) : null;
  return plain?.[1] ?? "Nebenkostenpauschale.pdf";
}

function download(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function FlatRateLetterButton({ tenancyId }: { tenancyId: string }) {
  const t = useT(flatRateText);
  return (
    <ActionDialog label={t.writeLetter} title={t.letterTitle} buttonClass="secondary">
      {() => <LetterForm tenancyId={tenancyId} />}
    </ActionDialog>
  );
}

const LETTER_KEYS = ["sent_on", "sender_name", "sender_address"] as const;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const loadOwners = () => ok(api.GET("/api/owners"));

function canShareFiles(files: File[]): boolean {
  if (
    files.length === 0 ||
    typeof navigator === "undefined" ||
    typeof navigator.share !== "function" ||
    typeof navigator.canShare !== "function"
  ) {
    return false;
  }
  try {
    return navigator.canShare({ files });
  } catch {
    return false;
  }
}

export function LetterForm({ tenancyId }: { tenancyId: string }) {
  const t = useT(flatRateText);
  const [sentOn, setSentOn] = useState(todayIso());
  const [typedName, setTypedName] = useState<string | null>(null);
  const [address, setAddress] = useState(rememberedAddress);
  const [remember, setRemember] = useState(true);
  const [excludedIds, setExcludedIds] = useState<Set<string>>(() => new Set());
  const [combinePdf, setCombinePdf] = useState(false);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [combinedCount, setCombinedCount] = useState(0);
  const [createdFiles, setCreatedFiles] = useState<File[]>([]);
  const [enclosureWarning, setEnclosureWarning] = useState(false);
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | null>(null);
  const mountedRef = useRef(true);
  const submitGenRef = useRef(0);
  const form = useFormErrors(LETTER_KEYS);

  function clearOutput() {
    setCreatedFiles([]);
    setDone(null);
    setCombinedCount(0);
    setEnclosureWarning(false);
  }

  function resetOutput() {
    submitGenRef.current += 1;
    clearOutput();
  }

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      submitGenRef.current += 1;
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  const owners = useLoad(loadOwners);
  const ownerNames = (owners.data ?? []).map((owner) => owner.full_name).join(" und ");
  const name = typedName ?? ownerNames;

  const loadFigures = useCallback(
    (): Promise<FlatRateLetterFigures | null> =>
      DATE.test(sentOn)
        ? ok(
            api.GET("/api/tenancies/{tenancy_id}/flat-rate-letter", {
              params: { path: { tenancy_id: tenancyId }, query: { sent_on: sentOn } },
            }),
          )
        : Promise.resolve(null),
    [tenancyId, sentOn],
  );
  const figures = useLoad(loadFigures);
  const letterFigures = figures.data;
  const enclosures = letterFigures?.enclosures ?? [];
  const selectedEnclosures = enclosures.filter((enc) => !excludedIds.has(enc.document_id));
  const selectedPdfEnclosures = selectedEnclosures.filter((enc) => enc.media_type === "application/pdf");
  const selectedNonPdfEnclosures = selectedEnclosures.filter((enc) => enc.media_type !== "application/pdf");
  const selectedPdfIds = selectedPdfEnclosures.map((enc) => enc.document_id);
  const isCombined = combinePdf && selectedPdfIds.length > 0;
  const emailDraft =
    letterFigures && (letterFigures.kind === "raise" || letterFigures.kind === "lower")
      ? buildFlatRateEmailDraft({
          kind: letterFigures.kind,
          unitLabel: letterFigures.unit_label,
          pauschale: letterFigures.pauschale,
          newPauschale: letterFigures.new_pauschale,
          newTotal: letterFigures.new_total,
          startsOn: letterFigures.starts_on,
          tenantNames: letterFigures.tenant_names ?? [],
          tenantEmails: letterFigures.tenant_emails ?? [],
          senderName: name,
          enclosureLabels: (isCombined ? selectedPdfEnclosures : selectedEnclosures).map((enc) => enc.label),
          combinedPdf: isCombined,
          separateEnclosureLabels: isCombined ? selectedNonPdfEnclosures.map((enc) => enc.label) : [],
        })
      : null;

  const shareableFiles = selectShareableFiles(createdFiles, canShareFiles);

  async function downloadEnclosure(enc: (typeof enclosures)[number]): Promise<void> {
    if (downloadingId !== null) return;
    setDownloadingId(enc.document_id);
    try {
      const { data } = await api.GET("/api/documents/{document_id}/original", {
        params: { path: { document_id: enc.document_id } },
        parseAs: "blob",
      });
      if (!mountedRef.current) return;
      download(data as Blob, enc.filename);
    } catch (error) {
      if (mountedRef.current) form.fail(error);
    } finally {
      if (mountedRef.current) setDownloadingId(null);
    }
  }

  async function shareCreatedFiles(): Promise<void> {
    if (shareableFiles.length === 0) return;
    try {
      await navigator.share({
        files: shareableFiles,
        title: emailDraft?.subject,
        text: emailDraft?.body,
      });
    } catch (error) {
      if (error instanceof Error && error.name === "AbortError") return;
    }
  }

  async function copyRecipients(): Promise<void> {
    if (!emailDraft || emailDraft.recipients.length === 0) return;
    try {
      await navigator.clipboard.writeText(emailDraft.recipients.join(", "));
      setCopied(true);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => {
        setCopied(false);
        copyTimerRef.current = null;
      }, 2000);
    } catch {
      // Clipboard unavailable or denied: nothing breaks.
    }
  }

  const canShare = shareableFiles.length > 0;
  const canCopy = Boolean(
    emailDraft && emailDraft.recipients.length > 0 && typeof navigator !== "undefined" && navigator.clipboard?.writeText,
  );

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = collector();
    const lines = address
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean);
    if (!DATE.test(sentOn)) values.messages.sent_on = [t.dateRequired];
    if (!name.trim()) values.messages.sender_name = [t.senderRequired];
    else if (name.trim().length > MAX_LINE) values.messages.sender_name = [t.maxChars(MAX_LINE)];
    if (lines.length > MAX_ADDRESS_LINES) values.messages.sender_address = [t.maxLines(MAX_ADDRESS_LINES)];
    else if (lines.some((line) => line.length > MAX_LINE)) values.messages.sender_address = [t.maxCharsPerLine(MAX_LINE)];
    if (Object.keys(values.messages).length > 0) return form.invalid(values.messages);
    const attachIds = isCombined ? selectedPdfIds : [];
    const gen = ++submitGenRef.current;
    setBusy(true);
    clearOutput();
    form.clear();
    try {
      const { data, response } = await api.POST("/api/tenancies/{tenancy_id}/flat-rate-letter", {
        params: { path: { tenancy_id: tenancyId } },
        body: { sent_on: sentOn, sender_name: name.trim(), sender_address: lines, attach_document_ids: attachIds },
        parseAs: "blob",
      });
      if (submitGenRef.current !== gen) return;
      rememberAddress(remember ? lines.join("\n") : null);
      const file = fileName(response.headers.get("Content-Disposition"));
      const blob = data as Blob;
      download(blob, file);
      const letterFile = new File([blob], file, { type: "application/pdf" });
      const files: File[] = [letterFile];
      const filesToPrefetch = isCombined ? selectedNonPdfEnclosures : selectedEnclosures;
      let warning = false;
      if (filesToPrefetch.length > 0 && canShareFiles([letterFile])) {
        for (const enc of filesToPrefetch) {
          try {
            const { data: encData } = await api.GET("/api/documents/{document_id}/original", {
              params: { path: { document_id: enc.document_id } },
              parseAs: "blob",
            });
            if (submitGenRef.current !== gen) return;
            files.push(
              new File([encData as Blob], enc.filename, {
                type: enc.media_type || "application/pdf",
              }),
            );
          } catch {
            if (submitGenRef.current !== gen) return;
            warning = true;
          }
        }
      }
      if (submitGenRef.current !== gen) return;
      setEnclosureWarning(warning);
      setCreatedFiles(files);
      setCombinedCount(isCombined ? selectedPdfIds.length : 0);
      setDone(file);
    } catch (error) {
      if (submitGenRef.current === gen) form.fail(error);
    } finally {
      if (submitGenRef.current === gen) setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <Card variant="top">
        <Loading state={figures}>{(data) => (data ? <LetterPreview figures={data} /> : null)}</Loading>
        <Field
          id="flat-rate-letter-sent-on"
          label={t.sentOn}
          description={t.sentOnDescription}
          errors={form.of("sent_on")}
        >
          <input
            type="date"
            value={sentOn}
            disabled={busy}
            onChange={(e) => {
              setSentOn(e.target.value);
              resetOutput();
            }}
            required
          />
        </Field>
        <Field
          id="flat-rate-letter-name"
          label={t.sender}
          description={t.senderDescription}
          errors={form.of("sender_name")}
        >
          <input type="text" value={name} onChange={(e) => setTypedName(e.target.value)} maxLength={MAX_LINE} autoComplete="name" />
        </Field>
        <Field
          id="flat-rate-letter-address"
          label={t.senderAddress}
          hint={t.senderAddressHint}
          description={t.senderAddressDescription}
          errors={form.of("sender_address")}
        >
          <textarea rows={3} value={address} onChange={(e) => setAddress(e.target.value)} autoComplete="street-address" />
        </Field>
        <label className="inline">
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> {t.rememberAddress}
        </label>
        {enclosures.length > 0 ? (
          <fieldset className="stack">
            <legend>{t.enclosuresTitle}</legend>
            <p className="muted">{t.enclosuresHint}</p>
            {enclosures.map((enc) => (
              <div key={enc.document_id} className="inline">
                <label className="inline">
                  <input
                    type="checkbox"
                    disabled={busy}
                    checked={!excludedIds.has(enc.document_id)}
                    onChange={(e) => {
                      setExcludedIds((prev) => {
                        const next = new Set(prev);
                        if (e.target.checked) next.delete(enc.document_id);
                        else next.add(enc.document_id);
                        return next;
                      });
                      resetOutput();
                    }}
                  />{" "}
                  {enc.label}
                </label>{" "}
                <a
                  href={`/api/documents/${enc.document_id}/original?disposition=inline`}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {t.enclosurePreview}
                </a>{" "}
                <button
                  type="button"
                  className="link"
                  disabled={busy || downloadingId === enc.document_id}
                  onClick={() => void downloadEnclosure(enc)}
                >
                  {t.enclosureDownload}
                </button>
              </div>
            ))}
            {selectedPdfIds.length > 0 ? (
              <label className="inline">
                <input
                  type="checkbox"
                  disabled={busy}
                  checked={combinePdf}
                  onChange={(e) => {
                    setCombinePdf(e.target.checked);
                    resetOutput();
                  }}
                />{" "}
                {t.combineIntoOnePdf}
              </label>
            ) : null}
          </fieldset>
        ) : null}
      </Card>
      <Buttons>
        <Submit busy={busy} busyLabel={t.creating}>
          {t.createPdf}
        </Submit>
        {emailDraft ? (
          <a href={emailDraft.mailtoHref} className="k-btn k-sec">
            {t.openEmailDraft}
          </a>
        ) : null}
        {canShare ? (
          <Button secondary type="button" onClick={() => void shareCreatedFiles()}>
            {t.sharePdfs(shareableFiles.length)}
          </Button>
        ) : null}
        {canCopy ? (
          <Button secondary type="button" onClick={() => void copyRecipients()}>
            {copied ? t.copiedEmail : t.copyEmail}
          </Button>
        ) : null}
      </Buttons>
      {done ? (
        <p className="muted">{combinedCount > 0 ? t.downloadedCombined(done, combinedCount) : t.downloaded(done)}</p>
      ) : null}
      {enclosureWarning ? <p className="muted">{t.enclosureShareWarning}</p> : null}
      {emailDraft ? (
        <p className="muted">
          {emailDraft.recipients.length > 0 ? t.emailHintWithRecipients(emailDraft.recipients.join(", ")) : t.emailHintNoRecipients}
        </p>
      ) : null}
      <FormBanner errors={form.errors} />
    </form>
  );
}

/** What the letter will say, before the PDF is made: the new Pauschale, the start, the reasons. */
function LetterPreview({ figures }: { figures: FlatRateLetterFigures }) {
  const t = useT(flatRateText);
  const f = useFormat();
  const raise = figures.kind === "raise";
  return (
    <div className="stack">
      <p>
        <strong>
          {t.previewHeading(raise, figures.unit_label, f.money(figures.pauschale), f.money(figures.new_pauschale), f.date(figures.starts_on))}
        </strong>
      </p>
      <p className="muted">
        {t.previewText(
          f.money(figures.new_total),
          f.money(figures.cold_rent),
          figures.reasons.map((reason) => `${ALLOCATION_CATEGORY[reason.category]} ${signed(reason.change)}`).join(", "),
          f.decimal(figures.share_percent, 1),
        )}
      </p>
      {raise && figures.cost_from && figures.cost_from > figures.sent_on ? <p className="muted">{t.decidedNotDue}</p> : null}
      <p className="muted">{t.notAdvice}</p>
    </div>
  );
}
