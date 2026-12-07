"use client";

// The yearly questions, "Jahresfragen" (docs/phases/phase-4b.md §10, D110), at
// /tax/<year>/fragen: one answer slot per screen, mobile-first.
//
// Everything a screen says comes from GET /api/tax/questionnaire: the year's questions (text,
// "Warum", section, answer type, choices, targets, carry-forward) and its slots (one per owner,
// once for the household, one per property), each with last year's answer, the rows proposed
// from last year and the spanning rows to reconfirm, plus the progress. Slots are shown per
// owner ("Fragen für A"), then the household's, then per property.
//
// An answer is a code (Ja / Nein / Trifft nicht zu, or a choice's code; never free text). A
// "Ja" on a question with input targets opens the target kind's form inline: last year's rows
// pre-filled with "Vorjahr übernommen — prüfen und bestätigen" and each carried value marked,
// else one empty item. POST /api/tax/questionnaire/answers writes the answer and its rows in
// one transaction. A reconfirm question lists the standing items ("weiter genutzt" / "nicht
// mehr genutzt seit …"); an item no longer used is a superseding row with disposed_on. A
// reminder question shows the sentence it prints. "Später beantworten" leaves the slot open.
//
// An answered slot shows its answer (the view's current_answer) and "Antwort ändern": the new
// answer supersedes it (supersedes_id). On a facts question the slot's rows of this year are
// loaded from /return-inputs or the property's /tax-inputs and pre-filled; an edited row is
// posted with its own supersedes_id, an untouched one not at all, and a removed one (or every
// one, when the answer is no longer "Ja") as a withdrawal repeating its value.
//
// No euro figure is computed here: the last screen shows the estimate as the API returns it.
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import { ApiError, ruleCodes } from "@/api/errors";
import type { Owner, Property } from "@/api/schemas";
import type { components } from "@/api/types";

import { formatter, translate, useFormat, useT } from "@/i18n";
import { common } from "@/i18n/common";
import { questionnaireFields, questionnaireText, type QuestionnaireField } from "@/i18n/questionnaire";

import { Field, FormBanner, Submit, useFormErrors, type FieldMessages } from "./form";
import { decimalInput, toDecimalString, toFraction, toMoneyString, type Parsed } from "./input";
import {
  COMMUTE_KIND,
  HOUSEHOLD_SERVICE_CLASS,
  HOUSEHOLD_SERVICE_SOURCE,
  ITEM_CLASS,
  OTHER_EXPENSE_CLASS,
  PRIVATE_COST_CLASS,
  QUESTION_SECTION,
  QUESTIONNAIRE_ANSWER,
  RETURN_INPUT_KIND,
  WORK_ROOM_PREFER,
} from "./labels";
import { taxFormHref, type QuestionTarget } from "./taxYear";
import { FieldHelpNote, RareFields, useFormHelp } from "./fieldHelp";
import { type FormField, type HelpForm } from "./returnInputFields";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { Loading } from "./ui";
import { useLoad } from "./useLoad";

import "./questionnaire.css";

type Schemas = components["schemas"];
type View = Schemas["QuestionnaireView"];
type Question = Schemas["Question"];
type Target = Schemas["QuestionTarget"];
type Slot = Schemas["QuestionnaireSlot"];
type AnswerValue = Schemas["QuestionnaireAnswerValue"];
type AnswerBody = Schemas["QuestionnaireAnswerBody"];
type ReturnInputCreate = Schemas["ReturnInputCreate"];
type TaxInputCreate = Schemas["TaxInputCreate"];
type ReturnInputFact = Schemas["ReturnInputFact"];
type ReturnEstimate = Schemas["ReturnEstimate"];
type Value = Record<string, unknown>;

// --- loading --------------------------------------------------------------------------------

interface FlowData {
  view: View;
  owners: Owner[];
  properties: Property[];
  children: ReturnInputFact[];
}

async function loadFlow(year: number): Promise<FlowData> {
  const [view, owners, properties, children] = await Promise.all([
    ok(api.GET("/api/tax/questionnaire", { params: { query: { tax_year: year } } })),
    ok(api.GET("/api/owners")),
    ok(api.GET("/api/properties")),
    ok(api.GET("/api/return-inputs", { params: { query: { tax_year: year, kind: "child" } } })),
  ]);
  return { view, owners, properties, children };
}

function codesOf(error: unknown): string[] {
  return error instanceof ApiError && error.body ? ruleCodes(error.body) : [];
}

// --- the slots in screen order ----------------------------------------------------------------

interface Step {
  slot: Slot;
  question: Question;
  group: string;
}

function sameSlot(a: Pick<Slot, "key" | "owner_id" | "property_id">, b: Pick<Slot, "key" | "owner_id" | "property_id">) {
  return a.key === b.key && (a.owner_id ?? null) === (b.owner_id ?? null) && (a.property_id ?? null) === (b.property_id ?? null);
}

/** The owners' slots per owner, then the household's, then each property's; file order inside. */
function steps(data: FlowData): Step[] {
  const t = translate(questionnaireText);
  const questions = new Map(data.view.questions.map((q) => [q.key, q]));
  const ownerName = new Map(data.owners.map((o) => [o.id, o.full_name]));
  const propertyName = new Map(data.properties.map((p) => [p.id, p.label]));
  const groups = new Map<string, Step[]>();
  const order: string[] = [];
  const add = (groupKey: string, step: Step) => {
    if (!groups.has(groupKey)) {
      groups.set(groupKey, []);
      order.push(groupKey);
    }
    groups.get(groupKey)?.push(step);
  };
  const owners: Step[] = [];
  const household: Step[] = [];
  const properties: Step[] = [];
  for (const slot of data.view.slots) {
    const question = questions.get(slot.key);
    if (!question) continue;
    if (slot.owner_id) {
      owners.push({ slot, question, group: t.groupOwner(ownerName.get(slot.owner_id) ?? t.owner) });
    } else if (slot.property_id) {
      properties.push({ slot, question, group: t.groupProperty(propertyName.get(slot.property_id) ?? "").trim() });
    } else {
      household.push({ slot, question, group: t.groupHousehold });
    }
  }
  for (const step of owners) add(`o:${step.slot.owner_id}`, step);
  for (const step of household) add("h", step);
  for (const step of properties) add(`p:${step.slot.property_id}`, step);
  return order.flatMap((key) => groups.get(key) ?? []);
}

function isOpen(view: View, slot: Slot): boolean {
  return (view.progress.open ?? []).some((o) => sameSlot(o, slot));
}

// --- an answer shown at once, saved in the background (phase 10 §7.13 (c) 3, D315) ------------

/** A plain answer (no rows to write) the screen shows before its POST has landed. */
interface Pending {
  slot: Pick<Slot, "key" | "owner_id" | "property_id">;
  body: AnswerBody;
  shown: Schemas["QuestionnaireAnswer"];
}

const PENDING_ID = "pending:";

/** The view as it will read once the pending answers are saved: each slot answered, none open. */
function withPending(view: View, pending: readonly Pending[]): View {
  if (pending.length === 0) return view;
  const mine = (slot: Pick<Slot, "key" | "owner_id" | "property_id">) => pending.find((p) => sameSlot(p.slot, slot));
  return {
    ...view,
    slots: view.slots.map((slot) => {
      const p = mine(slot);
      return p ? { ...slot, current_answer: p.shown } : slot;
    }),
    progress: { ...view.progress, open: (view.progress.open ?? []).filter((o) => !mine(o)) },
  };
}

// --- the input forms per target kind ----------------------------------------------------------

type FieldType = "text" | "money" | "int" | "decimal" | "date" | "month" | "bool" | "select" | "fraction" | "child";

interface FieldSpec {
  name: string;
  label: QuestionnaireField;
  type: FieldType;
  optional?: boolean;
  options?: Record<string, string>;
  hint?: QuestionnaireField;
  /** The empty form's value, for the year asked. */
  initial?: (year: number) => string;
  /** Shown only for an item whose stored value passes (otherwise neither asked nor saved). */
  when?: (base: Value) => boolean;
}

/** Phase 3 D137: a cost paid from another account in a category the 15 % test counts. Rows
 * typed here have no category; those read from a bill (D135) carry repairs. */
const COUNTS_FOR_15_PERCENT = (base: Value) => base.category === "repairs" || base.category === "renovation";

function shown(spec: FieldSpec, item: Item): boolean {
  return !spec.when || spec.when(item.base);
}

/** The return_input kinds the flow cannot type: their document is read instead (D96, D105). */
const DOCUMENT_KINDS: ReadonlySet<string> = new Set(["wage_certificate", "payslip"]);

/** Kinds whose standing items end with a disposal date (D108 (a)). */
const DISPOSABLE: ReadonlySet<string> = new Set(["work_equipment"]);

/** The forms by kind. A return_input form's field names are those of returnInputFields.ts (the
 * field help of D294 names the same), so a field without help fails `tsc`; private_cost is a
 * property's tax_input and has no field help. */
type FormSpecs = { [F in HelpForm]?: (FieldSpec & { name: FormField<F> })[] } & { private_cost: FieldSpec[] };

const FORM_SPECS = {
  commute: [
    { name: "kind", label: "type", type: "select", options: COMMUTE_KIND, initial: () => "first_workplace" },
    { name: "workplace_label", label: "workplace", type: "text", hint: "workplaceHint" },
    { name: "period_from", label: "from", type: "date", initial: (y) => `${y}-01-01` },
    { name: "period_to", label: "to", type: "date", initial: (y) => `${y}-12-31` },
    { name: "days_per_week", label: "daysPerWeek", type: "int", initial: () => "5" },
    { name: "days", label: "daysAtWorkplace", type: "int" },
    { name: "km", label: "distance", type: "int" },
    {
      name: "km_collective",
      label: "kmCollective",
      type: "int",
      optional: true,
      hint: "kmCollectiveHint",
    },
    { name: "km_other", label: "kmOther", type: "int", optional: true },
    { name: "absent_days", label: "absentDays", type: "int", optional: true },
    { name: "public_transport_costs", label: "publicTransportCosts", type: "money", optional: true },
  ],
  home_office: [
    {
      name: "days_other_workplace",
      label: "homeOfficeWithDesk",
      type: "int",
      initial: () => "0",
    },
    {
      name: "days_no_other_workplace",
      label: "homeOfficeWithoutDesk",
      type: "int",
      initial: () => "0",
    },
  ],
  work_room: [
    { name: "months", label: "monthsUsed", type: "int", initial: () => "12" },
    { name: "room_m2", label: "roomArea", type: "decimal" },
    { name: "home_m2", label: "homeArea", type: "decimal" },
    { name: "rent_year", label: "yearlyRent", type: "money" },
    { name: "running_costs_year", label: "runningCostsYear", type: "money", optional: true },
    { name: "room_only_costs_year", label: "roomOnlyCosts", type: "money", optional: true },
    { name: "prefer", label: "choice", type: "select", options: WORK_ROOM_PREFER, optional: true },
  ],
  work_equipment: [
    { name: "label", label: "label", type: "text" },
    { name: "item_class", label: "type", type: "select", options: ITEM_CLASS, initial: () => "computer" },
    { name: "gross", label: "grossPrice", type: "money" },
    { name: "bought_on", label: "boughtOn", type: "date" },
    { name: "professional_share", label: "professionalShare", type: "fraction", initial: () => "1/1", hint: "shareHint" },
    { name: "useful_life_months", label: "usefulLife", type: "int", optional: true },
    { name: "disposed_on", label: "disposedOn", type: "date", optional: true },
  ],
  telecom: [
    { name: "bills_year", label: "billsYear", type: "money" },
    { name: "months", label: "months", type: "int", initial: () => "12" },
    { name: "employer_reimbursed", label: "employerReimbursed", type: "money", optional: true },
  ],
  professional_association: [
    { name: "name", label: "association", type: "text" },
    { name: "amount", label: "contributionsYear", type: "money" },
    { name: "is_union", label: "union", type: "bool", initial: () => "false" },
  ],
  training: [
    { name: "label", label: "label", type: "text" },
    { name: "amount", label: "costs", type: "money" },
  ],
  other_expense: [
    { name: "expense_class", label: "type", type: "select", options: OTHER_EXPENSE_CLASS, initial: () => "other" },
    { name: "label", label: "label", type: "text" },
    { name: "amount", label: "amount", type: "money", optional: true },
  ],
  other_insurance: [{ name: "amount", label: "contributionsYear", type: "money" }],
  child: [
    { name: "born_on", label: "bornOn", type: "date", hint: "bornOnHint" },
    { name: "kindergeld_from", label: "kindergeldFrom", type: "month", optional: true },
  ],
  childcare_cost: [
    { name: "child_id", label: "child", type: "child" },
    { name: "amount", label: "costsYear", type: "money" },
    { name: "paid_to_account", label: "paidByTransfer", type: "bool", initial: () => "true" },
  ],
  household_services: [
    { name: "service_class", label: "type", type: "select", options: HOUSEHOLD_SERVICE_CLASS, initial: () => "handwerker" },
    { name: "labour_cost", label: "labourCost", type: "money" },
    { name: "source", label: "source", type: "select", options: HOUSEHOLD_SERVICE_SOURCE, initial: () => "own_invoice" },
    { name: "paid_to_account", label: "paidByTransfer", type: "bool", initial: () => "true" },
  ],
  special_expense: [
    { name: "recipient_label", label: "recipient", type: "text" },
    { name: "amount", label: "amount", type: "money" },
  ],
  private_cost: [
    { name: "cost_class", label: "type", type: "select", options: PRIVATE_COST_CLASS, initial: () => "postage" },
    { name: "label", label: "label", type: "text" },
    { name: "amount", label: "amount", type: "money", optional: true },
    { name: "trips", label: "trips", type: "int", optional: true },
    { name: "km_round_trip", label: "kmPerTrip", type: "int", optional: true },
    { name: "share", label: "lettingShare", type: "fraction", initial: () => "1/1" },
    {
      name: "performed_on",
      label: "performedOn",
      type: "date",
      optional: true,
      when: COUNTS_FOR_15_PERCENT,
      hint: "performedOnHint",
    },
    {
      name: "amount_net",
      label: "net",
      type: "money",
      optional: true,
      when: COUNTS_FOR_15_PERCENT,
      hint: "netHint",
    },
  ],
} satisfies FormSpecs;

const FORMS: Record<string, FieldSpec[] | undefined> = FORM_SPECS;

/** Values a kind always has and the form does not ask for. */
const FIXED: Record<string, Value> = {
  special_expense: { expense_class: "donation" },
};

function hasForm(target: Target): boolean {
  return target.kind !== "reminder" && !!target.input_kind && !DOCUMENT_KINDS.has(target.input_kind) && !!FORMS[target.input_kind];
}

/** A stored value as the input shows it. */
function toRaw(type: FieldType, value: unknown): string {
  if (value === null || value === undefined) return "";
  switch (type) {
    case "money":
    case "decimal":
      return decimalInput(String(value));
    case "month":
      return String(value).slice(0, 7);
    case "bool":
      return value ? "true" : "false";
    case "fraction": {
      const f = value as { numerator: number; denominator: number };
      return `${f.numerator}/${f.denominator}`;
    }
    default:
      return String(value);
  }
}

function parseField(spec: FieldSpec, raw: string): Parsed<unknown> {
  const t = translate(questionnaireText);
  const text = raw.trim();
  switch (spec.type) {
    case "money":
      return toMoneyString(text);
    case "decimal":
      return toDecimalString(text, 2);
    case "int":
      return /^\d+$/.test(text) ? { ok: true, value: Number(text) } : { ok: false, message: t.wholeNumber };
    case "date":
      return /^\d{4}-\d{2}-\d{2}$/.test(text) ? { ok: true, value: text } : { ok: false, message: t.enterDate };
    case "month":
      return /^\d{4}-\d{2}$/.test(text) ? { ok: true, value: `${text}-01` } : { ok: false, message: t.pickMonth };
    case "bool":
      return { ok: true, value: text === "true" };
    case "fraction":
      return toFraction(text);
    default:
      return text === "" ? { ok: false, message: t.required } : { ok: true, value: text };
  }
}

/** One item being entered: its target, the inputs, and what it was pre-filled from. */
interface Item {
  key: number;
  target: Target;
  kind: string;
  raw: Record<string, string>;
  /** The carried values as first shown (null: not from last year). */
  carried: Record<string, string> | null;
  base: Value;
  carriedFromId: string | null;
  /** The stored row this item edits (a correction supersedes it), with its inputs as loaded. */
  existing: Existing | null;
  originalRaw: Record<string, string> | null;
}

/** A current row of this year written for the slot, as "Antwort ändern" loads it. */
interface Existing {
  table: "return_inputs" | "tax_inputs";
  id: string;
  kind: string;
  taxYear: number;
  ownerId: string | null;
  propertyId: string | null;
  documentId: string | null;
  value: Value;
}

let itemCounter = 0;

function blankText(spec: FieldSpec, year: number): string {
  return spec.initial ? spec.initial(year) : spec.type === "bool" ? "false" : "";
}

function blankItem(target: Target, year: number): Item {
  const kind = target.input_kind ?? "";
  const raw: Record<string, string> = {};
  for (const spec of FORMS[kind] ?? []) raw[spec.name] = blankText(spec, year);
  for (const [name, value] of Object.entries(target.value_match ?? {})) raw[name] = value;
  return { key: ++itemCounter, target, kind, raw, carried: null, base: {}, carriedFromId: null, existing: null, originalRaw: null };
}

function rawOf(kind: string, value: Value): Record<string, string> {
  const raw: Record<string, string> = {};
  for (const spec of FORMS[kind] ?? []) raw[spec.name] = toRaw(spec.type, value[spec.name]);
  return raw;
}

function matches(value: Value, match: Record<string, string>): boolean {
  return Object.entries(match).every(([name, code]) => value[name] === code);
}

/**
 * The question's target a row of `kind` belongs to: one whose value_match it meets, or one
 * without value_match when no question's value_match claims it (the backend's prefill reads
 * rows the same way).
 */
function targetFor(question: Question, questions: Question[], kind: string, value: Value): Target | null {
  const claimed = questions.some((q) =>
    (q.targets ?? []).some((t) => t.input_kind === kind && t.value_match && matches(value, t.value_match)),
  );
  return (
    (question.targets ?? []).find(
      (t) => t.input_kind === kind && hasForm(t) && (t.value_match ? matches(value, t.value_match) : !claimed),
    ) ?? null
  );
}

/** True when the item edits a stored row and none of its inputs changed: nothing to post. */
function unchanged(item: Item): boolean {
  if (item.existing === null || item.originalRaw === null) return false;
  const original = item.originalRaw;
  return Object.entries(item.raw).every(([name, raw]) => raw === (original[name] ?? ""));
}

/**
 * The slot's current rows of this year, as editable items. A reconfirm question whose kind a
 * yearly question also asks for (the work items: equipment_new) leaves this year's rows to
 * that question, so one row is never edited from two screens.
 */
async function loadSlotRows(year: number, slot: Slot, question: Question, questions: Question[]): Promise<Item[]> {
  const items: Item[] = [];
  const kinds = new Map<string, Target>();
  for (const t of question.targets ?? []) if (hasForm(t) && t.input_kind) kinds.set(t.input_kind, t);
  for (const [kind, target] of kinds) {
    if (
      question.carry_forward === "reconfirm" &&
      questions.some((q) => q.carry_forward !== "reconfirm" && (q.targets ?? []).some((t) => t.input_kind === kind))
    ) {
      continue;
    }
    let rows: Existing[];
    if (target.kind === "tax_input") {
      if (!slot.property_id) continue;
      const list = await ok(
        api.GET("/api/properties/{property_id}/tax-inputs", {
          params: { path: { property_id: slot.property_id }, query: { tax_year: year, kind: kind as TaxInputCreate["kind"] } },
        }),
      );
      rows = list.map((r) => ({
        table: "tax_inputs",
        id: r.id,
        kind: r.kind,
        taxYear: r.tax_year ?? year,
        ownerId: null,
        propertyId: r.property_id,
        documentId: r.document_id ?? null,
        value: r.value as unknown as Value,
      }));
    } else {
      const query: { tax_year: number; kind: ReturnInputCreate["kind"]; owner_id?: string } = {
        tax_year: year,
        kind: kind as ReturnInputCreate["kind"],
      };
      if (slot.owner_id) query.owner_id = slot.owner_id;
      const list = await ok(api.GET("/api/return-inputs", { params: { query } }));
      rows = list.map((r) => ({
        table: "return_inputs",
        id: r.id,
        kind: r.kind,
        taxYear: r.tax_year,
        ownerId: r.owner_id ?? null,
        propertyId: null,
        documentId: r.document_id ?? null,
        value: r.value as unknown as Value,
      }));
    }
    for (const row of rows) {
      if (row.taxYear !== year || (row.table === "return_inputs" && row.ownerId !== (slot.owner_id ?? null))) continue;
      const own = targetFor(question, questions, kind, row.value);
      if (own === null) continue;
      const raw = rawOf(kind, row.value);
      items.push({
        key: ++itemCounter,
        target: own,
        kind,
        raw,
        carried: null,
        base: row.value,
        carriedFromId: null,
        existing: row,
        originalRaw: { ...raw },
      });
    }
  }
  return items;
}

function proposedItem(row: ReturnInputCreate | TaxInputCreate, question: Question): Item | null {
  const value = row.value as unknown as Value;
  const target = question.targets?.find(
    (t) =>
      t.input_kind === row.kind &&
      Object.entries(t.value_match ?? {}).every(([name, code]) => value[name] === code),
  );
  if (!target || !hasForm(target)) return null;
  const raw = rawOf(row.kind, value);
  const carriedFromId = row.carried_from_id ?? null;
  return {
    key: ++itemCounter,
    target,
    kind: row.kind,
    raw,
    carried: carriedFromId ? { ...raw } : null,
    base: value,
    carriedFromId,
    existing: null,
    originalRaw: null,
  };
}

/**
 * The codes a select may not offer on this target: what other questions' value_match claim for
 * the same kind (e.g. a subscription belongs to its own question, D110), unless this target
 * itself is the one that claims them.
 */
function excludedCodes(questions: Question[], target: Target, field: string): Set<string> {
  const out = new Set<string>();
  if (target.value_match?.[field] !== undefined) return out;
  for (const q of questions) {
    for (const t of q.targets ?? []) {
      const code = t.value_match?.[field];
      if (t.input_kind === target.input_kind && code !== undefined) out.add(code);
    }
  }
  return out;
}

/** The item's value, or the messages of its inputs under `prefix`. */
function buildValue(item: Item, prefix: string, messages: FieldMessages): Value | null {
  const value: Value = { ...item.base, ...(FIXED[item.kind] ?? {}) };
  let fine = true;
  for (const spec of FORMS[item.kind] ?? []) {
    const raw = item.raw[spec.name] ?? "";
    if (!shown(spec, item)) {
      delete value[spec.name];
      continue;
    }
    if (raw.trim() === "" && spec.type !== "bool") {
      delete value[spec.name];
      if (!spec.optional) {
        messages[`${prefix}.${spec.name}`] = [translate(questionnaireText).required];
        fine = false;
      }
      continue;
    }
    const parsed = parseField(spec, raw);
    if (parsed.ok) value[spec.name] = parsed.value;
    else {
      messages[`${prefix}.${spec.name}`] = [parsed.message];
      fine = false;
    }
  }
  if (item.kind === "commute" && fine) {
    // The car's share of the route is what the other two leave (km_car + km_collective +
    // km_other = km, CommuteFact): whole kilometres, not money. The form does not ask for it,
    // so it is set afresh each time (an edited distance must not keep last value's share).
    const rest = Number(value.km) - Number(value.km_collective ?? 0) - Number(value.km_other ?? 0);
    value.km_car = Math.max(0, rest);
  }
  return fine ? value : null;
}

// --- describing standing rows ----------------------------------------------------------------

function monthText(isoDate: string): string {
  const [year, month] = isoDate.split("-").map(Number);
  if (!year || !month) return isoDate;
  return formatter().month(isoDate);
}

function childLabel(row: ReturnInputFact, index: number): string {
  const v = row.value as { born_on: string };
  return translate(questionnaireText).child(index + 1, monthText(v.born_on));
}

function describeRow(row: ReturnInputFact, index: number): string {
  if (row.kind === "child") return childLabel(row, index);
  if (row.kind === "work_equipment") {
    const v = row.value as { label: string; bought_on: string; item_class: keyof typeof ITEM_CLASS };
    return translate(questionnaireText).equipment(v.label, ITEM_CLASS[v.item_class], formatter().date(v.bought_on));
  }
  return RETURN_INPUT_KIND[row.kind];
}

// --- the page -------------------------------------------------------------------------------

/** What a question of Eure Angaben shows above its answers: a booked proposal as the pre-filled
 * answer (22c frame 3). `answer` answers the slot „Ja“ (with the choice for a choice question),
 * `other` opens the question's own form („Anders eintragen“). */
export interface SlotExtra {
  slot: Slot;
  question: Question;
  answer: (choice: string | null) => void;
  other: () => void;
}

/** `start` opens the flow at that slot (a link from the Anlage N tab); without it, or when the
 * year has no such slot, the flow opens at the first open question.
 *
 * Eure Angaben (phase 10 §7.8 (b), D294) embeds the same flow per topic: `topic` keeps that
 * topic's owner and household questions, `propertyId` one property's questions (the Immobilie
 * step's „Fragen zum Jahr“), `embedded` drops the page's heading and back link and ends on a short
 * summary of the shown questions, and `extra` puts a booked proposal above a question's answers.
 * The answers go through the same POST /tax/questionnaire/answers. */
export function QuestionnaireFlow({
  year,
  start,
  topic,
  propertyId,
  embedded = false,
  extra,
  end,
  onAnswered: answered,
}: {
  year: number;
  start?: QuestionTarget | null;
  topic?: string;
  propertyId?: string;
  embedded?: boolean;
  extra?: (props: SlotExtra) => ReactNode;
  /** Called once an answer is saved; `rows` when it wrote return or tax inputs, which other parts
   * of the screen show (a plain answer changes only the questions). */
  onAnswered?: (rows: boolean) => void;
  /** The embedded summary's way on (Eure Angaben's „Weiter: <next topic>“, phase 10 §7.13 (c) 1,
   * D315): shown at the end of the topic's questions and followed only on a click. */
  end?: ReactNode;
}) {
  const t = useT(questionnaireText);
  const load = useCallback(() => loadFlow(year), [year]);
  const state = useLoad(load);
  const [index, setIndex] = useState<number | null>(null);
  // A plain answer is shown at once and posted in the background, one POST after the other; once
  // it landed only the questions are read again (GET /tax/questionnaire), never the whole page.
  const [pending, setPending] = useState<Pending[]>([]);
  const [fresh, setFresh] = useState<{ of: FlowData; view: View } | null>(null);
  const [saveError, setSaveError] = useState<unknown>(null);
  const queue = useRef<Promise<void>>(Promise.resolve());
  const latest = useRef<{ data: FlowData | undefined; view: View | undefined }>({ data: undefined, view: undefined });
  const loadedView = fresh && fresh.of === state.data ? fresh.view : state.data?.view;
  useEffect(() => {
    latest.current = { data: state.data, view: loadedView };
  }, [state.data, loadedView]);

  const saveInBackground = useCallback(
    (body: AnswerBody, back: number) => {
      const slot = { key: body.answer.question_key, owner_id: body.answer.owner_id ?? null, property_id: body.answer.property_id ?? null };
      const entry: Pending = {
        slot,
        body,
        shown: { ...body.answer, id: `${PENDING_ID}${slot.key}`, workspace_id: "", recorded_at: new Date().toISOString(), recorded_by: null },
      };
      setSaveError(null);
      setPending((list) => [...list.filter((p) => !sameSlot(p.slot, slot)), entry]);
      queue.current = queue.current.then(async () => {
        // An answer changed again before the first one landed supersedes the one now stored.
        let answer = body.answer;
        if (answer.supersedes_id?.startsWith(PENDING_ID)) {
          const stored = latest.current.view?.slots.find((s) => sameSlot(s, slot))?.current_answer?.id ?? null;
          answer = { ...answer, supersedes_id: stored };
        }
        let failed: unknown = null;
        try {
          await ok(api.POST("/api/tax/questionnaire/answers", { body: { ...body, answer } }));
        } catch (error) {
          failed = error;
        }
        const of = latest.current.data;
        let view: View | null = null;
        try {
          view = await ok(api.GET("/api/tax/questionnaire", { params: { query: { tax_year: year } } }));
        } catch {
          view = null;
        }
        if (of && view) setFresh({ of, view });
        setPending((list) => list.filter((p) => p !== entry));
        if (failed !== null) {
          setSaveError(failed);
          setIndex(back);
        } else {
          answered?.(false);
        }
      });
    },
    [year, answered],
  );

  return (
    <section className={embedded ? "fragen fragen-embedded" : "fragen"}>
      {embedded ? null : (
        <>
          <p className="fragen-back">
            <Link href={`/tax/${year}`}>{t.back(year)}</Link>
          </p>
          <h1>{t.title(year)}</h1>
        </>
      )}
      <Loading state={state}>
        {(loaded) => {
          const data: FlowData = { ...loaded, view: withPending(loadedView ?? loaded.view, pending) };
          const list = steps(data).filter(
            (s) =>
              (topic === undefined || (!s.slot.property_id && s.question.topic === topic)) &&
              (propertyId === undefined || s.slot.property_id === propertyId),
          );
          if (embedded && list.length === 0) return null;
          const firstOpen = list.findIndex((s) => isOpen(data.view, s.slot));
          const startAt = start
            ? list.findIndex((s) =>
                sameSlot(s.slot, { key: start.key, owner_id: start.ownerId ?? null, property_id: start.propertyId ?? null }),
              )
            : -1;
          const current = index ?? (startAt !== -1 ? startAt : firstOpen === -1 ? list.length : firstOpen);
          const reload = () => state.reload();
          return (
            <>
              {saveError != null ? <ErrorNotice error={saveError} /> : null}
              {data.view.reused_from != null ? (
                <p className="notice notice-info">{t.reusedFrom(year, data.view.reused_from)}</p>
              ) : null}
              {current >= list.length ? (
                embedded ? (
                  <TopicSummary data={data} steps={list} onJump={setIndex} end={end} />
                ) : (
                  <Summary year={year} data={data} steps={list} onJump={setIndex} />
                )
              ) : (
                <StepScreen
                  key={`${current}:${list[current]?.slot.key}:${list[current]?.slot.current_answer?.id ?? "open"}`}
                  year={year}
                  data={data}
                  step={list[current]!}
                  position={current}
                  total={list.length}
                  answered={list.filter((s) => !isOpen(data.view, s.slot)).length}
                  onBack={() => setIndex(Math.max(0, current - 1))}
                  onNext={() => setIndex(current + 1)}
                  skipLabel={embedded ? t.skip : undefined}
                  extra={extra}
                  onAnswered={(changed, body) => {
                    // A first answer moves on to the next open slot after this one, else to the
                    // last screen (which lists any slot left open before it); a changed answer
                    // moves on by one.
                    const next = changed
                      ? current + 1
                      : list.findIndex((s, at) => at > current && isOpen(data.view, s.slot));
                    setIndex(next === -1 ? list.length : next);
                    if (body) {
                      saveInBackground(body, current);
                    } else {
                      reload();
                      answered?.(true);
                    }
                  }}
                />
              )}
            </>
          );
        }}
      </Loading>
    </section>
  );
}

function ProgressBar({ position, total, answered }: { position: number; total: number; answered: number }) {
  const t = useT(questionnaireText);
  return (
    <div className="fragen-progress">
      <div className="row fragen-progress-head">
        <strong>{t.questionOf(position, total)}</strong>
        <span className="muted">{t.answeredOf(answered, total)}</span>
      </div>
      <progress max={total} value={position} aria-label={t.questionOf(position, total)} />
    </div>
  );
}

function StepScreen({
  year,
  data,
  step,
  position,
  total,
  answered,
  onBack,
  onNext,
  onAnswered,
  skipLabel,
  extra,
}: {
  year: number;
  data: FlowData;
  step: Step;
  position: number;
  total: number;
  /** Answered of the shown questions (phase 10 §7.13 (c) 2, D315): within the topic, never the
   * year's count against the topic's total (it read „3 von 2“). */
  answered: number;
  onBack: () => void;
  onNext: () => void;
  /** `body` when the answer writes no rows: the flow shows it at once and posts it in the
   * background; without it the answer was posted and awaited (its rows can be refused per field). */
  onAnswered: (changed: boolean, body?: AnswerBody) => void;
  skipLabel?: string;
  extra?: (props: SlotExtra) => ReactNode;
}) {
  const t = useT(questionnaireText);
  const words = useT(common);
  const { slot, question } = step;
  const open = isOpen(data.view, slot);
  const targets = question.targets ?? [];
  const reminders = targets.filter((t) => t.kind === "reminder");
  const formTargets = targets.filter(hasForm);
  const documentsOnly = targets.length > 0 && targets.every((t) => t.input_kind && DOCUMENT_KINDS.has(t.input_kind));
  // Phase 4b §16 (D110 amended): business trips are typed on the Anlage N tab's trips card.
  const trips = targets.some((t) => t.input_kind === "business_trip");
  const reconfirm = useMemo(
    () => (question.carry_forward === "reconfirm" ? (slot.reconfirm_rows ?? []) : []),
    [question.carry_forward, slot.reconfirm_rows],
  );
  const facts = question.answer_type !== "choice" && formTargets.length > 0;

  const [expanded, setExpanded] = useState(false);
  // „Anders eintragen“ on a booked proposal: the question's own answers instead (22c frame 3).
  const [otherChosen, setOtherChosen] = useState(false);
  const [items, setItems] = useState<Item[]>(() => initialItems(slot, question, formTargets, reconfirm, year));
  // A standing item's "nicht mehr genutzt seit" as stored (null: in use), so only a change is posted.
  const storedDisposal = useMemo(
    () =>
      Object.fromEntries(
        reconfirm
          .filter((r) => DISPOSABLE.has(r.kind))
          .map((r) => [r.id, ((r.value as unknown as Value).disposed_on as string | null | undefined) ?? null]),
      ) as Record<string, string | null>,
    [reconfirm],
  );
  const [disposed, setDisposed] = useState<Record<string, string | null>>(storedDisposal);
  const [busy, setBusy] = useState(false);
  // "Antwort ändern": the slot's answer is open again; its rows of this year are loaded for editing.
  const current = slot.current_answer ?? null;
  const [changing, setChanging] = useState(false);
  const [existing, setExisting] = useState<Existing[]>([]);
  const [loadingRows, setLoadingRows] = useState(false);
  const asking = open || changing;
  const keys = useMemo(() => fieldKeys(items), [items]);
  const form = useFormErrors(keys);
  const carriedAny = items.some((i) => i.carried !== null);

  async function send(answer: AnswerValue, choice: string | null, withRows: boolean) {
    const messages: FieldMessages = {};
    const returnInputs: ReturnInputCreate[] = [];
    const taxInputs: TaxInputCreate[] = [];
    const kept = new Set<string>();
    if (withRows) {
      for (const item of items) {
        if (item.existing) kept.add(item.existing.id);
        if (unchanged(item)) continue;
        const table = tableOf(item);
        const at = table === "tax_inputs" ? taxInputs.length : returnInputs.length;
        const value = buildValue(item, `${table}.${at}.value`, messages);
        if (value === null) {
          // keep the indexes aligned with the keys the inputs use
          if (table === "tax_inputs") taxInputs.push(undefined as unknown as TaxInputCreate);
          else returnInputs.push(undefined as unknown as ReturnInputCreate);
          continue;
        }
        if (table === "tax_inputs") {
          taxInputs.push({
            property_id: slot.property_id ?? "",
            kind: item.kind as TaxInputCreate["kind"],
            tax_year: year,
            document_id: item.existing?.documentId ?? null,
            value: value as unknown as TaxInputCreate["value"],
            supersedes_id: item.existing?.id ?? null,
            carried_from_id: item.carriedFromId,
            withdrawn: false,
          });
        } else {
          returnInputs.push({
            owner_id: slot.owner_id ?? null,
            kind: item.kind as ReturnInputCreate["kind"],
            tax_year: year,
            document_id: item.existing?.documentId ?? null,
            value: value as unknown as ReturnInputCreate["value"],
            supersedes_id: item.existing?.id ?? null,
            carried_from_id: item.carriedFromId,
            withdrawn: false,
          });
        }
      }
    }
    // A stored row removed from the list, or every one when the answer is no longer "Ja": a
    // withdrawal, a new row repeating its value with withdrawn = true.
    for (const row of existing) {
      if (kept.has(row.id)) continue;
      if (row.table === "tax_inputs") {
        taxInputs.push({
          property_id: row.propertyId ?? "",
          kind: row.kind as TaxInputCreate["kind"],
          tax_year: row.taxYear,
          document_id: row.documentId,
          value: row.value as unknown as TaxInputCreate["value"],
          supersedes_id: row.id,
          withdrawn: true,
        });
      } else {
        returnInputs.push({
          owner_id: row.ownerId,
          kind: row.kind as ReturnInputCreate["kind"],
          tax_year: row.taxYear,
          document_id: row.documentId,
          value: row.value as unknown as ReturnInputCreate["value"],
          supersedes_id: row.id,
          withdrawn: true,
        });
      }
    }
    // A standing item no longer used: a superseding row of its own year with disposed_on.
    for (const row of reconfirm) {
      if (!DISPOSABLE.has(row.kind)) continue;
      const since = disposed[row.id] ?? null;
      if (since === (storedDisposal[row.id] ?? null)) continue;
      if (since !== null && !/^\d{4}-\d{2}-\d{2}$/.test(since)) {
        messages[`dispose.${row.id}`] = [t.disposalDate];
        continue;
      }
      returnInputs.push({
        owner_id: row.owner_id ?? null,
        kind: row.kind,
        tax_year: row.tax_year,
        document_id: row.document_id ?? null,
        value: { ...(row.value as unknown as Value), disposed_on: since } as unknown as ReturnInputCreate["value"],
        supersedes_id: row.id,
        withdrawn: false,
      });
    }
    if (Object.keys(messages).length > 0) return form.invalid(messages);
    const prior = slot.prior_answer;
    const body: AnswerBody = {
      answer: {
        question_key: slot.key,
        tax_year: year,
        owner_id: slot.owner_id ?? null,
        property_id: slot.property_id ?? null,
        answer,
        choice,
        supersedes_id: changing ? (current?.id ?? null) : null,
        carried_from_id: prior && prior.answer === answer && (prior.choice ?? null) === choice ? prior.id : null,
        withdrawn: false,
      },
      return_inputs: returnInputs,
      tax_inputs: taxInputs,
    };
    if (returnInputs.length === 0 && taxInputs.length === 0) {
      form.clear();
      onAnswered(changing, body);
      return;
    }
    setBusy(true);
    form.clear();
    try {
      await ok(api.POST("/api/tax/questionnaire/answers", { body }));
      onAnswered(changing);
    } catch (error) {
      if (codesOf(error).includes("questionnaire.not_current")) {
        form.invalid({ answer: [t.answeredElsewhere] });
      } else {
        form.fail(error);
      }
    } finally {
      setBusy(false);
    }
  }

  function answerNo(answer: AnswerValue) {
    if (answer === "no" && reconfirm.some((r) => DISPOSABLE.has(r.kind))) {
      // "Nein" to items still in use: each one ends; its date is asked for.
      const missing = reconfirm.filter((r) => DISPOSABLE.has(r.kind) && !disposed[r.id]);
      if (missing.length > 0) {
        setDisposed((d) => ({ ...d, ...Object.fromEntries(missing.map((r) => [r.id, d[r.id] ?? ""])) }));
        form.invalid(Object.fromEntries(missing.map((r) => [`dispose.${r.id}`, [t.sinceWhen]])));
        return;
      }
    }
    void send(answer, null, false);
  }

  async function startChange() {
    form.clear();
    if (!facts) {
      setChanging(true);
      return;
    }
    setLoadingRows(true);
    try {
      const loaded = await loadSlotRows(year, slot, question, data.view.questions);
      setExisting(loaded.flatMap((i) => (i.existing ? [i.existing] : [])));
      setItems(loaded.length > 0 ? loaded : reconfirm.length > 0 ? [] : [blankItem(formTargets[0]!, year)]);
      setExpanded(current?.answer === "yes" && loaded.length > 0);
      setChanging(true);
    } catch (error) {
      form.fail(error);
    } finally {
      setLoadingRows(false);
    }
  }

  function onSubmitFacts(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send("yes", null, true);
  }

  const prior = slot.prior_answer;
  const suggestion = slot.proposed_answer
    ? t.suggestion(prior ? t.priorYear : t.proposal, QUESTIONNAIRE_ANSWER[slot.proposed_answer])
    : prior?.choice
      ? t.suggestion(t.priorYear, question.choices?.find((c) => c.code === prior.choice)?.label_de ?? prior.choice)
      : null;

  return (
    <div className="fragen-card">
      <ProgressBar position={position + 1} total={total} answered={answered} />
      <p className="fragen-group">
        {step.group} · <span className="muted">{QUESTION_SECTION[question.section]}</span>
      </p>
      <h2 className="fragen-question">{question.question_de}</h2>
      <p className="fragen-why">
        <strong>{t.why}</strong> {question.why_de}
      </p>
      {question.key === EXTRAORDINARY_KEY ? <ZumutbareBelastung year={year} /> : null}
      {reminders.map((target) => (
        <p key={target.reminder_de} className="notice notice-info">
          {t.reminderOnOverview(target.reminder_de ?? "")}
        </p>
      ))}
      {trips ? (
        <p className="muted">
          {t.tripsBefore}
          <Link href={`${taxFormHref("n", { year, propertyId: null, ownerId: slot.owner_id ?? null })}#tax-n-trips`}>
            {t.tripsLink}
          </Link>
          {t.tripsAfter}
        </p>
      ) : null}
      {documentsOnly ? (
        <p className="muted">
          {t.documentsBefore}
          <Link href="/documents">{t.documentsLink}</Link>
          {t.documentsAfter}
        </p>
      ) : null}

      {!asking ? (
        <>
          <p className="notice notice-ok">
            {current ? (
              <>
                {t.yourAnswer}
                <strong>{answerText(question, current.answer, current.choice ?? null)}</strong>
              </>
            ) : (
              t.alreadyAnswered
            )}
          </p>
          {current ? (
            <div className="row">
              <button type="button" className="secondary" disabled={loadingRows} onClick={() => void startChange()}>
                {loadingRows ? words.loading : t.changeAnswer}
              </button>
            </div>
          ) : null}
          <FormBanner errors={form.errors} />
        </>
      ) : (
        <>
          {changing && current ? (
            <p className="muted">{t.before(answerText(question, current.answer, current.choice ?? null))}</p>
          ) : suggestion ? (
            <p className="muted">{suggestion}</p>
          ) : null}
          {changing && existing.length > 0 && !expanded ? (
            <p className="muted">{t.withdrawNote(existing.length)}</p>
          ) : null}
          {reconfirm.length > 0 ? (
            <Reconfirm
              rows={reconfirm}
              disposed={disposed}
              onChange={setDisposed}
              errors={(id) => form.of(`dispose.${id}`)}
            />
          ) : null}
          {extra && !otherChosen
            ? extra({
                slot,
                question,
                answer: (choice) => void send("yes", choice, false),
                other: () => {
                  setOtherChosen(true);
                  if (facts) setExpanded(true);
                },
              })
            : null}
          {question.answer_type === "choice" ? (
            <div className="fragen-answers" role="group" aria-label={t.answer}>
              {(question.choices ?? []).map((c) => (
                <button
                  key={c.code}
                  type="button"
                  className={prior?.choice === c.code ? "" : "secondary"}
                  disabled={busy}
                  onClick={() => void send("yes", c.code, false)}
                >
                  {c.label_de}
                </button>
              ))}
              <button type="button" className="secondary" disabled={busy} onClick={() => void send("not_applicable", null, false)}>
                {QUESTIONNAIRE_ANSWER.not_applicable}
              </button>
            </div>
          ) : expanded && facts ? (
            <form className="stack" onSubmit={onSubmitFacts} noValidate aria-label={t.facts}>
              {carriedAny ? (
                <p className="notice notice-info">{t.carried}</p>
              ) : null}
              {items.map((item, at) => (
                <ItemForm
                  key={item.key}
                  item={item}
                  index={at}
                  year={year}
                  prefix={prefixOf(items, at)}
                  questions={data.view.questions}
                  childRows={data.children}
                  errors={form.of}
                  onChange={(raw) => setItems((list) => list.map((i) => (i.key === item.key ? { ...i, raw } : i)))}
                  onRemove={() => setItems((list) => list.filter((i) => i.key !== item.key))}
                />
              ))}
              <div className="row">
                <button
                  type="button"
                  className="secondary"
                  onClick={() => setItems((list) => [...list, blankItem(formTargets[0]!, year)])}
                >
                  {items.length === 0 ? t.addItem : t.addAnother}
                </button>
              </div>
              <div className="fragen-answers">
                <Submit busy={busy}>{t.saveNext}</Submit>
                <button type="button" className="secondary" onClick={() => setExpanded(false)}>
                  {words.cancel}
                </button>
              </div>
            </form>
          ) : (
            <div className="fragen-answers" role="group" aria-label={t.answer}>
              <button
                type="button"
                className={slot.proposed_answer === "yes" ? "" : "secondary"}
                disabled={busy}
                onClick={() => (facts ? setExpanded(true) : void send("yes", null, false))}
              >
                {QUESTIONNAIRE_ANSWER.yes}
              </button>
              <button type="button" className="secondary" disabled={busy} onClick={() => answerNo("no")}>
                {QUESTIONNAIRE_ANSWER.no}
              </button>
              <button type="button" className="secondary" disabled={busy} onClick={() => answerNo("not_applicable")}>
                {QUESTIONNAIRE_ANSWER.not_applicable}
              </button>
            </div>
          )}
          {form.of("answer").map((m) => (
            <p key={m} className="notice notice-error">
              {m}
            </p>
          ))}
          <FormBanner errors={form.errors} />
          {changing ? (
            <div className="row">
              <button
                type="button"
                className="link"
                onClick={() => {
                  setChanging(false);
                  setExpanded(false);
                  setExisting([]);
                  setDisposed(storedDisposal);
                  form.clear();
                }}
              >
                {t.keep}
              </button>
            </div>
          ) : null}
        </>
      )}

      <div className="row fragen-nav">
        <button type="button" className="link" onClick={onBack} disabled={position === 0}>
          {words.back}
        </button>
        {open ? (
          <button type="button" className="link" onClick={onNext}>
            {skipLabel ?? t.later}
          </button>
        ) : (
          <button type="button" className="link" onClick={onNext}>
            {t.next}
          </button>
        )}
      </div>
    </div>
  );
}

/** The end of a topic's questions in Eure Angaben: what is still open among them, with a jump. */
function TopicSummary({
  data,
  steps: list,
  onJump,
  end,
}: {
  data: FlowData;
  steps: Step[];
  onJump: (index: number) => void;
  end?: ReactNode;
}) {
  const t = useT(questionnaireText);
  const open = list.map((s, at) => [s, at] as const).filter(([s]) => isOpen(data.view, s.slot));
  // What the year's „Ja“ answers leave to type by hand in ELSTER, for this topic's questions only.
  const own = new Set(
    list.flatMap((s) =>
      (s.question.targets ?? []).flatMap((target) => (target.kind === "reminder" && target.reminder_de ? [target.reminder_de] : [])),
    ),
  );
  const reminders = data.view.reminders.filter((text) => own.has(text));
  return (
    <div className="fragen-card stack">
      <p className="fragen-question">{open.length === 0 ? t.topicDone : t.stillOpen(open.length)}</p>
      {open.length > 0 ? (
        <ul className="fragen-standing">
          {open.map(([s, at]) => (
            <li key={`${s.slot.key}:${s.slot.owner_id ?? ""}:${s.slot.property_id ?? ""}`}>
              <button type="button" className="link" onClick={() => onJump(at)}>
                {s.group}: {s.question.question_de}
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {reminders.length > 0 ? (
        <>
          <h3>{t.byHand}</h3>
          <ul>
            {reminders.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </>
      ) : null}
      <div className="fragen-answers">
        {end}
        <button type="button" className="secondary" onClick={() => onJump(0)}>
          {t.toFirst}
        </button>
      </div>
    </div>
  );
}

/** An answer as the screen names it: the choice's label, or Ja / Nein / Trifft nicht zu. */
function answerText(question: Question, answer: AnswerValue, choice: string | null): string {
  if (choice) return question.choices?.find((c) => c.code === choice)?.label_de ?? choice;
  return QUESTIONNAIRE_ANSWER[answer];
}

function initialItems(slot: Slot, question: Question, formTargets: Target[], reconfirm: ReturnInputFact[], year: number): Item[] {
  if (formTargets.length === 0) return [];
  const proposed = (slot.proposed_rows ?? [])
    .map((row) => proposedItem(row, question))
    .filter((i): i is Item => i !== null);
  if (proposed.length > 0) return proposed;
  if (reconfirm.length > 0) return [];
  return [blankItem(formTargets[0]!, year)];
}

/** The body path of an item's value, as the API reports a field error. */
function prefixOf(items: Item[], at: number): string {
  const item = items[at]!;
  if (unchanged(item)) return `kept.${item.key}.value`;
  const table = tableOf(item);
  const index = items.slice(0, at).filter((i) => tableOf(i) === table && !unchanged(i)).length;
  return `${table}.${index}.value`;
}

function tableOf(item: Item): "return_inputs" | "tax_inputs" {
  return item.target.kind === "tax_input" ? "tax_inputs" : "return_inputs";
}

function fieldKeys(items: Item[]): string[] {
  return items.flatMap((item, at) =>
    (FORMS[item.kind] ?? []).filter((spec) => shown(spec, item)).map((spec) => `${prefixOf(items, at)}.${spec.name}`),
  );
}

function ItemForm({
  item,
  index,
  year,
  prefix,
  questions,
  childRows,
  errors,
  onChange,
  onRemove,
}: {
  item: Item;
  index: number;
  year: number;
  prefix: string;
  questions: Question[];
  childRows: ReturnInputFact[];
  errors: (key: string) => string[];
  onChange: (raw: Record<string, string>) => void;
  onRemove: () => void;
}) {
  const t = useT(questionnaireText);
  const fields = useT(questionnaireFields);
  const fixed = item.target.value_match ?? {};
  const set = (name: string, value: string) => onChange({ ...item.raw, [name]: value });
  const id = (name: string) => `item-${item.key}-${name}`;
  const help = useFormHelp(item.kind);
  const visible = (FORMS[item.kind] ?? []).filter((spec) => shown(spec, item));
  // With one child, a child field starts on that child (22c frame 7, Kita); with more, a person picks.
  const onlyChild = childRows.length === 1 ? childRows[0]!.id : null;
  const childSpecs = visible.filter((spec) => spec.type === "child" && (item.raw[spec.name] ?? "") === "").map((spec) => spec.name);
  const preselect = onlyChild !== null && childSpecs.length > 0;
  useEffect(() => {
    if (!preselect || onlyChild === null) return;
    onChange({ ...item.raw, ...Object.fromEntries(childSpecs.map((name) => [name, onlyChild])) });
    // once per item: the effect runs again only while a child field is still empty
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preselect, onlyChild]);
  return (
    <fieldset className="fragen-item">
      <legend>
        {item.kind === "private_cost" ? t.paidElsewhere : RETURN_INPUT_KIND[item.kind as keyof typeof RETURN_INPUT_KIND]}{" "}
        {index + 1}
      </legend>
      <div className="grid">
        {visible.filter((spec) => !help.rare(spec.name)).map(renderSpec)}
        {visible.some((spec) => help.rare(spec.name)) ? (
          <RareFields
            open={visible.some(
              (spec) =>
                help.rare(spec.name) &&
                ((item.raw[spec.name] ?? "") !== blankText(spec, year) || errors(`${prefix}.${spec.name}`).length > 0),
            )}
          >
            {visible.filter((spec) => help.rare(spec.name)).map(renderSpec)}
          </RareFields>
        ) : null}
      </div>
      <button type="button" className="link" onClick={onRemove}>
        {t.removeItem}
      </button>
    </fieldset>
  );

  function renderSpec(spec: FieldSpec) {
          const raw = item.raw[spec.name] ?? "";
          const carried = item.carried !== null && raw !== "" && raw === item.carried[spec.name];
          const label = (
            <>
              {fields[spec.label]}
              {carried ? <span className="badge fragen-carried">{t.priorYear}</span> : null}
            </>
          );
          // The field help of Eure Angaben (phase 10 D294); nothing outside its provider.
          const note = <FieldHelpNote form={item.kind} field={spec.name} label={fields[spec.label]} />;
          const hint = spec.hint ? fields[spec.hint] : undefined;
          if (fixed[spec.name] !== undefined) {
            return (
              <p key={spec.name} className="field">
                <span className="muted">{fields[spec.label]}: </span>
                {spec.options?.[fixed[spec.name]!] ?? fixed[spec.name]}
              </p>
            );
          }
          if (spec.type === "bool") {
            return (
              <label key={spec.name} className="inline">
                <input type="checkbox" checked={raw === "true"} onChange={(e) => set(spec.name, e.target.checked ? "true" : "false")} />
                {label} {note}
              </label>
            );
          }
          return (
            <Field
              key={spec.name}
              id={id(spec.name)}
              label={label}
              hint={help.loaded ? <>{hint}{hint ? " " : null}{note}</> : hint}
              errors={errors(`${prefix}.${spec.name}`)}
            >
              {spec.type === "select" ? (
                <select value={raw} onChange={(e) => set(spec.name, e.target.value)}>
                  {spec.optional ? <option value="">–</option> : null}
                  {Object.entries(spec.options ?? {})
                    .filter(([code]) => !excludedCodes(questions, item.target, spec.name).has(code))
                    .map(([code, text]) => (
                      <option key={code} value={code}>
                        {text}
                      </option>
                    ))}
                </select>
              ) : spec.type === "child" ? (
                <select value={raw} onChange={(e) => set(spec.name, e.target.value)}>
                  <option value="">–</option>
                  {childRows.map((row, at) => (
                    <option key={row.id} value={row.id}>
                      {childLabel(row, at)}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  type={spec.type === "date" ? "date" : spec.type === "month" ? "month" : "text"}
                  inputMode={spec.type === "money" || spec.type === "decimal" ? "decimal" : spec.type === "int" ? "numeric" : undefined}
                  value={raw}
                  onChange={(e) => set(spec.name, e.target.value)}
                  autoComplete="off"
                />
              )}
            </Field>
          );
  }
}

function Reconfirm({
  rows,
  disposed,
  onChange,
  errors,
}: {
  rows: ReturnInputFact[];
  disposed: Record<string, string | null>;
  onChange: (next: Record<string, string | null>) => void;
  errors: (id: string) => string[];
}) {
  const t = useT(questionnaireText);
  let childIndex = 0;
  return (
    <div className="stack">
      <p className="muted">{t.standing}</p>
      <ul className="fragen-standing">
        {rows.map((row) => {
          const text = describeRow(row, row.kind === "child" ? childIndex++ : 0);
          if (!DISPOSABLE.has(row.kind)) return <li key={row.id}>{text}</li>;
          const since = disposed[row.id];
          const ended = since !== undefined && since !== null;
          const name = `reconfirm-${row.id}`;
          return (
            <li key={row.id} className="stack">
              <strong>{text}</strong>
              <div role="radiogroup" aria-label={text} className="stack">
                <label className="inline">
                  <input type="radio" name={name} checked={!ended} onChange={() => onChange({ ...disposed, [row.id]: null })} />
                  {t.stillUsed}
                </label>
                <label className="inline">
                  <input type="radio" name={name} checked={ended} onChange={() => onChange({ ...disposed, [row.id]: since ?? "" })} />
                  {t.noLongerUsed}
                </label>
              </div>
              {ended ? (
                <Field id={`${name}-since`} label={t.noLongerUsedSince} errors={errors(row.id)}>
                  <input type="date" value={since} onChange={(e) => onChange({ ...disposed, [row.id]: e.target.value })} />
                </Field>
              ) : null}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

// --- the last screen ------------------------------------------------------------------------

function loadEstimate(year: number): Promise<ReturnEstimate | null> {
  return ok(api.GET("/api/tax/return-estimate", { params: { query: { tax_year: year } } })).catch(() => null);
}

/** The §33 question (außergewöhnliche Belastungen, not computed by the app, D112). */
const EXTRAORDINARY_KEY = "household.extraordinary";

/** The household's zumutbare Belastung as the estimate computes it (a reminder figure: the
 * receipts count only above it; nothing is subtracted). Nothing while it loads or fails. */
function ZumutbareBelastung({ year }: { year: number }) {
  const t = useT(questionnaireText);
  const f = useFormat();
  const load = useCallback(() => loadEstimate(year), [year]);
  const estimate = useLoad(load);
  const threshold = estimate.data?.extraordinary_threshold;
  if (threshold == null) return null;
  return (
    <p className="notice notice-info fragen-threshold">
      {t.thresholdBefore(year)}
      <strong>{f.money(threshold)}</strong>
      {t.thresholdAfter}
    </p>
  );
}

function Summary({
  year,
  data,
  steps: list,
  onJump,
}: {
  year: number;
  data: FlowData;
  steps: Step[];
  onJump: (index: number) => void;
}) {
  const t = useT(questionnaireText);
  const f = useFormat();
  const load = useCallback(() => loadEstimate(year), [year]);
  const estimate = useLoad(load);
  const { progress, reminders } = data.view;
  const open = list.map((s, at) => [s, at] as const).filter(([s]) => isOpen(data.view, s.slot));
  const result = estimate.data?.result;
  return (
    <div className="fragen-card stack">
      <div className="fragen-progress">
        <progress max={progress.total} value={progress.answered} aria-label={t.answeredOf(progress.answered, progress.total)} />
      </div>
      <h2 className="fragen-question">
        {open.length === 0 ? t.allAnswered : t.stillOpen(open.length)}
      </h2>
      <p>{t.answeredSentence(progress.answered, progress.total)}</p>
      {result ? (
        <p>
          {/^-?0+(\.0+)?$/.test(result)
            ? t.neither
            : result.startsWith("-")
              ? t.refund
              : t.backPayment}{" "}
          <strong>{f.money(result.replace(/^-/, ""))}</strong>{" "}
          <span className="badge">{estimate.data?.status === "certified" ? t.certified : t.estimate}</span>
        </p>
      ) : null}
      {open.length > 0 ? (
        <ul className="fragen-standing">
          {open.map(([s, at]) => (
            <li key={`${s.slot.key}:${s.slot.owner_id ?? ""}:${s.slot.property_id ?? ""}`}>
              <button type="button" className="link" onClick={() => onJump(at)}>
                {s.group}: {s.question.question_de}
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {reminders.length > 0 ? (
        <>
          <h3>{t.byHand}</h3>
          <ul>
            {reminders.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </>
      ) : null}
      <div className="fragen-answers">
        <Link className="button-link" href={`/tax/${year}`}>
          {t.toTaxYear(year)}
        </Link>
        {list.length > 0 ? (
          <button type="button" className="secondary" onClick={() => onJump(0)}>
            {t.toFirst}
          </button>
        ) : null}
      </div>
    </div>
  );
}
