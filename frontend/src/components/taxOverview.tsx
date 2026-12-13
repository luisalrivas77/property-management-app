"use client";

// Steuern › Überblick in the card style (phase 10 §7.39, D542, D543; mockup 35e frames 1, 2, 25,
// 28): the estimate's result as the main card („›“ opens „So rechnet die Schätzung“), „Jetzt
// dran“ with its one button, the four steps and the forms to look at. Everything on the page is
// GET /tax/{year}/guide's (one request); the panel reads GET /tax/return-estimate only when it
// opens. Every euro figure is the server's (principle 1): the page words, links and formats them,
// it adds nothing up.
import type { ReactNode } from "react";

import type { Owner, Property } from "@/api/schemas";
import type { components } from "@/api/types";
import { type Translation, useFormat, useT } from "@/i18n";
import { taxGuide as guideText } from "@/i18n/taxGuide";
import { angaben as angabenText } from "@/i18n/angaben";
import { taxOverview as messages } from "@/i18n/taxOverview";
import { returnEstimate as estimateText } from "@/i18n/returnEstimate";

import { DetailLayout, DetailPanel, useDetail } from "./DetailPanel";
import { Button, Calc, Card, CardHead, Chip, Fold, MainCard, PanelBody, PanelHead, PanelStep, useKitFormat, type CalcLine, type Tone } from "./kit";
import { Breakdown, isZeroAmount, MissingRows, notModelledText, taxClassSentence, useReturnEstimate, type ReturnEstimate } from "./returnEstimate";
import { WARNING_TEXT } from "./labels";
import { angabenTopicHref, TaxHead, taxFormHref, taxGuideHref, taxStepHref } from "./taxYear";
import { WarningActionView, WhatToDo } from "./todos";
import { TaxRow, TaxRows } from "./taxRows";

type TaxGuide = components["schemas"]["TaxGuide"];
type GuideStep = components["schemas"]["GuideStep"];
type GuideFormResult = components["schemas"]["GuideFormResult"];
type T = Translation<(typeof messages)["de"]>;
type G = Translation<(typeof guideText)["de"]>;

/** The panel's kind: `#d-schaetzung-<year>`. */
export const ESTIMATE_DETAIL = "schaetzung";

function magnitude(value: string): string {
  return value.replace(/^-/, "");
}

/** „Erstattung“ for a negative result, „Nachzahlung“ for a positive one (the server's sign). */
function direction(result: string, t: T): string {
  if (isZeroAmount(result)) return t.neither;
  return result.startsWith("-") ? t.refund : t.backPayment;
}

/** The squares' colours of the four steps and of the forms (mockup 35e frame 1). */
const STEP_TONES: readonly Tone[] = ["cmo", "cre", "cfr", "cdr"];
const FORM_TONE: Record<string, Tone> = { V: "cre", N: "cdr", A: "cmo" };

interface StepView {
  letter: string;
  title: string;
  sub: string;
  href: string;
}

function propertyLabel(properties: readonly Property[], id: string | null | undefined): string {
  return properties.find((p) => p.id === id)?.label ?? "";
}

function stepView(step: GuideStep, index: number, year: number, properties: readonly Property[], g: G): StepView {
  const letter = String(index + 1);
  switch (step.kind) {
    case "angaben":
      return { letter, title: g.stepAngaben, sub: g.stepAngabenSub, href: taxFormHref("angaben", { year, propertyId: null, ownerId: null }) };
    case "property":
      return {
        letter,
        title: g.stepProperty(propertyLabel(properties, step.property_id)),
        sub: g.stepPropertySub,
        href: taxStepHref(year, "immobilie", step.property_id ?? null),
      };
    case "documents":
      return {
        letter,
        title: g.stepBelege,
        sub: step.total ? g.stepBelegeSub(step.done ?? 0, step.total) : g.stepBelegeNone,
        href: taxStepHref(year, "belege"),
      };
    default:
      return { letter, title: g.stepReview, sub: g.stepReviewSub, href: taxStepHref(year, "pruefen") };
  }
}

/** A step's state on its row: „N offen“ (warn), „ab <Monat>“, „noch nicht“, „erledigt“. */
function stepState(step: GuideStep, g: G, month: (iso: string) => string): string {
  if (step.state === "done") return step.kind === "review" ? g.stateReady : g.stateDone;
  if (step.state === "waiting") return step.waiting_from ? g.stateWaiting(month(step.waiting_from)) : g.stateNotYet;
  return g.stateOpen(step.open);
}

/** One row of „Formulare ansehen“ for a form result of the guide. */
function formRow(
  form: GuideFormResult,
  year: number,
  properties: readonly Property[],
  owners: readonly Owner[],
  t: T,
  money: (value: string) => string,
): { key: string; letter: string; title: string; sub: string; href: string } {
  if (form.form === "anlage_v") {
    const label = propertyLabel(properties, form.property_id);
    const result = form.result;
    const figure =
      result == null ? t.noFigure : result.startsWith("-") ? t.loss(money(result)) : t.surplus(money(result));
    return {
      key: `v-${form.property_id ?? ""}`,
      letter: "V",
      title: t.formV(label),
      sub: figure,
      href: taxFormHref("v", { year, propertyId: form.property_id ?? null, ownerId: null }),
    };
  }
  const name = owners.find((o) => o.id === form.owner_id)?.full_name ?? "";
  return {
    key: `n-${form.owner_id ?? ""}`,
    letter: "N",
    title: t.formN(name),
    sub: form.result == null ? t.noFigure : t.income(money(form.result)),
    href: taxFormHref("n", { year, propertyId: null, ownerId: form.owner_id ?? null }),
  };
}

export function TaxOverview({
  guide,
  properties,
  owners,
  now,
}: {
  guide: TaxGuide;
  properties: readonly Property[];
  owners: readonly Owner[];
  /** The „Jetzt dran“ sentence and its step's button, worded by the guide screen. */
  now: { text: string; button: { label: string; href: string } | null };
}) {
  const t = useT(messages);
  const g = useT(guideText);
  const a = useT(angabenText);
  const f = useFormat();
  const k = useKitFormat();
  const year = guide.tax_year;
  const detail = useDetail(ESTIMATE_DETAIL);
  const estimate = guide.estimate;
  const total = guide.steps.length;
  const forms = guide.forms ?? [];
  const nextStep = guide.next_step != null ? guide.steps[guide.next_step] : null;
  const openTopics = (guide.topics ?? []).filter((topic) => topic.state === "open").length;
  const nowLine = nextStep?.kind === "angaben" && openTopics > 0 ? t.nowAngaben(openTopics) : now.text;
  const firstTopic = (guide.topics ?? []).find((topic) => topic.state === "open");
  const nowButton =
    nextStep?.kind === "angaben" && firstTopic ? { label: t.inOrder, href: angabenTopicHref(year, firstTopic.topic) } : now.button;
  const panel = detail.id === String(year) ? <EstimatePanel year={year} owners={owners} properties={properties} onClose={detail.close} /> : null;

  const main = (
    <MainCard
      className="tax-k-a-main"
      icon="E"
      title={t.mainTitle(year)}
      link={estimate ? detail.linkProps(String(year)) : undefined}
      number={estimate ? f.money(magnitude(estimate.result)) : "–"}
      chips={
        estimate ? (
          <>
            <Chip tone={estimate.result.startsWith("-") ? "up" : isZeroAmount(estimate.result) ? undefined : "down"}>
              {direction(estimate.result, t)}
            </Chip>
            <Chip neutral>{estimate.status === "certified" ? t.certified : t.estimated}</Chip>
          </>
        ) : (
          <Chip neutral>{t.noEstimate}</Chip>
        )
      }
      sub={t.dueLine(`${k.shortDay(guide.filing_deadline)} ${guide.filing_deadline.slice(0, 4)}`, guide.steps_done, total)}
    />
  );
  const nowCard = (
    <Card variant="top" tone="warn" label={t.nowTitle} className="tax-k-a-now">
      <CardHead icon="!">{t.nowTitle}</CardHead>
      <p className="tax-k-flag">
        {nowLine}
        {firstTopic && nowLine !== now.text ? <span className="tax-k-flag-sub">{t.nextTopic(a.topic(firstTopic.topic))}</span> : null}
      </p>
      {nowButton ? (
        <div className="k-btns">
          <Button link={{ href: nowButton.href, "data-back": "none" }}>{nowButton.label}</Button>
        </div>
      ) : null}
    </Card>
  );
  const stepsCard = (
    <Card variant="top" tone="accent" label={t.stepsTitle} className="tax-k-a-steps">
      <CardHead icon="S">{t.stepsTitle}</CardHead>
      <TaxRows label={t.stepsTitle} stay>
        {guide.steps.map((step, index) => {
          const view = stepView(step, index, year, properties, g);
          return (
            <TaxRow
              key={`${step.kind}-${step.property_id ?? ""}`}
              href={view.href}
              letter={view.letter}
              title={view.title}
              sub={view.sub}
              state={stepState(step, g, k.shortMonth)}
              tone={STEP_TONES[index % STEP_TONES.length]}
              warn={step.state === "open"}
              current={index === guide.next_step}
            />
          );
        })}
      </TaxRows>
    </Card>
  );
  const formsCard = (
    <Card variant="top" tone="cre" label={t.formsTitle} className="tax-k-a-forms">
      <CardHead icon="F">{t.formsTitle}</CardHead>
      <TaxRows label={t.formsTitle} stay>
        {forms.map((form) => {
          const row = formRow(form, year, properties, owners, t, f.money);
          return <TaxRow key={row.key} href={row.href} letter={row.letter} tone={FORM_TONE[row.letter]} title={row.title} sub={row.sub} />;
        })}
        <TaxRow
          href={taxFormHref("angaben", { year, propertyId: null, ownerId: null })}
          letter="A"
          tone={FORM_TONE.A}
          title={t.angabenRow}
          sub={t.angabenSub}
        />
      </TaxRows>
      <p className="tax-k-note">{t.kapSo}</p>
    </Card>
  );
  return (
    <DetailLayout panel={panel}>
      <TaxHead current="guide" state={{ year, propertyId: null, ownerId: null }} />
      <div className="tax-k-wrap">
        <div className="tax-k-grid tax-k-overview">
          {main}
          {nowCard}
          {stepsCard}
          {formsCard}
        </div>
      </div>
    </DetailLayout>
  );
}

// --- „So rechnet die Schätzung“ (frame 2) ------------------------------------------------------

function EstimatePanel({
  year,
  owners,
  properties,
  onClose,
}: {
  year: number;
  owners: readonly Owner[];
  properties: readonly Property[];
  onClose: () => void;
}) {
  const t = useT(messages);
  const g = useT(guideText);
  const state = useReturnEstimate(year);
  let body: ReactNode;
  if (state.data === undefined) {
    body =
      state.error == null ? null : (
        <PanelBody>
          <p className="muted">{t.failed}</p>
          <Button secondary onClick={state.reload}>
            {t.retry}
          </Button>
        </PanelBody>
      );
  } else if (state.data === null) {
    body = (
      <PanelBody>
        <p className="muted">{t.noRuleSet(year)}</p>
      </PanelBody>
    );
  } else {
    body = <EstimateBody estimate={state.data} owners={owners} properties={properties} onChanged={state.reload} />;
  }
  return (
    <DetailPanel title={t.panelTitle} backLabel={g.backLabel} onClose={onClose}>
      {body}
    </DetailPanel>
  );
}

function EstimateBody({
  estimate,
  owners,
  properties,
  onChanged,
}: {
  estimate: ReturnEstimate;
  owners: readonly Owner[];
  properties: readonly Property[];
  onChanged: () => void;
}) {
  const t = useT(messages);
  const e = useT(estimateText);
  const f = useFormat();
  const year = estimate.tax_year;
  const result = estimate.result;
  const a = estimate.assessed;
  const ownerName = (id: string | null | undefined) => owners.find((o) => o.id === id)?.full_name ?? e.owner;
  const propertyName = (id: string) => properties.find((p) => p.id === id)?.label ?? e.property;
  const income: CalcLine[] = [
    ...(estimate.income_n ?? []).map((n, index) => ({
      key: `n-${n.owner_id}`,
      op: (index === 0 ? "" : "+") as CalcLine["op"],
      label: `Anlage N · ${ownerName(n.owner_id)}`,
      value: f.money(n.result),
    })),
    ...(estimate.income_v ?? []).map((v, index) => ({
      key: `v-${v.property_id}`,
      op: (index === 0 && (estimate.income_n ?? []).length === 0 ? "" : "+") as CalcLine["op"],
      label: `Anlage V · ${propertyName(v.property_id)}`,
      value: f.money(v.result),
    })),
    { key: "sum", op: "=", label: e.totalIncome, value: f.money(estimate.total_income) },
  ];
  const zve: CalcLine[] = [
    { op: "", label: e.totalIncome, value: f.money(estimate.total_income) },
    { op: "−", label: t.specialTotal, value: f.money(estimate.special_expenses) },
    { op: "=", label: t.zve, value: f.money(estimate.zve) },
  ];
  const tax: CalcLine[] = [
    { key: "est", op: "", label: t.incomeTax, value: f.money(a.est) },
    ...(!isZeroAmount(a.credit_35a) ? [{ key: "35a", op: "−" as const, label: t.credit35a, value: f.money(a.credit_35a) }] : []),
    { key: "soli", op: "+", label: t.soli, value: f.money(a.soli) },
    { key: "church", op: "+", label: t.church, value: f.money(a.church) },
    { key: "total", op: "=", label: t.assessed, value: f.money(a.total) },
  ];
  const outcome: CalcLine[] = [
    { op: "", label: t.assessed, value: f.money(a.total) },
    { op: "−", label: t.withheld, value: f.money(estimate.withheld.total) },
    {
      op: "=",
      label: isZeroAmount(result) ? t.expectedNeither : result.startsWith("-") ? t.resultRefund : t.resultBackPayment,
      value: f.money(magnitude(result)),
    },
  ];
  const filing = estimate.filing_required;
  const classes = taxClassSentence(estimate);
  const missing = estimate.missing ?? [];
  // The estimate's own notes with their action (a proposal to look at, a value to type); the
  // filing duty and the open questions are said above.
  const notes = (estimate.warnings ?? []).filter(
    (w) => w.code !== "return.filing_required" && w.code !== "return.questionnaire_open",
  );
  return (
    <>
      <PanelHead
        eyebrow={t.panelEyebrow(year)}
        number={f.money(magnitude(result))}
        tone={result.startsWith("-") ? "up" : isZeroAmount(result) ? "accent" : "down"}
        chips={
          <>
            <Chip>{isZeroAmount(result) ? t.expectedNeither : result.startsWith("-") ? t.expectedRefund : t.expectedBackPayment}</Chip>
            <Chip neutral>{estimate.status === "certified" ? t.certified : t.estimated}</Chip>
          </>
        }
        sub={`${t.panelSub(year)} · ${
          filing.required
            ? e.filingRequired((filing.reasons ?? []).join("; "), f.date(filing.deadline))
            : e.filingVoluntary((filing.reasons ?? []).join("; "))
        }`}
      />
      <PanelBody>
        <div className="tax-k-pgrid">
          <PanelStep title={t.block1}>
            <Calc lines={income} label={t.block1} />
          </PanelStep>
          <PanelStep title={t.block2}>
            <Calc lines={zve} label={t.block2} />
          </PanelStep>
          <PanelStep title={t.block3}>
            <Calc lines={tax} label={t.block3} />
          </PanelStep>
          <PanelStep title={t.block4}>
            <Calc lines={outcome} label={t.block4} />
          </PanelStep>
        </div>
        {missing.length > 0 ? (
          <Card variant="top" tone="warn" label={t.missingTitle(missing.length)}>
            <CardHead icon="!">{t.missingTitle(missing.length)}</CardHead>
            <MissingRows items={missing} owners={[...owners]} year={year} />
          </Card>
        ) : null}
        {notes.length > 0 ? (
          <Card variant="top" tone="warn" label={t.notesTitle}>
            <CardHead icon="!">{t.notesTitle}</CardHead>
            {notes.map((warning, index) => (
              <div key={`${warning.code}-${index}`} className="tax-k-noterow">
                <p className="k-one">{WARNING_TEXT[warning.code](warning.params ?? {})}</p>
                <WhatToDo warning={warning} />
                <WarningActionView warning={warning} ctx={{ year }} onChanged={onChanged} />
              </div>
            ))}
          </Card>
        ) : null}
        {classes || (estimate.not_modelled ?? []).length > 0 ? (
          <Card label={t.furtherTitle}>
            <CardHead>{t.furtherTitle}</CardHead>
            {classes ? <p className="k-one">{classes}</p> : null}
            {(estimate.not_modelled ?? []).length > 0 ? <p className="k-one">{e.notConsidered((estimate.not_modelled ?? []).map((code) => notModelledText(code, estimate, e, f)).join(", "))}</p> : null}
          </Card>
        ) : null}
        <Card label={t.linesTitle}>
          <CardHead>{t.linesTitle}</CardHead>
          <Fold openLabel={t.linesOpen} closeLabel={t.linesClose} more={<Breakdown estimate={estimate} owners={[...owners]} properties={[...properties]} />}>
            {null}
          </Fold>
        </Card>
        <p className="tax-k-note">{t.note}</p>
      </PanelBody>
    </>
  );
}

/** Prüfen und abgeben's „Ergebnis“ (frame 15): the guide's estimate with its direction and the
 * open points; „›“ opens the estimate's panel on Überblick. */
export function ResultCard({ guide, open }: { guide: TaxGuide; open: number }) {
  const g = useT(guideText);
  const t = useT(messages);
  const f = useFormat();
  const year = guide.tax_year;
  const estimate = guide.estimate;
  return (
    <MainCard
      icon="E"
      title={t.resultTitle}
      link={estimate ? { href: `${taxGuideHref(year)}#d-${ESTIMATE_DETAIL}-${year}` } : undefined}
      number={estimate ? f.money(magnitude(estimate.result)) : "–"}
      chips={
        estimate ? (
          <>
            <Chip tone={estimate.result.startsWith("-") ? "up" : isZeroAmount(estimate.result) ? undefined : "down"}>
              {direction(estimate.result, t)}
            </Chip>
            {open > 0 ? <Chip tone="warn">{t.pointsOpen(open)}</Chip> : <Chip neutral>{t.allClear}</Chip>}
          </>
        ) : (
          <Chip neutral>{t.noEstimate}</Chip>
        )
      }
      sub={guide.ready ? g.resultFinal : g.resultChanges}
    />
  );
}
