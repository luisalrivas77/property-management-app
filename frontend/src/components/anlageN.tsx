"use client";

// Steuern › one tax year › Anlage N (phase-4b.md §10, D99): one owner's employment draft as
// GET /api/owners/{id}/anlage-n computes it on every read, and in the right column the open
// points, the documents and the hand-over. Since phase 10 D281 it shows the form only: the
// owner's Eingaben (append-only return_input rows) are typed under Steuern › Eure Angaben, and a
// tapped line opens in the detail panel with „So gerechnet“ and „Ändern in Eure Angaben“. The owner is ?eigentuemer=… (the first one when absent). Every euro figure is
// the backend's (principle 1): this screen picks, names and formats, it adds nothing up.
import Link from "next/link";
import { useCallback } from "react";

import { api, ok } from "@/api/client";
import { ApiError, ruleCodes } from "@/api/errors";
import type { Owner } from "@/api/schemas";
import type { components } from "@/api/types";

import { ReadUpload } from "./documents";
import { ANLAGE_N_STATUS, RETURN_INPUT_KIND, WARNING_TEXT } from "./labels";
import { BlockRows, hasBlocks } from "./anlageNBlocks";
import { TRIPS_DETAIL, TripsCard, TripsPanel, useBusinessTrips } from "./businessTrips";
import { NoPayButton, WithdrawNoPayButton, noPayHint } from "./noPay";
import { EvidenceFold } from "./returnInputEvidence";
import { type ReturnInput } from "./returnInputs";
import { useReturnEstimate, type ReturnEstimate } from "./returnEstimate";
import { ExportCard, SourcesButton, type ExportButton } from "./tax";
import { WarningActionView, WhatToDo, resolveAction } from "./todos";
import { DetailLayout, DetailPanel, useDetail } from "./DetailPanel";
import { questionnaireHref, TaxHead, taxFormHref, type TaxYearState } from "./taxYear";
import { Loading } from "./ui";
import { useLoad, type Loaded } from "./useLoad";
import { CardHead, Chip, MainCard, PanelBody, PanelHead } from "./kit";
import { FoldList, TaxRow, TaxRows } from "./taxRows";
import { DOCUMENT, OnTopLink, useRecordLink } from "./RecordPanels";
import { formatter, translate, useFormat, useT } from "@/i18n";
import { anlageN } from "@/i18n/anlageN";
import { tax as messages } from "@/i18n/tax";

type AnlageNDraft = components["schemas"]["AnlageNDraft"];
type DraftLine = components["schemas"]["DraftLine"];
type DraftWarning = components["schemas"]["DraftWarning"];
type Payslip = components["schemas"]["Payslip"];
type WageCertificate = components["schemas"]["WageCertificate"];

const loadOwners = () => ok(api.GET("/api/owners"));
// The year's questions with their German text (the open ones are listed under Offene Punkte).
const loadQuestionnaire = (year: number) =>
  ok(
    api.GET("/api/tax/questionnaire", {
      params: { query: { tax_year: year } },
    }),
  );

/** The draft, or why there is none: no pay source yet, or no rule set for the year. */
type DraftState =
  { draft: AnlageNDraft } | { missing: "no_pay" | "no_rule_set" };

export function AnlageNScreen({
  year,
  ownerParam,
  propertyParam,
}: {
  year: number;
  ownerParam: string | null;
  propertyParam: string | null;
}) {
  const owners = useLoad(loadOwners);
  const n = useT(anlageN);
  return (
    <Loading state={owners}>
      {(list) => {
        const owner = list.find((o) => o.id === ownerParam) ?? list[0];
        const state: TaxYearState = {
          year,
          propertyId: propertyParam,
          ownerId: owner?.id ?? null,
        };
        if (!owner) {
          return (
            <>
              <TaxHead current="n" state={state} />
              <p className="muted">
                {n.noOwner}{" "}
                <Link href="/owners">{n.createOwner}</Link>{n.noOwnerRest}
              </p>
            </>
          );
        }
        return (
          <OwnerScreen
            key={`${owner.id}-${year}`}
            owner={owner}
            owners={list}
            state={state}
          />
        );
      }}
    </Loading>
  );
}

function OwnerScreen({
  owner,
  owners,
  state,
}: {
  owner: Owner;
  owners: Owner[];
  state: TaxYearState;
}) {
  const year = state.year;
  const t = useT(messages);
  const estimate = useReturnEstimate(year);
  const loadDraft = useCallback(async (): Promise<DraftState> => {
    try {
      const draft = await ok(
        api.GET("/api/owners/{owner_id}/anlage-n", {
          params: { path: { owner_id: owner.id }, query: { tax_year: year } },
        }),
      );
      return { draft };
    } catch (error) {
      const codes =
        error instanceof ApiError && error.body ? ruleCodes(error.body) : [];
      if (codes.includes("anlage_n.no_pay")) return { missing: "no_pay" };
      if (codes.includes("tax.no_rule_set")) return { missing: "no_rule_set" };
      throw error;
    }
  }, [owner.id, year]);
  const draft = useLoad(loadDraft);
  const loadRows = useCallback(
    () =>
      ok(
        api.GET("/api/return-inputs", {
          params: { query: { tax_year: year, owner_id: owner.id } },
        }),
      ),
    [owner.id, year],
  );
  const rows = useLoad(loadRows);
  const trips = useBusinessTrips(year);
  const reloadEstimate = estimate.reload;
  const reloadDraft = draft.reload;
  const reloadRows = rows.reload;
  const reloadTrips = trips.reload;
  // A saved input changes the draft and the whole-return estimate: reload all of them.
  const changed = useCallback(() => {
    reloadRows();
    reloadDraft();
    reloadEstimate();
    reloadTrips();
  }, [reloadRows, reloadDraft, reloadEstimate, reloadTrips]);

  return (
    <>
      <TaxHead current="n" state={state}>
        {owners.length > 1 ? (
          <nav aria-label={t.owners} className="tax-k-who">
            {owners.map((o) => (
              <Link
                key={o.id}
                href={taxFormHref("n", { ...state, ownerId: o.id })}
                aria-current={o.id === owner.id ? "page" : undefined}
                scroll={false}
              >
                {o.full_name}
              </Link>
            ))}
          </nav>
        ) : null}
      </TaxHead>
      <Loading state={draft}>
        {(result) => (
          <DraftView
            result={result}
            owner={owner}
            owners={owners}
            year={year}
            rows={rows}
            estimate={estimate.data ?? null}
            trips={trips}
            onChanged={changed}
          />
        )}
      </Loading>
      <p className="muted tax-footer">{t.footer}</p>
    </>
  );
}

function DraftView({
  result,
  owner,
  owners,
  year,
  rows,
  estimate,
  trips,
  onChanged,
}: {
  result: DraftState;
  owner: Owner;
  owners: Owner[];
  year: number;
  rows: Loaded<ReturnInput[]>;
  estimate: ReturnEstimate | null;
  trips: ReturnType<typeof useBusinessTrips>;
  onChanged: () => void;
}) {
  const t = useT(messages);
  const n = useT(anlageN);
  const f = useFormat();
  const lineDetail = useDetail("nline");
  const tripsDetail = useDetail(TRIPS_DETAIL);
  const pointDetail = useDetail(N_POINT_DETAIL);
  const draft = "draft" in result ? result.draft : null;
  const list = rows.data ?? [];
  if ("missing" in result && result.missing === "no_rule_set") {
    return (
      <p className="muted">
        {n.noRuleSet(year)}
      </p>
    );
  }
  const selectedLine = (draft?.lines ?? []).find((line) => line.key === lineDetail.id) ?? null;
  const warnings = (draft?.warnings ?? []).filter(
    (w) => w.code !== "anlage_n.form_provisional",
  );
  const openPoint = sortedPoints(warnings).find((w, index) => nPointKey(w, index) === pointDetail.id) ?? null;
  // „Kein Arbeitslohn in <Jahr>“ (phase 4b D195): no Anlage N, so no form lines to show.
  const declared = draft?.gross_source === "declared_none";
  return (
    <div className="stack">
      {draft && draft.form.form_status === "provisional" ? (
        <div className="notice notice-info" role="status">
          <p>
            {n.provisional(year, draft.form.form_year, draft.form.version)}
          </p>
        </div>
      ) : null}
      <DetailLayout
        panel={
          tripsDetail.id ? (
            <TripsPanel
              trips={trips}
              owner={owner}
              owners={owners}
              year={year}
              amount={draft && !declared ? (draft.components?.trips?.amount ?? "0.00") : null}
              onChanged={onChanged}
            />
          ) : openPoint ? (
            <NPointPanel warning={openPoint} ownerId={owner.id} year={year} onChanged={onChanged} onClose={pointDetail.close} />
          ) : selectedLine ? (
            <DetailPanel title={routeLabel(selectedLine)} backLabel={t.lineBack} onClose={lineDetail.close}>
              <LinePanel line={selectedLine} ownerId={owner.id} year={year} />
            </DetailPanel>
          ) : null
        }
      >
      <div className="tax-layout">
        <div className="stack tax-main">
          {draft && declared ? (
            <div className="notice notice-info" role="status">
              <p>
                {n.declaredNone(owner.full_name, year)}
                <Link href={`${angabenHref(owner.id, year)}#eingabe-replacement_income`}>{t.inputsTab}</Link>.
              </p>
              <div className="row todo-actions">
                <WithdrawNoPayButton
                  ownerId={owner.id}
                  year={year}
                  label={n.withdrawNoPay}
                  className=""
                  onDone={onChanged}
                />
              </div>
            </div>
          ) : draft ? (
            <>
              <MainCard icon="N" tone="cre" title={`Anlage N · ${owner.full_name}`} number={f.money(draft.result)} />
              <PayCard draft={draft} rows={list} />
              <CostsCard draft={draft} />
              <TripsCard trips={trips} ownerId={owner.id} amount={draft.components?.trips?.amount ?? "0.00"} />
            </>
          ) : (
            <div className="notice notice-info" role="status">
              <p>
                {n.noPay(owner.full_name, year)}
                <Link href={`${angabenHref(owner.id, year)}#arbeitslohn`}>{t.inputsTab}</Link>{n.noPayRest}
              </p>
              <div className="row todo-actions">
                <ReadUpload
                  label={n.uploadCertificate}
                  onUploaded={onChanged}
                />
                <Link href={`${angabenHref(owner.id, year)}#arbeitslohn`}>
                  {n.enterExpectedPay}
                </Link>
                <NoPayButton ownerId={owner.id} year={year} onDone={onChanged} />
              </div>
              <p className="muted">{noPayHint()}</p>
            </div>
          )}
          {/* §7.46 (2), D629: the trips card with no Anlage N draft too, so a trip paid only in
              cash can be entered („+ Dienstreise“); no deductible sum without a draft. */}
          {!draft || declared ? <TripsCard trips={trips} ownerId={owner.id} amount={null} /> : null}
          {rows.error != null && rows.data === undefined ? (
            <p className="notice notice-error">
              {n.rowsFailed}
            </p>
          ) : null}
          <p className="muted">
            {t.lineChangeHint}{" "}
            <Link href={`${angabenHref(owner.id, year)}#tax-inputs-title`}>{t.lineChange} ›</Link>
          </p>
        </div>
        <aside
          className="stack tax-side"
          aria-label={n.sideLabel}
        >
          <OpenPoints warnings={warnings} estimate={estimate} ownerId={owner.id} year={year} />
          <Documents rows={list} year={year} />
          <AnlageNHandOver
            ownerId={owner.id}
            year={year}
            ready={draft !== null && !declared}
            declared={declared}
          />
        </aside>
      </div>
      </DetailLayout>
    </div>
  );
}

/** Steuern › Eure Angaben of this owner and year (D281). */
function angabenHref(ownerId: string, year: number): string {
  return taxFormHref("angaben", { year, propertyId: null, ownerId });
}

/** Where a line's figure is typed under Eure Angaben: the input block of its kind, the pay
 * inputs for the pay lines, else the owner's inputs. */
function lineAnchor(key: string): string {
  if (key === "pay.replacement_benefits") return "eingabe-replacement_income";
  const prefix = key.split(".")[0] ?? "";
  const kinds: Record<string, string> = {
    pay: "arbeitslohn",
    commute: "eingabe-commute",
    home_office: "eingabe-home_office",
    work_room: "eingabe-work_room",
    equipment: "eingabe-work_equipment",
    training: "eingabe-training",
    other: "eingabe-other_expense",
  };
  return kinds[prefix] ?? "tax-inputs-title";
}

/** The panel of one line: its amount and form line, „So gerechnet“ (the draft's own notes and
 * single items, and its sources), and „Ändern in Eure Angaben“. */
function LinePanel({ line, ownerId, year }: { line: DraftLine; ownerId: string; year: number }) {
  const t = useT(messages);
  const f = useFormat();
  const count = COUNT_LINE.test(line.key);
  const ref = formRef(line);
  const notes = [...(line.notes ?? []), ...(line.einzelangaben ?? [])];
  return (
    <div className="stack">
      <dl className="facts">
        <div>
          <dt>{t.lineAmount}</dt>
          <dd className="num">{line.amount == null ? "–" : count ? f.decimal(line.amount) : f.money(line.amount)}</dd>
        </div>
        {ref ? (
          <div>
            <dt>{t.lineForm}</dt>
            <dd>{ref}</dd>
          </div>
        ) : null}
      </dl>
      {line.provisional ? <p className="muted">{t.lineProvisional}</p> : null}
      <section className="tax-line-calc" aria-label={t.lineCalculated}>
        <h3>{t.lineCalculated}</h3>
        {notes.length > 0 ? (
          <ul>
            {notes.map((note, index) => (
              <li key={index}>{note}</li>
            ))}
          </ul>
        ) : null}
        {(line.sources ?? []).length > 0 ? (
          <SourcesButton refs={line.sources ?? []} title={line.label} />
        ) : (
          <p className="muted">{t.lineNoSources}</p>
        )}
      </section>
      <p className="muted">{t.lineChangeHint}</p>
      <Link className="button-link" href={`${angabenHref(ownerId, year)}#${lineAnchor(line.key)}`}>
        {t.lineChange} ›
      </Link>
    </div>
  );
}

// --- Übergabe: the owner's field sheet (phase 4b D104) ---------------------------------------

function AnlageNHandOver({
  ownerId,
  year,
  ready,
  declared,
}: {
  ownerId: string;
  year: number;
  ready: boolean;
  /** „Kein Arbeitslohn“ for the year (D195): no sheet, and the note says why. */
  declared: boolean;
}) {
  const n = useT(anlageN);
  const sheetButtons: ExportButton[] = [{ kind: "anlage_n_sheet", label: n.sheet }];
  const loadHistory = useCallback(
    () =>
      ok(
        api.GET("/api/owners/{owner_id}/anlage-n/exports", {
          params: { path: { owner_id: ownerId }, query: { tax_year: year } },
        }),
      ),
    [ownerId, year],
  );
  const queue = useCallback(
    async (kind: ExportButton["kind"]) => {
      const queued = await ok(
        api.POST("/api/owners/{owner_id}/anlage-n/exports", {
          params: { path: { owner_id: ownerId } },
          body: { tax_year: year, kind },
        }),
      );
      return queued.export_id;
    },
    [ownerId, year],
  );
  return (
    <ExportCard
      key={`${ownerId}-${year}`}
      titleId="tax-n-handover"
      taxYear={year}
      buttons={sheetButtons}
      disabled={!ready}
      note={
        ready
          ? n.sheetReady
          : declared
            ? n.sheetDeclared
            : n.sheetWaiting
      }
      loadHistory={loadHistory}
      queue={queue}
    />
  );
}

// --- the form lines -------------------------------------------------------------------------

function formRef(line: DraftLine): string | null {
  const zeile =
    line.zeile == null
      ? null
      : line.zeile_from != null && line.zeile_from !== line.zeile
        ? `Z. ${line.zeile_from}–${line.zeile}`
        : `Z. ${line.zeile}`;
  const kennzahl = line.kennzahl ? `Kz. ${line.kennzahl}` : null;
  return [zeile, kennzahl].filter(Boolean).join(" · ") || null;
}

/** Lines whose amount is a count (days, km), not euros. */
const COUNT_LINE =
  /^(commute\.route_\d+\.(days|km|km_car|km_collective|km_other)|home_office\.days_[a-z_]+)$/;

function LineItem({ line, label }: { line: DraftLine; label?: string }) {
  const count = COUNT_LINE.test(line.key);
  const detail = useDetail("nline");
  const n = useT(anlageN);
  const f = useFormat();
  const sub = [formRef(line), line.provisional ? n.provisionalBadge : null].filter(Boolean).join(" · ");
  return (
    <TaxRow
      link={detail.linkProps(line.key)}
      title={label ?? line.label}
      sub={sub || undefined}
      figure={line.amount == null ? "–" : count ? f.decimal(line.amount) : f.money(line.amount)}
      warn={line.provisional}
    />
  );
}

/** "2026-03" → „März 2026“ (English „March 2026“). */
function monthLabel(iso: string): string {
  return /^(\d{4})-(\d{2})/.test(iso) ? formatter().month(iso) : iso;
}

/** Where the gross pay comes from: the certificate, the latest payslip's projection, or the
 * expected pay typed on the Eigentümer page. */
function grossSource(draft: AnlageNDraft, rows: ReturnInput[]): string {
  const n = translate(anlageN);
  switch (draft.gross_source) {
    case "certificate":
      return n.fromCertificate;
    case "payslip": {
      const slips = rows
        .filter(
          (row) => row.kind === "payslip" && row.tax_year === draft.tax_year,
        )
        .map((row) => row.value as Payslip)
        .sort((a, b) => a.period_month.localeCompare(b.period_month));
      const latest = slips[slips.length - 1];
      if (!latest) return n.projection;
      return n.projectionFrom(monthLabel(latest.period_month), latest.months_remaining_paid);
    }
    case "expected":
      return n.fromExpected;
    case "declared_none":
      return n.declaredNoneSource;
    default:
      return n.noPaySource;
  }
}

function PayCard({
  draft,
  rows,
}: {
  draft: AnlageNDraft;
  rows: ReturnInput[];
}) {
  const n = useT(anlageN);
  const f = useFormat();
  const lines = (draft.lines ?? []).filter((line) =>
    line.key.startsWith("pay."),
  );
  return (
    <section className="k-card k-top k-tone-cmo tax-k-lines" aria-label={n.pay}>
      <CardHead icon="L" aside={<Chip neutral>{ANLAGE_N_STATUS[draft.status]}</Chip>}>
        {n.pay}
      </CardHead>
      <p className="k-oneline">{grossSource(draft, rows)}</p>
      <TaxRows>
        {lines.map((line) => (
          <LineItem key={line.key} line={line} />
        ))}
      </TaxRows>
      <p className="tax-k-kv">
        <span>{n.employmentIncome}</span>
        <b>{f.money(draft.result)}</b>
      </p>
    </section>
  );
}

const TOTAL_KEYS = new Set(["wk.itemised", "wk.allowance", "wk.applied"]);

/** "Arbeitsweg 1: Tage" for the route lines (commute.route_1.days …). */
function routeLabel(line: DraftLine): string {
  const match = /^commute\.route_(\d+)\./.exec(line.key);
  return match ? translate(anlageN).route(match[1] ?? "", line.label) : line.label;
}

/** Which of the two the draft applied, by comparing the API's own figures (no arithmetic). */
function comparison(draft: AnlageNDraft): string {
  const n = translate(anlageN);
  const unionZero = /^-?0*(\.0*)?$/.test(draft.wk_union);
  if (!unionZero) {
    return n.union(formatter().money(draft.wk_union));
  }
  if (draft.wk_itemised === draft.wk_allowance)
    return n.equal;
  if (draft.wk_applied === draft.wk_allowance) {
    return n.allowanceHigher;
  }
  return n.itemisedHigher;
}

function CostsCard({ draft }: { draft: AnlageNDraft }) {
  const all = draft.lines ?? [];
  const items = all.filter(
    (line) => !line.key.startsWith("pay.") && !TOTAL_KEYS.has(line.key),
  );
  const totals = ["wk.itemised", "wk.allowance", "wk.applied"]
    .map((key) => all.find((line) => line.key === key))
    .filter((line): line is DraftLine => line !== undefined);
  const blocks = draft.components;
  const n = useT(anlageN);
  return (
    <section className="k-card k-top k-tone-cfr tax-k-lines" aria-label={n.costs}>
      <CardHead icon="W">{n.costs}</CardHead>
      {hasBlocks(blocks) ? (
        <BlockRows blocks={blocks} year={draft.tax_year} />
      ) : (
        <p className="muted">
          {n.noCosts}
        </p>
      )}
      <TaxRows>
        {totals.map((line) => (
          <LineItem key={line.key} line={line} />
        ))}
      </TaxRows>
      <p className="tax-k-note">{comparison(draft)}</p>
      {items.length > 0 ? (
        <details className="tax-form-lines">
          <summary>{n.formLines}</summary>
          <TaxRows>
            {items.map((line) => (
              <LineItem key={line.key} line={line} label={routeLabel(line)} />
            ))}
          </TaxRows>
          <p className="muted tax-subline">
            {n.formLinesNote}
          </p>
        </details>
      ) : null}
    </section>
  );
}

// --- right column ---------------------------------------------------------------------------

/** The panel's kind of one open point of Anlage N (`#d-npunkt-<index>-<code>`). */
const N_POINT_DETAIL = "npunkt";

/** Warnings first, then information; within each, the order the draft gave. */
function sortedPoints(warnings: DraftWarning[]): DraftWarning[] {
  return [...warnings.filter((w) => w.severity === "warning"), ...warnings.filter((w) => w.severity === "info")];
}

function nPointKey(warning: DraftWarning, index: number): string {
  return `${index}-${warning.code}`;
}

/** One open point's panel: its text, „Was tun“, its button and its sources. */
function NPointPanel({
  warning,
  ownerId,
  year,
  onChanged,
  onClose,
}: {
  warning: DraftWarning;
  ownerId: string;
  year: number;
  onChanged: () => void;
  onClose: () => void;
}) {
  const n = useT(anlageN);
  const ctx = { year, ownerId };
  const warn = warning.severity === "warning";
  return (
    <DetailPanel title={n.openPoint} backLabel={n.openPoints} onClose={onClose}>
      <PanelHead
        eyebrow={n.openPoints}
        number={n.openPoint}
        tone={warn ? "warn" : undefined}
        chips={<Chip tone={warn ? "warn" : undefined}>{warn ? n.check : n.hint}</Chip>}
        sub={WARNING_TEXT[warning.code](warning.params ?? {})}
      />
      <PanelBody>
        <WhatToDo warning={warning} />
        {resolveAction(warning, ctx) || (warning.refs ?? []).length > 0 ? (
          <div className="k-btns tax-k-col-btns">
            <WarningActionView warning={warning} ctx={ctx} onChanged={onChanged} />
            {(warning.refs ?? []).length > 0 ? <SourcesButton refs={warning.refs ?? []} title={n.openPoint} /> : null}
          </div>
        ) : null}
      </PanelBody>
    </DetailPanel>
  );
}

function OpenPoints({
  warnings,
  estimate,
  ownerId,
  year,
}: {
  warnings: DraftWarning[];
  estimate: ReturnEstimate | null;
  ownerId: string;
  year: number;
}) {
  const n = useT(anlageN);
  const detail = useDetail(N_POINT_DETAIL);
  const load = useCallback(() => loadQuestionnaire(year), [year]);
  const view = useLoad(load);
  // This person's open slots, then the household's (no owner, no property); the property
  // questions belong to the Anlage V tab.
  const open = (
    view.data?.progress.open ??
    estimate?.questionnaire.open ??
    []
  ).filter(
    (q) =>
      q.owner_id === ownerId || (q.owner_id == null && q.property_id == null),
  );
  const text = new Map(
    (view.data?.questions ?? []).map((q) => [q.key, q.question_de]),
  );
  const questionItems = open.map((q) => (
    <li key={`${q.key}-${q.owner_id ?? "household"}`}>
      <TaxRow
        href={questionnaireHref(year, { key: q.key, ownerId: q.owner_id })}
        title={text.get(q.key) ?? n.questionOpen}
        sub={q.owner_id == null ? n.householdQuestion : n.question}
        state={n.answer}
      />
    </li>
  ));
  // A warning is one short row (phase 10 §7.39, D548); its „Was tun“, button and sources sit in
  // its panel (NPointPanel).
  const warningItems = sortedPoints(warnings).map((warning, index) => (
    <li key={nPointKey(warning, index)}>
      <TaxRow
        link={detail.linkProps(nPointKey(warning, index))}
        title={WARNING_TEXT[warning.code](warning.params ?? {})}
        state={warning.severity === "warning" ? n.check : n.hint}
        warn={warning.severity === "warning"}
      />
    </li>
  ));
  const items = [...warningItems, ...questionItems];
  return (
    <section className="k-card k-top k-tone-warn tax-open" aria-labelledby="tax-n-open">
      <CardHead icon="!" aside={items.length > 0 ? String(items.length) : undefined}>
        <span id="tax-n-open">{n.openPoints}</span>
      </CardHead>
      {items.length === 0 ? (
        <p className="k-oneline">{n.noOpenPoints}</p>
      ) : (
        <FoldList items={items} more={(count) => n.allPoints(count)} fewer={n.fewerPoints} />
      )}
    </section>
  );
}

/** "2026-03" for every month from the first to the last payslip of one employer. */
function monthRange(first: string, last: string): string[] {
  const out: string[] = [];
  let y = Number(first.slice(0, 4));
  let m = Number(first.slice(5, 7));
  const endY = Number(last.slice(0, 4));
  const endM = Number(last.slice(5, 7));
  while (y < endY || (y === endY && m <= endM)) {
    out.push(`${y}-${String(m).padStart(2, "0")}`);
    m += 1;
    if (m > 12) {
      m = 1;
      y += 1;
    }
  }
  return out;
}

/** Unterlagen: the certificate per employer, the payslips per month (a missing month marked),
 * and the receipts linked to the owner's inputs. */
function Documents({ rows, year }: { rows: ReturnInput[]; year: number }) {
  const certificates = rows.filter(
    (row) => row.kind === "wage_certificate" && row.tax_year === year,
  );
  const slips = rows.filter(
    (row) => row.kind === "payslip" && row.tax_year === year,
  );
  const byEmployer = new Map<string, Map<string, ReturnInput>>();
  for (const row of slips) {
    const value = row.value as Payslip;
    const months =
      byEmployer.get(value.employer) ?? new Map<string, ReturnInput>();
    months.set(value.period_month.slice(0, 7), row);
    byEmployer.set(value.employer, months);
  }
  const n = useT(anlageN);
  const f = useFormat();
  const record = useRecordLink();
  const receipts = rows.filter(
    (row) =>
      row.document_id &&
      row.kind !== "wage_certificate" &&
      row.kind !== "payslip",
  );

  return (
    <section className="k-card k-top k-tone-cdr tax-n-documents" aria-labelledby="tax-n-documents">
      <CardHead icon="U">
        <span id="tax-n-documents">{n.documents}</span>
      </CardHead>
      <TaxRows label={n.certificate}>
        {certificates.length === 0 ? (
          <TaxRow plain title={n.certificate} sub={n.noCertificate(year)} state={n.missingBadge} warn />
        ) : (
          certificates.map((row) => {
            const value = row.value as WageCertificate;
            return (
              <TaxRow
                key={row.id}
                plain
                title={`${n.certificate} · ${value.employer}`}
                sub={
                  <>
                    {f.date(value.period_from)} {n.until} {f.date(value.period_to)}
                    {row.document_id ? (
                      <>
                        {" · "}
                        <OnTopLink href={`/documents/${row.document_id}`}>{n.openDocument}</OnTopLink>
                        <EvidenceFold returnInputId={row.id} />
                      </>
                    ) : null}
                  </>
                }
                state="✓"
              />
            );
          })
        )}
      </TaxRows>
      <TaxRows label={n.payslips}>
        {byEmployer.size === 0 ? (
          <TaxRow plain title={n.payslips} sub={n.noPayslips(year)} />
        ) : (
          [...byEmployer.entries()].map(([employer, months]) => {
            const keys = [...months.keys()].sort();
            const range = monthRange(keys[0] ?? "", keys[keys.length - 1] ?? "");
            const gaps = range.filter((month) => !months.has(month)).length;
            return (
              <div key={employer}>
                <TaxRow
                  plain
                  title={`${n.payslips} · ${employer}`}
                  sub={`${monthLabel(range[0] ?? "")} – ${monthLabel(range[range.length - 1] ?? "")}`}
                  state={gaps > 0 ? `${gaps} ${n.missingBadge}` : "✓"}
                  warn={gaps > 0}
                />
                <details className="k-fold">
                  <summary className="k-fold-toggle">
                    <span className="k-fold-o">{n.allMonths(range.length)}</span>
                    <span className="k-fold-c">{n.fewerPoints}</span>
                  </summary>
                  <ul className="tax-estimate-list tax-payslip-months">
                    {range.map((month) => {
                      const row = months.get(month);
                      return row ? (
                        <li key={month}>
                          {monthLabel(month)}
                          {row.document_id ? (
                            <>
                              {" · "}
                              <OnTopLink href={`/documents/${row.document_id}`}>{n.openDocument}</OnTopLink>
                              <EvidenceFold returnInputId={row.id} />
                            </>
                          ) : null}
                        </li>
                      ) : (
                        <li key={month}>
                          {monthLabel(month)} <span className="badge badge-warn">{n.missingBadge}</span>
                        </li>
                      );
                    })}
                  </ul>
                </details>
              </div>
            );
          })
        )}
      </TaxRows>
      {receipts.length > 0 ? (
        <TaxRows label={n.receipts}>
          {receipts.map((row) => (
            <TaxRow key={row.id} link={row.document_id ? record(DOCUMENT, row.document_id, RETURN_INPUT_KIND[row.kind]) : undefined} title={RETURN_INPUT_KIND[row.kind]} sub={n.openDocument} />
          ))}
        </TaxRows>
      ) : null}
      <div className="k-btns">
        <ReadUpload label={n.uploadPayDocument} />
      </div>
    </section>
  );
}
