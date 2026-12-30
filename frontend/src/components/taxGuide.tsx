"use client";

// Steuern as one guided path of five steps (phase 10 §7.6, D290, mockup 22b). GET
// /tax/{year}/guide (rules/tax_guide.py) decides every step's state, „Jetzt dran“, the points
// and the Belege; this screen formats them and reuses the existing to-do actions (todos.tsx),
// input sections (taxInputs.tsx) and export cards (tax.tsx, anlageN.tsx). No figure is computed
// here: the results and the estimate are the forms' own, copied by the server.
//
// URLs (taxYear.tsx): /tax/<year> the start page; ?schritt=immobilie&immobilie=<id> the
// property's tax inputs; ?schritt=belege the year's Belege; ?schritt=pruefen „Prüfen und
// abgeben“, each point opening alone in the detail panel (#d-punkt-<key>). Eure Angaben stays
// ?tab=angaben and the Jahresfragen /tax/<year>/fragen.
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useId, useMemo, useState, type MouseEvent, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import { ApiError, ruleCodeText } from "@/api/errors";
import type { components } from "@/api/types";
import type { AllocationFact, AnlageVDraft, DocumentChecklistItem, Owner, Property } from "@/api/schemas";
import { ChecklistTab } from "@/app/(app)/properties/[id]/ChecklistTab";
import { formatter, translate, useFormat, useT } from "@/i18n";
import { getLocale } from "@/i18n/locale";
import { taxGuide as messages } from "@/i18n/taxGuide";
import { taxDraft } from "@/i18n/taxDraft";
import { angaben as angabenText } from "@/i18n/angaben";
import { todosText } from "@/i18n/todos";
import { common } from "@/i18n/common";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { deductions as deductionsText } from "@/i18n/deductions";
import { Icon } from "@/lib/icons";

import { DeductionsOpenLink } from "./deductions";
import { ElsterCard } from "./elster";
import { DetailLayout, DetailPanel, useDetail } from "./DetailPanel";
import { detailHref, openDetail, replaceWithDetail } from "@/lib/detailHash";
import { Calc, Card, CardHead, Chip, Count, PanelBody, PanelHead, TodoRow } from "./kit";
import { FoldList, TaxRow, TaxRows } from "./taxRows";
import { ReadUpload } from "./documents";
import { QuestionnaireFlow } from "./questionnaire";
import { decimalInput, toMoneyString } from "./input";
import { HOUSEHOLD_SERVICE_CLASS, REPLACEMENT_BENEFIT, WARNING_TEXT } from "./labels";
import { NoPayButton, noPayHint } from "./noPay";
import { useReturnInputsSync } from "./returnInputsSync";
import { HandOverCard } from "./tax";
import {
  GrundsteuerSection,
  MovableAssetSection,
  PRICE_RENOVATION_ANCHOR,
  PriceRenovationSection,
  type TaxInput,
  UsefulLifeSection,
} from "./taxInputs";
import {
  checklistAction,
  checklistEntry,
  type GuideContext,
  noteEntry,
  requirementGuide,
  type TodoEntry,
  TodoList,
  warningEntry,
} from "./todos";
import {
  guidePointKey,
  type GuideStepParam,
  POINT_DETAIL_KIND,
  propertyAnchorHref,
  payInputsHref,
  taxFormHref,
  taxGuideHref,
  taxStepHref,
} from "./taxYear";
import { ActionDialog, Loading } from "./ui";
import { useLoad, type Loaded } from "./useLoad";

import "./tax.css";
import "./taxGuide.css";
import { ResultCard, TaxOverview } from "./taxOverview";
import { areaHref } from "./propertyAreas";
import { rememberOrigin } from "@/lib/backTrail";

type TaxGuide = components["schemas"]["TaxGuide"];
type LimitStatus = components["schemas"]["LimitStatus"];
type GuideStep = components["schemas"]["GuideStep"];
type GuidePoint = components["schemas"]["GuidePoint"];
type GuideDocument = components["schemas"]["GuideDocument"];
type GuideFormResult = components["schemas"]["GuideFormResult"];
type BookedProposal = components["schemas"]["BookedProposal"];
type ReturnInputCreate = components["schemas"]["ReturnInputCreate"];
export type TaxGuideText = ReturnType<typeof translate<typeof messages.de>>;
type T = ReturnType<typeof translate<typeof messages.de>>;

const loadProperties = () => ok(api.GET("/api/properties"));
const loadOwners = () => ok(api.GET("/api/owners"));

export function useGuide(year: number): Loaded<TaxGuide> {
  const load = useCallback(() => ok(api.GET("/api/tax/{tax_year}/guide", { params: { path: { tax_year: year } } })), [year]);
  return useLoad(load);
}

/** What the to-do actions of one property need: its draft (null without a rule set) and the
 * payments the draft cites, by allocation id. */
interface PropertyContext {
  draft: AnlageVDraft | null;
  payments: Map<string, AllocationFact>;
}

async function loadPropertyContext(propertyId: string, year: number): Promise<PropertyContext> {
  const draft = await ok(
    api.GET("/api/properties/{property_id}/anlage-v", {
      params: { path: { property_id: propertyId }, query: { tax_year: year } },
    }),
  ).catch(() => null);
  if (!draft) return { draft: null, payments: new Map() };
  const rows = await ok(
    api.GET("/api/properties/{property_id}/anlage-v/sources", {
      params: { path: { property_id: propertyId }, query: { tax_year: year } },
    }),
  ).catch(() => []);
  return { draft, payments: new Map(rows.map((row) => [row.allocation_id, row])) };
}

/** The contexts of the given properties, keyed by id. */
function usePropertyContexts(year: number, propertyIds: readonly string[]): Loaded<Map<string, PropertyContext>> {
  const key = propertyIds.join(",");
  const load = useCallback(async () => {
    const ids = key ? key.split(",") : [];
    const loaded = await Promise.all(ids.map((id) => loadPropertyContext(id, year)));
    return new Map(ids.map((id, index) => [id, loaded[index] as PropertyContext]));
  }, [key, year]);
  return useLoad(load);
}

function propertyLabel(properties: readonly Property[], id: string | null | undefined, t: T): string {
  return properties.find((p) => p.id === id)?.label ?? t.unknownProperty;
}

function ownerName(owners: readonly Owner[], id: string | null | undefined): string {
  return owners.find((o) => o.id === id)?.full_name ?? "";
}

// --- the screen ----------------------------------------------------------------------------

export function TaxGuideScreen({
  year,
  step,
  propertyParam,
}: {
  year: number;
  step: GuideStepParam | null;
  propertyParam: string | null;
}) {
  const guide = useGuide(year);
  const properties = useLoad(loadProperties);
  const owners = useLoad(loadOwners);
  return (
    <Loading state={guide}>
      {(data) => {
        const ps = properties.data ?? [];
        const os = owners.data ?? [];
        const onChanged = guide.reload;
        // A step's page (D545): its head, then its sections as cards in one column.
        if (step === "immobilie") {
          return (
            <div className="tax-k-steppage">
              <PropertyStep guide={data} properties={ps} propertyParam={propertyParam} onChanged={onChanged} />
            </div>
          );
        }
        if (step === "belege") {
          return (
            <div className="tax-k-steppage">
              <DocumentsStep guide={data} properties={ps} owners={os} onChanged={onChanged} />
            </div>
          );
        }
        if (step === "pruefen") {
          return (
            <div className="tax-k-steppage">
              <ReviewStep guide={data} properties={ps} owners={os} onChanged={onChanged} />
            </div>
          );
        }
        return <StartPage guide={data} properties={ps} owners={os} />;
      }}
    </Loading>
  );
}

// --- the start page --------------------------------------------------------------------------

interface StepView {
  title: string;
  sub: string;
  href: string;
}

function stepView(step: GuideStep, year: number, properties: readonly Property[], t: T): StepView {
  switch (step.kind) {
    case "angaben":
      return {
        title: t.stepAngaben,
        sub: t.stepAngabenSub,
        href: taxFormHref("angaben", { year, propertyId: null, ownerId: null }),
      };
    case "property":
      return {
        title: t.stepProperty(propertyLabel(properties, step.property_id, t)),
        sub: t.stepPropertySub,
        href: taxStepHref(year, "immobilie", step.property_id ?? null),
      };
    case "documents":
      return {
        title: t.stepBelege,
        sub: step.total ? t.stepBelegeSub(step.done ?? 0, step.total) : t.stepBelegeNone,
        href: taxStepHref(year, "belege"),
      };
    default:
      return { title: t.stepReview, sub: t.stepReviewSub, href: taxStepHref(year, "pruefen") };
  }
}

function StepState({ step }: { step: GuideStep }) {
  const t = useT(messages);
  const f = useFormat();
  if (step.state === "done") {
    return <span className="badge">{step.kind === "review" ? t.stateReady : t.stateDone}</span>;
  }
  if (step.state === "waiting") {
    // Without a month: the review step while another step is not done yet („noch nicht“).
    return <span className="badge badge-muted">{step.waiting_from ? t.stateWaiting(f.month(step.waiting_from)) : t.stateNotYet}</span>;
  }
  return <span className="badge badge-warn">{t.stateOpen(step.open)}</span>;
}


/** Why the year cannot be finished, when a source could not be read (`unavailable`): the
 *  rules for the year are missing (tax.no_rule_set), or some other part refused. */
function unavailableText(guide: TaxGuide, t: T): string | null {
  const codes = guide.unavailable ?? [];
  if (codes.length === 0) return null;
  return codes.some((c) => c.endsWith(":tax.no_rule_set")) ? t.nowUnavailable(guide.tax_year) : t.nowUnavailableOther(guide.tax_year);
}

/** Überblick (phase 10 §7.39, D542; mockup 35e frame 1): the cards of `taxOverview.tsx`, with
 * the „Jetzt dran“ sentence and button worded here as before. */
function StartPage({ guide, properties, owners }: { guide: TaxGuide; properties: readonly Property[]; owners: readonly Owner[] }) {
  const t = useT(messages);
  const f = useFormat();
  const year = guide.tax_year;
  const next = guide.next_step != null ? guide.steps[guide.next_step] : null;
  const nextView = next ? stepView(next, year, properties, t) : null;
  let now: string;
  if (guide.ready) now = t.nowReady;
  else if (next?.kind === "documents") now = t.nowBelege(next.open);
  else if (next) now = t.nowOpen(next.open);
  // Nothing to do now, yet the year cannot be computed: say so instead of „Alles ist geklärt“.
  else now = unavailableText(guide, t) ?? t.nowWaiting(guide.waiting_from ? f.month(guide.waiting_from) : "…");
  if ((guide.unavailable ?? []).length > 0 && next) now = `${now} ${t.unavailable}`;
  return (
    <TaxOverview
      guide={guide}
      properties={properties}
      owners={owners}
      now={{ text: now, button: nextView ? { label: `${t.nowOpenStep}: ${nextView.title}`, href: nextView.href } : null }}
    />
  );
}

// --- one step's frame -------------------------------------------------------------------------

/** `listed`: the points the page lists, when it lists more than the step's own (Prüfen und
 * abgeben lists every point, so its badge counts the same list). */
function StepHead({
  guide,
  kind,
  propertyId,
  title,
  listed,
}: {
  guide: TaxGuide;
  kind: GuideStep["kind"];
  propertyId?: string | null;
  title: string;
  listed?: number;
}) {
  const t = useT(messages);
  const index = guide.steps.findIndex((s) => s.kind === kind && (kind !== "property" || s.property_id === propertyId));
  const step = index >= 0 ? guide.steps[index] : null;
  return (
    <div className="tax-k-head tax-k-stephead">
      <Link href={taxGuideHref(guide.tax_year)} className="tax-k-back">
        {t.back}
      </Link>
      <p className="tax-k-year">{index >= 0 ? t.stepNumber(index + 1, guide.steps.length) : null}</p>
      <div className="tax-k-steptitle">
        <h1>{title}</h1>
        {listed ? <span className="badge badge-warn">{t.stateOpen(listed)}</span> : step ? <StepState step={step} /> : null}
      </div>
    </div>
  );
}

// --- points as to-do entries ------------------------------------------------------------------

interface PointScope {
  year: number;
  properties: readonly Property[];
  owners: readonly Owner[];
  contexts: Map<string, PropertyContext> | undefined;
  /** Every checklist item the guide holds for a property (a deposit split names the tenancies by them). */
  items: (propertyId: string) => DocumentChecklistItem[];
  onChanged: () => void;
}

function pointKey(point: GuidePoint): string {
  return guidePointKey({
    code: point.code,
    property_id: point.property_id,
    owner_id: point.owner_id,
    item_scope_id: point.item?.scope.id,
    // A proposal is named by its payments (digested, so no payee lands in the URL) and its
    // amount: a row that covers part of it gives a new point, and a fresh card.
    params: point.proposal
      ? { group: point.proposal.group, difference: point.proposal.difference }
      : point.refused
        ? { refused: point.refused }
        : point.warning?.params,
    refs: point.proposal ? point.proposal.allocation_ids.map((id) => ({ kind: "allocation", id })) : point.warning?.refs,
  });
}

function pointContext(point: GuidePoint, scope: PointScope, t: T): string | undefined {
  if (point.property_id) return propertyLabel(scope.properties, point.property_id, t);
  if (point.owner_id) return ownerName(scope.owners, point.owner_id) || undefined;
  return undefined;
}

/** One point as a to-do entry, with the action todos.tsx gives its code. */
function pointEntry(point: GuidePoint, scope: PointScope, t: T): TodoEntry | null {
  const key = pointKey(point);
  const context = pointContext(point, scope, t);
  if (point.code === "anlage_n.no_pay" && point.owner_id) {
    const n = translate(todosText);
    return {
      key,
      title: n.noPayTitle(scope.year),
      text: n.noPayText + noPayHint(),
      action: (
        <>
          <ReadUpload label={n.uploadPayslip} onUploaded={scope.onChanged} />
          <Link href={payInputsHref(scope.year, point.owner_id)}>{n.typeGrossPay}</Link>
          <NoPayButton ownerId={point.owner_id} year={scope.year} onDone={scope.onChanged} />
        </>
      ),
      context,
    };
  }
  if (point.code === "anlage_n.benefit_letter" && point.owner_id) {
    // Announced in the Jahresfragen, not typed yet (the estimate's `benefit_letter`): the
    // Lohnersatzleistungen form of Eure Angaben, as the Gesamt card's „Es fehlt noch“ links it.
    return {
      key,
      title: t.benefitLetterTitle,
      text: t.benefitLetterText,
      action: (
        <Link href={`${taxFormHref("angaben", { year: scope.year, propertyId: null, ownerId: point.owner_id })}#eingabe-replacement_income`}>
          {t.benefitLetterAction}
        </Link>
      ),
      context,
    };
  }
  if (point.proposal) return proposalEntry(point.proposal, key, scope, t, context);
  if (point.code === "deduction.candidates_open" && point.count) {
    // Phase 11 step 4 (§12): the open deduction candidates of one group; the panel
    // „Absetzbares“ opens on top (never blocking).
    const d = translate(deductionsText);
    return {
      key,
      title: d.pointTitle(d.group(point.deduction_group ?? ""), point.count),
      text: d.pointText,
      action: <DeductionsOpenLink year={scope.year}>{d.inboxOpen}</DeductionsOpenLink>,
      context,
    };
  }
  if (point.code === "return_input.refused") {
    // An input the rules refuse (rules/tax_guide.py REFUSAL_CODES): the rule's own sentence,
    // and the tab where the input is changed.
    return {
      key,
      title: (point.refused ? ruleCodeText(point.refused) : null) ?? t.refusedTitle,
      text: t.refusedText,
      action: (
        <Link href={taxFormHref("angaben", { year: scope.year, propertyId: null, ownerId: point.owner_id ?? null })}>{t.refusedAction}</Link>
      ),
      context,
    };
  }
  const property = point.property_id ? scope.contexts?.get(point.property_id) : undefined;
  if (point.warning) {
    const ctx: GuideContext = {
      year: scope.year,
      propertyId: point.property_id ?? undefined,
      ownerId: point.owner_id ?? undefined,
      draft: property?.draft ?? undefined,
      payments: property?.payments,
    };
    // A note of a form that carries an action is listed with it (rules/tax_guide.py NOTE_STEP).
    const entry = point.note
      ? noteEntry(point.warning, ctx, key, scope.onChanged, context)
      : warningEntry(point.warning, ctx, key, scope.onChanged, context);
    return (
      entry ?? {
        key,
        title: WARNING_TEXT[point.warning.code](point.warning.params ?? {}),
        text: null,
        action: null,
        context,
      }
    );
  }
  if (point.item && point.property_id) {
    const checklistCtx = {
      propertyId: point.property_id,
      payments: property?.payments,
      items: scope.items(point.property_id),
      onChanged: scope.onChanged,
    };
    // The server counts this point, so it is never dropped: an item todos.tsx lists no to-do for
    // keeps its requirement's title and action.
    return (
      checklistEntry(point.item, scope.year, checklistCtx, context) ?? {
        key,
        title: requirementGuide(point.item.code).title(point.item, scope.year),
        text: requirementGuide(point.item.code).hint,
        action: checklistAction(point.item, checklistCtx),
        context,
      }
    );
  }
  return null;
}

// --- bookings that propose a tax input (phase 10 §7.8 (a), D293) ----------------------------

/** A proposal as a card: what it is and the amount, its explanation behind „Warum?“, and the
 * buttons. Nothing counts before „Übernehmen“ (principle 3), which posts the server's payload
 * with the fields the bookings cannot say. */
/** A booked proposal's card title and line (phase 10 D293); Eure Angaben's walk-through uses them
 * too (components/angaben.tsx). */
export function proposalTexts(proposal: BookedProposal, t: T): [string, string] {
  const amount = formatter(getLocale()).money(proposal.difference);
  const payee = proposal.payee_name ?? proposal.payee ?? null;
  return proposal.group === "benefit"
      ? [t.proposalBenefit(amount), t.proposalBenefitText]
      : proposal.group === "donation"
        ? [t.proposalDonation(payee, amount), t.proposalDonationText]
        : proposal.group === "childcare"
          ? [t.proposalChildcare(payee, amount), t.proposalChildcareText]
          : [t.proposalServices(payee, amount), t.proposalServicesText];
}

function proposalEntry(proposal: BookedProposal, key: string, scope: PointScope, t: T, context: string | undefined): TodoEntry {
  const [title, text] = proposalTexts(proposal, t);
  return {
    key,
    title,
    text,
    // Keyed by the point, so the „taken“ state never passes to the proposal that moves into its
    // place.
    action: <ProposalAction key={key} proposal={proposal} owners={scope.owners} onChanged={scope.onChanged} />,
    context,
  };
}

/** The benefits a booking can be: Kurzarbeitergeld is on the wage certificate and never
 * proposed from the account (phase 6 D159 amended (8)). */
const BOOKED_BENEFITS = (Object.keys(REPLACEMENT_BENEFIT) as (keyof typeof REPLACEMENT_BENEFIT)[]).filter(
  (b) => b !== "kurzarbeitergeld",
);
/** The 409 constraint of a row taken from a card the guide no longer shows (D293 review). */
export const PROPOSAL_STALE = "return_input.proposal_stale";
const SERVICE_CLASSES = Object.keys(HOUSEHOLD_SERVICE_CLASS) as (keyof typeof HOUSEHOLD_SERVICE_CLASS)[];

export function ProposalAction({ proposal, owners, onChanged }: { proposal: BookedProposal; owners: readonly Owner[]; onChanged: () => void }) {
  const t = useT(messages);
  // Once saved, „Übernehmen“ stays off until the guide has reloaded without this proposal: the
  // server takes a second identical row for these kinds, which would count the sum twice.
  const [taken, setTaken] = useState(false);
  return (
    <>
      <ActionDialog label={taken ? t.saved : t.take} title={t.takeTitle} buttonClass="" disabled={taken}>
        {(close) => (
          <ProposalForm
            proposal={proposal}
            owners={owners}
            onDone={() => {
              setTaken(true);
              close();
              onChanged();
            }}
            onStale={() => {
              // The card was out of date (taken already, or the bookings changed): the server
              // wrote nothing, so reload the guide and show the proposals as they are now.
              close();
              onChanged();
            }}
            onCancel={close}
          />
        )}
      </ActionDialog>
      <PaymentsDialog proposal={proposal} />
      {proposal.receipt_needed ? <ReadUpload label={t.uploadReceipt} onUploaded={onChanged} /> : null}
      {proposal.group === "household_services" ? <ReadUpload label={t.uploadInvoice} onUploaded={onChanged} /> : null}
    </>
  );
}

/** „Zahlungen ansehen“: the payments the proposal sums, by date, payee and amount (never the
 * purpose text, which the server does not send). */
export function PaymentsDialog({ proposal }: { proposal: BookedProposal }) {
  const t = useT(messages);
  const f = useFormat();
  const lines = proposal.lines ?? [];
  if (lines.length === 0) return null;
  return (
    <ActionDialog label={t.showPayments(lines.length)} title={t.paymentsTitle} buttonClass="link">
      {() => (
        <ul className="tax-guide-payments">
          {lines.map((line) => (
            <li key={line.allocation_id} className="row">
              <span>{f.date(line.booking_date)}</span>
              <span>{line.payee_name ?? line.payee ?? t.noPayee}</span>
              <span className="spacer" />
              <span>{f.money(line.amount)}</span>
            </li>
          ))}
        </ul>
      )}
    </ActionDialog>
  );
}

export function ProposalForm({
  proposal,
  owners,
  onDone,
  onStale,
  onCancel,
  submitLabel,
  cancelLabel,
}: {
  proposal: BookedProposal;
  owners: readonly Owner[];
  onDone: () => void;
  onStale: () => void;
  onCancel: () => void;
  /** Eure Angaben's question card says „Ja, übernehmen“ and „Anders eintragen“ (22c frame 3). */
  submitLabel?: string;
  cancelLabel?: string;
}) {
  const t = useT(messages);
  const f = useFormat();
  const ids = useId();
  const needs = new Set(proposal.needs ?? []);
  const services = proposal.group === "household_services";
  // §35a: the bank line is the whole invoice, so the labour share starts empty and is typed from
  // the invoice; every other group starts at the booked amount, which the person may change.
  const [amount, setAmount] = useState(services ? "" : decimalInput(proposal.difference));
  const [owner, setOwner] = useState(proposal.owner_id ?? "");
  const [benefit, setBenefit] = useState(proposal.benefit ?? "");
  // Kita (22c frame 7): the one child is pre-selected; with several the person picks.
  const [child, setChild] = useState(proposal.child_choices?.length === 1 ? (proposal.child_choices[0]?.id ?? "") : "");
  const [serviceClass, setServiceClass] = useState("");
  const [recipient, setRecipient] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setProblem(null);
    setError(null);
    const parsed = toMoneyString(amount);
    if (!parsed.ok) {
      setProblem(parsed.message);
      return;
    }
    if (
      (needs.has("owner") && !owner) ||
      (needs.has("benefit") && !benefit) ||
      (needs.has("child") && !child) ||
      (needs.has("service_class") && !serviceClass) ||
      (needs.has("recipient") && !recipient.trim())
    ) {
      setProblem(t.missingField);
      return;
    }
    const payload = proposal.payload as { value?: Record<string, unknown> } & Record<string, unknown>;
    const value: Record<string, unknown> = { ...(payload.value ?? {}) };
    if (services) value.labour_cost = parsed.value;
    else value.amount = parsed.value;
    if (needs.has("benefit")) value.benefit = benefit;
    if (needs.has("child")) value.child_id = child;
    if (needs.has("service_class")) value.service_class = serviceClass;
    if (needs.has("recipient")) value.recipient_label = recipient.trim();
    // What the card showed: the server refuses the row (409) unless the proposal still matches.
    const from_proposal = {
      group: proposal.group,
      allocation_ids: proposal.allocation_ids,
      difference: proposal.difference,
    };
    const body = {
      ...payload,
      value,
      from_proposal,
      ...(needs.has("owner") ? { owner_id: owner } : {}),
    } as unknown as ReturnInputCreate;
    // Off while the request runs; the card's button stays off after it (ProposalAction).
    setBusy(true);
    try {
      await ok(api.POST("/api/return-inputs", { body }));
      onDone();
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409 && caught.body?.constraint === PROPOSAL_STALE) {
        onStale();
        return;
      }
      setError(caught);
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={(event) => void submit(event)}>
      {needs.has("owner") ? (
        <label htmlFor={`${ids}-owner`}>
          {t.ownerAsk}
          <select id={`${ids}-owner`} value={owner} onChange={(event) => setOwner(event.target.value)}>
            <option value="">{t.pick}</option>
            {owners.map((o) => (
              <option key={o.id} value={o.id}>
                {o.full_name}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {needs.has("benefit") ? (
        <label htmlFor={`${ids}-benefit`}>
          {t.benefitAsk}
          <select id={`${ids}-benefit`} value={benefit} onChange={(event) => setBenefit(event.target.value)}>
            <option value="">{t.pick}</option>
            {BOOKED_BENEFITS.map((b) => (
              <option key={b} value={b}>
                {REPLACEMENT_BENEFIT[b]}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {needs.has("child") ? (
        <label htmlFor={`${ids}-child`}>
          {t.childAsk}
          <select id={`${ids}-child`} value={child} onChange={(event) => setChild(event.target.value)}>
            <option value="">{t.pick}</option>
            {(proposal.child_choices ?? []).map((c, index) => (
              <option key={c.id} value={c.id}>
                {t.childOption(index + 1, f.month(c.born_on.slice(0, 7)))}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {needs.has("service_class") ? (
        <label htmlFor={`${ids}-class`}>
          {t.serviceClassAsk}
          <select id={`${ids}-class`} value={serviceClass} onChange={(event) => setServiceClass(event.target.value)}>
            <option value="">{t.pick}</option>
            {SERVICE_CLASSES.map((c) => (
              <option key={c} value={c}>
                {HOUSEHOLD_SERVICE_CLASS[c]}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {needs.has("recipient") ? (
        <label htmlFor={`${ids}-recipient`}>
          {t.recipientAsk}
          <input id={`${ids}-recipient`} value={recipient} maxLength={120} onChange={(event) => setRecipient(event.target.value)} />
        </label>
      ) : null}
      <label htmlFor={`${ids}-amount`}>
        {services ? t.labourCost : t.amount}
        <input id={`${ids}-amount`} inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} />
      </label>
      {services ? <p className="muted">{t.billSum(f.money(proposal.difference))}</p> : null}
      {proposal.group === "childcare" ? <p className="muted">{t.childcareHint}</p> : null}
      {problem ? (
        <p className="notice notice-error" role="alert">
          {problem}
        </p>
      ) : null}
      <ErrorNotice error={error} />
      <div className="row">
        <button type="submit" disabled={busy}>
          {busy ? t.saving : (submitLabel ?? t.take)}
        </button>
        <button type="button" className="secondary" onClick={onCancel}>
          {cancelLabel ?? t.cancel}
        </button>
      </div>
    </form>
  );
}

/** The ids of the properties whose draft the shown points or Belege need (their to-do actions
 * read the draft and its payments), so a step drafts no property it does not show. */
function propertyIdsOf(points: readonly GuidePoint[], documents: readonly GuideDocument[] = []): string[] {
  const ids = new Set<string>();
  for (const p of points) if (p.property_id) ids.add(p.property_id);
  for (const d of documents) if (d.property_id) ids.add(d.property_id);
  return [...ids].sort();
}

function usePointScope(
  guide: TaxGuide,
  properties: readonly Property[],
  owners: readonly Owner[],
  onChanged: () => void,
  propertyIds: readonly string[],
) {
  const idKey = propertyIds.join(",");
  const ids = useMemo(() => (idKey ? idKey.split(",") : []), [idKey]);
  const contexts = usePropertyContexts(guide.tax_year, ids);
  const reloadContexts = contexts.reload;
  const changed = useCallback(() => {
    reloadContexts();
    onChanged();
  }, [reloadContexts, onChanged]);
  const scope: PointScope = {
    year: guide.tax_year,
    properties,
    owners,
    contexts: contexts.data,
    items: (propertyId) => [
      ...(guide.documents ?? []).filter((d) => d.property_id === propertyId && d.item).map((d) => d.item as DocumentChecklistItem),
      ...(guide.points ?? []).filter((p) => p.property_id === propertyId && p.item).map((p) => p.item as DocumentChecklistItem),
    ],
    onChanged: changed,
  };
  return { scope, contexts };
}

/** A step's own points as „Was noch fehlt“ (Eure Angaben and Immobilie), as drawn in frame 8 and
 * on Übersicht's „Jetzt dran“ (§7.44 (a)): a kit card, each point one row (its title, its
 * property or owner under it, its button) whose „›“ opens the point's own panel on Prüfen und
 * abgeben (frame 16), where its explanation lives; the first five rows, the rest under „Alle N
 * Punkte ▾“. No „Warum?“ fold inside the row. */
function StepPoints({
  entries,
  empty,
  loading,
  titleId,
  year,
}: {
  entries: TodoEntry[];
  empty: string;
  loading: boolean;
  titleId: string;
  year: number;
}) {
  const t = useT(messages);
  const n = useT(todosText);
  const c = useT(common);
  return (
    <Card variant="top" tone="warn" label={n.stillMissing}>
      <CardHead>
        <span id={titleId}>{n.stillMissing}</span> {entries.length > 0 ? <Count>{entries.length}</Count> : null}
      </CardHead>
      {entries.length === 0 ? (
        <p className="k-oneline">{loading ? c.loading : empty}</p>
      ) : (
        <FoldList
          todos
          items={entries.map((entry) => (
            <TodoRow
              key={entry.key}
              link={{ href: `${taxStepHref(year, "pruefen")}${detailHref(POINT_DETAIL_KIND, entry.key)}` }}
              title={entry.title}
              sub={entry.context}
              action={entry.action}
            />
          ))}
          more={(count) => t.allPoints(count)}
          fewer={t.fewerInputs}
        />
      )}
    </Card>
  );
}

/** The points of Eure Angaben (phase 10 D290), at the top of Steuern › Eure Angaben. */
/** The points of the Eure Angaben step: all of them, one topic's (`topic`), or with
 * `topic: null` those no topic holds (the topic list shows them below the topics). */
/** The Angaben step's points of one topic (undefined: all; null: those of no topic), as „Was noch
 * fehlt“ lists them; the topic's question summary names their count (Luis, 10 Dec 2026). */
export function angabenTopicPoints(guide: TaxGuide, topic?: string | null): GuidePoint[] {
  return (guide.points ?? []).filter(
    (p) => p.step === "angaben" && (topic === undefined || (topic === null ? !p.topic : p.topic === topic)),
  );
}

export function AngabenPoints({ year, topic }: { year: number; topic?: string | null }) {
  const t = useT(messages);
  const guide = useGuide(year);
  const properties = useLoad(loadProperties);
  const owners = useLoad(loadOwners);
  // A proposal taken over here adds a row to the blocks below, and a row typed there ends a
  // proposal here (components/returnInputsSync.ts).
  const changed = useReturnInputsSync(guide.reload);
  const data = guide.data;
  if (!data) return null;
  return (
    <AngabenPointList
      guide={data}
      properties={properties.data ?? []}
      owners={owners.data ?? []}
      onChanged={changed}
      empty={t.pointsNone}
      topic={topic}
    />
  );
}

function AngabenPointList({
  guide,
  properties,
  owners,
  onChanged,
  empty,
  topic,
}: {
  guide: TaxGuide;
  properties: readonly Property[];
  owners: readonly Owner[];
  onChanged: () => void;
  empty: string;
  /** Only the points of one topic of Eure Angaben (phase 10 D294, GuidePoint.topic); null for
   * the points of no topic. */
  topic?: string | null;
}) {
  const points = angabenTopicPoints(guide, topic);
  const { scope } = usePointScope(guide, properties, owners, onChanged, propertyIdsOf(points));
  const t = useT(messages);
  const entries = points
    .map((p) => pointEntry(p, scope, t))
    .filter((e): e is TodoEntry => e !== null);
  if (entries.length === 0) return null;
  return <StepPoints titleId="tax-angaben-points" entries={entries} empty={empty} loading={false} year={guide.tax_year} />;
}

// --- the Immobilie step ----------------------------------------------------------------------

function liveRows(rows: readonly TaxInput[]): TaxInput[] {
  const superseded = new Set(rows.map((r) => r.supersedes_id).filter(Boolean));
  return rows.filter((r) => !superseded.has(r.id) && !r.withdrawn);
}

/** Opens the `<details>` the URL's hash names: on arrival, on a hash change, and on a click of a
 * same-page `#…` link (a Next `<Link>` moves the hash by pushState, which fires no hashchange). */
export function useOpenAnchor() {
  useEffect(() => {
    function openId(id: string) {
      if (!id || id.startsWith("d-")) return;
      const target = document.getElementById(id);
      if (target instanceof HTMLDetailsElement) {
        target.open = true;
        target.scrollIntoView({ block: "start" });
      }
    }
    function fromHash() {
      openId(window.location.hash.slice(1));
    }
    function onClick(event: globalThis.MouseEvent) {
      const anchor = (event.target as Element | null)?.closest?.("a");
      const href = anchor?.getAttribute("href");
      if (href && href.startsWith("#")) openId(decodeURIComponent(href.slice(1)));
    }
    fromHash();
    window.addEventListener("hashchange", fromHash);
    document.addEventListener("click", onClick, true);
    return () => {
      window.removeEventListener("hashchange", fromHash);
      document.removeEventListener("click", onClick, true);
    };
  }, []);
}

/** The point code of a missing comparable rent (rules/tax_guide.py), whose gap sits in its own card. */
const MARKET_RENT_CODE = "reduced_rent.no_market_rent";

/** The Immobilie step's input panels (frames 8, 10, 11, 12): `#d-<kind>-<property id>`. */
const INPUT_PANELS = {
  usefulLife: "nutzung",
  movable: "kueche",
  renovation: "renovierung",
  grundsteuer: "grundsteuer",
  repairs: "reparaturen",
} as const;

/** The anchors these inputs had while they were inline forms (`<details id=…>`; to-dos,
 * reminders, bookmarks and the point panel still link them, D553): each opens its panel. */
const ANCHOR_PANEL: Readonly<Record<string, string>> = {
  "tax-useful-life": INPUT_PANELS.usefulLife,
  "tax-movable-asset": INPUT_PANELS.movable,
  "tax-grundsteuer": INPUT_PANELS.grundsteuer,
  [PRICE_RENOVATION_ANCHOR]: INPUT_PANELS.renovation,
};

function panelOfAnchor(hash: string): string | null {
  const id = decodeURIComponent(hash.replace(/^#/, ""));
  if (id in ANCHOR_PANEL) return ANCHOR_PANEL[id] ?? null;
  return id.startsWith(`${PRICE_RENOVATION_ANCHOR}-`) ? INPUT_PANELS.renovation : null;
}

/** An old anchor on arrival, or a click on a same-page link to one, opens its panel. */
function useAnchorPanels(propertyId: string) {
  useEffect(() => {
    function fromHash() {
      const kind = panelOfAnchor(window.location.hash);
      if (kind) replaceWithDetail(kind, propertyId);
    }
    fromHash();
    function onClick(event: globalThis.MouseEvent) {
      const href = (event.target as Element | null)?.closest?.("a")?.getAttribute("href");
      const target = href && href.startsWith("#") ? panelOfAnchor(href) : null;
      if (!target) return;
      event.preventDefault();
      openDetail(target, propertyId);
    }
    window.addEventListener("hashchange", fromHash);
    document.addEventListener("click", onClick, true);
    return () => {
      window.removeEventListener("hashchange", fromHash);
      document.removeEventListener("click", onClick, true);
    };
  }, [propertyId]);
}

/** One input of the Immobilie step as a panel (frames 10, 11): its form in a card, „Warum?“ as
 * a card under it. */
function InputPanel({
  title,
  eyebrow,
  why,
  onClose,
  children,
}: {
  title: string;
  eyebrow: string;
  why: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const t = useT(messages);
  const n = useT(todosText);
  return (
    <DetailPanel title={title} backLabel={t.limitStep} onClose={onClose}>
      <PanelHead eyebrow={eyebrow} />
      <PanelBody>
        <Card variant="top" tone="cre" className="tax-k-inpanel" label={title}>
          {children}
        </Card>
        <Card variant="top" tone="cfr" label={n.why}>
          <CardHead icon="?">{n.why}</CardHead>
          <p className="k-oneline">{why}</p>
        </Card>
      </PanelBody>
    </DetailPanel>
  );
}

function PropertyStep({
  guide,
  properties,
  propertyParam,
  onChanged,
}: {
  guide: TaxGuide;
  properties: readonly Property[];
  propertyParam: string | null;
  onChanged: () => void;
}) {
  const t = useT(messages);
  const steps = guide.steps.filter((s) => s.kind === "property");
  const propertyId = steps.find((s) => s.property_id === propertyParam)?.property_id ?? propertyParam ?? steps[0]?.property_id ?? null;
  const property = properties.find((p) => p.id === propertyId);
  if (!propertyId) {
    return (
      <div className="stack tax-guide">
        <StepHead guide={guide} kind="property" title={t.stepProperty(t.unknownProperty)} />
        <p className="muted">{t.propertyEmpty}</p>
      </div>
    );
  }
  return (
    <div className="stack tax-guide">
      <StepHead guide={guide} kind="property" propertyId={propertyId} title={t.stepProperty(property?.label ?? t.unknownProperty)} />
      <PropertyStepBody key={propertyId} guide={guide} properties={properties} propertyId={propertyId} property={property} onChanged={onChanged} />
    </div>
  );
}

function PropertyStepBody({
  guide,
  properties,
  propertyId,
  property,
  onChanged,
}: {
  guide: TaxGuide;
  properties: readonly Property[];
  propertyId: string;
  property: Property | undefined;
  onChanged: () => void;
}) {
  const t = useT(messages);
  const a = useT(angabenText);
  const f = useFormat();
  const year = guide.tax_year;
  // ?frage=… (an old /tax/<year>/fragen link to a property question) opens that question.
  const frage = useSearchParams().get("frage");
  // This property's draft (the 15 % limit, the kitchen's purchase year) and its points' actions.
  const { scope, contexts } = usePointScope(guide, properties, [], onChanged, [propertyId]);
  const loadInputs = useCallback(
    () => ok(api.GET("/api/properties/{property_id}/tax-inputs", { params: { path: { property_id: propertyId }, query: {} } })),
    [propertyId],
  );
  const inputs = useLoad(loadInputs);
  const reloadInputs = inputs.reload;
  const scopeChanged = scope.onChanged;
  const changed = useCallback(() => {
    reloadInputs();
    scopeChanged();
  }, [reloadInputs, scopeChanged]);
  useOpenAnchor();

  // Frame 8: what is missing is the first, washed row of the card it belongs to, with its button
  // in the row (no card of its own for it): the comparable rent in its own card, every other
  // point at the top of „Angaben zur Immobilie“.
  const entries = (guide.points ?? [])
    .filter((p) => p.step === "property" && p.property_id === propertyId)
    .map((p) => ({ code: p.code, entry: pointEntry(p, scope, t) }))
    .filter((e): e is { code: string; entry: TodoEntry } => e.entry !== null);
  const missingRow = (entry: TodoEntry) => (
    <TodoRow
      key={`missing-${entry.key}`}
      warn
      link={{ href: `${taxStepHref(year, "pruefen")}${detailHref(POINT_DETAIL_KIND, entry.key)}` }}
      title={entry.title}
      sub={entry.context}
      action={entry.action}
    />
  );
  const rentGap = entries.find((e) => e.code === MARKET_RENT_CODE);
  const otherGaps = entries.filter((e) => e !== rentGap);
  const live = liveRows(inputs.data ?? []);
  const of = (kind: TaxInput["kind"]) => live.filter((r) => r.kind === kind);
  const usefulLife = of("useful_life")[0];
  const movable = of("movable_asset");
  const renovation = of("price_renovation")[0];
  // The repair and renovation elections are answered on the payment (allocations.tsx), so this
  // row counts them and leads to the cost lines; the comparable rent is entered per flat.
  const elections = live.filter(
    (r) => (r.kind === "spread_82b" || r.kind === "renovation_treatment" || r.kind === "exclude_from_15pct") && (r.tax_year == null || r.tax_year <= year),
  );
  const marketRents = of("market_rent");
  const schedules = of("grundsteuer_schedule");
  const schedule = schedules.find((r) => r.tax_year === year) ?? schedules[0];
  const draft = contexts.data?.get(propertyId)?.draft ?? null;
  const limit = draft?.limit_15 ?? null;
  const value = (v: ReactNode) => (inputs.loading && !inputs.data ? "…" : v);
  const limitDetail = useDetail(LIMIT_DETAIL);
  const usefulLifeDetail = useDetail(INPUT_PANELS.usefulLife);
  const movableDetail = useDetail(INPUT_PANELS.movable);
  const renovationDetail = useDetail(INPUT_PANELS.renovation);
  const grundsteuerDetail = useDetail(INPUT_PANELS.grundsteuer);
  const repairsDetail = useDetail(INPUT_PANELS.repairs);
  useAnchorPanels(propertyId);
  const label = propertyLabel(properties, propertyId, t);
  const eyebrow = `${label} · ${t.limitStep}`;
  const usefulLifeValue = usefulLife && "years" in usefulLife.value ? t.usefulLifeYears(String(usefulLife.value.years)) : t.usefulLifeStatutory;
  const movableValue =
    movable.length > 0
      ? movable.map((r) => ("amount" in r.value && "useful_life_years" in r.value ? f.money(r.value.amount) : "")).join(", ")
      : t.none;
  const renovationValue = renovation && "amount_net" in renovation.value ? f.money(renovation.value.amount) : t.noneClaimed;
  const grundsteuerValue = schedule && "annual_amount" in schedule.value ? f.money(schedule.value.annual_amount) : null;
  // Frames 10–12: one panel at a time, each holding its input's own form.
  let panel: ReactNode = null;
  if (limitDetail.id === propertyId) {
    panel = <LimitPanel limit={limit} label={label} onClose={limitDetail.close} />;
  } else if (usefulLifeDetail.id === propertyId) {
    panel = (
      <InputPanel title={t.rowUsefulLife} eyebrow={eyebrow} why={t.usefulLifeWhy} onClose={usefulLifeDetail.close}>
        <UsefulLifeSection propertyId={propertyId} defaultYear={year} onChanged={changed} />
      </InputPanel>
    );
  } else if (movableDetail.id === propertyId) {
    panel = (
      <InputPanel title={t.rowMovableAsset} eyebrow={eyebrow} why={t.movableAssetWhy} onClose={movableDetail.close}>
        <MovableAssetSection propertyId={propertyId} purchaseYear={draft?.header.transfer_date ? Number(draft.header.transfer_date.slice(0, 4)) : year} onChanged={changed} />
      </InputPanel>
    );
  } else if (renovationDetail.id === propertyId) {
    panel = (
      <InputPanel title={t.rowPriceRenovation} eyebrow={eyebrow} why={t.priceRenovationWhy} onClose={renovationDetail.close}>
        <PriceRenovationSection
          propertyId={propertyId}
          title={t.rowPriceRenovation}
          anchor={`${PRICE_RENOVATION_ANCHOR}-${propertyId}`}
          onChanged={changed}
        />
      </InputPanel>
    );
  } else if (grundsteuerDetail.id === propertyId) {
    panel = (
      <InputPanel title={t.rowGrundsteuer} eyebrow={eyebrow} why={t.grundsteuerWhy} onClose={grundsteuerDetail.close}>
        <GrundsteuerSection propertyId={propertyId} defaultYear={year} />
      </InputPanel>
    );
  } else if (repairsDetail.id === propertyId) {
    panel = (
      <RepairsPanel
        limit={limit}
        elections={elections.length}
        eyebrow={eyebrow}
        costsHref={taxFormHref("v", { year, propertyId, ownerId: null })}
        onClose={repairsDetail.close}
      />
    );
  }
  // Frame 8: every input one row with its value; a missing one first, washed, with „Eintragen“.
  const rows: { key: string; missing: boolean; row: ReactNode }[] = [
    {
      key: "grundsteuer",
      missing: grundsteuerValue == null,
      row: (
        <TaxRow
          link={grundsteuerDetail.linkProps(propertyId)}
          letter="G"
          tone="cre"
          title={t.rowGrundsteuer}
          sub={value(grundsteuerValue ?? t.notEntered)}
          state={grundsteuerValue == null && inputs.data ? t.enter : undefined}
          warn={grundsteuerValue == null && Boolean(inputs.data)}
        />
      ),
    },
    {
      key: "nutzung",
      missing: false,
      row: <TaxRow link={usefulLifeDetail.linkProps(propertyId)} letter="N" tone="cre" title={t.rowUsefulLife} sub={value(usefulLifeValue)} />,
    },
    {
      key: "kueche",
      missing: false,
      row: <TaxRow link={movableDetail.linkProps(propertyId)} letter="K" tone="cre" title={t.rowMovableAsset} sub={value(movableValue)} />,
    },
    {
      key: "renovierung",
      missing: false,
      row: <TaxRow link={renovationDetail.linkProps(propertyId)} letter="R" tone="cre" title={t.rowPriceRenovation} sub={value(renovationValue)} />,
    },
    {
      key: "reparaturen",
      missing: false,
      row: <TaxRow link={repairsDetail.linkProps(propertyId)} letter="R" tone="cre" title={t.rowElections} sub={value(t.electionsValue(elections.length))} />,
    },
    {
      key: "uebergabe",
      missing: false,
      row: <TaxRow href={areaHref(propertyId, "kauf")} letter="Ü" tone="cre" title={t.rowHandover} sub={property ? f.date(property.purchase_date) : "…"} />,
    },
  ];
  const ordered = [...rows.filter((r) => r.missing), ...rows.filter((r) => !r.missing)];
  const marketRentSub = value(
    marketRents.length > 0
      ? t.marketRentValue(marketRents.map((r) => ("cold_rent_per_m2" in r.value ? f.money(r.value.cold_rent_per_m2) : "")).join(", "))
      : t.notEntered,
  );

  return (
    <DetailLayout panel={panel}>
      <section className="k-card k-top k-tone-cre" aria-labelledby="tax-guide-inputs">
        <CardHead icon="A">
          <span id="tax-guide-inputs">{t.inputsTitle}</span>
        </CardHead>
        <FoldList
          items={[
            ...otherGaps.map((g) => missingRow(g.entry)),
            ...ordered.map((r) => (
              <li key={r.key}>{r.row}</li>
            )),
          ]}
          more={(n) => t.allInputs(n)}
          fewer={t.fewerInputs}
        />
        {!draft && contexts.data ? <p className="muted">{t.noDraft}</p> : null}
      </section>
      {/* The comparable rent (frame 8): its own card; missing, its gap is the card's first row. */}
      <section className="k-card k-top k-tone-cre" aria-label={t.rowMarketRent}>
        {rentGap ? (
          <ul className="k-todos">{missingRow(rentGap.entry)}</ul>
        ) : (
          <TaxRows label={t.rowMarketRent}>
            <TaxRow href={areaHref(propertyId, "einheiten")} letter="O" tone="cre" title={t.rowMarketRent} sub={marketRentSub} />
          </TaxRows>
        )}
      </section>
      {/* The 15 % limit (frames 8 and 9): its own card; „›“ opens the panel with the calculation. */}
      <section id="tax-limit" className="k-card k-top k-tone-cfr" aria-label={t.rowLimit}>
        <TaxRows label={t.rowLimit}>
          <TaxRow
            link={limitDetail.linkProps(propertyId)}
            letter="%"
            tone="cfr"
            title={t.rowLimit}
            sub={
              limit && limit.limit != null
                ? `${t.limitOf(f.money(limit.limit))}${limit.ratio_percent != null ? ` · ${f.decimal(limit.ratio_percent)} %` : ""}`
                : t.limitNone
            }
            figure={limit && limit.limit != null ? f.money(limit.used_net) : undefined}
            warn={limit?.exceeded === true}
          />
        </TaxRows>
      </section>
      {/* The property's questions of the year (trips, privately paid costs), the Jahresfragen
          until phase 10 §7.8 (b): the same questionnaire, this property's slots only. */}
      <section className="card stack" aria-labelledby="tax-year-questions">
        <h2 id="tax-year-questions">{a.yearQuestions}</h2>
        <p className="muted">{a.yearQuestionsLine}</p>
        <QuestionnaireFlow
          year={year}
          propertyId={propertyId}
          embedded
          start={frage ? { key: frage, propertyId } : null}
          onAnswered={changed}
        />
      </section>
    </DetailLayout>
  );
}

/** The panel's kind of the 15 % limit (frame 9): `#d-grenze-<property id>`. */
const LIMIT_DETAIL = "grenze";

/** Frame 9: the limit, used and left, as the draft serves it: the building's cost basis × 15 %
 * = the limit (both served), each counted cost's net and the used sum (served; nothing summed
 * here), the three-year window and what happens above the limit. */
function LimitPanel({ limit, label, onClose }: { limit: LimitStatus | null; label: string; onClose: () => void }) {
  const t = useT(messages);
  const d = useT(taxDraft);
  const f = useFormat();
  const over = limit?.exceeded === true;
  return (
    <DetailPanel title={t.rowLimit} backLabel={t.limitStep} onClose={onClose}>
      <PanelHead
        eyebrow={`${label} · ${t.limitStep}`}
        number={limit && limit.limit != null ? f.money(limit.used_net) : "–"}
        tone={over ? "warn" : undefined}
        chips={limit && limit.limit != null ? <Chip tone={over ? "warn" : "up"}>{over ? t.limitOver : t.limitUnder}</Chip> : null}
        sub={
          limit && limit.limit != null
            ? `${t.limitOf(f.money(limit.limit))}${limit.ratio_percent != null ? ` · ${f.decimal(limit.ratio_percent)} %` : ""}`
            : limit
              ? d.limitNoSplit
              : t.limitNone
        }
      />
      <PanelBody>
        {limit && limit.limit != null && limit.basis_building_cost != null ? (
          <Card variant="top" tone="cfr" label={t.limitThe}>
            <CardHead icon="=">{t.limitThe}</CardHead>
            <Calc
              label={t.limitThe}
              lines={[
                { key: "building", op: "", label: t.limitBuilding, value: f.money(limit.basis_building_cost) },
                { key: "rate", op: "×", label: d.limit, value: "15 %" },
                { key: "limit", op: "=", label: d.limit, value: f.money(limit.limit) },
              ]}
            />
          </Card>
        ) : null}
        {limit && (limit.counted ?? []).length > 0 ? (
          <Card variant="top" tone="cfr" label={d.limitUsed}>
            <CardHead icon="N">{d.limitUsed}</CardHead>
            <TaxRows label={d.limitUsed}>
              {(limit.counted ?? []).map((c, index) => (
                <TaxRow
                  key={c.allocation_id ?? c.tax_input_id ?? index}
                  plain
                  title={c.booking_date ? t.limitPayment(f.date(c.booking_date)) : t.limitOwnInput(c.tax_year)}
                  sub={c.net_source === "estimated" ? t.limitEstimatedNet(f.money(c.gross)) : t.limitGross(f.money(c.gross))}
                  figure={f.money(c.net)}
                />
              ))}
            </TaxRows>
            <p className="tax-k-kv">
              <span>{t.limitSum}</span>
              <b>{f.money(limit.used_net)}</b>
            </p>
          </Card>
        ) : null}
        {limit ? (
          <p className="tax-k-note">
            {d.limitWindow}: {d.limitWindowRange(f.date(limit.window_start), f.date(limit.window_end))}
          </p>
        ) : null}
        {over ? <p className="tax-k-note">{d.limitExceeded(limit?.exceeded_in_year ?? null)}</p> : null}
        {(limit?.counted ?? []).some((c) => c.net_source === "estimated") ? <p className="tax-k-note">{d.limitEstimated}</p> : null}
        <Card variant="top" tone="warn" label={t.limitOverTitle}>
            <CardHead icon="?">{t.limitOverTitle}</CardHead>
          <p className="k-oneline">{t.limitWhy}</p>
        </Card>
      </PanelBody>
    </DetailPanel>
  );
}

/** Frame 12: the repairs and renovations that count towards the 15 % limit, as the draft serves
 * them (each by its payment date, its gross and its net), the net used of the limit, and how
 * many are already sorted (Erhalt or Herstellung, spread or not, left out of the limit). Each
 * payment is sorted on its own booking (the questions under its cost line), so the panel leads
 * there; the choice per invoice is not drawn here (§7.39 third pass, left-out). */
function RepairsPanel({
  limit,
  elections,
  eyebrow,
  costsHref,
  onClose,
}: {
  limit: LimitStatus | null;
  elections: number;
  eyebrow: string;
  costsHref: string;
  onClose: () => void;
}) {
  const t = useT(messages);
  const d = useT(taxDraft);
  const f = useFormat();
  const counted = limit?.counted ?? [];
  return (
    <DetailPanel title={t.rowElections} backLabel={t.limitStep} onClose={onClose}>
      <PanelHead
        eyebrow={eyebrow}
        label={t.repairsCounted}
        icon="R"
        tone="cre"
        number={limit ? f.money(limit.used_net) : "–"}
        chips={
          <>
            <Chip neutral>{t.repairsCount(counted.length)}</Chip>
            {limit && limit.limit != null ? (
              <Chip tone={limit.exceeded ? "warn" : "up"}>{limit.exceeded ? t.limitOver : t.limitUnder}</Chip>
            ) : null}
          </>
        }
        sub={t.electionsValue(elections)}
      />
      <PanelBody>
        {counted.length > 0 ? (
          <Card variant="top" tone="cre" label={d.limitUsed}>
            <CardHead icon="N">{d.limitUsed}</CardHead>
            <TaxRows label={d.limitUsed}>
              {counted.map((c, index) => (
                <TaxRow
                  key={c.allocation_id ?? c.tax_input_id ?? index}
                  plain
                  title={c.booking_date ? t.limitPayment(f.date(c.booking_date)) : t.limitOwnInput(c.tax_year)}
                  sub={c.net_source === "estimated" ? t.limitEstimatedNet(f.money(c.gross)) : t.limitGross(f.money(c.gross))}
                  figure={f.money(c.net)}
                />
              ))}
            </TaxRows>
          </Card>
        ) : null}
        <Card variant="top" tone="cfr" label={t.repairsSortTitle}>
          <CardHead icon="?">{t.repairsSortTitle}</CardHead>
          <p className="k-oneline">{t.electionsWhy}</p>
        </Card>
        <div className="k-btns tax-k-col-btns">
          <Link className="k-btn" href={costsHref}>
            {t.viewCosts}
          </Link>
        </div>
      </PanelBody>
    </DetailPanel>
  );
}

// --- the Belege step -------------------------------------------------------------------------

function documentTitle(doc: GuideDocument, year: number, t: T): string {
  if (doc.item) return requirementGuide(doc.item.code).title(doc.item, year);
  return t.wageCertificate;
}

function DocumentWhen({ doc }: { doc: GuideDocument }) {
  const t = useT(messages);
  const f = useFormat();
  if (doc.status === "missing" && doc.due_on) return <span className="badge badge-warn">{t.dueSince(f.month(doc.due_on))}</span>;
  if (doc.usual_from && doc.usual_to && doc.usual_from.slice(0, 7) !== doc.usual_to.slice(0, 7)) {
    return <span className="badge badge-muted">{t.usualBetween(f.month(doc.usual_from), f.month(doc.usual_to))}</span>;
  }
  if (doc.usual_from) return <span className="badge badge-muted">{t.usualIn(f.month(doc.usual_from))}</span>;
  return null;
}

function DocumentsStep({
  guide,
  properties,
  owners,
  onChanged,
}: {
  guide: TaxGuide;
  properties: readonly Property[];
  owners: readonly Owner[];
  onChanged: () => void;
}) {
  const t = useT(messages);
  const year = guide.tax_year;
  const docs = guide.documents ?? [];
  const proofPoints = (guide.points ?? []).filter((p) => p.code === "payment_proof.missing");
  // The full checklists below load on their own: the counter reloads them after any change here.
  const [refresh, setRefresh] = useState(0);
  const changed = useCallback(() => {
    setRefresh((n) => n + 1);
    onChanged();
  }, [onChanged]);
  const { scope } = usePointScope(guide, properties, owners, changed, propertyIdsOf(proofPoints, docs));
  const missing = docs.filter((d) => d.status !== "present");
  const present = docs.filter((d) => d.status === "present");
  const context = (d: GuideDocument) =>
    d.property_id ? propertyLabel(properties, d.property_id, t) : d.owner_id ? ownerName(owners, d.owner_id) : "";
  // The bills that still need their proof of payment (a review point, D143): a Beleg too, so
  // they are uploaded here as well.
  const proofs = proofPoints
    .map((p) => pointEntry(p, scope, t))
    .filter((e): e is TodoEntry => e !== null);
  const stepPropertyIds = guide.steps.filter((s) => s.kind === "property" && s.property_id).map((s) => s.property_id as string);

  const docDetail = useDetail(DOC_DETAIL);
  const openDoc = missing.find((doc) => docKey(doc) === docDetail.id) ?? null;
  const docPanel = openDoc ? (
    <DetailPanel title={documentTitle(openDoc, year, t)} backLabel={t.stepBelege} onClose={docDetail.close}>
      <PanelHead
        eyebrow={t.belegeOf(year)}
        number={documentTitle(openDoc, year, t)}
        tone="warn"
        chips={
          <>
            <Chip tone="warn">{t.missingTitle}</Chip>
            <DocumentWhen doc={openDoc} />
          </>
        }
        sub={[context(openDoc), openDoc.sender ? t.sender(openDoc.sender) : null].filter(Boolean).join(" · ")}
      />
      <PanelBody>
        <div className="k-btns tax-k-col-btns">
          {openDoc.item && openDoc.property_id
            ? checklistAction(openDoc.item, {
                propertyId: openDoc.property_id,
                payments: scope.contexts?.get(openDoc.property_id)?.payments,
                items: scope.items(openDoc.property_id),
                onChanged: scope.onChanged,
              })
            : <ReadUpload label={t.uploadWageCertificate} onUploaded={scope.onChanged} />}
        </div>
        {openDoc.property_id ? (
          <Link className="tax-k-back" href={`${taxStepHref(year, "belege")}#alle-${openDoc.property_id}`}>
            {t.allDocumentsOf(propertyLabel(properties, openDoc.property_id, t))}
          </Link>
        ) : null}
      </PanelBody>
    </DetailPanel>
  ) : null;

  return (
    <DetailLayout panel={docPanel}>
    <div className="stack tax-guide">
      <StepHead guide={guide} kind="documents" title={t.stepBelege} />
      <p className="muted">{t.belegeIntro}</p>
      {/* Fehlt noch (frame 13): a row per document, more than five folded; a row opens its
          panel (frame 14) with what proves it and its button. */}
      <section className="k-card k-top k-tone-warn" aria-labelledby="tax-guide-missing">
        <CardHead icon="!" aside={missing.length > 0 ? String(missing.length) : undefined}>
          <span id="tax-guide-missing">{t.missingTitle}</span>
        </CardHead>
        {missing.length === 0 ? (
          <p className="k-oneline">{t.noneMissing}</p>
        ) : (
          <FoldList
            items={missing.map((doc) => (
              <li key={docKey(doc)}>
                <TaxRow
                  link={docDetail.linkProps(docKey(doc))}
                  title={`${documentTitle(doc, year, t)}${context(doc) ? ` · ${context(doc)}` : ""}`}
                  sub={
                    <>
                      {doc.sender ? `${t.sender(doc.sender)} ` : null}
                      <DocumentWhen doc={doc} />
                    </>
                  }
                  warn
                />
              </li>
            ))}
            more={(n) => t.allOf(n)}
            fewer={t.fewer}
          />
        )}
      </section>
      {proofs.length > 0 ? <TodoList titleId="tax-guide-proofs" entries={proofs} empty={t.noneMissing} /> : null}
      <section className="k-card k-top k-tone-up" aria-labelledby="tax-guide-present">
        <CardHead icon="✓" aside={present.length > 0 ? String(present.length) : undefined}>
          <span id="tax-guide-present">{t.presentTitle}</span>
        </CardHead>
        {present.length === 0 ? (
          <p className="k-oneline">{t.nonePresent}</p>
        ) : (
          <FoldList
            items={present.map((doc) => (
              <li key={docKey(doc)}>
                <TaxRow plain title={`${documentTitle(doc, year, t)}${context(doc) ? ` · ${context(doc)}` : ""}`} state="✓" />
              </li>
            ))}
            more={(n) => t.allOf(n)}
            fewer={t.fewer}
          />
        )}
        <div className="k-btns">
          <ReadUpload label={t.uploadBeleg} onUploaded={scope.onChanged} />
        </div>
        <p className="tax-k-note">{t.uploadNote}</p>
      </section>
      {stepPropertyIds.map((id) => (
        <details key={id} id={`alle-${id}`} className="card tax-guide-all">
          <summary>{t.allDocumentsOf(propertyLabel(properties, id, t))}</summary>
          <ChecklistTab propertyId={id} year={year} refresh={refresh} payments={scope.contexts?.get(id)?.payments} onChanged={scope.onChanged} />
        </details>
      ))}
    </div>
    </DetailLayout>
  );
}

/** The panel's kind of one missing document on Belege (frame 14): `#d-beleg-<key>`. */
const DOC_DETAIL = "beleg";

/** A document's key in the list and its panel: its kind and what it belongs to. */
function docKey(doc: GuideDocument): string {
  return [doc.kind, doc.property_id ?? doc.owner_id ?? "", doc.item?.scope.id ?? ""].join("-");
}


// --- Prüfen und abgeben ----------------------------------------------------------------------

function FormCard({ form, year, properties, owners }: { form: GuideFormResult; year: number; properties: readonly Property[]; owners: readonly Owner[] }) {
  const t = useT(messages);
  const f = useFormat();
  const title =
    form.form === "anlage_v" ? t.anlageVOf(propertyLabel(properties, form.property_id, t)) : t.anlageNOf(ownerName(owners, form.owner_id));
  const href =
    form.form === "anlage_v"
      ? taxFormHref("v", { year, propertyId: form.property_id ?? null, ownerId: null })
      : taxFormHref("n", { year, propertyId: null, ownerId: form.owner_id ?? null });
  return (
    <li>
      <Link href={href} className="detail-row">
        <span className="detail-row-text">
          <span className="detail-row-title">{title}</span>
          <span className="detail-row-sub">{form.result != null ? f.money(form.result) : t.formNoResult}</span>
        </span>
        {/* „fertig“ only under a result: a form with no draft for the year is not done */}
        {form.open > 0 ? (
          <span className="badge badge-warn">{t.formOpen(form.open)}</span>
        ) : form.result == null ? (
          <span className="badge badge-muted">{t.stateNotYet}</span>
        ) : (
          <span className="badge">{t.formDone}</span>
        )}
        <Icon name="chevronRight" size={18} />
      </Link>
    </li>
  );
}

const POINT_KIND = POINT_DETAIL_KIND;

function ReviewStep({
  guide,
  properties,
  owners,
  onChanged,
}: {
  guide: TaxGuide;
  properties: readonly Property[];
  owners: readonly Owner[];
  onChanged: () => void;
}) {
  const t = useT(messages);
  const year = guide.tax_year;
  const detail = useDetail(POINT_KIND);
  const points = guide.points ?? [];
  const { scope } = usePointScope(guide, properties, owners, onChanged, propertyIdsOf(points));
  const keys: string[] = points.map(pointKey);
  const openIndex = detail.id ? keys.indexOf(detail.id) : -1;
  const openSteps = guide.steps.filter((s) => s.kind !== "review" && s.state !== "done");
  // A note or a proposal a person may rightly leave is listed but never counted (GuidePoint.blocking).
  const blocking = points.filter((p) => p.blocking !== false).length;
  // Every step's open count: its blocking points, its open Jahresfragen (Eure Angaben and
  // Immobilie since D294 folded the Jahresfragen step into them) and the Belege missing.
  const stillOpen = guide.steps.reduce((n, s) => n + s.open, 0);
  // Nothing left to clear, yet a part of the year cannot be computed: say that, not „0 Punkte“.
  const elsterWhy = (stillOpen === 0 ? unavailableText(guide, t) : null) ?? t.elsterNotYet(stillOpen);
  // The open point, remembered: once it is cleared (the guide reloads without it), „Nächster
  // Punkt“ offers the next point of the same kind on the same property (a payment's twin, which
  // the reload may have moved), else the point that moved into its place, so the flow never
  // dead-ends.
  const [last, setLast] = useState<{ index: number; code: string; propertyId: string | null }>({ index: 0, code: "", propertyId: null });
  const opened = openIndex >= 0 ? points[openIndex] : undefined;
  // Kept during render, not in an effect: React re-renders at once with the new value.
  if (opened && (openIndex !== last.index || opened.code !== last.code || (opened.property_id ?? null) !== last.propertyId)) {
    setLast({ index: openIndex, code: opened.code, propertyId: opened.property_id ?? null });
  }
  const twin = points.findIndex((p) => p.code === last.code && (p.property_id ?? null) === last.propertyId);
  const nextIndex =
    points.length === 0
      ? -1
      : openIndex < 0
        ? twin >= 0
          ? twin
          : Math.min(last.index, points.length - 1)
        : points.length > 1
          ? (openIndex + 1) % points.length
          : -1;
  const nextKey = nextIndex >= 0 ? keys[nextIndex] : undefined;
  const sheets = (guide.forms ?? []).filter((form) => form.form === "anlage_n" && form.owner_id && form.result != null);

  const panel = detail.id ? (
    <PointPanel
      point={points[openIndex] ?? null}
      index={openIndex}
      total={points.length}
      scope={scope}
      onClose={detail.close}
      onNext={nextKey !== undefined ? () => detail.open(nextKey) : null}
    />
  ) : null;

  return (
    <DetailLayout panel={panel}>
      <div className="stack tax-guide">
        <StepHead guide={guide} kind="review" title={t.stepReview} listed={blocking} />
        <p className="muted">{t.reviewIntro}</p>
        <section aria-labelledby="tax-guide-points" className="stack">
          <h2 id="tax-guide-points">{blocking > 0 ? t.pointsTitle(blocking) : points.length > 0 ? t.suggestionsTitle : t.pointsNone}</h2>
          {points.length > 0 ? (
            <ul className="detail-rows">
              {points.map((point) => {
                const entry = pointEntry(point, scope, t);
                return (
                  <li key={pointKey(point)}>
                    <a {...detail.linkProps(pointKey(point))} className="detail-row">
                      <span className="detail-row-text">
                        <span className="detail-row-title">{entry?.title ?? point.code}</span>
                        <span className="detail-row-sub">
                          {t.formLabel(point.form)}
                          {entry?.context ? ` · ${entry.context}` : ""}
                        </span>
                      </span>
                      <Icon name="chevronRight" size={18} />
                    </a>
                  </li>
                );
              })}
            </ul>
          ) : null}
        </section>
        <section aria-labelledby="tax-guide-forms" className="stack">
          <h2 id="tax-guide-forms">{t.formsTitle}</h2>
          <ul className="detail-rows">
            {(guide.forms ?? []).map((form) => (
              <FormCard key={`${form.form}-${form.property_id ?? form.owner_id ?? ""}`} form={form} year={year} properties={properties} owners={owners} />
            ))}
          </ul>
        </section>
        <section aria-label={t.resultTitle}>
          <ResultCard guide={guide} open={stillOpen} />
        </section>
        {/* Phase 12 step 5 (mockup 35e frame 37): filing through ELSTER, beside the by-hand way. */}
        <ElsterCard year={year} />
        {guide.ready ? (
          <>
            {/* Frame 17: how to file as three rows, then the exports (the handover cards). */}
            <section className="k-card k-top k-tone-accent" aria-labelledby="tax-guide-elster">
              <CardHead icon="S">
                <span id="tax-guide-elster">{t.readyTitle}</span>
              </CardHead>
              <TaxRows label={t.readyTitle}>
                <TaxRow link={{ href: "#tax-guide-handover" }} letter="1" tone="accent" title={t.ready1} sub={t.ready1Text} />
                <TaxRow plain letter="2" tone="accent" title={t.ready2} sub={t.ready2Text} />
                <TaxRow link={{ href: "#tax-guide-handover" }} letter="3" tone="accent" title={t.ready3} sub={t.ready3Text} />
              </TaxRows>
            </section>
            <div id="tax-guide-handover" className="stack tax-k-col">
              {(guide.forms ?? []).map((form) =>
                form.form === "anlage_v" && form.property_id ? (
                  <HandOverCard key={form.property_id} propertyId={form.property_id} taxYear={year} titleId={`tax-guide-v-${form.property_id}`} />
                ) : null,
              )}
              {sheets.length > 0 ? (
                <section className="k-card k-top k-tone-cdr" aria-label={t.anlageNSheets}>
                  <CardHead icon="N">{t.anlageNSheets}</CardHead>
                  <TaxRows label={t.anlageNSheets}>
                    {/* the form view decides whether the sheet can be made (a „Kein Arbeitslohn“ year makes none) */}
                    {sheets.map((form) => (
                      <TaxRow
                        key={form.owner_id}
                        href={`${taxFormHref("n", { year, propertyId: null, ownerId: form.owner_id ?? null })}#tax-n-handover`}
                        title={t.anlageNSheetOf(ownerName(owners, form.owner_id))}
                      />
                    ))}
                  </TaxRows>
                </section>
              ) : null}
            </div>
          </>
        ) : (
          <section className="card stack" aria-labelledby="tax-guide-elster">
            <h2 id="tax-guide-elster">{t.elsterTitle}</h2>
              <button type="button" disabled aria-describedby="tax-guide-elster-why">
                {t.elsterButton}
              </button>
              <div id="tax-guide-elster-why">
                <p>{elsterWhy}</p>
                {openSteps.length > 0 ? (
                  <p>
                    {t.elsterStepsOpen}{" "}
                    {openSteps.map((s, i) => {
                      const view = stepView(s, year, properties, t);
                      return (
                        <span key={`${s.kind}-${s.property_id ?? ""}`}>
                          {i > 0 ? " · " : null}
                          <Link href={view.href}>{view.title}</Link>
                        </span>
                      );
                    })}
                  </p>
                ) : null}
              </div>
              <p className="muted">
                {t.elsterAnyway}{" "}
                <Link href={`${taxFormHref("v", { year, propertyId: null, ownerId: null })}#tax-handover-title`}>Anlage V</Link>
                {" · "}
                <Link href={taxFormHref("n", { year, propertyId: null, ownerId: null })}>Anlage N</Link>
              </p>
          </section>
        )}
      </div>
    </DetailLayout>
  );
}

/** One point, alone (phase 10 D290): its title, what the rule found, where it belongs, the
 * action, „Warum?“, „Später“ and „Nächster Punkt“. A to-do's `#tax-…` link (an anchor of the
 * Anlage V page until D290) goes to the Immobilie step, where those inputs live now. */
function PointPanel({
  point,
  index,
  total,
  scope,
  onClose,
  onNext,
}: {
  point: GuidePoint | null;
  index: number;
  total: number;
  scope: PointScope;
  onClose: () => void;
  onNext: (() => void) | null;
}) {
  const t = useT(messages);
  const n = useT(todosText);
  const router = useRouter();
  const entry = point ? pointEntry(point, scope, t) : null;
  const sentence = point?.warning ? WARNING_TEXT[point.warning.code](point.warning.params ?? {}) : null;
  // Frame 16 (§7.44 (a)): „Was zu tun ist“ holds the one instruction (the to-do text the guide
  // already has for this kind, todos.tsx); „Warum?“ is its own card with what the rule found (the
  // warning's sentence) and, for a checklist row, what its document is for (the requirement's
  // hint). The actions are buttons under the cards (Q-O400 answered: the finding is the reason).
  const finding = sentence && sentence !== entry?.title && sentence !== entry?.text ? sentence : null;
  const instruction = entry?.text ?? null;
  const hint = point?.item ? requirementGuide(point.item.code).hint : null;
  const reason = hint && hint !== instruction && hint !== entry?.title && hint !== finding ? hint : null;

  function retarget(event: MouseEvent<HTMLDivElement>) {
    const anchor = (event.target as HTMLElement).closest("a");
    const href = anchor?.getAttribute("href");
    if (!anchor || !href || !href.startsWith("#") || href.startsWith("#d-")) return;
    event.preventDefault();
    const propertyId = point?.property_id ?? null;
    // An input of the Immobilie step opens there; any other anchor (the field sheet) is the
    // Anlage V view's. Phase 10 §7.58: the jump keeps its way back („Im Schritt klären“).
    rememberOrigin(anchor);
    router.push(
      propertyAnchorHref(scope.year, propertyId, href) ?? `${taxFormHref("v", { year: scope.year, propertyId, ownerId: null })}${href}`,
    );
  }

  const buttons = (
    <div className="k-btns tax-k-col-btns">
      {onNext ? (
        <button type="button" className="k-btn k-sec" onClick={onNext}>
          {t.nextPoint}
        </button>
      ) : null}
      <button type="button" className="link tax-k-later" onClick={onClose}>
        {t.later}
      </button>
    </div>
  );
  // Frame 16: the point's place as chips, „Was zu tun ist“ and „Warum?“ as cards, the actions as
  // buttons (the first filled), then „Nächster Punkt“ outlined and „Später“ as a plain link.
  return (
    <DetailPanel title={entry?.title ?? t.pointGone} backLabel={t.stepReview} onClose={onClose}>
      {point && entry ? (
        <div className="tax-guide-point">
          <PanelHead
            eyebrow={t.stepReview}
            number={t.pointOf(index + 1, total)}
            tone="warn"
            chips={<Chip neutral>{t.formLabel(point.form)}</Chip>}
            sub={entry.context}
          />
          <PanelBody>
            {instruction ? (
              <Card variant="top" tone="accent" label={t.whatToDo}>
                <CardHead icon="→">{t.whatToDo}</CardHead>
                <p className="k-oneline todo-text">{instruction}</p>
              </Card>
            ) : null}
            {finding || reason ? (
              <Card variant="top" tone="cfr" label={n.why}>
                <CardHead icon="?">{n.why}</CardHead>
                {finding ? <p className="k-oneline todo-text">{finding}</p> : null}
                {reason ? <p className="k-oneline todo-text">{reason}</p> : null}
              </Card>
            ) : null}
            {entry.action ? (
              <div className="tax-k-pointacts" onClickCapture={retarget}>
                {entry.action}
              </div>
            ) : null}
            {buttons}
          </PanelBody>
        </div>
      ) : (
        <div className="stack tax-guide-point">
          <p className="muted">{t.pointGone}</p>
          {buttons}
        </div>
      )}
    </DetailPanel>
  );
}
