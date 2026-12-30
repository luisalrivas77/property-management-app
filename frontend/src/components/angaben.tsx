"use client";

// Steuern › one tax year › Eure Angaben as topics (phase 10 §7.8 (b) part 2, D294, mockup 22c).
//
// ?tab=angaben is the topic list (frame 2): on top „Aus euren Konten: N Vorschläge“ with „Der Reihe
// nach prüfen“ (the booked proposals of §7.8 (a), each confirmed through POST /return-inputs with
// `from_proposal`, a 409 return_input.proposal_stale reloading the guide), then the seven topics of
// GET /tax/{year}/guide in the server's order, each with its state and one line worded from the
// server's facts; the browser computes no count and no state. ?thema=<topic> opens one topic
// (frames 3–7): its questions one at a time through the Jahresfragen flow (questionnaire.tsx, the
// same POST /tax/questionnaire/answers), a booked proposal as the question's pre-filled answer,
// then the topic's entries (the input blocks of returnInputs.tsx and householdReturn.tsx, the pay
// inputs of income.tsx). Every field below the FieldHelpProvider explains itself (fieldHelp.tsx).
//
// Old addresses: `#eingabe-<kind>`, `#arbeitslohn`, `#kinder`, `#haushalt` and `#tax-inputs-title`
// open their topic (topicOfAnchor), `#tax-price-renovation` the Immobilie step, and
// /tax/<year>/fragen forwards here (app/(app)/tax/[year]/fragen). Without topics (the year's
// questions cannot be read) the page is the one-page form of before (taxAngaben.tsx).
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api, ok } from "@/api/client";
import type { DocumentDetail, Owner, StateCode } from "@/api/schemas";
import type { components } from "@/api/types";
import { useFormat, useT } from "@/i18n";
import { angaben as messages } from "@/i18n/angaben";
import { taxGuide as guideText } from "@/i18n/taxGuide";

import { AbsetzbaresCard, useDeductionsChanged } from "./deductions";
import { ReadUpload, UploadControl, type Uploaded } from "./documents";
import { loadDirectory } from "./entities";
import { FieldHelpNote, FieldHelpProvider } from "./fieldHelp";
import { FormBanner, useFormErrors } from "./form";
import { HouseholdReturnBlocks } from "./householdReturn";
import { IncomeSection } from "./income";
import { STATE_CODE } from "./labels";
import { ProposalSection } from "./proposals";
import { QuestionnaireFlow, type SlotExtra } from "./questionnaire";
import { InputsPanel } from "./returnInputs";
import { ReturnInputsSync, useReturnInputsSync } from "./returnInputsSync";
import { TaxInputsHead, TaxInputsScreen } from "./taxAngaben";
import { AngabenPoints, angabenTopicPoints, PaymentsDialog, ProposalForm, proposalTexts, useGuide, useOpenAnchor } from "./taxGuide";
import {
  angabenTopicHref,
  propertyAnchorHref,
  questionnaireHref,
  taxFormHref,
  taxStepHref,
  topicOfAnchor,
  type AngabenTopic,
  type TaxYearState,
} from "./taxYear";
import { ActionDialog, Loading, Notice } from "./ui";
import { CardHead, Chip, type Tone } from "./kit";
import { TaxRow, TaxRows } from "./taxRows";
import { useLoad } from "./useLoad";
import { OnTopLink } from "./RecordPanels";

import "./tax.css";

type TaxGuide = components["schemas"]["TaxGuide"];
type GuideTopic = components["schemas"]["GuideTopic"];
type GuideTopicOwner = components["schemas"]["GuideTopicOwner"];
type BookedProposal = components["schemas"]["BookedProposal"];

const TOPICS: readonly AngabenTopic[] = ["couple", "pay", "work_costs", "insurance", "benefits", "children", "household"];

export function isTopic(value: string | null | undefined): value is AngabenTopic {
  return value != null && (TOPICS as readonly string[]).includes(value);
}

/** The question a booked proposal answers (rules/angaben_topics.py PROPOSAL_TOPIC's questions):
 * the proposal is shown as that question's pre-filled answer (22c frame 3). */
const PROPOSAL_QUESTION: Readonly<Record<string, string>> = {
  benefit: "owner.replacement_income",
  donation: "household.donations",
  childcare: "household.childcare",
  household_services: "household.services_35a",
};

/** The return-input kinds of a topic the owner's input blocks show (rules/angaben_topics.py
 * TOPIC_KINDS; the household's kinds are householdReturn.tsx's blocks). */
const OWNER_KINDS: Partial<Record<AngabenTopic, readonly string[]>> = {
  work_costs: ["commute", "home_office", "work_room", "work_equipment", "telecom", "professional_association", "training", "other_expense"],
  insurance: ["other_insurance", "vorsorge_override"],
  benefits: ["replacement_income"],
};

const loadOwners = () => ok(api.GET("/api/owners"));

function proposalKey(proposal: BookedProposal): string {
  return `${proposal.group}:${proposal.owner_id ?? ""}:${proposal.payee ?? ""}:${[...proposal.allocation_ids].sort().join(",")}`;
}

function proposalsOf(guide: TaxGuide): BookedProposal[] {
  return (guide.points ?? []).flatMap((p) => (p.step === "angaben" && p.proposal ? [p.proposal] : []));
}

export function AngabenScreen({
  year,
  ownerParam,
  propertyParam,
  topicParam,
  frage,
}: {
  year: number;
  ownerParam: string | null;
  propertyParam: string | null;
  topicParam: string | null;
  frage: string | null;
}) {
  // One version for the guide's proposals, the questions and the typing blocks
  // (components/returnInputsSync.ts).
  const [version, setVersion] = useState(0);
  const sync = useMemo(() => ({ version, bump: () => setVersion((n) => n + 1), active: true }), [version]);
  return (
    <ReturnInputsSync.Provider value={sync}>
      <FieldHelpProvider year={year}>
        <AngabenBody year={year} ownerParam={ownerParam} propertyParam={propertyParam} topicParam={topicParam} frage={frage} />
      </FieldHelpProvider>
    </ReturnInputsSync.Provider>
  );
}

function AngabenBody({
  year,
  ownerParam,
  propertyParam,
  topicParam,
  frage,
}: {
  year: number;
  ownerParam: string | null;
  propertyParam: string | null;
  topicParam: string | null;
  frage: string | null;
}) {
  const router = useRouter();
  const owners = useLoad(loadOwners);
  const guide = useGuide(year);
  const changed = useReturnInputsSync(guide.reload);
  const topic = isTopic(topicParam) ? topicParam : null;
  useOpenAnchor();
  // A deduction taken over or dismissed in the panel on top: the card's count and the topics.
  useDeductionsChanged(guide.reload);
  // A plain answer reads only its topic's questions again (phase 10 §7.13 (c) 3, D315), so the
  // topic list's states are read once the topic is left, not after every answer.
  const shownTopic = useRef(topic);
  const reloadGuide = guide.reload;
  useEffect(() => {
    if (shownTopic.current === topic) return;
    shownTopic.current = topic;
    reloadGuide();
  }, [topic, reloadGuide]);

  // An old anchor of the one-page Eure Angaben opens where its form is now.
  useEffect(() => {
    function route() {
      const hash = window.location.hash;
      if (!hash || hash.startsWith("#d-")) return;
      // The price renovation card (phase 3 D287) is on the Immobilie step now; its per-property
      // anchor `#tax-price-renovation-<id>` names the property.
      const renovation = /^#tax-price-renovation-(.+)$/.exec(hash);
      const property = renovation
        ? `${taxStepHref(year, "immobilie", renovation[1] ?? null)}${hash}`
        : propertyAnchorHref(year, propertyParam, hash);
      if (property) {
        router.replace(property);
        return;
      }
      if (topic) return;
      const named = topicOfAnchor(hash);
      if (named) router.replace(`${angabenTopicHref(year, named, { ownerId: ownerParam })}${hash}`);
    }
    route();
    window.addEventListener("hashchange", route);
    return () => window.removeEventListener("hashchange", route);
  }, [year, propertyParam, ownerParam, topic, router]);

  return (
    <Loading state={guide}>
      {(data) => {
        if (data.topics == null) {
          return <TaxInputsScreen year={year} ownerParam={ownerParam} propertyParam={propertyParam} />;
        }
        const list = owners.data ?? [];
        const state: TaxYearState = { year, propertyId: propertyParam, ownerId: ownerParam };
        return (
          <>
            <TaxInputsHead state={state} />
            {topic ? (
              <TopicScreen
                key={topic}
                year={year}
                topic={topic}
                guide={data}
                owners={list}
                ownerParam={ownerParam}
                frage={frage}
                onOwnersChanged={owners.reload}
                onChanged={changed}
              />
            ) : (
              <TopicList year={year} guide={data} owners={list} onChanged={changed} />
            )}
          </>
        );
      }}
    </Loading>
  );
}

/** Opens and scrolls to the element the URL's hash names once it exists: the topic's blocks load
 * after the page, so the browser's own jump (and useOpenAnchor's, on mount) finds nothing. */
function useHashTarget(ready: unknown) {
  useEffect(() => {
    const id = decodeURIComponent(window.location.hash.slice(1));
    if (!id || id.startsWith("d-")) return;
    const target = document.getElementById(id);
    if (!target) return;
    if (target instanceof HTMLDetailsElement) target.open = true;
    target.scrollIntoView({ block: "start" });
  }, [ready]);
}

// --- the topic list (frame 2) ---------------------------------------------------------------

function TopicList({ year, guide, owners, onChanged }: { year: number; guide: TaxGuide; owners: readonly Owner[]; onChanged: () => void }) {
  const a = useT(messages);
  const proposals = proposalsOf(guide);
  // Once shown, the box stays on the page, so confirming the last proposal in the walk does not
  // unmount its dialog before „Alle Vorschläge sind geprüft“.
  const [shown, setShown] = useState(proposals.length > 0);
  if (proposals.length > 0 && !shown) setShown(true);
  return (
    <div className="stack angaben tax-k-col">
      {shown ? <ProposalsBox proposals={proposals} owners={owners} onChanged={onChanged} /> : null}
      {/* Phase 11 step 4 (mockup 35e frame 30): found, not yet confirmed, like the proposals. */}
      {guide.deductions_open != null ? <AbsetzbaresCard year={year} count={guide.deductions_open} /> : null}
      <TopicCards year={year} topics={guide.topics ?? []} owners={owners} />
      <section className="k-card" aria-label={a.questionsCard}>
        <Link href={questionnaireHref(year)} className="k-head k-head-link">
          <span className="k-title">
            <span className="k-ic" aria-hidden="true">
              F
            </span>
            {a.questionsCard}
          </span>
          <span className="k-more" aria-hidden="true">
            ›
          </span>
        </Link>
        <p className="k-oneline">{questionsLine(guide.topics ?? [], a)}</p>
      </section>
      {/* The guide's points of this step that belong to no topic (none today; a new rule's
          point stays visible here until it is given one). */}
      <AngabenPoints year={year} topic={null} />
    </div>
  );
}

/** The questionnaire's Steuerklasse code as printed (questionnaire/2026.yaml's labels). */
function taxClassLabel(code: string | null | undefined): string | null {
  if (!code) return null;
  return code === "iv_factor" ? "IV + Faktor" : code.toUpperCase();
}

function TopicRow({ year, topic, owners }: { year: number; topic: GuideTopic; owners: readonly Owner[] }) {
  const a = useT(messages);
  const f = useFormat();
  const name = (id: string) => owners.find((o) => o.id === id)?.full_name ?? "";
  let line: string;
  if (topic.topic === "couple") {
    line = (topic.owners ?? [])
      .map((o) =>
        o.tax_state
          ? a.churchLine(name(o.owner_id), o.church_tax === true, STATE_CODE[o.tax_state as StateCode] ?? o.tax_state, taxClassLabel(o.tax_class))
          : a.missingState(name(o.owner_id)),
      )
      .join(" · ");
  } else if (topic.topic === "pay") {
    line = (topic.owners ?? [])
      .map((o) =>
        o.gross_source ? a.payLine(name(o.owner_id), o.gross ? f.money(o.gross) : null, a.payFrom(o.gross_source)) : a.payNone(name(o.owner_id)),
      )
      .join(" · ");
  } else if (topic.proposals > 0) {
    line = a.proposalsOpen(topic.proposals);
  } else if (topic.questions_open > 0) {
    line = a.questionsOpen(topic.questions_open);
  } else if (topic.state === "done" && topic.questions_total > 0) {
    line = a.questionsAnswered(topic.questions_total);
  } else {
    line = a.nothingYet;
  }
  const stateText = topic.state === "done" ? `✓ ${a.stateDone}` : topic.state === "not_needed" ? a.stateNotNeeded : a.stateOpen(topic.open);
  return (
    <TaxRow
      href={angabenTopicHref(year, topic.topic)}
      letter={a.topic(topic.topic).slice(0, 1)}
      tone={TOPIC_TONES[topic.topic] ?? "cmo"}
      title={a.topic(topic.topic)}
      sub={line || undefined}
      state={stateText}
      warn={isOpenTopic(topic)}
    />
  );
}

const TOPIC_TONES: Record<string, Tone> = {
  couple: "cmo",
  pay: "cre",
  work_costs: "cfr",
  insurance: "cdr",
  benefits: "cmo",
  children: "cre",
  household: "cfr",
};

function isOpenTopic(topic: GuideTopic): boolean {
  return topic.state !== "done" && topic.state !== "not_needed";
}

/** „Themen“ (frame 3): the open topics first, then the finished ones folded under „Alle N
 * Themen ▾“, each group in the server's order. */
/** One row of „Themen“: a topic, or Arbeitslohn once per person (frame 3; each from its own
 * entry of the topic's `owners`, as the server serves it). */
interface TopicEntry {
  key: string;
  open: boolean;
  row: ReactNode;
}

function topicEntries(year: number, topics: readonly GuideTopic[], owners: readonly Owner[]): TopicEntry[] {
  return topics.flatMap((topic): TopicEntry[] => {
    // One row per person only when the people's own open counts make up the topic's: a proposal
    // or a point without an owner keeps the one topic row, so nothing open reads „✓ fertig“.
    const people = topic.owners ?? [];
    const split = people.length > 0 && topic.proposals === 0 && people.reduce((n, o) => n + o.open, 0) === topic.open;
    if (topic.topic === "pay" && split) {
      return (topic.owners ?? []).map((o) => ({
        key: `pay-${o.owner_id}`,
        open: o.open > 0,
        row: <PayRow key={`pay-${o.owner_id}`} year={year} entry={o} owners={owners} />,
      }));
    }
    return [{ key: topic.topic, open: isOpenTopic(topic), row: <TopicRow key={topic.topic} year={year} topic={topic} owners={owners} /> }];
  });
}

function TopicCards({ year, topics, owners }: { year: number; topics: readonly GuideTopic[]; owners: readonly Owner[] }) {
  const a = useT(messages);
  const entries = topicEntries(year, topics, owners);
  const open = entries.filter((e) => e.open);
  const rest = entries.filter((e) => !e.open);
  return (
    <section className="k-card k-top k-tone-accent" aria-labelledby="angaben-topics">
      <CardHead icon="T" aside={open.length > 0 ? a.stateOpen(open.length) : undefined}>
        <span id="angaben-topics">{a.topicsLabel}</span>
      </CardHead>
      <TaxRows label={a.topicsLabel} stay>
        {(open.length > 0 ? open : rest).map((e) => e.row)}
        {open.length > 0 && rest.length > 0 ? (
          <details className="k-fold">
            <summary className="k-fold-toggle">
              <span className="k-fold-o">{a.allTopicsFold(entries.length)}</span>
              <span className="k-fold-c">{a.fewerTopics}</span>
            </summary>
            {rest.map((e) => e.row)}
          </details>
        ) : null}
      </TaxRows>
    </section>
  );
}

/** Arbeitslohn for one person: their gross pay and where it comes from, or that nothing is
 * entered yet; „n offen“ or „✓ fertig“ from their own open count. */
function PayRow({ year, entry, owners }: { year: number; entry: GuideTopicOwner; owners: readonly Owner[] }) {
  const a = useT(messages);
  const f = useFormat();
  const name = owners.find((o) => o.id === entry.owner_id)?.full_name ?? "";
  return (
    <TaxRow
      href={angabenTopicHref(year, "pay", { ownerId: entry.owner_id })}
      letter={a.topic("pay").slice(0, 1)}
      tone={TOPIC_TONES.pay ?? "cre"}
      title={a.topic("pay")}
      sub={entry.gross_source ? a.payLine(name, entry.gross ? f.money(entry.gross) : null, a.payFrom(entry.gross_source)) : a.payNone(name)}
      state={entry.open > 0 ? a.stateOpen(entry.open) : `✓ ${a.stateDone}`}
      warn={entry.open > 0}
    />
  );
}

/** „Fragen zum Jahr“'s line: how many of the year's questions are answered, over all topics. */
function questionsLine(topics: readonly GuideTopic[], a: { questionsCardLine: (answered: number, total: number) => string }): string {
  const total = topics.reduce((sum, topic) => sum + topic.questions_total, 0);
  const open = topics.reduce((sum, topic) => sum + topic.questions_open, 0);
  return a.questionsCardLine(total - open, total);
}


/** „Aus euren Konten: N Vorschläge“ and „Der Reihe nach prüfen“: the proposals one at a time,
 * each through the same ProposalForm as the to-do's „Übernehmen“ (taxGuide.tsx). */
function ProposalsBox({ proposals, owners, onChanged }: { proposals: BookedProposal[]; owners: readonly Owner[]; onChanged: () => void }) {
  const a = useT(messages);
  const t = useT(guideText);
  const f = useFormat();
  return (
    <section className="k-card k-top k-tone-cre angaben-proposals" aria-label={proposals.length > 0 ? a.proposalsTitle(proposals.length) : a.proposalsDone}>
      <CardHead icon="K" aside={proposals.length > 0 ? String(proposals.length) : undefined}>
        <span id="angaben-proposals">{a.fromAccountsTitle}</span>
      </CardHead>
      {proposals.length > 0 ? (
        <TaxRows label={a.fromAccountsTitle}>
          {proposals.map((p) => {
            const [title, sub] = proposalTexts(p, t);
            return <TaxRow key={proposalKey(p)} plain title={title} sub={sub} />;
          })}
        </TaxRows>
      ) : (
        <p className="k-oneline">{a.proposalsDone}</p>
      )}
      {proposals.length > 0 ? <p className="tax-k-note">{a.proposalsNotYet}</p> : null}
      <div className="k-btns" hidden={proposals.length === 0}>
        <ActionDialog label={a.proposalsWalk} title={a.proposalsWalk} buttonClass="k-btn">
          {(close) => <ProposalWalk proposals={proposals} owners={owners} onChanged={onChanged} onClose={close} money={f.money} />}
        </ActionDialog>
      </div>
    </section>
  );
}

function ProposalWalk({
  proposals,
  owners,
  onChanged,
  onClose,
}: {
  proposals: BookedProposal[];
  owners: readonly Owner[];
  onChanged: () => void;
  onClose: () => void;
  money: (value: string) => string;
}) {
  const a = useT(messages);
  const t = useT(guideText);
  // A snapshot of the proposals when the walk began: a reload of the guide (after each save)
  // must not move the walk under the person.
  const [list] = useState(() => proposals);
  const [at, setAt] = useState(0);
  const current = list[at];
  if (!current) {
    return (
      <div className="stack">
        <p>{a.proposalsDone}</p>
        <div className="row">
          <button type="button" className="secondary" onClick={onClose}>
            {a.walkClose}
          </button>
        </div>
      </div>
    );
  }
  const [title, text] = proposalTexts(current, t);
  const next = () => setAt((n) => n + 1);
  return (
    <div className="stack" key={proposalKey(current)}>
      <p className="muted">{a.proposalOf(at + 1, list.length)}</p>
      <p>
        <strong>{title}</strong> <span className="angaben-source">{a.fromAccounts}</span>
      </p>
      <p className="muted">{text}</p>
      <ProposalExtras proposal={current} onChanged={onChanged} />
      <ProposalForm
        proposal={current}
        owners={owners}
        onDone={() => {
          onChanged();
          next();
        }}
        onStale={() => {
          // The proposal was out of date: the server wrote nothing; the guide reloads and the
          // walk moves on.
          onChanged();
          next();
        }}
        onCancel={next}
        cancelLabel={a.proposalLater}
      />
    </div>
  );
}

/** What a proposal shows beside its form: its payments, and the upload a donation above 300 €
 * (`receipt_needed`, decided by the server) or a household service's invoice needs. */
function ProposalExtras({ proposal, onChanged }: { proposal: BookedProposal; onChanged: () => void }) {
  const a = useT(messages);
  const t = useT(guideText);
  return (
    <>
      <PaymentsDialog proposal={proposal} />
      {proposal.group === "donation" ? <p className="muted">{proposal.receipt_needed ? a.receiptAbove : a.receiptBelow}</p> : null}
      {proposal.receipt_needed ? (
        <ReadUpload label={proposal.group === "donation" ? a.receiptUpload : t.uploadReceipt} onUploaded={onChanged} />
      ) : null}
      {proposal.group === "household_services" ? (
        <>
          <p className="muted">{a.servicesLabour}</p>
          <ReadUpload label={t.uploadInvoice} onUploaded={onChanged} />
        </>
      ) : null}
    </>
  );
}

// --- one topic (frames 3–7) -----------------------------------------------------------------

function TopicScreen({
  year,
  topic,
  guide,
  owners,
  ownerParam,
  frage,
  onOwnersChanged,
  onChanged,
}: {
  year: number;
  topic: AngabenTopic;
  guide: TaxGuide;
  owners: readonly Owner[];
  ownerParam: string | null;
  frage: string | null;
  onOwnersChanged: () => void;
  onChanged: () => void;
}) {
  const a = useT(messages);
  const proposals = proposalsOf(guide).filter((p) => PROPOSAL_QUESTION[p.group] !== undefined);
  const mine = proposals.filter((p) => topicOfProposal(p) === topic);
  // Opened at the question asked for, else at the first question a proposal pre-fills, else at
  // the first open one (the flow's own default).
  const first = mine[0];
  const start = frage
    ? { key: frage, ownerId: ownerParam }
    : first
      ? { key: PROPOSAL_QUESTION[first.group]!, ownerId: first.group === "benefit" ? (first.owner_id ?? null) : null }
      : null;
  const extra = useCallback(
    (slot: SlotExtra) => <SlotProposals key={`${slot.slot.key}:${slot.slot.owner_id ?? ""}`} extra={slot} proposals={mine} owners={owners} onChanged={onChanged} />,
    [mine, owners, onChanged],
  );
  const kinds = OWNER_KINDS[topic];
  // The person whose page this is (frames 4 and 7: „Eure Angaben · <Name>“), for a topic per person.
  const eyebrowOwner = topic === "pay" || kinds ? (owners.find((o) => o.id === ownerParam) ?? owners[0] ?? null) : null;
  useHashTarget(topic);
  // Phase 10 §7.13 (c) 1, D315: the end of a topic offers the next one and waits for the click
  // (Luis: „Wait to click next“); the last topic leads back to the list.
  const order = (guide.topics ?? []).map((t) => t.topic).filter(isTopic);
  const following = order[order.indexOf(topic) + 1] ?? null;
  const own = (guide.topics ?? []).find((t) => t.topic === topic);
  const end = (
    // Topic to topic and back to the list stay inside Eure Angaben: no back bar (§7.58); the
    // screen's own „‹ Eure Angaben“ leads back.
    <Link
      className="button-link"
      data-back="none"
      href={following ? angabenTopicHref(year, following) : taxFormHref("angaben", { year, propertyId: null, ownerId: null })}
    >
      {following ? a.nextTopic(a.topic(following)) : a.allTopics}
    </Link>
  );
  return (
    <div className="stack angaben angaben-topic-screen">
      <p className="fragen-back" data-back="none">
        <Link href={taxFormHref("angaben", { year, propertyId: null, ownerId: null })}>{a.back}</Link>
      </p>
      <p className="k-eyebrow">{eyebrowOwner ? a.eyebrowOf(eyebrowOwner.full_name) : a.eyebrow}</p>
      <h2>{a.topic(topic)}</h2>
      {topic === "pay" ? <PayEntries year={year} guide={guide} owners={owners} ownerParam={ownerParam} onChanged={onChanged} /> : null}
      {topic === "couple" ? (
        owners.map((owner) => (
          <OwnerTaxCard
            key={owner.id}
            owner={owner}
            onSaved={() => {
              onOwnersChanged();
              onChanged();
            }}
          />
        ))
      ) : null}
      <QuestionnaireFlow year={year} topic={topic} embedded start={start} extra={extra} end={end} missing={angabenTopicPoints(guide, topic).length} onAnswered={(rows) => (rows ? onChanged() : undefined)} />
      <AngabenPoints year={year} topic={topic} />
      {kinds ? <OwnerEntries year={year} topic={topic} kinds={kinds} owners={owners} ownerParam={ownerParam} /> : null}
      {topic === "children" || topic === "household" ? (
        <section className="card stack" aria-labelledby="angaben-entries">
          <h3 id="angaben-entries">{a.otherEntries}</h3>
          <p className="muted">{a.otherEntriesLine}</p>
          <HouseholdReturnBlocks year={year} part={topic} />
        </section>
      ) : null}
      {/* A topic without questions (its entries only) ends here instead of in the flow's summary. */}
      {own && own.questions_total === 0 ? <div className="row">{end}</div> : null}
    </div>
  );
}

function topicOfProposal(proposal: BookedProposal): AngabenTopic | null {
  if (proposal.group === "benefit") return "benefits";
  if (proposal.group === "childcare") return "children";
  if (proposal.group === "donation" || proposal.group === "household_services") return "household";
  return null;
}

/** A question's pre-filled answer from the bookings (frame 3; frame 5 per donation recipient):
 * „aus euren Konten“, its payments, „Ja, übernehmen“ and „Anders eintragen“. Each proposal is
 * saved through ProposalForm (POST /return-inputs with from_proposal); the last one answers the
 * question „Ja“, since its row is written. */
function SlotProposals({
  extra,
  proposals,
  owners,
  onChanged,
}: {
  extra: SlotExtra;
  proposals: readonly BookedProposal[];
  owners: readonly Owner[];
  onChanged: () => void;
}) {
  const a = useT(messages);
  const t = useT(guideText);
  const f = useFormat();
  const [taken, setTaken] = useState<readonly string[]>([]);
  // A benefit booked on a joint account names no owner: it is offered on each owner's question,
  // and ProposalForm asks whose it is.
  const matching = proposals.filter(
    (p) =>
      PROPOSAL_QUESTION[p.group] === extra.slot.key &&
      (p.group !== "benefit" || p.owner_id == null || p.owner_id === (extra.slot.owner_id ?? null)),
  );
  const left = matching.filter((p) => !taken.includes(proposalKey(p)));
  const current = left[0];
  if (matching.length === 0 || !current) return null;
  const [title, text] = proposalTexts(current, t);
  return (
    <div className="card stack angaben-prefill">
      {matching.length > 1 ? (
        <ul className="angaben-recipients" aria-label={a.donationsList}>
          {matching.map((p) => (
            <li key={proposalKey(p)} className="row">
              <span>{p.payee_name ?? p.payee ?? "–"}</span>
              <span className="spacer" />
              <span>{f.money(p.difference)}</span>
              <span className="angaben-source">{taken.includes(proposalKey(p)) ? a.payAlready : a.fromAccounts}</span>
            </li>
          ))}
        </ul>
      ) : null}
      <p>
        <strong>{title}</strong> <span className="angaben-source">{a.fromAccounts}</span>
      </p>
      <p className="muted">{text}</p>
      <ProposalExtras proposal={current} onChanged={onChanged} />
      <ProposalForm
        key={proposalKey(current)}
        proposal={current}
        owners={owners}
        submitLabel={a.takeYes}
        cancelLabel={a.enterOther}
        onDone={() => {
          const rest = left.length - 1;
          setTaken((list) => [...list, proposalKey(current)]);
          onChanged();
          if (rest > 0) return;
          // Every row is written, so the question is answered: „Ja“ for a yes/no question; for
          // the benefit question (a choice) the proposal's benefit when it is one of the choices,
          // else the person picks it below.
          if (extra.question.answer_type !== "choice") extra.answer(null);
          else if (current.benefit && (extra.question.choices ?? []).some((c) => c.code === current.benefit)) extra.answer(current.benefit);
        }}
        onStale={onChanged}
        onCancel={extra.other}
      />
    </div>
  );
}

/** „Ihr beide“: church tax and Bundesland of one owner, two questions saved through the owner
 * command (PATCH /owners/{id}, the Eigentümer form's body); church tax needs the Bundesland. */
function OwnerTaxCard({ owner, onSaved }: { owner: Owner; onSaved: () => void }) {
  const a = useT(messages);
  const form = useFormErrors(["church_tax", "tax_state"]);
  const [church, setChurch] = useState<boolean | null>(owner.church_tax ?? null);
  const [state, setState] = useState<StateCode | "">(owner.tax_state ?? "");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const churchId = `angaben-church-${owner.id}`;
  const stateId = `angaben-state-${owner.id}`;
  async function save() {
    setBusy(true);
    setSaved(false);
    form.clear();
    try {
      await ok(
        api.PATCH("/api/owners/{owner_id}", {
          params: { path: { owner_id: owner.id } },
          body: {
            full_name: owner.full_name,
            tax_id_ref: owner.tax_id_ref ?? null,
            church_tax: church === true,
            tax_state: state === "" ? null : state,
          },
        }),
      );
      setSaved(true);
      onSaved();
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="card stack" aria-labelledby={`${churchId}-title`}>
      <h3 id={`${churchId}-title`}>{a.ownerQuestions(owner.full_name)}</h3>
      <fieldset className="stack">
        <legend id={churchId}>{a.churchAskOwner(owner.full_name)}</legend>
        <FieldHelpNote form="owner" field="church_tax" label={a.churchAskOwner(owner.full_name)} />
        <div className="fragen-answers" role="group" aria-labelledby={churchId}>
          <button type="button" className={church === true ? "" : "secondary"} aria-pressed={church === true} onClick={() => setChurch(true)}>
            {a.yes}
          </button>
          <button type="button" className={church === false ? "" : "secondary"} aria-pressed={church === false} onClick={() => setChurch(false)}>
            {a.no}
          </button>
        </div>
      </fieldset>
      <label htmlFor={stateId}>{a.stateAsk(owner.full_name)}</label>
      <FieldHelpNote form="owner" field="tax_state" label={a.stateAsk(owner.full_name)} />
      <select id={stateId} value={state} onChange={(e) => setState(e.target.value as StateCode | "")}>
        <option value="">{a.pick}</option>
        {(Object.entries(STATE_CODE) as [StateCode, string][]).map(([code, label]) => (
          <option key={code} value={code}>
            {label}
          </option>
        ))}
      </select>
      <FormBanner errors={form.errors} />
      <div className="row">
        <button type="button" disabled={busy || church === null || state === ""} onClick={() => void save()}>
          {busy ? a.saving : a.save}
        </button>
        {saved ? <span className="muted">{a.saved}</span> : null}
      </div>
    </section>
  );
}

/** Arbeitslohn of one person (mockup 35e frame 4): the gross pay as the guide serves it (its
 * source as a chip), „Kein Arbeitslohn“ as a row (it opens the inputs below), „Warum?“ in one
 * line, then „Lohnsteuerbescheinigung hochladen“ (read by the same upload and suggestion form as
 * on the document page, phase 4b step 2; its values shown with their line and saved with „Stimmt
 * so“) and „Ohne Dokument eintragen“ (the pay inputs, income.tsx: expected gross pay, a Bescheid's
 * zvE, a typed rate, „Kein Arbeitslohn“). */
function PayEntries({
  year,
  guide,
  owners,
  ownerParam,
  onChanged,
}: {
  year: number;
  guide: TaxGuide;
  owners: readonly Owner[];
  ownerParam: string | null;
  onChanged: () => void;
}) {
  const a = useT(messages);
  const f = useFormat();
  const [uploaded, setUploaded] = useState<Uploaded | null>(null);
  const without = useRef<HTMLDetailsElement>(null);
  const owner = owners.find((o) => o.id === ownerParam) ?? owners[0] ?? null;
  const entry = (guide.topics ?? []).find((t) => t.topic === "pay")?.owners?.find((o) => o.owner_id === owner?.id) ?? null;
  function openWithout() {
    if (!without.current) return;
    without.current.open = true;
    without.current.scrollIntoView({ block: "start" });
  }
  return (
    <>
      <section className="k-card k-top k-panel-head k-tone-cre angaben-pay-head" aria-labelledby="angaben-pay-head">
        <CardHead icon="L">
          <span id="angaben-pay-head">{a.payHeadTitle(year)}</span>
        </CardHead>
        <p className="k-panel-main">{entry?.gross ? f.money(entry.gross) : "–"}</p>
        <span className="k-chips k-panel-chips">
          {entry?.gross_source ? <Chip tone={entry.gross_source === "certificate" ? "up" : "warn"}>{a.payFrom(entry.gross_source)}</Chip> : null}
          {owner ? <Chip neutral>{owner.full_name}</Chip> : null}
        </span>
        <p className="k-panel-sub">{entry?.gross_source === "certificate" ? a.payHeadRead : entry?.gross_source ? a.payHeadUntil : a.payHeadNone}</p>
      </section>
      <section className="k-card k-top k-tone-cre" aria-label={a.noPayTitle}>
        <TaxRows label={a.noPayTitle}>
          <TaxRow
            link={{
              href: "#arbeitslohn",
              onClick: (event) => {
                event.preventDefault(); // the inputs are hidden until opened: open them, then scroll
                openWithout();
              },
            }}
            letter="K" tone="cre" title={a.noPayTitle} sub={a.noPayLine(year)} />
        </TaxRows>
      </section>
      <p className="tax-k-note">{a.payWhy}</p>
      {uploaded ? (
        <section className="card stack" aria-labelledby="angaben-pay-upload">
          <h3 id="angaben-pay-upload">{a.payUploadTitle}</h3>
          <ReadCertificate uploaded={uploaded} onApplied={onChanged} onAnother={() => setUploaded(null)} />
        </section>
      ) : null}
      <div className="k-btns tax-k-col-btns">
        <UploadControl button label={a.payUpload} prefill onUploaded={setUploaded} />
        <button type="button" className="k-btn k-sec" onClick={openWithout}>
          {a.payWithout}
        </button>
      </div>
      <details id="arbeitslohn" ref={without} className="card stack angaben-without">
        <summary>{a.payWithout}</summary>
        <IncomeSection owners={[...owners]} fixedYear={year} />
      </details>
    </>
  );
}

function ReadCertificate({ uploaded, onApplied, onAnother }: { uploaded: Uploaded; onApplied: () => void; onAnother: () => void }) {
  const a = useT(messages);
  const id = uploaded.document.id;
  const load = useCallback(() => ok(api.GET("/api/documents/{document_id}", { params: { path: { document_id: id } } })), [id]);
  const detail = useLoad(load);
  const directory = useLoad(loadDirectory);
  // The read runs as a job; ProposalSection polls it and shows its values once it settles.
  return (
    <div className="stack">
      <p className="muted">
        {a.payReadFrom} · <OnTopLink href={`/documents/${id}`}>{uploaded.document.original_filename ?? id}</OnTopLink>
      </p>
      {uploaded.aiUnavailable ? (
        <Notice>
          <OnTopLink href={`/documents/${id}`}>{uploaded.document.original_filename ?? id}</OnTopLink>
        </Notice>
      ) : (
        <Loading state={detail}>
          {(data: DocumentDetail) => (
            <ProposalSection
              detail={data}
              directory={directory.data ?? null}
              onApplied={() => {
                detail.reload();
                onApplied();
              }}
              applyLabel={a.stimmtSo}
            />
          )}
        </Loading>
      )}
      <div className="row">
        <button type="button" className="link" onClick={onAnother}>
          {a.payUpload}
        </button>
      </div>
    </div>
  );
}

/** One owner's input blocks of a topic (returnInputs.tsx InputsPanel, only the topic's kinds),
 * the owner picked by ?eigentuemer=…. Each block keeps its anchor `#eingabe-<kind>`. */
function OwnerEntries({
  year,
  topic,
  kinds,
  owners,
  ownerParam,
}: {
  year: number;
  topic: AngabenTopic;
  kinds: readonly string[];
  owners: readonly Owner[];
  ownerParam: string | null;
}) {
  const a = useT(messages);
  const owner = owners.find((o) => o.id === ownerParam) ?? owners[0] ?? null;
  const ownerId = owner?.id ?? "";
  const loadRows = useCallback(
    () => ok(api.GET("/api/return-inputs", { params: { query: { tax_year: year, owner_id: ownerId } } })),
    [ownerId, year],
  );
  const rows = useLoad(loadRows);
  const changed = useReturnInputsSync(rows.reload);
  useHashTarget(rows.data);
  if (!owner) return null;
  return (
    <section className="card stack" aria-labelledby="angaben-entries">
      <h3 id="angaben-entries">{a.otherEntries}</h3>
      {owners.length > 1 ? (
        <nav aria-label={a.pickOwner} className="row tax-owner-switch">
          {owners.map((o) => (
            <Link key={o.id} href={angabenTopicHref(year, topic, { ownerId: o.id })} aria-current={o.id === owner.id ? "page" : undefined} scroll={false}>
              {o.full_name}
            </Link>
          ))}
        </nav>
      ) : null}
      <p className="muted">{a.entriesFor(owner.full_name)}</p>
      <Loading state={rows}>
        {(list) => <InputsPanel key={owner.id} ownerId={owner.id} year={year} rows={list} onChanged={changed} kinds={kinds} />}
      </Loading>
    </section>
  );
}
