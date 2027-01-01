"use client";

// Übersicht's to-dos (phase-3.md D136; shown as „Jetzt dran“ since phase 10 §7.14, mockup 33k,
// components/overviewNow.tsx; „Was noch fehlt“ until then): every open to-do of the household,
// each with what to do and its button or link. It reads only existing endpoints:
// per property the checklist and the Anlage V draft of the checklist's default year (the
// current year within the years the property has), per owner the Anlage N draft, the
// whole-return estimate (its warnings and its open Jahresfragen, one entry for all of them)
// and the reminders the page already holds. What counts as a to-do and what to do about it
// is components/todos.tsx; a source that cannot be read (no rule set for the year, no pay
// yet) adds nothing. The Anlage V tab keeps its own list for one property. Per property also
// the Nebenkostenpauschale rise test (phase-4.md D155 (4)): a Pauschale that can rise or must
// fall is a to-do with its pre-filled „Mietänderung“ and the letter (components/flatRate.tsx).
// In December the year-end checklist comes first (phase-3.md D329, components/yearEnd.tsx): what
// only counts for the year if done by 31 December.
import Link from "next/link";
import { useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import { ApiError, ruleCodes } from "@/api/errors";
import type { AnlageVDraft, DocumentChecklistItem, DraftWarning, FlatRateCheck, Owner, Property } from "@/api/schemas";
import type { components } from "@/api/types";
import { translate } from "@/i18n";
import { todosText } from "@/i18n/todos";

import { ReadUpload } from "./documents";
import { flatRateTodos } from "./flatRate";
import { todayIso } from "./format";
import { NoPayButton, noPayHint } from "./noPay";
import { ReminderDone, reminderLabel, reminderLink, type Reminder } from "./reminders";
import { payInputsHref, questionnaireHref, taxFormHref } from "./taxYear";
import {
  REMINDER_GUIDE,
  checklistEntry,
  reminderTodo,
  coveredByWarning,
  resolveAction,
  warningEntry,
  type GuideContext,
  type TodoEntry,
} from "./todos";
import { useLoad, type Loaded } from "./useLoad";
import { loadActiveTaxYear } from "@/lib/taxYear";
import { loadYearEnd, yearEndTodos, type YearEndChecklist } from "./yearEnd";

type AnlageNDraft = components["schemas"]["AnlageNDraft"];
type ReturnEstimate = components["schemas"]["ReturnEstimate"];

interface PropertyTodos {
  property: Property;
  year: number | null;
  items: DocumentChecklistItem[];
  draft: AnlageVDraft | null;
  flatRate: FlatRateCheck | null;
}

interface OverviewTodosData {
  year: number;
  properties: PropertyTodos[];
  /** noPay: the owner has no certificate, payslip or expected pay this year (anlage_n.no_pay). */
  owners: { owner: Owner; draft: AnlageNDraft | null; noPay: boolean }[];
  estimate: ReturnEstimate | null;
  yearEnd: YearEndChecklist | null;
}

/** A source that cannot be read adds nothing (its own screen says why). */
function orNull<T>(promise: Promise<T>): Promise<T | null> {
  return promise.then(
    (value) => value,
    () => null,
  );
}

async function loadTodos(): Promise<OverviewTodosData> {
  const [year, properties, owners, yearEnd] = await Promise.all([
    loadActiveTaxYear(),
    ok(api.GET("/api/properties")),
    orNull(ok(api.GET("/api/owners"))),
    orNull(loadYearEnd(todayIso())),
  ]);
  const [estimate, perProperty, perOwner] = await Promise.all([
    orNull(ok(api.GET("/api/tax/return-estimate", { params: { query: { tax_year: year } } }))),
    Promise.all(
      properties.map(async (property): Promise<PropertyTodos> => {
        const path = { property_id: property.id };
        const flatRatePromise = orNull(ok(api.GET("/api/properties/{property_id}/flat-rate-check", { params: { path } })));
        const checklist = await orNull(ok(api.GET("/api/properties/{property_id}/checklist", { params: { path } })));
        const draft = checklist
          ? await orNull(
              ok(api.GET("/api/properties/{property_id}/anlage-v", { params: { path, query: { tax_year: checklist.tax_year } } })),
            )
          : null;
        const flatRate = await flatRatePromise;
        return { property, year: checklist?.tax_year ?? null, items: checklist?.items ?? [], draft, flatRate };
      }),
    ),
    Promise.all(
      (owners ?? []).map(async (owner) => {
        try {
          const draft = await ok(
            api.GET("/api/owners/{owner_id}/anlage-n", { params: { path: { owner_id: owner.id }, query: { tax_year: year } } }),
          );
          return { owner, draft, noPay: false };
        } catch (error) {
          // No pay at all is a to-do of its own (below); any other failure adds nothing.
          const codes = error instanceof ApiError && error.body ? ruleCodes(error.body) : [];
          return { owner, draft: null, noPay: codes.includes("anlage_n.no_pay") };
        }
      }),
    ),
  ]);
  return { year, properties: perProperty, owners: perOwner, estimate, yearEnd };
}

// The open Jahresfragen are one entry of their own; these say the same.
const QUESTION_CODES = new Set(["return.questionnaire_open", "tax_export.questions_open"]);

/** A warning's key: its scope, its code and how many of that code came before it there, so a
 * to-do's panel (Übersicht, phase 10 §7.14) keeps its to-do when another one before it is done,
 * where a key by position would pass to its neighbour. */
function warningKeys(scope: string): (warning: DraftWarning) => string {
  const seen = new Map<string, number>();
  return (warning) => {
    const n = seen.get(warning.code) ?? 0;
    seen.set(warning.code, n + 1);
    return `${scope}-${warning.code}-${n}`;
  };
}

/** A to-do warning with its action; where the action needs what only the Steuern screen loads
 * (the payments a warning cites), a link to that screen instead. */
function entryWithFallback(
  warning: DraftWarning,
  ctx: GuideContext,
  key: string,
  fallback: string,
  onChanged: () => void,
  context: string,
): TodoEntry | null {
  const entry = warningEntry(warning, ctx, key, onChanged, context);
  if (!entry) return null;
  if (resolveAction(warning, ctx) === null) entry.action = <Link href={fallback}>{translate(todosText).seeOnTax}</Link>;
  return entry;
}

function buildEntries(data: OverviewTodosData, reminders: Reminder[], onChanged: () => void): TodoEntry[] {
  const t = translate(todosText);
  const entries: TodoEntry[] = [];
  const seen = new Set<string>();
  const once = (warning: DraftWarning, scope: string) => {
    const key = `${scope}|${warning.code}|${JSON.stringify(warning.params ?? {})}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  };

  const label = (id: string) => data.properties.find((p) => p.property.id === id)?.property.label ?? "";
  entries.push(...yearEndTodos(data.yearEnd, label));

  for (const { property, year, items, draft, flatRate } of data.properties) {
    // The rise test needs no tax year, so it is listed even when the checklist is unreadable.
    entries.push(...flatRateTodos(flatRate, { propertyId: property.id, context: property.label }));
    if (year === null) continue;
    const ctx: GuideContext = { year, propertyId: property.id, draft: draft ?? undefined };
    const tax = taxFormHref("v", { year, propertyId: property.id, ownerId: null });
    const warnings = draft?.warnings ?? [];
    const propertyKey = warningKeys(`${property.id}-w`);
    warnings.forEach((warning) => {
      if (QUESTION_CODES.has(warning.code) || !once(warning, property.id)) return;
      const entry = entryWithFallback(warning, ctx, propertyKey(warning), tax, onChanged, property.label);
      if (entry) entries.push(entry);
    });
    for (const item of items) {
      if (coveredByWarning(item, warnings)) continue;
      const entry = checklistEntry(item, year, { propertyId: property.id, items, onChanged }, property.label);
      if (entry) entries.push(entry);
    }
  }

  let certificateMissing = false;
  for (const { owner, draft, noPay } of data.owners) {
    // Before, the Anlage N draft's anlage_n.no_pay was swallowed here, so an owner without any
    // pay for the year had no to-do at all (Luis, 12 Nov 2026). A confirmed payslip or
    // certificate, or an expected gross pay typed on Eigentümer, clears it, and so does
    // „Kein Arbeitslohn in <Jahr>“ for a year without salary (phase 4b D195, Luis 15 Nov 2026).
    if (noPay) {
      entries.push({
        key: `${owner.id}-no-pay`,
        title: t.noPayTitle(data.year),
        text: t.noPayText + noPayHint(),
        action: (
          <>
            <ReadUpload label={t.uploadPayslip} onUploaded={onChanged} />
            <Link href={payInputsHref(data.year, owner.id)}>{t.typeGrossPay}</Link>
            <NoPayButton ownerId={owner.id} year={data.year} onDone={onChanged} />
          </>
        ),
        context: owner.full_name,
      });
    }
    const ctx: GuideContext = { year: data.year, ownerId: owner.id };
    const tax = taxFormHref("n", { year: data.year, propertyId: null, ownerId: owner.id });
    const ownerKey = warningKeys(`${owner.id}-n`);
    (draft?.warnings ?? []).forEach((warning) => {
      if (QUESTION_CODES.has(warning.code) || !once(warning, owner.id)) return;
      if (warning.code === "anlage_n.certificate_missing") certificateMissing = true;
      const entry = entryWithFallback(warning, ctx, ownerKey(warning), tax, onChanged, owner.full_name);
      if (entry) entries.push(entry);
    });
  }

  const estimate = data.estimate;
  if (estimate) {
    const ctx: GuideContext = { year: data.year };
    const tax = taxFormHref("v", { year: data.year, propertyId: null, ownerId: null });
    const householdKey = warningKeys("household");
    (estimate.warnings ?? []).forEach((warning) => {
      if (QUESTION_CODES.has(warning.code) || !once(warning, "household")) return;
      const entry = entryWithFallback(warning, ctx, householdKey(warning), tax, onChanged, t.household);
      if (entry) entries.push(entry);
    });
    const open = estimate.questionnaire.open?.length ?? 0;
    if (open > 0) {
      entries.push({
        key: "questions",
        title: t.questionsTitle(open, data.year),
        text: t.questionsText,
        action: <Link href={questionnaireHref(data.year)}>{t.answerQuestions}</Link>,
      });
    }
  }

  // A reminder becomes a to-do on its visible_from day, the day its Zu prüfen card appears;
  // until then it is only a date under Nächste Termine. Before, every listed reminder was a
  // to-do, so the bank.sync_stale watchdog, due 35 days after the last good fetch, read as
  // "Bankabruf … lange nicht erfolgreich" the morning after a successful one (12 Nov 2026).
  const today = todayIso();
  for (const reminder of reminders) {
    const guide = REMINDER_GUIDE[reminder.kind];
    if (!guide?.todo || reminder.kind === "tax.questionnaire_open") continue;
    if (reminder.visible_from > today) continue;
    if (reminder.kind === "tax.wage_certificate_missing" && certificateMissing) continue;
    const link = reminderLink(reminder);
    entries.push({
      key: `reminder-${reminder.id}`,
      title: reminderLabel(reminder),
      text: reminderTodo(reminder),
      action: (
        <>
          {link ? <Link href={link.href}>{link.label}</Link> : null}
          {reminder.severity === "action" ? <ReminderDone reminder={reminder} onDone={onChanged} /> : null}
        </>
      ),
    });
  }
  return entries;
}

/** The to-dos Übersicht shows: `entries` in the order built above (the list's own first, then
 * the reminders'); `loading` until the list and the reminders have both been read once, so a
 * to-do's panel never reads as gone while its source is still on its way; `failed` when the
 * list could not be read. */
export interface OverviewTodosState {
  entries: TodoEntry[];
  loading: boolean;
  failed: boolean;
}

const NOW: Promise<unknown> = Promise.resolve();

/** `reminders` is the page's (the Nächste Termine card shares it). `after`: the list's reads
 * start once it settles; Übersicht lets its top cards' reads go first on the small container
 * (21 Nov 2026). Without it they start at once. */
export function useOverviewTodos(reminders: Loaded<Reminder[]>, after: Promise<unknown> = NOW): OverviewTodosState {
  const [refresh, setRefresh] = useState(0);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- refresh forces a reload
  const load = useCallback(() => after.then(loadTodos), [refresh, after]);
  const data = useLoad(load);
  const reloadReminders = reminders.reload;
  const changed = useCallback(() => {
    setRefresh((n) => n + 1);
    reloadReminders();
  }, [reloadReminders]);
  const entries = data.data ? buildEntries(data.data, reminders.data ?? [], changed) : [];
  const remindersPending = reminders.data === undefined && reminders.error == null;
  return {
    entries,
    loading: (data.data === undefined && data.error == null) || remindersPending,
    failed: data.data === undefined && data.error != null,
  };
}
