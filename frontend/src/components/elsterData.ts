"use client";

// Über ELSTER abgeben's data (phase 12 step 5, docs/phases/phase-12.md §10, §12): the reads the
// screens share, the events that tell them a write happened, and the pure helpers that turn the
// server's return view into what the cards show (the blockers sorted into gaps, blocks and
// waivable claims; the fields grouped by form for the preview). Nothing here computes a figure:
// every value is the server's, only written in the page's language (principle 1).
import { useCallback, useEffect, useState } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { type Formatter, type Translation } from "@/i18n";
import { elster as messages } from "@/i18n/elster";
import { fieldKind, fieldLabel } from "@/i18n/elsterFields";

import { WARNING_TEXT } from "./labels";
import { useLoad } from "./useLoad";

export type ReturnView = components["schemas"]["ElsterReturnView"];
export type ElsterStatus = components["schemas"]["ElsterStatus"];
export type Issue = components["schemas"]["ElsterIssue"];
export type PreviewField = components["schemas"]["ElsterPreviewField"];
export type SourceRef = components["schemas"]["ElsterSourceRef"];
export type Transmission = components["schemas"]["ElsterTransmission"];
export type SendResult = components["schemas"]["ElsterSendResult"];
export type IdentityRow = components["schemas"]["FilerIdentityRow"];
export type IdentitySubjectInfo = components["schemas"]["ElsterIdentitySubject"];
export type BelegeView = components["schemas"]["ElsterBelegeView"];
export type BelegeResult = components["schemas"]["ElsterBelegeResult"];
export type BelegItem = components["schemas"]["BelegItem"];
export type BelegDifference = components["schemas"]["BelegDifference"];
export type ElsterPermission = components["schemas"]["ElsterPermission"];
export type BelegDecision = components["schemas"]["ElsterBelegDecisionBody"]["decision"];
export type Owner = components["schemas"]["Owner"];
export type T = Translation<(typeof messages)["de"]>;

/** The panels' hash kinds (lib/detailHash.ts). */
export const ELSTER_PANEL = "elster"; // #d-elster-<year>: the four steps, or the sent / unknown state
export const ELSTER_PART = "elsterteil"; // #d-elsterteil-<year>.<part>
export const ELSTER_FIELD = "elsterfeld"; // #d-elsterfeld-<year>.<entry>: „Woher?“
export const ELSTER_PERSON = "elsterperson"; // #d-elsterperson-<owner id> | haushalt | kind.<id> | unterhalt.<id>
export const ELSTER_UPLOAD = "elsterzert"; // #d-elsterzert-neu: the certificate form
export const ELSTER_NOTICES = "elsterhinweise"; // #d-elsterhinweise-1
export const ELSTER_SETTINGS = "elstereinst"; // #d-elstereinst-1: Einstellungen › ELSTER on top
export const ELSTER_TEST = "elstertest"; // #d-elstertest-<year>: a test send from Einstellungen
export const HOUSEHOLD = "haushalt";
export const CHILD_PREFIX = "kind.";
export const SUPPORTED_PREFIX = "unterhalt.";

export function childSubject(id: string): string {
  return `${CHILD_PREFIX}${id}`;
}

export function supportedSubject(id: string, year?: number): string {
  return year != null ? `${SUPPORTED_PREFIX}${id}.${year}` : `${SUPPORTED_PREFIX}${id}`;
}

export type ParsedPersonSubject =
  | { kind: "household"; id: null }
  | { kind: "child"; id: string }
  | { kind: "supported_person"; id: string; year: number | null }
  | { kind: "owner"; id: string };

export function parsePersonSubject(raw: string): ParsedPersonSubject {
  if (raw === HOUSEHOLD) return { kind: "household", id: null };
  if (raw.startsWith(CHILD_PREFIX)) return { kind: "child", id: raw.slice(CHILD_PREFIX.length) };
  if (raw.startsWith(SUPPORTED_PREFIX)) {
    const rest = raw.slice(SUPPORTED_PREFIX.length);
    const dot = rest.lastIndexOf(".");
    if (dot > 0) {
      const maybeYear = Number(rest.slice(dot + 1));
      if (Number.isInteger(maybeYear) && maybeYear >= 2000 && maybeYear <= 2100) {
        return { kind: "supported_person", id: rest.slice(0, dot), year: maybeYear };
      }
    }
    return { kind: "supported_person", id: rest, year: null };
  }
  return { kind: "owner", id: raw };
}

export type Part = "fehlt" | "daten" | "vorschau" | "senden";
export const PARTS: readonly Part[] = ["fehlt", "daten", "vorschau", "senden"];

const RETURN_CHANGED = "hausbuch:elster-return";
const STATUS_CHANGED = "hausbuch:elster-status";
const BELEGE_CHANGED = "hausbuch:elster-belege";
export const IDENTITY_CHANGED = "hausbuch:elster-identity";

export function identityChanged(): void {
  window.dispatchEvent(new Event(IDENTITY_CHANGED));
  returnChanged(null);
}

// --- the reads ----------------------------------------------------------------------------------

/** The year's return view read in flight, shared by the card and a panel asking at once; never
 * kept after its answer (the server's kept answer makes a second read cheap until a write). */
const returns = new Map<number, Promise<ReturnView>>();

export function loadReturn(year: number): Promise<ReturnView> {
  let pending = returns.get(year);
  if (!pending) {
    const read = ok(api.GET("/api/tax/{tax_year}/elster/return", { params: { path: { tax_year: year } } }));
    pending = read;
    returns.set(year, read);
    const drop = () => {
      if (returns.get(year) === read) returns.delete(year);
    };
    read.then(drop, drop);
  }
  return pending;
}

/** After a write: `view` is the write's own answer (validate, confirm, waive, resolve return the
 * view); without it every screen showing the year reads it again. `year` null: every year. */
export function returnChanged(year: number | null, view?: ReturnView): void {
  if (year !== null) returns.delete(year);
  else returns.clear();
  window.dispatchEvent(new CustomEvent(RETURN_CHANGED, { detail: { year, view } }));
}

export function useReturnView(year: number) {
  const load = useCallback(() => loadReturn(year), [year]);
  const state = useLoad(load);
  const [fresh, setFresh] = useState<ReturnView | null>(null);
  const { reload } = state;
  useEffect(() => {
    const listener = (event: Event) => {
      const detail = (event as CustomEvent<{ year: number | null; view?: ReturnView }>).detail;
      if (detail.year !== null && detail.year !== year) return;
      if (detail.view) {
        setFresh(detail.view);
      } else {
        setFresh(null);
        reload();
      }
    };
    window.addEventListener(RETURN_CHANGED, listener);
    return () => window.removeEventListener(RETURN_CHANGED, listener);
  }, [year, reload]);
  return { ...state, data: fresh ?? state.data };
}

const loadStatus = () => ok(api.GET("/api/elster/status"));
const loadOwners = () => ok(api.GET("/api/owners"));

/** After a change in Einstellungen › ELSTER: the status and every year's view (the switch, the
 * certificate and the notices are blockers there). `status` is the write's own answer. */
export function statusChanged(status?: ElsterStatus): void {
  window.dispatchEvent(new CustomEvent(STATUS_CHANGED, { detail: status }));
  returnChanged(null);
}

export function useElsterStatus() {
  const state = useLoad(loadStatus);
  const [fresh, setFresh] = useState<ElsterStatus | null>(null);
  const { reload } = state;
  useEffect(() => {
    const listener = (event: Event) => {
      const status = (event as CustomEvent<ElsterStatus | undefined>).detail;
      if (status) setFresh(status);
      else {
        setFresh(null);
        reload();
      }
    };
    window.addEventListener(STATUS_CHANGED, listener);
    return () => window.removeEventListener(STATUS_CHANGED, listener);
  }, [reload]);
  return { ...state, data: fresh ?? state.data };
}

export function useOwners() {
  return useLoad(loadOwners);
}

const belegeInFlight = new Map<number, Promise<BelegeView>>();

export function loadBelege(year: number): Promise<BelegeView> {
  let pending = belegeInFlight.get(year);
  if (!pending) {
    const read = ok(api.GET("/api/tax/{tax_year}/elster/belege", { params: { path: { tax_year: year } } }));
    pending = read;
    belegeInFlight.set(year, read);
    const drop = () => {
      if (belegeInFlight.get(year) === read) belegeInFlight.delete(year);
    };
    read.then(drop, drop);
  }
  return pending;
}

export function belegeChanged(year: number, view?: BelegeView): void {
  belegeInFlight.delete(year);
  window.dispatchEvent(new CustomEvent(BELEGE_CHANGED, { detail: { year, view } }));
  returnChanged(year);
}

export function useBelegeView(year: number) {
  const load = useCallback(() => loadBelege(year), [year]);
  const state = useLoad(load);
  const [fresh, setFresh] = useState<BelegeView | null>(null);
  const { reload } = state;
  useEffect(() => {
    const listener = (event: Event) => {
      const detail = (event as CustomEvent<{ year: number; view?: BelegeView }>).detail;
      if (detail.year !== year) return;
      if (detail.view) setFresh(detail.view);
      else {
        setFresh(null);
        reload();
      }
    };
    window.addEventListener(BELEGE_CHANGED, listener);
    return () => window.removeEventListener(BELEGE_CHANGED, listener);
  }, [year, reload]);
  return { ...state, data: fresh ?? state.data };
}

// --- people -------------------------------------------------------------------------------------

/** Person A is the owner who sends (the return view's or status's `person_a`), B the other one. */
export function personIds(personA: string | null | undefined, owners: readonly Owner[] | undefined): { A: string | null; B: string | null } {
  const a = personA ?? owners?.[0]?.id ?? null;
  const b = owners?.find((o) => o.id !== a)?.id ?? null;
  return { A: a, B: b };
}

export function ownerName(owners: readonly Owner[] | undefined, id: string | null | undefined): string | null {
  return owners?.find((o) => o.id === id)?.full_name ?? null;
}

export function personName(person: string | undefined, personA: string | null | undefined, owners: readonly Owner[] | undefined, t: T): string {
  const ids = personIds(personA, owners);
  if (person === "A") return ownerName(owners, ids.A) ?? t.personA;
  if (person === "B") return ownerName(owners, ids.B) ?? t.personB;
  return person ?? "";
}

// --- the blockers -------------------------------------------------------------------------------

/** Blockers that are no point of „Was noch fehlt“: the other owner's tick is Senden's, a sent or
 * unclear year has its own state. */
const NOT_MISSING = new Set(["elster.other_owner_unconfirmed", "elster.already_sent", "elster.outcome_unknown"]);
/** What the household can fill in or set up (a „Lücke“). */
const GAP_CODES = new Set([
  "elster.gap",
  "elster.questions_open",
  "elster.pay_projected",
  "elster.live_off",
  "elster.certificate_missing_or_expired",
  "elster.notices_unseen",
]);
/** Gaps set in Einstellungen › ELSTER. */
export const SETTINGS_CODES = new Set(["elster.live_off", "elster.certificate_missing_or_expired", "elster.notices_unseen"]);

export function missingIssues(view: ReturnView): Issue[] {
  return view.blockers.filter((i) => !NOT_MISSING.has(i.code));
}

export interface Sorted {
  gaps: Issue[];
  blocks: Issue[];
  waivable: Issue[];
}

export function sortIssues(issues: readonly Issue[]): Sorted {
  const out: Sorted = { gaps: [], blocks: [], waivable: [] };
  for (const issue of issues) {
    if (issue.waiver_key) out.waivable.push(issue);
    else if (GAP_CODES.has(issue.code)) out.gaps.push(issue);
    else out.blocks.push(issue);
  }
  return out;
}

/** The person form an identity gap opens: the owner's id, HOUSEHOLD, kind.<id>, unterhalt.<id>[.<year>], or null. */
export function gapForm(
  issue: Issue,
  personA: string | null | undefined,
  owners: readonly Owner[] | undefined,
  status?: ElsterStatus | null,
  view?: ReturnView | null,
): string | null {
  if (issue.code !== "elster.gap") return null;
  const params = issue.params ?? {};
  const field = params.field ?? "";
  const key = params.key ?? "";
  if (field.startsWith("owner.") || (key.startsWith("owner.") && params.person)) {
    const ids = personIds(personA, owners);
    return (params.person === "B" ? ids.B : ids.A) ?? null;
  }
  if (field.startsWith("household.") || key.startsWith("household.") || key.startsWith("header.tax_office") || key.startsWith("header.state") || key.startsWith("vorsatz.")) {
    return HOUSEHOLD;
  }
  if (field.startsWith("child.") || (key.startsWith("child.") && params.instance)) {
    const idx = Number(params.instance ?? 1) - 1;
    const fromView = view?.child_ids;
    if (fromView && fromView.length > 0) {
      const id = fromView[idx] ?? (fromView.length === 1 ? fromView[0] : undefined);
      return id ? childSubject(id) : null;
    }
    const found = status?.children?.[idx] ?? (status?.children?.length === 1 ? status.children[0] : undefined);
    return found ? childSubject(found.subject_id) : null;
  }
  if (field.startsWith("supported_person.") || (key.startsWith("unterhalt.") && params.instance)) {
    const idx = Number(params.instance ?? 1) - 1;
    const year = view?.tax_year;
    const fromView = view?.supported_person_ids;
    if (fromView && fromView.length > 0) {
      const id = fromView[idx] ?? (fromView.length === 1 ? fromView[0] : undefined);
      return id ? supportedSubject(id, year) : null;
    }
    const found =
      status?.supported_persons?.[idx] ??
      (status?.supported_persons?.length === 1 ? status.supported_persons[0] : undefined);
    return found ? supportedSubject(found.subject_id, year) : null;
  }
  return null;
}

export interface TextContext {
  t: T;
  locale: "de" | "en";
  year: number;
  name: (person: string | undefined) => string;
}

function label(key: string | undefined, c: TextContext): string {
  return (key && fieldLabel(key, c.locale)) ?? key ?? "";
}

/** One blocker's or warning's sentence (§9) in the page's language. */
export function issueText(issue: Issue, c: TextContext): string {
  const { t } = c;
  const code = issue.code.replace(/^elster\./, "");
  const p = issue.params ?? {};
  switch (code) {
    case "pay_projected":
      return t.payProjected(c.name(p.person));
    case "gap": {
      if (p.key === "pay.gross" && p.field === "wage_certificate") return t.payUnknown(c.name(p.person));
      const keyMsg = t.gapKey(p.key ?? "");
      if (keyMsg) return keyMsg;
      const reasonMsg = t.gapReason(p.reason ?? "");
      const [subject, attr] = (p.field ?? "").split(".");
      if (subject === "owner" && attr) {
        const what = t.identity(attr) || label(p.key, c);
        return reasonMsg ? `${what} (${c.name(p.person)}): ${reasonMsg}` : t.identityGap(what, c.name(p.person));
      }
      if (subject === "household" && attr) {
        const what = t.identity(attr) || label(p.key, c);
        return reasonMsg ? `${what}: ${reasonMsg}` : t.householdGap(what);
      }
      if (subject === "child" && attr) {
        const who = t.childLabel(Number(p.instance ?? 1));
        const what = t.identity(attr) || label(p.key, c);
        return reasonMsg ? `${what} (${who}): ${reasonMsg}` : t.identityGap(what, who);
      }
      if (subject === "supported_person" && attr) {
        const who = t.supportedLabel(Number(p.instance ?? 1));
        const what = t.identity(attr) || label(p.key, c);
        return reasonMsg ? `${what} (${who}): ${reasonMsg}` : t.identityGap(what, who);
      }
      const extra = p.person ? c.name(p.person) : p.instance ? Number(p.instance) : undefined;
      const where = formTitle(p.form ?? "", c.t, extra);
      return reasonMsg ? `${label(p.key, c)} (${where}): ${reasonMsg}` : t.fieldGap(label(p.key, c), where);
    }
    case "line_not_placed": {
      const extra = p.person ? c.name(p.person) : p.instance ? Number(p.instance) : undefined;
      return t.lineNotPlaced(label(p.key, c), formTitle(p.form ?? "", c.t, extra));
    }
    case "private_insurance":
      return t.privateInsurance(c.name(p.person));
    case "other_owner_unconfirmed":
      return t.otherUnconfirmed(c.name("B"));
    case "before_year_end":
      return t.beforeYearEnd(c.year);
    case "form_planned": {
      const what = t.plannedKey(issue.waiver_key ?? "") || t.plannedKey(p.key ?? "") || label(p.key, c);
      return issue.waiver_key ? t.planned(what) : t.plannedBlocked(what);
    }
    case "draft_warning": {
      if (p.kind === "estimate") return t.estimateN(c.name(p.subject));
      if (p.kind === "provisional_line") return t.provisionalLine(label(p.code, c));
      const params = Object.fromEntries(Object.entries(p).flatMap(([k, v]) => (k.startsWith("param.") ? [[k.slice(6), v]] : [])));
      const text = (WARNING_TEXT as Record<string, ((params: Record<string, string>) => string) | undefined>)[p.code ?? ""];
      return text ? text(params) : t.draftWarning;
    }
    case "deduction_proposals_open":
      return t.proposalsOpen(Number(p.count ?? 0));
    default:
      return t.issue(code) || issue.code;
  }
}

// --- the preview --------------------------------------------------------------------------------

export function formTitle(form: string, t: T, extra?: string | number | null): string {
  switch (form) {
    case "Vorsatz":
      return t.formVorsatz;
    case "ESt1A":
      return t.formEst1a;
    case "N":
      return t.formN(String(extra ?? ""));
    case "V":
      return typeof extra === "string" ? `Anlage V · ${extra}` : t.formV(Number(extra ?? 1));
    case "VOR":
      return t.formVor;
    case "SA":
      return t.formSa;
    case "HA_35a":
      return t.formHa;
    case "Kind":
      return t.formKind(Number(extra ?? 1));
    case "ESt1A_U":
      return extra != null ? t.formUnterhalt(Number(extra)) : t.formUnterhaltOnce;
    default:
      return t.formOther(form);
  }
}

const FORM_ORDER = ["ESt1A", "N", "V", "VOR", "SA", "HA_35a", "Kind", "ESt1A_U", "Vorsatz"];

/** One row of the preview: a field, or a block's row with its parts (label, amount, …) merged. */
export interface Entry {
  index: number;
  group: string;
  key: string;
  title: string;
  value: string;
  line: number | null;
  sub: string | null;
  edaten: boolean;
  sendEdaten: boolean;
  sum: boolean;
  sources: SourceRef[];
}

export interface Group {
  id: string;
  form: string;
  person: string | null;
  instance: number | null;
  title: string;
  entries: Entry[];
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function wholeEuros(text: string): string {
  return text.replace(/[.,]00(?=\D|$)/, "");
}

const MONEY_ROW_FIELDS = new Set([
  "amount",
  "total",
  "value",
  "health_insurance",
  "sick_pay_share",
  "costs",
  "taxable_part",
  "basis",
  "public_transport_costs",
]);

/** A value as the form shows it, in the page's language. */
export function formatValue(key: string, part: string, rowField: string | null | undefined, value: string | boolean, f: Formatter, t: T): string {
  if (typeof value === "boolean") return value ? t.yes : t.no;
  const kind =
    part === "sum" || (rowField != null && MONEY_ROW_FIELDS.has(rowField))
      ? "m"
      : rowField === "area"
        ? "a"
        : rowField
          ? "t"
          : fieldKind(key);
  if (ISO_DATE.test(value)) return f.date(value);
  if (kind === "m" && /^-?\d+(\.\d+)?$/.test(value)) return value.includes(".") ? f.money(value) : wholeEuros(f.money(value));
  if (kind === "p" && /^-?\d+(\.\d+)?$/.test(value)) return `${f.decimal(value)} %`;
  if (kind === "a" && /^\d+(\.\d+)?$/.test(value)) return f.area(value);
  return value;
}

function mergeSources(into: SourceRef[], more: readonly SourceRef[]): void {
  for (const s of more) {
    if (!into.some((x) => x.kind === s.kind && (x.id ?? null) === (s.id ?? null))) into.push(s);
  }
}

const PER_INSTANCE_FORMS = new Set(["V", "Kind", "ESt1A_U"]);

/** The fields grouped by form (and owner for Anlage N, or instance for V / Kind / Unterhalt),
 * blocks' rows merged, in form order. Single-form cards (ESt 1 A, Vorsorge, …) keep both
 * owners' fields together and name the person on each row's sub line. */
export function groupFields(fields: readonly PreviewField[], c: { t: T; f: Formatter; locale: "de" | "en"; name: (person: string | undefined) => string }): Group[] {
  const groups = new Map<string, Group>();
  const rows = new Map<string, { entry: Entry; parts: Map<string, PreviewField>; who: string | null }>();
  for (const field of fields) {
    const groupPerson = field.form === "N" ? (field.person ?? null) : null;
    const groupInstance = PER_INSTANCE_FORMS.has(field.form) ? (field.instance ?? null) : null;
    const gid = `${field.form}|${groupPerson ?? ""}|${groupInstance ?? ""}`;
    let group = groups.get(gid);
    if (!group) {
      group = { id: gid, form: field.form, person: groupPerson, instance: groupInstance, title: "", entries: [] };
      groups.set(gid, group);
    }
    const who = groupPerson === null && field.person ? c.name(field.person) : null;
    const part = field.part ?? "value";
    if (part === "row") {
      const rid = `${gid}|${field.person ?? ""}|${field.key}|${field.row ?? ""}`;
      let row = rows.get(rid);
      if (!row) {
        row = {
          entry: { index: 0, group: gid, key: field.key, title: "", value: "", line: field.line ?? null, sub: null, edaten: false, sendEdaten: false, sum: false, sources: [] },
          parts: new Map(),
          who,
        };
        rows.set(rid, row);
        group.entries.push(row.entry);
      }
      row.parts.set(field.row_field ?? "value", field);
      row.entry.edaten ||= Boolean(field.edaten);
      row.entry.sendEdaten ||= Boolean(field.send_edaten);
      mergeSources(row.entry.sources, field.sources);
      continue;
    }
    const keyLabel = fieldLabel(field.key, c.locale) ?? field.feldkennung;
    group.entries.push({
      index: 0,
      group: gid,
      key: field.key,
      title: part === "sum" ? `${keyLabel} · ${c.t.sum}` : keyLabel,
      value: formatValue(field.key, part, field.row_field, field.value, c.f, c.t),
      line: field.line ?? null,
      sub: who,
      edaten: Boolean(field.edaten),
      sendEdaten: Boolean(field.send_edaten),
      sum: part === "sum",
      sources: [...field.sources],
    });
  }
  // A block's row: its label part names it, its amount (or total) is its value, the rest its line.
  // Commute routes carry address/km/days/public_transport_costs instead of label/amount.
  for (const { entry, parts, who } of rows.values()) {
    const labelPart = parts.get("label") ?? (entry.key === "commute.route" ? parts.get("address") : undefined);
    const amount =
      entry.key === "commute.route"
        ? (parts.get("public_transport_costs") ?? parts.get("km") ?? parts.get("days"))
        : (parts.get("amount") ?? parts.get("total") ?? parts.get("value") ?? [...parts.values()].find((p) => p.row_field !== "label"));
    entry.title = labelPart && typeof labelPart.value === "string" ? labelPart.value : (fieldLabel(entry.key, c.locale) ?? entry.key);
    if (amount) {
      const raw = formatValue(amount.key, "row", amount.row_field, amount.value, c.f, c.t);
      entry.value = amount.row_field === "km" ? `${raw} km` : raw;
    }
    const rest = [...parts.entries()]
      .filter(([, p]) => p !== labelPart && p !== amount && !(entry.key === "commute.route" && p.row_field === "kind"))
      .map(([name, p]) => {
        const formatted = formatValue(p.key, "row", p.row_field, p.value, c.f, c.t);
        if (name === "km") return `${formatted} km`;
        if (name === "days") return `${formatted} ${c.t.days}`;
        return formatted;
      });
    const what = fieldLabel(entry.key, c.locale);
    entry.sub = [who, what, ...rest].filter(Boolean).join(" · ") || null;
  }
  const out = [...groups.values()].sort((a, b) => {
    const order = FORM_ORDER.indexOf(a.form) - FORM_ORDER.indexOf(b.form);
    if (order !== 0) return order;
    return (a.person ?? "").localeCompare(b.person ?? "") || (a.instance ?? 0) - (b.instance ?? 0);
  });
  let index = 0;
  for (const group of out) {
    const street = group.form === "V" ? group.entries.find((e) => e.key === "header.address.street")?.value : undefined;
    group.title = formTitle(group.form, c.t, group.form === "N" ? c.name(group.person ?? undefined) : group.form === "V" ? (street ?? group.instance) : group.instance);
    for (const entry of group.entries) entry.index = index++;
  }
  return out;
}

/** The latest finished test send of the year (Einstellungen' „Letzte: bestanden“). */
export function lastTest(rows: readonly Transmission[] | undefined): Transmission | null {
  const done = (rows ?? []).filter((r) => r.purpose === "test_send" && r.phase === "finished");
  return done.length > 0 ? (done[done.length - 1] ?? null) : null;
}
