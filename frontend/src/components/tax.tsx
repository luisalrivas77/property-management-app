"use client";

// The Anlage V draft of one property and tax year (phase-3.md §11, docs/mockups/04-tax-year.png).
// GET /properties/{id}/anlage-v computes it on every read; every euro figure on this screen is
// one the backend computed (principle 1). The screen formats, counts and links, nothing more:
// no sum, share or rate is computed here. No tenant name appears (D5): a payment is its date,
// category and amount, a counterparty only its masked IBAN.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState, type MouseEvent, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import { RULE_CODE_TEXT } from "@/api/errors";
import type {
  AnlageVDraft,
  DraftLine,
  DraftWarning,
  LimitStatus,
  Property,
  TaxExport,
  TaxExportKind,
  TaxExportState,
  SourcePayment,
  TaxSourceRef,
} from "@/api/schemas";
import { formatter, localized, translate, useFormat, useT } from "@/i18n";
import { common } from "@/i18n/common";
import { anlageVCards } from "@/i18n/anlageVCards";
import { taxDraft } from "@/i18n/taxDraft";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { loadActiveTaxYear } from "@/lib/taxYear";

import { formatShare } from "./format";
import { ReadUpload } from "./documents";
import { TaxEffectLine } from "./income";
import { ALLOCATION_CATEGORY, DOCUMENT_SUBTYPE, DOCUMENT_TYPE, TAX_SOURCE_KIND, WARNING_TEXT, taxNote } from "./labels";
import { ActionDialog, Loading } from "./ui";
import { DetailLayout, DetailPanel, useDetail } from "./DetailPanel";
import { Calc, Card, CardHead, Chip, MainCard, PanelBody, PanelHead, PanelStep, type CalcLine } from "./kit";
import { FoldList, TaxRow, TaxRows } from "./taxRows";
import { guidePointHref, propertyAnchorHref, taxFormHref, taxGuideHref, taxStepHref } from "./taxYear";
import { type GuideContext, isTodo, WarningActionView, WhatToDo, resolveAction } from "./todos";
import { useLoad, type Loaded } from "./useLoad";

import "./tax.css";
import { areaHref } from "./propertyAreas";
import { OnTopLink } from "./RecordPanels";
import { rememberedJump, rememberOrigin } from "@/lib/backTrail";

/** "0", "0.00", "-0.0": a decimal string that is zero. */
function isZero(value: string | null | undefined): boolean {
  return value == null || /^-?0*(\.0*)?$/.test(value);
}

/** "07/2026": the month a date falls in. */
interface Action {
  href: string;
  label: string;
}

/** Where a source can be opened today. Payments, transactions, tax inputs, return inputs and
 * the rule sets have no page of their own; they are listed in the sources drawer only. A
 * property ref opens its own property when it names one (the Gesamt card cites several), else
 * the screen's. */
export function linkFor(ref: TaxSourceRef, propertyId?: string): Action | null {
  const t = translate(taxDraft);
  const property = (ref.kind === "property" ? ref.id : null) ?? propertyId;
  switch (ref.kind) {
    case "document":
      return ref.id ? { href: `/documents/${ref.id}`, label: t.openDocument } : null;
    case "loan":
      return ref.id ? { href: `/loans/${ref.id}`, label: t.openLoan } : null;
    case "property":
      return property ? { href: areaHref(property, "stammdaten"), label: t.masterData } : null;
    case "price_split":
      return property ? { href: areaHref(property, "kauf"), label: t.priceSplit } : null;
    case "acquisition_cost":
      return property ? { href: areaHref(property, "kauf"), label: t.acquisitionCosts } : null;
    case "income_input":
      // The household's pay inputs, on Steuern › Eure Angaben since phase 10 D281.
      return { href: "/tax?tab=angaben", label: t.seeIncome };
    default:
      return null;
  }
}

/** A warning without an action of its own in components/todos.tsx (D136) still opens the first
 * source it cites that has a page. */
function refAction(warning: DraftWarning, propertyId: string): Action | null {
  for (const ref of warning.refs ?? []) {
    const link = linkFor(ref, propertyId);
    if (link) return link;
  }
  return null;
}

// --- The screen ---------------------------------------------------------------------------

/** `summary` (the household's Gesamt card, phase-4b.md §10) goes between the header and the
 * tabs; `tabs` replaces the plain tab bar (the page adds Anlage N and the Jahresfragen). */
export function AnlageVScreen({
  property,
  properties,
  year,
  tabs,
}: {
  property: Property;
  properties: Property[];
  year: number;
  /** The head of the tax year (TaxHead, D540). */
  tabs?: ReactNode;
}) {
  const t = useT(taxDraft);
  const router = useRouter();
  const href = useCallback(
    (y: number, propertyId: string) =>
      taxFormHref("v", { year: y, propertyId: properties.length > 1 ? propertyId : null, ownerId: null }),
    [properties.length],
  );

  const loadDraft = useCallback(
    () =>
      ok(
        api.GET("/api/properties/{property_id}/anlage-v", {
          params: { path: { property_id: property.id }, query: { tax_year: year } },
        }),
      ),
    [property.id, year],
  );
  const draft = useLoad(loadDraft);
  // A bookmark or an old link to one of the inputs this page held until D290 (#tax-useful-life,
  // #tax-movable-asset, #tax-grundsteuer, #tax-limit) opens the Immobilie step at that input.
  useEffect(() => {
    const moved = propertyAnchorHref(year, property.id, window.location.hash);
    if (moved) router.replace(moved);
  }, [router, year, property.id]);

  return (
    <>
      {tabs}
      {properties.length > 1 ? (
        <nav aria-label={t.property} className="tax-k-who">
          {properties.map((p) => (
            <Link key={p.id} href={href(year, p.id)} aria-current={p.id === property.id ? "page" : undefined} scroll={false}>
              {p.label}
            </Link>
          ))}
        </nav>
      ) : null}
      <Loading state={draft}>{(data) => <DraftView draft={data} propertyId={property.id} propertyLabel={property.label} onChanged={draft.reload} />}</Loading>
      {/* The form is a view since phase 10 D290: its inputs live in the guided steps. */}
      <p className="muted tax-footer">
        {t.viewOnly} <Link href={taxStepHref(year, "immobilie", property.id)}>{t.toPropertyStep}</Link>
        {" · "}
        <Link href={taxGuideHref(year)}>{t.toAllSteps}</Link> · {t.footer}
      </p>
    </>
  );
}

const loadOwners = () => ok(api.GET("/api/owners"));

/** The panel's kind of one Anlage V line: `#d-zeile-<line key>` (D547). */
export const LINE_DETAIL = "zeile";

/** Whole cents of a money string, only to check that a line's sources add up to its amount
 * before the panel draws them as a sum (the figures shown are the server's). */
function centsOf(value: string | null | undefined): number | null {
  if (value == null) return null;
  const match = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(value.trim());
  if (!match) return null;
  const whole = Number(match[2]) * 100 + Number(((match[3] ?? "") + "00").slice(0, 2));
  return match[1] ? -whole : whole;
}

function DraftView({
  draft,
  propertyId,
  propertyLabel,
  onChanged,
}: {
  draft: AnlageVDraft;
  propertyId: string;
  propertyLabel: string;
  onChanged: () => void;
}) {
  const t = useT(taxDraft);
  const v = useT(anlageVCards);
  const f = useFormat();
  const owners = useLoad(loadOwners);
  const detail = useDetail(LINE_DETAIL);
  const lines = draft.lines ?? [];
  const income = lines.filter((line) => line.key.startsWith("income.") && line.key !== "income.total" && shown(line));
  const costs = lines.filter((line) => line.key.startsWith("wk.") && line.key !== "wk.total" && shown(line));
  const warnings = (draft.warnings ?? []).filter((w) => w.code !== "draft.form_provisional");
  const loadPayments = useCallback(
    () =>
      ok(
        api.GET("/api/properties/{property_id}/anlage-v/sources", {
          params: { path: { property_id: propertyId }, query: { tax_year: draft.tax_year } },
        }),
      ).then((rows) => new Map(rows.map((row) => [row.allocation_id, row]))),
    [propertyId, draft.tax_year],
  );
  const payments = useLoad(loadPayments);
  // A note's action (a document read, a payment opened) reloads the draft and the cited
  // payments: a re-booking (D140) supersedes every row of its bank line, so a point left on that
  // line cites new allocation ids.
  const reloadPayments = payments.reload;
  const changed = useCallback(() => {
    reloadPayments();
    onChanged();
  }, [onChanged, reloadPayments]);
  const ctx = { year: draft.tax_year, propertyId, draft, payments: payments.data };
  const result = draft.totals.result;
  const provisional = draft.rule_set.form_status === "provisional";
  const { months_owned: owned, months_covered: covered, covered_through: through } = draft.coverage;
  const ownerName = (id: string) => owners.data?.find((o) => o.id === id)?.full_name ?? t.owner;
  const open = lines.find((line) => line.key === detail.id);
  const pointDetail = useDetail(POINT_DETAIL);
  const openPoint = sortedPoints(warnings).find((w, index) => pointKey(w, index) === pointDetail.id);
  const panel = open ? (
    <LinePanel line={open} draft={draft} propertyId={propertyId} propertyLabel={propertyLabel} onClose={detail.close} />
  ) : openPoint ? (
    <OpenPointPanel warning={openPoint} ctx={ctx} onChanged={changed} onClose={pointDetail.close} />
  ) : null;
  const lineRow = (line: DraftLine) => (
    <TaxRow
      key={line.key}
      link={detail.linkProps(line.key)}
      title={line.zeile ? `Z. ${line.zeile} · ${line.label}` : line.label}
      sub={lineSublabel(line, draft).join(" · ") || undefined}
      figure={line.amount == null ? (line.ticked ? t.ticked : "–") : f.money(line.amount)}
      warn={(line.sources ?? []).some((ref) => ref.kind === "allocation" && ref.id != null && payments.data?.get(ref.id)?.receipt_missing)}
    />
  );
  const foldRows = (rows: DraftLine[], label: string) => (
    <TaxRows label={label}>
      {rows.slice(0, 5).map(lineRow)}
      {rows.length > 5 ? (
        <details className="k-fold">
          <summary className="k-fold-toggle">
            <span className="k-fold-o">{v.allLines(rows.length)}</span>
            <span className="k-fold-c">{v.fewer}</span>
          </summary>
          {rows.slice(5).map(lineRow)}
        </details>
      ) : null}
    </TaxRows>
  );

  return (
    <PaymentsContext.Provider value={payments}>
      <DetailLayout panel={panel}>
        <div className="tax-k-wrap">
          <div className="tax-k-grid tax-k-two">
            <div className="tax-k-col">
              <MainCard
                icon="V"
                tone="cre"
                title={`Anlage V · ${propertyLabel}`}
                number={f.money(result)}
                chips={
                  <>
                    <Chip tone={result.startsWith("-") ? "down" : "up"}>{result.startsWith("-") ? v.loss : v.surplus}</Chip>
                    {provisional ? <Chip tone="warn">{t.provisionalBadge}</Chip> : null}
                  </>
                }
                sub={[
                  provisional ? v.formNotPublished(draft.tax_year) : null,
                  draft.header.transfer_date.slice(0, 4) === String(draft.tax_year) ? t.ownedSince(f.month(draft.header.transfer_date.slice(0, 7))) : null,
                  owned > 0 && covered >= owned ? t.complete : through ? t.reconciledThrough(f.date(through)) : t.noReconciled,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              />
              <Card variant="top" tone="cdr" label={t.progressLabel}>
                <CardHead icon="S">{t.progressLabel}</CardHead>
                <div
                  className="k-bar tax-k-bar"
                  role="progressbar"
                  aria-label={t.reconciledMonths}
                  aria-valuemin={0}
                  aria-valuemax={owned}
                  aria-valuenow={covered}
                >
                  <i style={{ width: owned > 0 ? `${Math.min(100, (covered / owned) * 100)}%` : "0%" }} />
                </div>
                <p className="tax-k-pbf">
                  <span>{t.monthsReconciled(covered, owned)}</span>
                  {draft.excluded_open.count > 0 ? <Link href="/inbox">{t.excludedOpen(draft.excluded_open.count)}</Link> : null}
                </p>
                <TaxEffectLine propertyId={draft.property_id} taxYear={draft.tax_year} result={draft.totals.result} />
                {draft.header.sold ? <p className="tax-k-note">{t.sold(f.date(draft.header.sold))}</p> : null}
                {draft.tax_free_from ? <p className="tax-k-note">{t.taxFreeFrom(f.date(draft.tax_free_from))}</p> : null}
              </Card>
              <Card variant="top" tone="up" label={t.income}>
                <CardHead icon="E">{t.income}</CardHead>
                {income.length === 0 ? <p className="k-oneline">{t.noAmounts(draft.tax_year)}</p> : foldRows(income, t.income)}
                {income.some((line) => line.key === "income.rent_units" || line.key === "income.rent_total") ? (
                  <UnitRows draft={draft} propertyId={propertyId} />
                ) : null}
                <p className="tax-k-kv">
                  <span>{v.incomeTotal}</span>
                  <b>{f.money(draft.totals.income)}</b>
                </p>
              </Card>
              <Card variant="top" tone="down" label={t.costs}>
                <CardHead icon="W">{t.costs}</CardHead>
                {costs.length === 0 ? <p className="k-oneline">{t.noAmounts(draft.tax_year)}</p> : foldRows(costs, t.costs)}
                <p className="tax-k-kv">
                  <span>{v.costsTotal}</span>
                  <b>{f.money(draft.totals.costs)}</b>
                </p>
              </Card>
            </div>
            <div className="tax-k-col">
              {(draft.owners ?? []).length > 0 ? (
                <Card variant="top" tone="cmo" label={v.owners}>
                  <CardHead icon="E">{v.owners}</CardHead>
                  <TaxRows label={v.owners}>
                    {(draft.owners ?? []).map((owner) => (
                      <TaxRow
                        key={owner.owner_id}
                        plain
                        title={t.ownerShare(ownerName(owner.owner_id), formatShare(owner.share))}
                        figure={f.money(owner.amount)}
                      />
                    ))}
                  </TaxRows>
                </Card>
              ) : null}
              <NotDeductible draft={draft} propertyId={propertyId} />
              <OpenPoints warnings={warnings} />
              <LimitCard limit={draft.limit_15 ?? null} />
              <HandOverCard key={draft.tax_year} propertyId={propertyId} taxYear={draft.tax_year} />
            </div>
          </div>
        </div>
      </DetailLayout>
    </PaymentsContext.Provider>
  );
}

/** One line of Anlage V as a panel (frames 20, 21; D547): its amount, „So gerechnet“ (each
 * source's served amount in this line, „=“ the line's amount, drawn only when they add up),
 * „Belege und Quellen“ (each payment with its part in this line, its bank line and what proves
 * it; the other sources with their links). */
function LinePanel({
  line,
  draft,
  propertyId,
  propertyLabel,
  onClose,
}: {
  line: DraftLine;
  draft: AnlageVDraft;
  propertyId: string;
  propertyLabel: string;
  onClose: () => void;
}) {
  const t = useT(taxDraft);
  const v = useT(anlageVCards);
  const f = useFormat();
  const payments = useContext(PaymentsContext);
  const refs = line.sources ?? [];
  const facts = refs.map((ref) => (ref.kind === "allocation" && ref.id ? payments?.data?.get(ref.id) : undefined));
  // A source's part in this line: the amount the rule stated, else the whole payment's served amount.
  const partOf = (index: number): string | null => refs[index]?.amount ?? facts[index]?.amount ?? null;
  const parts = refs.map((_, index) => centsOf(partOf(index)));
  const total = centsOf(line.amount);
  const addsUp =
    refs.length > 0 &&
    total != null &&
    parts.every((p) => p != null) &&
    // one direction only: a refund among the costs would need a „−“ the sum does not draw
    (parts.every((p) => (p ?? 0) >= 0) || parts.every((p) => (p ?? 0) <= 0)) &&
    Math.abs(parts.reduce<number>((sum, p) => sum + (p ?? 0), 0)) === Math.abs(total);
  const sourceLabel = (index: number): string => {
    const ref = refs[index];
    const fact = facts[index];
    if (fact) return `${ALLOCATION_CATEGORY[fact.category]} ${f.date(fact.booking_date)}`;
    return ref ? TAX_SOURCE_KIND[ref.kind] : "";
  };
  const calc: CalcLine[] = addsUp
    ? [
        ...refs.map((ref, index) => ({
          key: `${ref.kind}-${ref.id ?? "rule"}-${index}`,
          op: (index === 0 ? "" : "+") as CalcLine["op"],
          label: sourceLabel(index),
          value: f.money(String(partOf(index) ?? "0").replace(/^-/, "")),
        })),
        { key: "line", op: "=", label: line.label, value: f.money(String(line.amount ?? "0").replace(/^-/, "")) },
      ]
    : [];
  const missing = facts.filter((fact) => fact?.receipt_missing).length;
  return (
    <DetailPanel title={line.label} backLabel="Anlage V" onClose={onClose}>
      <PanelHead
        eyebrow={`Anlage V · ${propertyLabel}`}
        number={line.amount == null ? (line.ticked ? t.ticked : "–") : f.money(line.amount)}
        tone="cre"
        chips={
          <>
            {line.zeile ? <Chip>{v.zeile(line.zeile)}</Chip> : null}
            {missing > 0 ? <Chip tone="warn">{v.receiptsMissing(missing)}</Chip> : <Chip neutral>{v.sources(refs.length)}</Chip>}
          </>
        }
        sub={[propertyLabel, v.taxYear(draft.tax_year), line.provisional ? t.provisionalBadge : null].filter(Boolean).join(" · ")}
      />
      <PanelBody>
        {addsUp ? (
          <PanelStep title={v.calculated}>
            <Calc lines={calc} label={v.calculated} />
            {lineSublabel(line, draft).map((text, index) => (
              <p key={index} className="tax-k-note">
                {text}
              </p>
            ))}
          </PanelStep>
        ) : lineSublabel(line, draft).length > 0 ? (
          <PanelStep title={v.calculated}>
            {lineSublabel(line, draft).map((text, index) => (
              <p key={index} className="k-one">
                {text}
              </p>
            ))}
          </PanelStep>
        ) : null}
        <PanelStep title={v.receipts}>
          {refs.length === 0 ? <p className="k-oneline">{v.noSources}</p> : null}
          {payments?.error != null ? <ErrorNotice error={payments.error} /> : null}
          <ul className="tax-sources tax-k-sources">
            {refs.map((ref, index) => {
              const key = `${ref.kind}-${ref.id ?? "rule"}-${index}`;
              if (ref.kind === "allocation") {
                return (
                  <li key={key}>
                    <PaymentSource source={ref} fact={facts[index]} />
                  </li>
                );
              }
              const link = linkFor(ref, propertyId);
              return (
                <li key={key}>
                  <span>{TAX_SOURCE_KIND[ref.kind]}</span>
                  {ref.amount != null ? <span className="num">{f.money(ref.amount)}</span> : null}
                  {link ? <OnTopLink href={link.href}>{link.label}</OnTopLink> : null}
                </li>
              );
            })}
          </ul>
        </PanelStep>
        {formRef(line) ? <p className="tax-k-note">{formRef(line)}</p> : null}
      </PanelBody>
    </DetailPanel>
  );
}

// --- Progress and the three figures -------------------------------------------------------


// --- Lines --------------------------------------------------------------------------------

/** Whether a line belongs on the screen: an amount other than zero, a ticked flag, or a
 * provisional line (shown even at 0,00 €, so the open Abrechnung is visible). */
function shown(line: DraftLine): boolean {
  return line.provisional || line.ticked === true || !isZero(line.amount);
}

function lineSublabel(line: DraftLine, draft: AnlageVDraft): string[] {
  const t = translate(taxDraft);
  const f = formatter();
  const parts: string[] = [];
  const afa = draft.afa;
  if (line.key === "wk.afa" && afa && afa.method === "useful_life" && afa.useful_life_years != null) {
    // D79: a Gutachten's shorter useful life replaces the statutory rate.
    parts.push(t.usefulLifeYears(afa.useful_life_years, String(afa.useful_life_from_year ?? "?")));
    if (afa.book_value_start != null && afa.remaining_months != null) {
      if (afa.months >= afa.remaining_months) {
        // the last year of the life takes the whole rest; after it nothing is left
        parts.push(t.residualWrittenOff(f.money(afa.book_value_start)));
      } else {
        parts.push(t.residualShare(f.money(afa.book_value_start), afa.months, afa.remaining_months));
      }
    }
    if (!isZero(afa.additions)) parts.push(t.basisAdditions(f.money(afa.additions)));
  } else if (line.key === "wk.afa" && afa && afa.basis != null && afa.rate != null) {
    parts.push(`${f.money(afa.basis)} × ${f.percent(afa.rate)} × ${afa.months}/12`);
    if (!isZero(afa.additions)) parts.push(t.basisAdditions(f.money(afa.additions)));
  }
  if (line.key === "wk.afa" && afa && !isZero(afa.movable_deducted ?? "0")) {
    // D80: the kitchen bought with the flat left the building's basis
    parts.push(t.basisWithoutKitchen(f.money(afa.movable_deducted ?? "0")));
  }
  if (line.key === "wk.afa_movable") {
    for (const asset of draft.movable_assets ?? []) {
      parts.push(
        asset.months >= asset.remaining_months
          ? t.kitchenWrittenOff(f.money(asset.book_value_start))
          : t.kitchenShare(f.money(asset.basis), asset.useful_life_years, asset.months),
      );
    }
  }
  if ((line.einzelangaben ?? []).length > 0) parts.push((line.einzelangaben ?? []).join(", "));
  for (const note of line.notes ?? []) parts.push(taxNote(note));
  return parts;
}

function formRef(line: DraftLine): string | null {
  const zeile = line.zeile == null ? null : line.zeile_from != null && line.zeile_from !== line.zeile ? `Z. ${line.zeile_from}–${line.zeile}` : `Z. ${line.zeile}`;
  const kennzahl = line.kennzahl ? `Kz. ${line.kennzahl}` : null;
  return [zeile, kennzahl].filter(Boolean).join(" · ") || null;
}


/** The Z13 rows (D71): one per Wohnung, with its rooms and the part booked before the
 * handover. */
function UnitRows({ draft, propertyId }: { draft: AnlageVDraft; propertyId: string }) {
  const t = useT(taxDraft);
  const f = useFormat();
  const rows = draft.unit_rows ?? [];
  if (rows.length === 0) return null;
  return (
    <ul className="tax-unit-rows">
      {rows.map((row) => (
        <li key={row.id}>
          <div className="row">
            <span>
              {row.area_m2 != null ? (
                <>
                  {row.label} · {f.decimal(row.area_m2, 2)} m²
                  {row.area_source === "units" ? t.unitsSum : ""}
                </>
              ) : (
                t.areaMissing(row.label)
              )}
            </span>
            <span className="spacer" />
            <span className="num">{f.money(row.amount)}</span>
            <SourcesButton refs={row.sources ?? []} title={row.label} propertyId={propertyId} />
          </div>
          {!isZero(row.pre_handover) ? <p className="tax-line-sub">{t.preHandoverPart(f.money(row.pre_handover))}</p> : null}
          {(row.rooms ?? []).length > 0 ? (
            <p className="tax-line-sub">
              {(row.rooms ?? []).map((room) => `${room.label} ${f.money(room.amount)}`).join(" · ")}
            </p>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** The grey footer: booked but not deductible this year, payments the ten-day rule moved to
 * or from another year, and income before the handover not yet assigned. */
function NotDeductible({ draft, propertyId }: { draft: AnlageVDraft; propertyId: string }) {
  const t = useT(taxDraft);
  const f = useFormat();
  const tracked = (draft.tracked_not_deductible ?? []).filter((item) => !isZero(item.amount));
  const moved = draft.moved_to_other_year ?? [];
  const preHandover = draft.pre_handover ?? [];
  const preHandoverWarning = (draft.warnings ?? []).find((w) => w.code === "income.pre_handover");
  if (tracked.length === 0 && moved.length === 0 && preHandover.length === 0) return null;
  // Three cards (frame 19): booked but not deductible this year, moved by the ten-day rule, and
  // before the handover; each row with its served amount and its sources.
  return (
    <>
      {tracked.length > 0 ? (
        <section className="k-card k-top k-tone-cre" aria-label={t.notDeductible}>
          <CardHead icon="N">{t.trackedHead}</CardHead>
          <TaxRows label={t.trackedHead}>
            {tracked.map((item) => (
              <TaxRow
                key={item.category}
                plain
                title={ALLOCATION_CATEGORY[item.category]}
                sub={<SourcesButton refs={item.sources ?? []} title={ALLOCATION_CATEGORY[item.category]} propertyId={propertyId} />}
                figure={f.money(item.amount)}
              />
            ))}
          </TaxRows>
        </section>
      ) : null}
      {moved.length > 0 ? (
        <section className="k-card k-top k-tone-cre" aria-label={t.movedHead}>
          <CardHead icon="Z" aside={String(moved.length)}>
            {t.movedHead}
          </CardHead>
          <TaxRows label={t.movedHead}>
            {moved.map((m) => (
              <TaxRow
                key={m.allocation_id}
                plain
                title={ALLOCATION_CATEGORY[m.category]}
                sub={`${f.date(m.booking_date)} · ${t.countsIn(m.tax_year)}`}
                figure={f.money(m.amount)}
              />
            ))}
          </TaxRows>
        </section>
      ) : null}
      {preHandover.length > 0 ? (
        <section className="k-card k-top k-tone-cre" aria-label={t.preHandoverHead}>
          <CardHead icon="V">{t.preHandoverHead}</CardHead>
          <TaxRows label={t.preHandoverHead}>
            <TaxRow
              plain
              title={t.preHandoverIncome(preHandover.length)}
              sub={<SourcesButton refs={preHandover} title={t.preHandoverHead} propertyId={propertyId} />}
              figure={preHandoverWarning?.params?.amount ? f.money(preHandoverWarning.params.amount) : undefined}
            />
          </TaxRows>
        </section>
      ) : null}
    </>
  );
}

// --- Sources drawer -----------------------------------------------------------------------

function sourcesLabel(refs: TaxSourceRef[]): string {
  const t = translate(taxDraft);
  const payments = refs.filter((ref) => ref.kind === "allocation").length;
  if (payments > 0) return t.payments(payments);
  const [only] = refs;
  return refs.length === 1 && only ? TAX_SOURCE_KIND[only.kind] : t.sources(refs.length);
}

/** The payments the draft's lines cite (GET …/anlage-v/sources), by allocation id. */
const PaymentsContext = createContext<Loaded<Map<string, SourcePayment>> | null>(null);

/** "01.01.2027 – 31.01.2027" for a service period. */
function periodLabel(fact: SourcePayment): string | null {
  const f = formatter();
  const period = fact.service_period;
  return period ? translate(taxDraft).period(f.date(period.start), f.date(period.end)) : null;
}

/** The name of a proof document: its subtype's label, else its type's (never its title, which
 * the API does not send: it can name a tenant, D5). */
function proofDocumentName(fact: SourcePayment): string | null {
  if (fact.proof_document_subtype) return DOCUMENT_SUBTYPE[fact.proof_document_subtype];
  if (fact.proof_document_type) return DOCUMENT_TYPE[fact.proof_document_type];
  return null;
}

/** What proves one payment (§7.13 follow-up, the server's receipt from rules/receipt_proof.py):
 * its linked Beleg; „Rechnung fehlt“ with „Rechnung hochladen“ for a bill the checklist asks for
 * (phase 10 §7.13 (c) 4, D315); for a contract payment the lease, loan contract, Wirtschaftsplan,
 * Verwaltervertrag, Grundsteuerbescheid or Kaufvertrag the app holds, else „<Vertrag> fehlt“
 * with its upload; else „Kein Beleg nötig – der Kontoauszug genügt“ (principle 7). Without
 * `receipt` (an older answer) it falls back to receipt_missing and document_id. */
function PaymentReceipt({ fact }: { fact: SourcePayment }) {
  const t = useT(taxDraft);
  const state = fact.receipt ?? (fact.receipt_missing ? "missing" : fact.document_id ? "linked" : undefined);
  const kind = t.proofKind(fact.proof ?? "bill");
  const named = proofDocumentName(fact);
  if (state === "linked" && fact.document_id) {
    return (
      <p className="tax-payment-links">
        <OnTopLink href={`/documents/${fact.document_id}`}>{named ? t.receiptOf(named) : t.openReceipt}</OnTopLink>
      </p>
    );
  }
  if (state === "missing") {
    return (
      <div className="tax-payment-missing">
        <p className="tax-line-sub">{t.receiptMissing}</p>
        <ReadUpload label={t.uploadReceipt} />
      </div>
    );
  }
  if (state === "contract") {
    if (fact.proof_document_id) {
      return (
        <p className="tax-payment-links">
          <OnTopLink href={`/documents/${fact.proof_document_id}`}>{t.receiptOf(named ?? kind)}</OnTopLink>
        </p>
      );
    }
    if (fact.proof_unassigned) return <p className="tax-line-sub">{t.proofUnassigned(kind)}</p>;
    return (
      <div className="tax-payment-missing">
        <p className="tax-line-sub">{t.proofMissing(kind)}</p>
        <ReadUpload label={t.proofUpload(kind)} />
      </div>
    );
  }
  if (state === "bank") return <p className="tax-line-sub">{t.bankEnough}</p>;
  return null;
}

/** One cited payment: date, amount, category, masked counterparty and period, with a link to
 * its bank line (the allocation panel, as Konten › Umsätze links it) and what proves it
 * (PaymentReceipt). No name or purpose text: the API sends none (D5). */
function PaymentSource({ source, fact }: { source: TaxSourceRef; fact: SourcePayment | undefined }) {
  const t = useT(taxDraft);
  const f = useFormat();
  if (!fact) {
    return (
      <>
        <span>{TAX_SOURCE_KIND[source.kind]}</span>
        {source.amount != null ? <span className="num">{f.money(source.amount)}</span> : null}
      </>
    );
  }
  const details = [fact.counterparty_iban_masked, periodLabel(fact)].filter(Boolean).join(" · ");
  // A payment that paid more than this line counts (a bill split across lines) states the part
  // the rule counted here beside the whole payment.
  const part =
    source.amount != null && Math.abs(Number(source.amount)) !== Math.abs(Number(fact.amount)) ? source.amount : null;
  return (
    <div className="tax-payment">
      <p className="tax-payment-head">
        <span>{f.date(fact.booking_date)}</span>
        <span>{ALLOCATION_CATEGORY[fact.category]}</span>
        <span className="num">{f.money(fact.amount)}</span>
      </p>
      {part != null ? <p className="tax-line-sub">{t.partOnLine(f.money(String(part).replace(/^-/, "")))}</p> : null}
      {details ? <p className="tax-line-sub">{details}</p> : null}
      <p className="tax-payment-links">
        {fact.transaction_id ? <OnTopLink href={`/inbox?umsatz=${fact.transaction_id}`}>{t.openBankLine}</OnTopLink> : null}
      </p>
      <PaymentReceipt fact={fact} />
    </div>
  );
}

/** "n Zahlungen": opens the line's sources (principle 2). A payment shows its date, amount,
 * category, masked counterparty and period with links to its bank line and Beleg; documents,
 * loans and the purchase records link to their pages; the rest show their kind and the amount
 * the rule stated. */
export function SourcesButton({ refs, title, propertyId }: { refs: TaxSourceRef[]; title: string; propertyId?: string }) {
  const t = useT(taxDraft);
  const c = useT(common);
  const f = useFormat();
  const payments = useContext(PaymentsContext);
  if (refs.length === 0) return null;
  const hasPayments = refs.some((ref) => ref.kind === "allocation");
  return (
    <ActionDialog label={sourcesLabel(refs)} title={t.sourcesTitle(title)} buttonClass="link tax-sources-button">
      {() => (
        <>
          {hasPayments && payments?.error != null ? <ErrorNotice error={payments.error} /> : null}
          {hasPayments && payments?.data === undefined && payments?.loading ? <p className="muted">{c.loading}</p> : null}
          <ul className="tax-sources">
            {refs.map((ref, index) => {
              const key = `${ref.kind}-${ref.id ?? "rule"}-${index}`;
              if (ref.kind === "allocation") {
                return (
                  <li key={key}>
                    <PaymentSource source={ref} fact={ref.id ? payments?.data?.get(ref.id) : undefined} />
                  </li>
                );
              }
              const link = linkFor(ref, propertyId);
              return (
                <li key={key}>
                  <span>{TAX_SOURCE_KIND[ref.kind]}</span>
                  {ref.amount != null ? <span className="num">{f.money(ref.amount)}</span> : null}
                  {link ? <OnTopLink href={link.href}>{link.label}</OnTopLink> : null}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </ActionDialog>
  );
}

// --- Right column -------------------------------------------------------------------------

/** Offene Punkte: every warning with what the rule found, what to do (D136) and its action; a
 * to-do is also listed under "Was noch fehlt" at the top of the tab. */
/** The to-do codes that are no point of Prüfen und abgeben (rules/tax_guide.py STEP_OF_WARNING):
 * the Jahresfragen count them by their own progress, and a missing Beleg is the Belege step's
 * while it is missing. Their action stays on the form, which leads to the same place. */
const NOT_A_POINT: ReadonlySet<string> = new Set([
  "return.questionnaire_open",
  "tax_export.questions_open",
  "anlage_n.certificate_missing",
  "hausgeld.abrechnung_pending",
]);

/** The panel's kind of one open point of Anlage V (`#d-vpunkt-<index>-<code>`). */
const POINT_DETAIL = "vpunkt";

/** Warnings first, then information; within each, the order the draft gave. */
function sortedPoints(warnings: DraftWarning[]): DraftWarning[] {
  return [...warnings.filter((w) => w.severity === "warning"), ...warnings.filter((w) => w.severity === "info")];
}

function pointKey(warning: DraftWarning, index: number): string {
  return `${index}-${warning.code}`;
}

/** „Offene Punkte“ (frame 19, D548): a short row per point, more than five folded; a row opens
 * the point's panel with what to do and its button. */
function OpenPoints({ warnings }: { warnings: DraftWarning[] }) {
  const t = useT(taxDraft);
  const v = useT(anlageVCards);
  const detail = useDetail(POINT_DETAIL);
  const sorted = sortedPoints(warnings);
  return (
    <section className={`k-card k-top ${sorted.length > 0 ? "k-tone-warn" : "k-tone-up"}`} aria-labelledby="tax-open-title">
      <CardHead icon={sorted.length > 0 ? "!" : "✓"} aside={sorted.length > 0 ? String(sorted.length) : undefined}>
        <span id="tax-open-title">{t.openPoints}</span>
      </CardHead>
      {sorted.length === 0 ? (
        <p className="k-oneline">{t.noOpenPoints}</p>
      ) : (
        <FoldList
          items={sorted.map((warning, index) => (
            <li key={pointKey(warning, index)}>
              <TaxRow
                link={detail.linkProps(pointKey(warning, index))}
                title={WARNING_TEXT[warning.code](warning.params ?? {})}
                state={warning.severity === "warning" ? t.check : t.note}
                warn={warning.severity === "warning"}
              />
            </li>
          ))}
          more={(n) => v.allPoints(n)}
          fewer={v.fewer}
        />
      )}
    </section>
  );
}

/** One open point's panel: its text, „Was tun“ and its action (a to-do opens on Prüfen und
 * abgeben, D290; a note keeps its action here). */
function OpenPointPanel({
  warning,
  ctx,
  onChanged,
  onClose,
}: {
  warning: DraftWarning;
  ctx: GuideContext & { propertyId: string };
  onChanged: () => void;
  onClose: () => void;
}) {
  const t = useT(taxDraft);
  const router = useRouter();
  // A note's link to an input that moved to the Immobilie step (D290) opens it there.
  function retarget(event: MouseEvent<HTMLElement>) {
    const href = (event.target as HTMLElement).closest("a")?.getAttribute("href");
    const moved = href ? propertyAnchorHref(ctx.year, ctx.propertyId, href) : null;
    if (!moved) return;
    event.preventDefault();
    // Phase 10 §7.58: a jump made here, not by the link, keeps its way back too.
    if (!rememberedJump(event.nativeEvent)) rememberOrigin(event.target as Element);
    router.push(moved);
  }
  const text = WARNING_TEXT[warning.code](warning.params ?? {});
  const point = isTodo(warning) && !NOT_A_POINT.has(warning.code);
  const guided = !point && resolveAction(warning, ctx) !== null;
  const fallback = point || guided ? null : refAction(warning, ctx.propertyId);
  const payments = (warning.refs ?? []).filter((ref) => ref.kind === "allocation");
  return (
    <DetailPanel title={t.openPoint} backLabel={t.openPoints} onClose={onClose}>
      <PanelHead
        eyebrow={t.openPoints}
        number={t.openPoint}
        tone={warning.severity === "warning" ? "warn" : undefined}
        chips={<Chip tone={warning.severity === "warning" ? "warn" : undefined}>{warning.severity === "warning" ? t.check : t.note}</Chip>}
        sub={text}
      />
      <PanelBody>
        <div className="stack" onClickCapture={retarget}>
          <WhatToDo warning={warning} />
          {point || guided || fallback || payments.length > 0 ? (
            <div className="k-btns tax-k-col-btns">
              {point ? (
                <Link
                  className="k-btn"
                  href={guidePointHref(ctx.year, {
                    code: warning.code,
                    property_id: ctx.propertyId,
                    params: warning.params,
                    refs: warning.refs,
                  })}
                >
                  {t.openPointInGuide}
                </Link>
              ) : null}
              {guided ? <WarningActionView warning={warning} ctx={ctx} onChanged={onChanged} /> : null}
              {fallback ? <OnTopLink href={fallback.href}>{fallback.label}</OnTopLink> : null}
              {payments.length > 0 ? <SourcesButton refs={warning.refs ?? []} title={t.openPoint} propertyId={ctx.propertyId} /> : null}
            </div>
          ) : null}
        </div>
      </PanelBody>
    </DetailPanel>
  );
}

export function LimitCard({ limit }: { limit: LimitStatus | null }) {
  const t = useT(taxDraft);
  const f = useFormat();
  if (!limit) return null;
  const estimated = (limit.counted ?? []).some((c) => c.net_source === "estimated");
  const ratio = limit.ratio_percent;
  return (
    <section className="k-card k-top k-tone-cfr tax-limit" aria-labelledby="tax-limit-title">
      <CardHead icon="%" aside={limit.exceeded ? <Chip tone="warn">{t.limitOverChip}</Chip> : undefined}>
        <span id="tax-limit-title">{t.limitTitle}</span>
      </CardHead>
      {limit.limit == null ? (
        <p className="k-oneline">{t.limitNoSplit}</p>
      ) : (
        <>
          <div
            className={`tax-bar${limit.exceeded ? " tax-bar-over" : ""}`}
            role="progressbar"
            aria-label={t.limitUsedLabel}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={ratio == null ? undefined : Math.min(100, Number(ratio))}
          >
            <span style={{ width: ratio == null ? "0%" : `${Math.min(100, Number(ratio))}%` }} />
          </div>
          <TaxRows label={t.limitTitle}>
            <TaxRow plain title={t.limitUsed} figure={`${f.money(limit.used_net)}${ratio != null ? t.limitRatio(f.decimal(ratio)) : ""}`} />
            <TaxRow plain title={t.limit} figure={f.money(limit.limit)} />
            <TaxRow plain title={t.limitWindow} sub={t.limitWindowRange(f.date(limit.window_start), f.date(limit.window_end))} />
          </TaxRows>
          {limit.exceeded ? <p className="tax-k-note tax-limit-note">{t.limitExceeded(limit.exceeded_in_year ?? null)}</p> : null}
          {estimated ? <p className="tax-k-note tax-limit-note">{t.limitEstimated}</p> : null}
        </>
      )}
    </section>
  );
}

// --- § 23 in the property header (phase-3.md §11, D68) -------------------------------------
// The date comes from the draft (rules/tax/spekulation.py), never computed here: the current
// (Berlin) year's draft, or last year's when this year has no rule set yet. Nothing is shown
// when neither draft can be computed or the property has no notarized date.

export async function taxFreeFrom(propertyId: string): Promise<string | null> {
  const year = await loadActiveTaxYear();
  for (const taxYear of [year, year - 1]) {
    try {
      const draft = await ok(
        api.GET("/api/properties/{property_id}/anlage-v", {
          params: { path: { property_id: propertyId }, query: { tax_year: taxYear } },
        }),
      );
      return draft.tax_free_from ?? null;
    } catch {
      // a year without a draft (before the purchase, no rule set yet): try the one before
    }
  }
  return null;
}

export function TaxFreeLine({ propertyId }: { propertyId: string }) {
  const load = useCallback(() => taxFreeFrom(propertyId), [propertyId]);
  const t = useT(taxDraft);
  const f = useFormat();
  const date = useLoad(load).data;
  return date ? <span className="muted">{t.taxFreeFrom(f.date(date))}</span> : null;
}

// --- Übergabe: the exports (phase-3.md §10, §12) -------------------------------------------
// POST queues the export; the card polls GET /tax-exports/{id} until it is ready or failed,
// then starts the download. A download URL is signed and expires after a few minutes, so it
// is fetched right before each download, never kept.

const EXPORT_KIND: Record<TaxExportKind, string> = localized<TaxExportKind>(
  {
    field_sheet: "Ausfüllhilfe (PDF)",
    archive: "Jahresarchiv (ZIP)",
    anlage_n_sheet: "Feldblatt Anlage N (PDF)",
  },
  {
    field_sheet: "ELSTER field sheet (PDF)",
    archive: "Yearly archive (ZIP)",
    anlage_n_sheet: "Field sheet Anlage N (PDF)",
  },
);
const EXPORT_POLL_MS = 2000;

async function downloadExport(exportId: string): Promise<void> {
  const state = await ok(api.GET("/api/tax-exports/{export_id}", { params: { path: { export_id: exportId } } }));
  if (state.download_url) window.location.assign(state.download_url);
}

function exportVersion(item: TaxExport): string {
  const t = translate(taxDraft);
  const form = item.form_status === "published" ? t.form(item.form_year) : t.formProvisional(item.form_year);
  return t.exportVersion(item.rule_set_version, form);
}

export type ExportButton = { kind: TaxExportKind; label: string; secondary?: boolean };

/** The Übergabe card of a tax screen: its export buttons, the running export's status (polled
 * until ready or failed, then downloaded) and the stored exports. `loadHistory` and `queue`
 * must be stable (useCallback); `queue` posts one export and answers its id. Used for a
 * property's Anlage V exports and an owner's Anlage N sheet (phase 4b D104). */
export function ExportCard({
  titleId,
  taxYear,
  buttons,
  note,
  disabled = false,
  loadHistory,
  queue,
}: {
  titleId: string;
  taxYear: number;
  buttons: ExportButton[];
  note: ReactNode;
  disabled?: boolean;
  loadHistory: () => Promise<TaxExport[]>;
  queue: (kind: TaxExportKind) => Promise<string>;
}) {
  const t = useT(taxDraft);
  const f = useFormat();
  const history = useLoad(loadHistory);
  const reloadHistory = history.reload;
  const [pending, setPending] = useState<TaxExportState | null>(null);
  const [failedCode, setFailedCode] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);

  async function start(kind: TaxExportKind) {
    setError(null);
    setFailedCode(null);
    try {
      const exportId = await queue(kind);
      setPending({ id: exportId, tax_year: taxYear, kind, status: "queued" });
    } catch (caught) {
      setError(caught);
    }
  }

  // Each answer is a new object, so the effect re-arms after every poll while queued.
  useEffect(() => {
    if (!pending || pending.status !== "queued") return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      ok(api.GET("/api/tax-exports/{export_id}", { params: { path: { export_id: pending.id } } })).then(
        (next) => {
          if (cancelled) return;
          if (next.status === "queued") {
            setPending(next);
            return;
          }
          setPending(null);
          reloadHistory();
          if (next.status === "failed") setFailedCode(next.error_code ?? "tax_export.failed");
          else if (next.download_url) window.location.assign(next.download_url);
        },
        (caught: unknown) => {
          if (cancelled) return;
          setPending(null);
          setError(caught);
        },
      );
    }, EXPORT_POLL_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [pending, reloadHistory]);

  async function download(exportId: string) {
    setError(null);
    try {
      await downloadExport(exportId);
    } catch (caught) {
      setError(caught);
    }
  }

  const v = useT(anlageVCards);
  const busy = pending !== null || disabled;
  const items = history.data ?? [];
  return (
    <section className="k-card k-top k-tone-cdr tax-handover" aria-labelledby={titleId}>
      <CardHead icon="⇩">
        <span id={titleId}>{t.handOver}</span>
      </CardHead>
      <div className="k-btns">
        {buttons.map((button) => (
          <button
            key={button.kind}
            type="button"
            className={button.secondary ? "k-btn k-sec" : "k-btn"}
            disabled={busy}
            onClick={() => void start(button.kind)}
          >
            {button.label}
          </button>
        ))}
      </div>
      <p className="tax-k-note tax-handover-note">{note}</p>
      {pending ? (
        <p className="tax-handover-status" role="status">
          {t.exportRunning(EXPORT_KIND[pending.kind])}
        </p>
      ) : null}
      {failedCode ? (
        <div className="notice notice-error" role="alert">
          <p>{RULE_CODE_TEXT[failedCode] ?? RULE_CODE_TEXT["tax_export.failed"]}</p>
        </div>
      ) : null}
      <ErrorNotice error={error ?? history.error} />
      {items.length > 0 ? (
        <>
          <h3 className="tax-handover-history-title">{t.previousExports}</h3>
          <FoldList
            items={items.map((item) => (
              <li key={item.id}>
                <TaxRow
                  plain
                  title={`${EXPORT_KIND[item.kind]} · ${f.dateTime(item.created_at)}`}
                  sub={exportVersion(item)}
                  state={
                    <button type="button" className="link" onClick={() => void download(item.id)}>
                      {t.download}
                    </button>
                  }
                />
              </li>
            ))}
            more={(n) => v.allOf(n)}
            fewer={v.fewer}
          />
        </>
      ) : null}
    </section>
  );
}

export function HandOverCard({
  propertyId,
  taxYear,
  titleId = "tax-handover-title",
}: {
  propertyId: string;
  taxYear: number;
  titleId?: string;
}) {
  const t = useT(taxDraft);
  const buttons: ExportButton[] = [
    { kind: "field_sheet", label: t.fieldSheetButton },
    { kind: "archive", label: t.archiveButton, secondary: true },
  ];
  const loadHistory = useCallback(
    () =>
      ok(
        api.GET("/api/properties/{property_id}/anlage-v/exports", {
          params: { path: { property_id: propertyId }, query: { tax_year: taxYear } },
        }),
      ),
    [propertyId, taxYear],
  );
  const queue = useCallback(
    async (kind: TaxExportKind) => {
      const queued = await ok(
        api.POST("/api/properties/{property_id}/anlage-v/exports", {
          params: { path: { property_id: propertyId } },
          body: { tax_year: taxYear, kind },
        }),
      );
      return queued.export_id;
    },
    [propertyId, taxYear],
  );
  return (
    <ExportCard
      titleId={titleId}
      taxYear={taxYear}
      buttons={buttons}
      note={t.handOverNote}
      loadHistory={loadHistory}
      queue={queue}
    />
  );
}
