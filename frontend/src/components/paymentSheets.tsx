"use client";

// The payment panel's fields as rows, and the sheets they open (phase 10 §7.57, D663; mockup 33a
// v17 frames 17.6z, 17.7, 17.8 a–f). One panel (AllocationPanel), so Zu prüfen, Konten and a
// payment opened on top change together.
//
// - Kategorie is a tappable field (the category bold, its group below, „›“) that opens a sheet:
//   search, a few suggestions (the chosen one, the AI's, the last ones picked in this browser),
//   the groups as cards with their categories, the chosen one marked. The retired
//   hh_subscriptions („Sonstige (alt)“, D658) is offered only while it is the row's value.
// - „Weitere Angaben“ are rows: Betrag; Immobilie ›; Zeitraum ›; Wiederkehrend (a switch, the
//   tax flag of §11 EStG, unchanged); Beleg ›. Each „›“ opens a sheet on top, with „‹ Zahlung“
//   and „×“; nothing is stored before „Bestätigen“, exactly as with the fields before.
// - The sheets are modal dialogs inside the payment panel's form, so the panel and its unsaved
//   answers stay as they are underneath (never a page change, D664). Their taps, Escape and
//   swipes stay in the sheet; Enter in a sheet's field never submits the payment.
// - Beleg: „+ Beleg hochladen“ opens the file or photo picker at once; the upload runs in the row
//   (name, size, „wird hochgeladen N %“, a bar, „×“ cancels), then the file with what is known of
//   it, „Öffnen“ (a preview sheet with the original and what was read) and „Entfernen“. The
//   documents list loads only when the Beleg sheet opens. „Passt wahrscheinlich“ and „N
//   KI-Vorschläge“ come from the server only: a receipt the proposal named (a document match).
//
// Nothing here computes money: the amount is the row's typed text, as before.
import "./paymentSheets.css";

import { type KeyboardEvent, type ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";

import { api, ok } from "@/api/client";
import type { AccountKind, AccountPurpose, Document, DocumentDetail, Property } from "@/api/schemas";
import type { components } from "@/api/types";
import { useFormat, useT } from "@/i18n";
import { getLocale } from "@/i18n/locale";
import { paymentSheets } from "@/i18n/paymentSheets";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { Icon } from "@/lib/icons";

import { documentKind, documentLabel, uploadDocumentWithProgress } from "./documents";
import { Chip } from "./kit";
import { categoryGroups, DOCUMENT_TYPE, PROPERTY_KIND } from "./labels";
import { isPdfFile, usePdfPasswordPrompt } from "./PdfPasswordDialog";
import { ZpIcon } from "./zuPruefenIcons";

type AllocationCategory = components["schemas"]["AllocationCategory"];

const RETIRED: AllocationCategory = "hh_subscriptions";
const RECENT_KEY = "hausbuch:recent-categories";
const SHOWN_DOCUMENTS = 5;
const RECEIPT_ACCEPT = "application/pdf,image/*";

function cx(...names: (string | false | null | undefined)[]): string {
  return names.filter(Boolean).join(" ");
}

/** Lower case without accents, for the searches. */
function folded(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase();
}

/** A long file name on one line, cut in the middle (17.8 c–f): the start shrinks with „…“, the
 * last characters (the date, the extension) always show. */
export function MiddleCut({ text }: { text: string }) {
  const cut = Math.max(0, text.length - 16);
  return (
    <span className="mt" title={text}>
      {/* read as one name; the two halves are only how it is cut on the screen */}
      <span className="visually-hidden">{text}</span>
      <span className="mt-s" aria-hidden="true">
        {text.slice(0, cut)}
      </span>
      <span className="mt-e" aria-hidden="true">
        {text.slice(cut)}
      </span>
    </span>
  );
}

function fileBadge(name: string | null | undefined, mediaType?: string): string {
  const extension = name?.includes(".") ? name.split(".").pop() : undefined;
  if (extension && extension.length <= 4) return extension.toUpperCase();
  if (mediaType === "application/pdf") return "PDF";
  return mediaType?.startsWith("image/") ? "FOTO" : "DOK";
}

function fileSize(bytes: number): string {
  const locale = getLocale() === "en" ? "en-GB" : "de-DE";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024)).toLocaleString(locale)} KB`;
  return `${(bytes / (1024 * 1024)).toLocaleString(locale, { maximumFractionDigits: 1 })} MB`;
}

// --- the sheet -------------------------------------------------------------------------------

/** A sheet on top of the payment panel (17.7, 17.8): a modal dialog inside the panel's form, with
 * „‹ Zahlung“ (when `back`) and „×“. Everything that happens in it stays in it: a tap on the dim
 * beside it closes only the sheet, Escape too, a swipe never reaches the panel underneath, and
 * Enter in its fields never submits the payment. */
export function Sheet({
  title,
  back,
  onClose,
  children,
}: {
  title: ReactNode;
  back?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const t = useT(paymentSheets);
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
    return () => {
      if (dialog?.open) dialog.close();
    };
  }, []);

  function onKeyDown(event: KeyboardEvent<HTMLDialogElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      onClose();
    } else if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
      event.preventDefault();
    }
  }

  const heading = (
    <h2 id={titleId} className="pk-title">
      {title}
    </h2>
  );
  return (
    <dialog
      ref={ref}
      className="pk-dialog"
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        event.stopPropagation();
        if (event.target === event.currentTarget) onClose();
      }}
      onKeyDown={onKeyDown}
      onTouchStart={(event) => event.stopPropagation()}
      onTouchEnd={(event) => event.stopPropagation()}
    >
      <div className="pk-sheet">
        <div className="pk-grab" aria-hidden="true" />
        <div className="pk-top">
          {back ? (
            <button type="button" className="detail-back" onClick={onClose}>
              <Icon name="chevronLeft" size={18} />
              {t.back}
            </button>
          ) : (
            heading
          )}
          <button type="button" className="detail-close" onClick={onClose} aria-label={t.close}>
            <Icon name="close" size={20} />
          </button>
        </div>
        {back ? heading : null}
        {children}
      </div>
    </dialog>
  );
}

function Errors({ id, messages }: { id?: string; messages: string[] }) {
  if (messages.length === 0) return null;
  return (
    <ul className="field-errors" id={id}>
      {messages.map((message, index) => (
        <li key={index}>{message}</li>
      ))}
    </ul>
  );
}

// --- Kategorie (17.6z, 17.7) -----------------------------------------------------------------

interface Group {
  key: string;
  label: string;
  categories: [AllocationCategory, string][];
}

function groupsOf(purpose: AccountPurpose, kind: AccountKind, title: string): Group[] {
  return categoryGroups(purpose, kind).map((group, index) => ({
    key: group.label ?? `all-${index}`,
    label: group.label ?? title,
    categories: group.categories,
  }));
}

function readRecent(): AllocationCategory[] {
  try {
    const kept = JSON.parse(window.localStorage.getItem(RECENT_KEY) ?? "[]") as unknown;
    return Array.isArray(kept) ? (kept.filter((entry) => typeof entry === "string") as AllocationCategory[]) : [];
  } catch {
    return [];
  }
}

function keepRecent(category: AllocationCategory): void {
  try {
    const next = [category, ...readRecent().filter((entry) => entry !== category)].slice(0, 6);
    window.localStorage.setItem(RECENT_KEY, JSON.stringify(next));
  } catch {
    // private mode: the suggestions then name the chosen and the AI's category only
  }
}

/** The category as a tappable field (17.6z): the category bold with the chip „KI-Vorschlag“ while
 * it is the AI's unchanged proposal, its group below, „›“; it opens the picker (17.7). Labelled
 * „Kategorie …“ for assistive tech. */
export function CategoryField({
  id,
  value,
  purpose,
  kind,
  aiCategory,
  errors,
  onChange,
}: {
  id: string;
  value: AllocationCategory | "";
  purpose: AccountPurpose;
  kind: AccountKind;
  /** The AI's proposed category for this row, if any. */
  aiCategory?: AllocationCategory | null;
  errors: string[];
  onChange: (category: AllocationCategory) => void;
}) {
  const t = useT(paymentSheets);
  const [open, setOpen] = useState(false);
  const groups = groupsOf(purpose, kind, t.categoriesTitle);
  const group = value === "" ? undefined : groups.find((entry) => entry.categories.some(([code]) => code === value));
  const label = group?.categories.find(([code]) => code === value)?.[1];
  const errorId = errors.length > 0 ? `${id}-error` : undefined;
  return (
    <div className={errors.length > 0 ? "field field-invalid" : "field"}>
      <span className="pk-label" id={`${id}-label`}>
        {t.category}
      </span>
      <button
        type="button"
        id={id}
        className="pk-field"
        aria-haspopup="dialog"
        aria-labelledby={`${id}-label ${id}-value`}
        aria-invalid={errors.length > 0 ? true : undefined}
        aria-describedby={errorId}
        onClick={() => setOpen(true)}
      >
        <span className="pk-fic" aria-hidden="true">
          <ZpIcon name="tag" size={18} />
        </span>
        <span className="pk-ft" id={`${id}-value`}>
          <span className="pk-fr">
            <b>{label ?? t.noCategory}</b>
            {aiCategory && value === aiCategory ? (
              <Chip nb>
                {t.aiChip}
              </Chip>
            ) : null}
          </span>
          {group && groups.length > 1 ? <span>{group.label}</span> : null}
        </span>
        <span className="pk-arr" aria-hidden="true">
          ›
        </span>
      </button>
      <Errors id={errorId} messages={errors} />
      {open ? (
        <CategoryPicker
          value={value}
          groups={groups}
          aiCategory={aiCategory ?? null}
          onClose={() => setOpen(false)}
          onPick={(category) => {
            keepRecent(category);
            onChange(category);
            setOpen(false);
          }}
        />
      ) : null}
    </div>
  );
}

function CategoryPicker({
  value,
  groups,
  aiCategory,
  onPick,
  onClose,
}: {
  value: AllocationCategory | "";
  groups: Group[];
  aiCategory: AllocationCategory | null;
  onPick: (category: AllocationCategory) => void;
  onClose: () => void;
}) {
  const t = useT(paymentSheets);
  const [query, setQuery] = useState("");
  const [opened, setOpened] = useState<Set<string>>(
    () => new Set(groups.filter((group) => groups.length === 1 || group.categories.some(([code]) => code === value)).map((group) => group.key)),
  );
  // The retired code is offered only while it is the row's value (D658).
  const offered = useMemo(
    () =>
      groups
        .map((group) => ({ ...group, categories: group.categories.filter(([code]) => code !== RETIRED || code === value) }))
        .filter((group) => group.categories.length > 0),
    [groups, value],
  );
  const labelOf = useMemo(() => new Map(offered.flatMap((group) => group.categories)), [offered]);
  const [recent] = useState(readRecent);
  const suggestions = [value, aiCategory, ...recent]
    .filter((code): code is AllocationCategory => Boolean(code) && labelOf.has(code as AllocationCategory))
    .filter((code, index, all) => all.indexOf(code) === index)
    .slice(0, 3);
  const asked = folded(query.trim());
  const shown = asked
    ? offered
        .map((group) => ({
          ...group,
          categories: group.categories.filter(([, label]) => folded(label).includes(asked) || folded(group.label).includes(asked)),
        }))
        .filter((group) => group.categories.length > 0)
    : // the chosen category's group first, the others in the taxonomy's order (frame 17.7)
      [...offered].sort((a, z) => Number(z.categories.some(([code]) => code === value)) - Number(a.categories.some(([code]) => code === value)));

  function option([code, label]: [AllocationCategory, string]) {
    const on = code === value;
    return (
      <button key={code} type="button" className={cx("pk-opt", on && "on")} aria-pressed={on} onClick={() => onPick(code)}>
        <span>{label}</span>
        {on ? (
          <span className="pk-chk" aria-hidden="true">
            ✓
          </span>
        ) : null}
      </button>
    );
  }

  return (
    <Sheet title={t.pickTitle} onClose={onClose}>
      <label className="pk-search">
        <ZpIcon name="search" size={18} />
        <input type="search" aria-label={t.searchLabel} placeholder={t.search} value={query} autoComplete="off" onChange={(event) => setQuery(event.target.value)} />
      </label>
      {!asked && suggestions.length > 0 ? (
        <div className="pk-sug">
          <p className="pk-lab">{t.suggestions}</p>
          <div className="pk-chips">
            {suggestions.map((code) => (
              <button key={code} type="button" className={cx("pk-chip", code === value && "on")} aria-pressed={code === value} onClick={() => onPick(code)}>
                {labelOf.get(code)}
              </button>
            ))}
          </div>
        </div>
      ) : null}
      {shown.length === 0 ? <p className="muted">{t.noMatch}</p> : null}
      {shown.map((group) =>
        asked || opened.has(group.key) ? (
          <section key={group.key} className="k-card k-top pk-g" aria-label={group.label}>
            {/* Luis 14 Dec 2026: an opened group folds again with a tap on its head. */}
            <button
              type="button"
              className="k-head pk-ghead"
              aria-expanded={true}
              disabled={Boolean(asked)}
              onClick={() =>
                setOpened((current) => {
                  const next = new Set(current);
                  next.delete(group.key);
                  return next;
                })
              }
            >
              <span className="k-title">{group.label}</span>
              <span className="pk-fn">
                <span className="pk-n">{group.categories.length}</span>
                {asked ? null : <span aria-hidden="true">▴</span>}
              </span>
            </button>
            <div className="pk-grid">{group.categories.map(option)}</div>
          </section>
        ) : (
          <button
            key={group.key}
            type="button"
            className="k-card k-top pk-fold"
            aria-expanded={false}
            onClick={() => setOpened((current) => new Set(current).add(group.key))}
          >
            <span className="k-head">
              <span className="k-title">{group.label}</span>
              <span className="pk-fn">
                {t.categoryCount(group.categories.length)}
                <span aria-hidden="true">▾</span>
              </span>
            </span>
          </button>
        ),
      )}
    </Sheet>
  );
}

// --- Immobilie (17.8a) -----------------------------------------------------------------------

export function PropertyRow({ value, properties, onChange }: { value: string; properties: Property[]; onChange: (propertyId: string) => void }) {
  const t = useT(paymentSheets);
  const [open, setOpen] = useState(false);
  const chosen = properties.find((property) => property.id === value);
  return (
    <>
      <button type="button" className="k-row" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <span className="k-label">
          <span>{t.property}</span>
        </span>
        <span className={cx("k-fig", !chosen && "k-quiet")}>{chosen?.label ?? t.propertyNone}</span>
        <span className="k-more" aria-hidden="true">
          ›
        </span>
      </button>
      {open ? (
        <Sheet title={t.property} back onClose={() => setOpen(false)}>
          <div className="pl" role="radiogroup" aria-label={t.property}>
            {[null, ...properties].map((property) => {
              const id = property?.id ?? "";
              const on = id === value;
              return (
                <button
                  key={id || "none"}
                  type="button"
                  className="im"
                  role="radio"
                  aria-checked={on}
                  onClick={() => {
                    onChange(id);
                    setOpen(false);
                  }}
                >
                  <span className="ft" aria-hidden="true">
                    <ZpIcon name={property ? "home" : "wallet"} size={18} />
                  </span>
                  <span className="im-t">
                    <b>{property?.label ?? t.propertyPrivate}</b>
                    {property ? <span>{PROPERTY_KIND[property.kind]}</span> : null}
                  </span>
                  <span className={cx("rd", on && "on")} aria-hidden="true">
                    {on ? "✓" : null}
                  </span>
                </button>
              );
            })}
          </div>
        </Sheet>
      ) : null}
    </>
  );
}

// --- Zeitraum (17.8b) ------------------------------------------------------------------------

function pad(n: number): string {
  return String(n).padStart(2, "0");
}

function isoOf(year: number, month: number, day: number): string {
  return `${year}-${pad(month)}-${pad(day)}`;
}

function daysIn(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

export function PeriodRow({
  start,
  end,
  bookingDate,
  errors,
  onChange,
}: {
  start: string;
  end: string;
  bookingDate: string;
  errors: string[];
  onChange: (start: string, end: string) => void;
}) {
  const t = useT(paymentSheets);
  const f = useFormat();
  const [open, setOpen] = useState(false);
  const shown = start || end ? `${start ? f.date(start) : "…"} – ${end ? f.date(end) : "…"}` : t.periodNone;
  return (
    <>
      <button type="button" className="k-row" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <span className="k-label">
          <span>{t.period}</span>
        </span>
        <span className={cx("k-fig", !(start || end) && "k-quiet")}>{shown}</span>
        <span className="k-more" aria-hidden="true">
          ›
        </span>
      </button>
      <Errors messages={errors} />
      {open ? (
        <PeriodSheet
          start={start}
          end={end}
          bookingDate={bookingDate}
          onClose={() => setOpen(false)}
          onApply={(from, to) => {
            onChange(from, to);
            setOpen(false);
          }}
        />
      ) : null}
    </>
  );
}

function PeriodSheet({
  start: initialStart,
  end: initialEnd,
  bookingDate,
  onApply,
  onClose,
}: {
  start: string;
  end: string;
  bookingDate: string;
  onApply: (start: string, end: string) => void;
  onClose: () => void;
}) {
  const t = useT(paymentSheets);
  const f = useFormat();
  const [start, setStart] = useState(initialStart);
  const [end, setEnd] = useState(initialEnd);
  const [active, setActive] = useState<"start" | "end">("start");
  const anchor = initialStart || bookingDate;
  const [month, setMonth] = useState(() => ({ year: Number(anchor.slice(0, 4)), month: Number(anchor.slice(5, 7)) }));
  const year = Number(bookingDate.slice(0, 4));
  const bookingMonth = Number(bookingDate.slice(5, 7));
  const presets: { label: string; start: string; end: string }[] = [
    { label: t.asBooking, start: bookingDate, end: bookingDate },
    { label: t.wholeMonth, start: isoOf(year, bookingMonth, 1), end: isoOf(year, bookingMonth, daysIn(year, bookingMonth)) },
    { label: t.wholeYear, start: isoOf(year, 1, 1), end: isoOf(year, 12, 31) },
    { label: t.clear, start: "", end: "" },
  ];
  const locale = getLocale() === "en" ? "en-GB" : "de-DE";
  const title = new Intl.DateTimeFormat(locale, { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(month.year, month.month - 1, 1)));
  const weekdays = Array.from({ length: 7 }, (_, index) =>
    new Intl.DateTimeFormat(locale, { weekday: "short", timeZone: "UTC" }).format(new Date(Date.UTC(2024, 0, 1 + index))).slice(0, 2),
  );
  const lead = (new Date(Date.UTC(month.year, month.month - 1, 1)).getUTCDay() + 6) % 7;
  const count = daysIn(month.year, month.month);

  function pick(day: string) {
    if (active === "start" || !start) {
      setStart(day);
      if (end && end < day) setEnd("");
      setActive("end");
    } else if (day < start) {
      setEnd(start);
      setStart(day);
      setActive("start");
    } else {
      setEnd(day);
      setActive("start");
    }
  }

  function step(by: number) {
    setMonth((current) => {
      const index = current.year * 12 + (current.month - 1) + by;
      return { year: Math.floor(index / 12), month: (index % 12) + 1 };
    });
  }

  return (
    <Sheet title={t.periodTitle} back onClose={onClose}>
      <div className="fd2">
        <label className={cx("fd", active === "start" && "on")}>
          <small>{t.from}</small>
          <input type="date" aria-label={t.fromLabel} value={start} onFocus={() => setActive("start")} onChange={(event) => setStart(event.target.value)} />
        </label>
        <label className={cx("fd", active === "end" && "on")}>
          <small>{t.to}</small>
          <input type="date" aria-label={t.toLabel} value={end} onFocus={() => setActive("end")} onChange={(event) => setEnd(event.target.value)} />
        </label>
      </div>
      <div className="pk-chips">
        {presets.map((preset) => {
          const on = preset.start === start && preset.end === end && (preset.start !== "" || start === "");
          return (
            <button
              key={preset.label}
              type="button"
              className={cx("pk-chip", on && "on")}
              aria-pressed={on}
              onClick={() => {
                setStart(preset.start);
                setEnd(preset.end);
                setActive("start");
                if (preset.start) setMonth({ year: Number(preset.start.slice(0, 4)), month: Number(preset.start.slice(5, 7)) });
              }}
            >
              {preset.label}
            </button>
          );
        })}
      </div>
      <div className="cal">
        <div className="cal-h">
          <button type="button" className="cal-step" aria-label={t.previousMonth} onClick={() => step(-1)}>
            ‹
          </button>
          <b>{title}</b>
          <button type="button" className="cal-step" aria-label={t.nextMonth} onClick={() => step(1)}>
            ›
          </button>
        </div>
        <div className="cal-g">
          {weekdays.map((weekday) => (
            <i key={weekday}>{weekday}</i>
          ))}
          {Array.from({ length: lead }, (_, index) => (
            <span key={`lead-${index}`} />
          ))}
          {Array.from({ length: count }, (_, index) => {
            const day = isoOf(month.year, month.month, index + 1);
            const column = (lead + index) % 7;
            const inside = Boolean(start) && Boolean(end) && day >= start && day <= end;
            const edge = day === start || day === end;
            const first = inside && (day === start || column === 0 || index === 0);
            const last = inside && (day === end || column === 6 || index === count - 1);
            return (
              <button
                key={day}
                type="button"
                className={cx("cal-d", (inside || edge) && "in", (first || (edge && !end)) && "rs", (last || (edge && !end)) && "re")}
                aria-label={f.date(day)}
                aria-pressed={edge}
                onClick={() => pick(day)}
              >
                {edge ? <u>{index + 1}</u> : index + 1}
              </button>
            );
          })}
        </div>
      </div>
      <div className="row zp-submit">
        <button type="button" onClick={() => onApply(start, end)}>
          {t.apply}
        </button>
      </div>
    </Sheet>
  );
}

// --- Beleg (17.8 c–f) ------------------------------------------------------------------------

interface Fresh {
  id: string;
  name: string;
  size: number;
  existed: boolean;
  reading: boolean;
}

interface Running {
  name: string;
  size: number;
  percent: number;
  controller: AbortController;
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

/** A hidden file input whose picker opens at once on the button's tap (17.8: „+ Beleg hochladen“
 * and the sheet's upload box each have their own, as the sheet is modal). */
function useFilePicker(onFile: (file: File) => void): { open: () => void; input: ReactNode } {
  const ref = useRef<HTMLInputElement>(null);
  return {
    open: () => ref.current?.click(),
    input: (
      <input
        ref={ref}
        type="file"
        accept={RECEIPT_ACCEPT}
        hidden
        data-testid="receipt-file"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) onFile(file);
        }}
      />
    ),
  };
}

export function ReceiptRow({
  value,
  suggestions,
  errors,
  onChange,
}: {
  value: string | null;
  /** Documents the server proposed for this payment (a document match), never the chosen one. */
  suggestions: string[];
  errors: string[];
  onChange: (documentId: string | null) => void;
}) {
  const t = useT(paymentSheets);
  const [sheet, setSheet] = useState<"pick" | "preview" | null>(null);
  const [running, setRunning] = useState<Running | null>(null);
  const [fresh, setFresh] = useState<Fresh | null>(null);
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const pdfPassword = usePdfPasswordPrompt();
  const waiting = suggestions.filter((id) => id !== value);

  // The chosen receipt's name and reading: one read per chosen document.
  useEffect(() => {
    if (!value) return;
    let cancelled = false;
    ok(api.GET("/api/documents/{document_id}", { params: { path: { document_id: value } } })).then(
      (answer) => !cancelled && setDetail(answer),
      () => undefined,
    );
    return () => {
      cancelled = true;
    };
  }, [value]);

  // An upload still running when the panel closes is cancelled.
  const runningRef = useRef<Running | null>(null);
  const uploadIdRef = useRef(0);
  useEffect(() => {
    runningRef.current = running;
  }, [running]);
  useEffect(
    () => () => {
      uploadIdRef.current += 1;
      runningRef.current?.controller.abort();
    },
    [],
  );

  function upload(file: File) {
    runningRef.current?.controller.abort();
    const uploadId = ++uploadIdRef.current;
    setError(null);
    setSheet(null);
    const batch = pdfPassword.createBatch();
    void (async () => {
      try {
        const outcome = await batch.upload({
          fileName: file.name,
          remainingCount: 0,
          isPdf: isPdfFile(file),
          run: async (password) => {
            if (uploadIdRef.current !== uploadId) {
              throw new DOMException("The upload was cancelled.", "AbortError");
            }
            const controller = new AbortController();
            const nextRunning: Running = { name: file.name, size: file.size, percent: 0, controller };
            runningRef.current = nextRunning;
            setRunning(nextRunning);
            try {
              return await uploadDocumentWithProgress(
                file,
                { autoRead: true, containsTenantData: false, ...(password ? { pdfPassword: password } : {}) },
                (percent) => setRunning((current) => (current?.controller === controller ? { ...current, percent } : current)),
                controller.signal,
              );
            } finally {
              setRunning((current) => (current?.controller === controller ? null : current));
              if (runningRef.current?.controller === controller) runningRef.current = null;
            }
          },
        });
        if (outcome.skipped || uploadIdRef.current !== uploadId) return;
        const result = outcome.value;
        setFresh({
          id: result.document.id,
          name: file.name,
          size: file.size,
          existed: result.existed,
          reading: result.proposalStatus === "queued" || result.proposalStatus === "running",
        });
        onChange(result.document.id);
      } catch (caught) {
        if (uploadIdRef.current === uploadId && !isAbort(caught)) setError(caught);
      } finally {
        batch.clear();
      }
    })();
  }

  const picker = useFilePicker(upload);
  const known = detail?.document.id === value ? detail : null;
  const ownFresh = fresh?.id === value ? fresh : null;
  const name = ownFresh?.name ?? (known ? (known.document.original_filename ?? documentLabel(known.document)) : "");

  return (
    <>
      {picker.input}
      {pdfPassword.dialog}
      {running ? (
        <div className="bl" role="group" aria-label={t.receipt}>
          <span className="bl-lab">{t.receipt}</span>
          <div className="bl-file">
            <span className="ft" aria-hidden="true">
              <span>{fileBadge(running.name)}</span>
            </span>
            <div className="bl-t">
              <MiddleCut text={running.name} />
              <span>{`${fileSize(running.size)} · ${t.uploading(running.percent)}`}</span>
              <div className="bl-bar" role="progressbar" aria-valuenow={running.percent} aria-valuemin={0} aria-valuemax={100} aria-label={t.uploading(running.percent)}>
                <i style={{ width: `${running.percent}%` }} />
              </div>
            </div>
            <button type="button" className="bl-x" aria-label={t.cancelUpload} onClick={() => running.controller.abort()}>
              <Icon name="close" size={16} />
            </button>
          </div>
        </div>
      ) : value ? (
        <div className="bl" role="group" aria-label={t.receipt}>
          <span className="bl-lab">{t.receipt}</span>
          <div className="bl-file">
            <span className="ft" aria-hidden="true">
              <span>{fileBadge(name, known?.media_type)}</span>
            </span>
            <div className="bl-t">
              {name ? <MiddleCut text={name} /> : <span className="mt">…</span>}
              {ownFresh ? (
                <span>{`${fileSize(ownFresh.size)} · ${ownFresh.reading ? t.aiReading : ownFresh.existed ? t.existed : t.uploaded}`}</span>
              ) : known ? (
                <span>{known.document.typing ? documentKind(known.document) : t.notRead}</span>
              ) : null}
            </div>
          </div>
          <div className="bl-act">
            <button type="button" className="link" onClick={() => setSheet("preview")}>
              {t.open}
            </button>
            <button
              type="button"
              className="link"
              onClick={() => {
                setFresh(null);
                onChange(null);
              }}
            >
              {t.remove}
            </button>
          </div>
        </div>
      ) : (
        <>
          <button type="button" className="k-row" aria-haspopup="dialog" onClick={() => setSheet("pick")}>
            <span className="k-label">
              <span className="pk-rl">
                {t.receipt}
                {waiting.length > 0 ? (
                  <Chip nb>
                    {t.aiSuggestions(waiting.length)}
                  </Chip>
                ) : null}
              </span>
            </span>
            <span className="k-fig k-quiet">{t.receiptNone}</span>
            <span className="k-more" aria-hidden="true">
              ›
            </span>
          </button>
          <div className="zp-up">
            <button type="button" className="link" onClick={picker.open}>
              {t.upload}
            </button>
          </div>
        </>
      )}
      <Errors messages={errors} />
      {error != null ? <ErrorNotice error={error} /> : null}
      {sheet === "pick" ? (
        <ReceiptSheet
          value={value}
          suggestions={waiting}
          onUpload={upload}
          onClose={() => setSheet(null)}
          onPick={(id) => {
            onChange(id);
            setSheet(null);
          }}
        />
      ) : null}
      {sheet === "preview" && value ? <PreviewSheet detail={known} name={name} onClose={() => setSheet(null)} /> : null}
    </>
  );
}

function ReceiptSheet({
  value,
  suggestions,
  onPick,
  onUpload,
  onClose,
}: {
  value: string | null;
  suggestions: string[];
  onPick: (documentId: string) => void;
  onUpload: (file: File) => void;
  onClose: () => void;
}) {
  const t = useT(paymentSheets);
  const [documents, setDocuments] = useState<Document[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [query, setQuery] = useState("");
  const [all, setAll] = useState(false);
  const picker = useFilePicker(onUpload);

  // GET /documents only when the sheet opens, once.
  useEffect(() => {
    let cancelled = false;
    ok(api.GET("/api/documents")).then(
      (list) => !cancelled && setDocuments([...list].sort((a, b) => b.received_at.localeCompare(a.received_at))),
      (caught: unknown) => !cancelled && setError(caught),
    );
    return () => {
      cancelled = true;
    };
  }, []);

  const asked = folded(query.trim());
  const matching = (documents ?? []).filter(
    (document) => !asked || folded(`${documentLabel(document)} ${document.original_filename ?? ""} ${documentKind(document)}`).includes(asked),
  );
  const likely = (documents ?? []).filter((document) => suggestions.includes(document.id));
  const listed = all || asked ? matching : matching.slice(0, SHOWN_DOCUMENTS);

  function row(document: Document, ai: boolean) {
    const name = document.original_filename ?? documentLabel(document);
    const on = document.id === value;
    return (
      <button key={`${ai ? "ai" : "all"}-${document.id}`} type="button" className="dr" aria-pressed={on} onClick={() => onPick(document.id)}>
        <span className="ft" aria-hidden="true">
          <span>{fileBadge(document.original_filename)}</span>
        </span>
        <span className="dr-t">
          {ai ? (
            <Chip nb>
              {t.aiChip}
            </Chip>
          ) : null}
          <MiddleCut text={name} />
          <span>{document.typing ? `${DOCUMENT_TYPE[document.typing.type]}${document.typing.document_date ? ` · ${documentKind(document).split(" · ")[1] ?? ""}` : ""}` : t.notRead}</span>
        </span>
        {on ? (
          <span className="pk-chk" aria-hidden="true">
            ✓
          </span>
        ) : null}
      </button>
    );
  }

  return (
    <Sheet title={t.receipt} back onClose={onClose}>
      {picker.input}
      <button type="button" className="up" onClick={picker.open}>
        <span className="up-ic" aria-hidden="true">
          <ZpIcon name="upload" size={20} />
        </span>
        <span className="up-t">
          <b>{t.uploadBox}</b>
          <span>{t.uploadHint}</span>
        </span>
      </button>
      {error != null ? <ErrorNotice error={error} /> : null}
      {likely.length > 0 ? (
        <>
          <p className="pk-lab">{t.likely}</p>
          <div className="pl">{likely.map((document) => row(document, true))}</div>
        </>
      ) : null}
      <label className="pk-search">
        <ZpIcon name="search" size={18} />
        <input
          type="search"
          aria-label={t.searchDocumentsLabel}
          placeholder={t.searchDocuments}
          value={query}
          autoComplete="off"
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>
      {documents === null && error == null ? <p className="muted">…</p> : null}
      {documents !== null && matching.length === 0 ? <p className="muted">{t.noDocuments}</p> : null}
      {listed.length > 0 ? (
        <div className="pl">
          {listed.map((document) => row(document, false))}
          {!all && !asked && matching.length > listed.length ? (
            <button type="button" className="pk-all2" onClick={() => setAll(true)}>
              <span>{t.allDocuments(matching.length)}</span>
              <span aria-hidden="true">›</span>
            </button>
          ) : null}
        </div>
      ) : null}
    </Sheet>
  );
}

function PreviewSheet({ detail, name, onClose }: { detail: DocumentDetail | null; name: string; onClose: () => void }) {
  const t = useT(paymentSheets);
  const f = useFormat();
  const base = detail ? `/api/documents/${detail.document.id}/original` : null;
  const typing = detail?.document.typing;
  return (
    <Sheet title={name ? <MiddleCut text={name} /> : t.receipt} back onClose={onClose}>
      {detail && base ? (
        <>
          {detail.opens_inline ? (
            <div className="pv">
              {detail.media_type.startsWith("image/") ? (
                // eslint-disable-next-line @next/next/no-img-element -- the original from the vault, not a static asset
                <img src={`${base}?disposition=inline`} alt={name} />
              ) : (
                <iframe src={`${base}?disposition=inline`} title={name} />
              )}
            </div>
          ) : (
            <p className="muted">{t.noPreview}</p>
          )}
          {typing ? (
            <div className="zp-detail k-rows">
              <div className="k-row k-two">
                <span className="k-label">
                  <span>{t.type}</span>
                </span>
                <span className="k-fig">{DOCUMENT_TYPE[typing.type]}</span>
              </div>
              {typing.title ? (
                <div className="k-row k-two">
                  <span className="k-label">
                    <span>{t.title}</span>
                  </span>
                  <span className="k-fig pk-wrap">{typing.title}</span>
                </div>
              ) : null}
              {typing.document_date ? (
                <div className="k-row k-two">
                  <span className="k-label">
                    <span>{t.date}</span>
                  </span>
                  <span className="k-fig">{f.date(typing.document_date)}</span>
                </div>
              ) : null}
            </div>
          ) : (
            <p className="muted">{t.notRead}</p>
          )}
          <a href={`${base}?disposition=attachment`} className="button-link secondary">
            {t.download}
          </a>
        </>
      ) : (
        <p className="muted">…</p>
      )}
    </Sheet>
  );
}
