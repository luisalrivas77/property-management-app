"use client";

// Steuern › Prüfen und abgeben › Über ELSTER abgeben (phase 12 step 5, docs/phases/phase-12.md
// §10, §13; mockup 35e frames 37–44, approved 15 Dec 2026).
//
// - The card „Über ELSTER abgeben ›“ (ElsterCard): the year's state in one chip and one line
//   (points still missing, ready to check, checked, filed with its transfer ticket, outcome
//   unclear), read from GET /tax/{year}/elster/return.
// - Its panel (`#d-elster-<year>`): the four steps as rows, each opening on top
//   (`#d-elsterteil-<year>.<part>`): „Was noch fehlt“ (the blockers as gaps with the form that
//   fills them, blocks with „Dieses Jahr von Hand abgeben“, waivable claims with „Dieses Jahr
//   ohne diese Kosten abgeben“), „Daten von ELSTER“ (ElsterBelegeCard, step 4/5 Belegabruf),
//   „Vorschau“ („Prüfen“, ERiC's PDF, every field by form with „Woher?“ on top,
//   `#d-elsterfeld-<year>.<n>`), „Senden“ (the other owner's tick, the PIN, „Verbindlich
//   senden“, „Testübertragung senden“). A filed year shows the sent state with its originals, an
//   unclear one the server's to-do (it names the tax office and the day, D709 (5)) with the two
//   answers.
// - The PIN is a password field, kept only in this component's state until its request leaves
//   (cleared before the answer comes), never in the URL, storage or a log. A send is never
//   repeated by the screen: the client retries no POST, and a broken connection re-reads the view.
//
// The host (ElsterPanels) is mounted once in the app layout, like DeductionPanels, so the forms of
// Einstellungen › ELSTER open on top of „Was noch fehlt“ and nothing leaves the page.
import "./elster.css";

import { type ChangeEvent, type ReactNode, useRef, useState } from "react";

import { api, ok } from "@/api/client";
import { ApiError } from "@/api/errors";
import { useFormat, useLocale, useT } from "@/i18n";
import { elster as messages } from "@/i18n/elster";
import { closeDetail, detailIdOf, useDetailHash } from "@/lib/detailHash";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { DetailPanel, useChildLink, useDetail } from "./DetailPanel";
import {
  ELSTER_FIELD,
  ELSTER_NOTICES,
  ELSTER_PANEL,
  ELSTER_PART,
  ELSTER_PERSON,
  ELSTER_SETTINGS,
  ELSTER_TEST,
  ELSTER_UPLOAD,
  type Entry,
  type Group,
  gapForm,
  groupFields,
  type Issue,
  issueText,
  missingIssues,
  type Owner,
  type Part,
  PARTS,
  returnChanged,
  type ReturnView,
  SETTINGS_CODES,
  sortIssues,
  type T,
  type TextContext,
  useBelegeView,
  useElsterStatus,
  useOwners,
  useReturnView,
} from "./elsterData";
import { ElsterBelegeCard } from "./elsterBelege";
import { PinField, SendOutcome, TestCard, useSender, useTextContext } from "./elsterSend";
import { ElsterSettingsPanel, NoticesPanel, PersonPanel, TestPanel, UploadPanel } from "./elsterSettings";
import { Button, Buttons, Card, CardHead, Chip, PanelHead } from "./kit";
import { TAX_SOURCE_KIND } from "./labels";
import { DOCUMENT, PAYMENT, useRecordLink } from "./RecordPanels";
import { FoldList, TaxRow, TaxRows } from "./taxRows";
import { LoadingLine } from "./ui";

// --- state ---------------------------------------------------------------------------------------

type CardState = { kind: "filed"; date: string; ticket: string } | { kind: "unknown" } | { kind: "missing"; n: number } | { kind: "checked" } | { kind: "ready" };

function cardState(view: ReturnView): CardState {
  if (view.status === "filed" && view.filed) return { kind: "filed", date: view.filed.recorded_at, ticket: view.filed.transfer_ticket ?? "" };
  if (view.status === "outcome_unknown") return { kind: "unknown" };
  const n = missingIssues(view).length;
  if (n > 0) return { kind: "missing", n };
  if (view.validation && view.validation.outcome === "ok") return { kind: "checked" };
  return { kind: "ready" };
}

// --- the card (frames 37a–c) ------------------------------------------------------------------------

/** „Über ELSTER abgeben ›“ on Prüfen und abgeben: its state in one chip and one line. */
export function ElsterCard({ year }: { year: number }) {
  const t = useT(messages);
  const f = useFormat();
  const detail = useDetail(ELSTER_PANEL);
  const view = useReturnView(year);
  if (view.error instanceof ApiError && view.error.body?.code === "tax.no_rule_set") return null;
  const state = view.data ? cardState(view.data) : null;
  let chip: ReactNode = view.error ? null : <Chip neutral>…</Chip>;
  let line = "";
  if (state?.kind === "filed") {
    chip = <Chip tone="up">{t.filedOn(f.date(state.date.slice(0, 10)))}</Chip>;
    line = state.ticket ? t.ticketLine(state.ticket) : "";
  } else if (state?.kind === "unknown") {
    chip = <Chip tone="warn">{t.unknownChip}</Chip>;
    line = t.unknownLine;
  } else if (state?.kind === "missing") {
    chip = <Chip tone="warn">{t.missing(state.n)}</Chip>;
    line = t.missingLine;
  } else if (state?.kind === "checked") {
    chip = <Chip tone="up">{t.checked}</Chip>;
    line = t.checkedLine;
  } else if (state?.kind === "ready") {
    chip = <Chip tone="up">{t.ready}</Chip>;
    line = t.readyLine;
  }
  return (
    <Card variant="top" tone="kb" link={detail.linkProps(String(year))} className="elster-card">
      <CardHead icon="E" more>
        {t.cardTitle}
      </CardHead>
      {chip ? (
        <span className="k-chips" data-testid="elster-card-state">
          {chip}
        </span>
      ) : null}
      {line ? <p className="k-oneline">{line}</p> : null}
      {view.error && !view.data ? <ErrorNotice error={view.error} /> : null}
    </Card>
  );
}

// --- the host ------------------------------------------------------------------------------------------

export function ElsterPanels() {
  const hash = useDetailHash();
  const year = detailIdOf(hash, ELSTER_PANEL);
  const part = detailIdOf(hash, ELSTER_PART);
  const field = detailIdOf(hash, ELSTER_FIELD);
  const person = detailIdOf(hash, ELSTER_PERSON);
  const upload = detailIdOf(hash, ELSTER_UPLOAD);
  const notices = detailIdOf(hash, ELSTER_NOTICES);
  const settings = detailIdOf(hash, ELSTER_SETTINGS);
  const test = detailIdOf(hash, ELSTER_TEST);
  let panel = null;
  if (year && /^\d{4}$/.test(year)) panel = <YearPanel key={hash} year={Number(year)} />;
  const partMatch = part ? /^(\d{4})\.([a-z]+)$/.exec(part) : null;
  if (partMatch && (PARTS as readonly string[]).includes(partMatch[2] ?? "")) {
    panel = <PartPanel key={hash} year={Number(partMatch[1])} part={partMatch[2] as Part} />;
  }
  const fieldMatch = field ? /^(\d{4})\.(\d+)$/.exec(field) : null;
  if (fieldMatch) panel = <FieldPanel key={hash} year={Number(fieldMatch[1])} index={Number(fieldMatch[2])} />;
  if (person) panel = <PersonPanel key={hash} subject={person} />;
  if (upload) panel = <UploadPanel key={hash} />;
  if (notices) panel = <NoticesPanel key={hash} />;
  if (settings) panel = <ElsterSettingsPanel key={hash} />;
  if (test && /^\d{4}$/.test(test)) panel = <TestPanel key={hash} year={Number(test)} />;
  return panel ? <div className="record-panels">{panel}</div> : null;
}

// --- the panel (frames 38, 43, 44) ------------------------------------------------------------------

function YearPanel({ year }: { year: number }) {
  const t = useT(messages);
  const f = useFormat();
  const view = useReturnView(year);
  const owners = useOwners();
  const v = view.data;
  const title =
    v?.status === "filed" && v.filed ? t.filedOn(f.date(v.filed.recorded_at.slice(0, 10))) : v?.status === "outcome_unknown" ? t.unknownTitle : t.cardTitle;
  return (
    <DetailPanel title={title} backLabel={t.pageName} onClose={closeDetail}>
      <PanelHead eyebrow={v && v.status !== "not_filed" ? t.eyebrow : t.eyebrowYear(year)} />
      {v ? (
        <div className="k-panel-body elster">
          {v.status === "filed" ? (
            <SentBody view={v} year={year} />
          ) : v.status === "outcome_unknown" ? (
            <UnknownBody view={v} year={year} />
          ) : (
            <StepsBody view={v} year={year} owners={owners.data} />
          )}
        </div>
      ) : view.error ? (
        <ErrorNotice error={view.error} />
      ) : (
        <LoadingLine />
      )}
    </DetailPanel>
  );
}

function StepsBody({ view, year, owners }: { view: ReturnView; year: number; owners: readonly Owner[] | undefined }) {
  const t = useT(messages);
  const f = useFormat();
  const locale = useLocale();
  const part = useDetail(ELSTER_PART);
  const child = useChildLink(part);
  const c = useTextContext(view, owners, year);
  const belege = useBelegeView(year);
  const missing = missingIssues(view).length;
  const fields = groupFields(view.fields, { t, f, locale, name: c.name }).reduce((n, g) => n + g.entries.length, 0);
  const testOpen = view.test_send_offered && view.test_blockers.length === 0;
  const sendState = missing === 0 ? t.sendReady : testOpen ? t.testOnly : t.locked;

  const b = belege.data;
  const items = b?.items ?? [];
  const belegeRows = b?.belege ?? [];
  const fetchedMap = b?.fetched ?? {};
  const differsCount = items.filter((i) => i.outcome === "differs" && !i.kept).length;
  const proposedCount = items.filter((i) => i.outcome === "proposed" || i.outcome === "identity_proposed").length;
  const fetchedAny = Object.keys(fetchedMap).length > 0 || belegeRows.length > 0;
  const dataState = !b
    ? "…"
    : differsCount > 0
      ? t.belegeDiffers(differsCount)
      : proposedCount > 0
        ? t.belegeProposed(proposedCount)
        : fetchedAny
          ? belegeRows.length > 0
            ? t.belegeReady(belegeRows.length)
            : t.belegeFetchedEmpty
          : t.belegeNone;
  const dataWarn = differsCount > 0 || proposedCount > 0;

  return (
    <>
      <Card variant="top" tone="kb" label={t.fourSteps}>
        <CardHead icon="E">{t.fourSteps}</CardHead>
        <TaxRows label={t.fourSteps}>
          <TaxRow link={child(`${year}.fehlt`)} letter="1" tone="warn" title={t.partMissing} sub={t.partMissingSub} state={missing > 0 ? t.open(missing) : t.noneOpen} warn={missing > 0} />
          <TaxRow link={child(`${year}.daten`)} letter="2" tone="cmo" title={t.partData} sub={t.partDataSub} state={dataState} warn={dataWarn} />
          <TaxRow link={child(`${year}.vorschau`)} letter="3" tone="kb" title={t.partPreview} sub={t.partPreviewSub} state={t.fields(fields)} />
          <TaxRow link={child(`${year}.senden`)} letter="4" tone="accent" title={t.partSend} sub={t.partSendSub(c.name("B"))} state={sendState} />
        </TaxRows>
      </Card>
      <p className="elster-note">{t.stepsNote}</p>
    </>
  );
}

const PART_TITLE: Record<Part, keyof T> = { fehlt: "partMissing", daten: "partData", vorschau: "partPreview", senden: "partSend" };

function PartPanel({ year, part }: { year: number; part: Part }) {
  const t = useT(messages);
  const view = useReturnView(year);
  const owners = useOwners();
  const v = view.data;
  return (
    <DetailPanel title={t[PART_TITLE[part]] as string} onClose={closeDetail}>
      <PanelHead eyebrow={t.eyebrow} />
      {part === "daten" ? (
        <div className="k-panel-body elster">
          <ElsterBelegeCard year={year} />
        </div>
      ) : v ? (
        <div className="k-panel-body elster">
          {part === "fehlt" ? (
            <MissingBody view={v} year={year} owners={owners.data} />
          ) : part === "vorschau" ? (
            <PreviewBody view={v} year={year} owners={owners.data} />
          ) : v.status === "filed" ? (
            <SentBody view={v} year={year} />
          ) : v.status === "outcome_unknown" ? (
            <UnknownBody view={v} year={year} />
          ) : (
            <SendBody view={v} year={year} owners={owners.data} />
          )}
        </div>
      ) : view.error ? (
        <ErrorNotice error={view.error} />
      ) : (
        <LoadingLine />
      )}
    </DetailPanel>
  );
}

// --- Was noch fehlt (frame 39) ------------------------------------------------------------------------

/** „Dieses Jahr von Hand abgeben“: back to Prüfen und abgeben, at the by-hand way (the field
 * sheet's export), on the same page. */
function toByHand(): void {
  closeDetail();
  window.setTimeout(() => {
    (document.getElementById("tax-guide-handover") ?? document.getElementById("tax-guide-elster"))?.scrollIntoView({ block: "start" });
  }, 250);
}

function MissingBody({ view, year, owners }: { view: ReturnView; year: number; owners: readonly Owner[] | undefined }) {
  const t = useT(messages);
  const c = useTextContext(view, owners, year);
  const status = useElsterStatus();
  const person = useChildLink(useDetail(ELSTER_PERSON));
  const settings = useChildLink(useDetail(ELSTER_SETTINGS));
  const part = useDetail(ELSTER_PART);
  const preview = useChildLink(part);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const { gaps, blocks, waivable } = sortIssues(missingIssues(view));

  async function waive(key: string) {
    setBusy(key);
    setError(null);
    try {
      const next = await ok(api.POST("/api/tax/{tax_year}/elster/waive", { params: { path: { tax_year: year } }, body: { key } }));
      returnChanged(year, next);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  const key = (i: Issue) => `${i.code}|${JSON.stringify(i.params ?? {})}|${i.waiver_key ?? ""}`;
  if (gaps.length + blocks.length + waivable.length === 0) {
    return (
      <>
        <p className="k-oneline" data-testid="elster-nothing-missing">
          {t.nothingMissing}
        </p>
        <Buttons>
          <Button link={preview(`${year}.vorschau`)}>{t.toPreview}</Button>
        </Buttons>
        {view.warnings.length > 0 ? <WarningsCard issues={view.warnings} c={c} /> : null}
      </>
    );
  }
  return (
    <>
      <span className="k-chips elster-chips">
        {gaps.length > 0 ? <Chip tone="warn">{t.gapsChip(gaps.length)}</Chip> : null}
        {blocks.length > 0 ? <Chip tone="down">{t.blocksChip(blocks.length)}</Chip> : null}
        {waivable.length > 0 ? <Chip neutral>{t.waivableChip(waivable.length)}</Chip> : null}
      </span>
      {gaps.length > 0 ? (
        <Card variant="top" tone="cmo" label={t.gapTitle} className="elster-gaps">
          <CardHead icon="L" aside={String(gaps.length)}>
            {t.gapTitle}
          </CardHead>
          {gaps.map((issue) => {
            const form = gapForm(issue, view.person_a, owners, status.data, view);
            return (
              <div key={key(issue)} className="elster-box elster-warn" data-testid="elster-gap">
                <p>{issueText(issue, c)}</p>
                {form ? (
                  <Button link={person(form)} className="elster-small">
                    {t.fillIn}
                  </Button>
                ) : SETTINGS_CODES.has(issue.code) ? (
                  <Button link={settings("1")} className="elster-small">
                    {t.openSettings}
                  </Button>
                ) : issue.code === "elster.questions_open" ? (
                  <Button link={{ href: `/tax/${year}?tab=angaben` }} className="elster-small">
                    {t.openQuestions}
                  </Button>
                ) : null}
              </div>
            );
          })}
        </Card>
      ) : null}
      {blocks.length > 0 ? (
        <Card variant="top" tone="down" label={t.blockTitle}>
          <CardHead icon="!" aside={String(blocks.length)}>
            {t.blockTitle}
          </CardHead>
          {blocks.map((issue) => (
            <p key={key(issue)} className="elster-text" data-testid="elster-block">
              {issueText(issue, c)}
            </p>
          ))}
          <p className="elster-box elster-warn elster-strong">{t.notWaivable}</p>
          <Buttons>
            <Button onClick={toByHand}>{t.byHand}</Button>
          </Buttons>
        </Card>
      ) : null}
      {waivable.length > 0 ? (
        <Card variant="top" tone="warn" label={t.waivableTitle}>
          <CardHead icon="A" aside={String(waivable.length)}>
            {t.waivableTitle}
          </CardHead>
          {waivable.map((issue) => (
            <div key={key(issue)} className="elster-waive" data-testid="elster-waivable">
              <p className="elster-text">{issueText(issue, c)}</p>
              <div className="elster-full">
                <Button onClick={() => void waive(issue.waiver_key ?? "")} disabled={busy !== null}>
                  {t.waive}
                </Button>
                <Button secondary onClick={part.back} disabled={busy !== null}>
                  {t.later}
                </Button>
              </div>
            </div>
          ))}
          <p className="elster-note">{t.waiveNote}</p>
        </Card>
      ) : null}
      <ErrorNotice error={error} />
      {view.warnings.length > 0 ? <WarningsCard issues={view.warnings} c={c} /> : null}
    </>
  );
}

function WarningsCard({ issues, c }: { issues: readonly Issue[]; c: TextContext }) {
  return (
    <Card variant="top" tone="muted" label={c.t.warningTitle}>
      <CardHead icon="i">{c.t.warningTitle}</CardHead>
      {issues.map((issue) => (
        <p key={`${issue.code}|${JSON.stringify(issue.params ?? {})}`} className="elster-text">
          {issueText(issue, c)}
        </p>
      ))}
    </Card>
  );
}

// --- Vorschau (frames 41a, 41b) --------------------------------------------------------------------------

const GROUP_ICON: Record<string, [string, "kb" | "cmo" | "up" | "muted"]> = {
  ESt1A: ["H", "kb"],
  N: ["N", "cmo"],
  V: ["V", "up"],
  Vorsatz: ["T", "muted"],
};

function useGroups(view: ReturnView, owners: readonly Owner[] | undefined, year: number): Group[] {
  const t = useT(messages);
  const f = useFormat();
  const locale = useLocale();
  const c = useTextContext(view, owners, year);
  return groupFields(view.fields, { t, f, locale, name: c.name });
}

function PreviewBody({ view, year, owners }: { view: ReturnView; year: number; owners: readonly Owner[] | undefined }) {
  const t = useT(messages);
  const f = useFormat();
  const groups = useGroups(view, owners, year);
  const fieldLink = useChildLink(useDetail(ELSTER_FIELD));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const validation = view.validation;
  const passed = validation != null && validation.outcome === "ok";
  const errors = (validation?.messages ?? []).filter((m) => m.kind === "error");
  const hints = (validation?.messages ?? []).filter((m) => m.kind === "hint");

  async function check() {
    setBusy(true);
    setError(null);
    try {
      const next = await ok(api.POST("/api/tax/{tax_year}/elster/validate", { params: { path: { tax_year: year } } }));
      returnChanged(year, next);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  if (!view.xml_sha256 || view.fields.length === 0) return <p className="k-oneline">{t.noFields}</p>;
  return (
    <>
      {passed && validation.preview_pdf ? (
        <>
          <Buttons>
            <Button
              link={{ href: `/api/tax/${year}/elster/preview?xml_sha256=${view.xml_sha256}`, target: "_blank", rel: "noopener", "data-back": "none" }}
              className="elster-wide"
            >
              {t.viewPreview}
            </Button>
          </Buttons>
          <p className="elster-note">{t.previewLine}</p>
          <p className="elster-box elster-warn elster-strong" data-testid="elster-draft-note">
            {t.draftNote(f.dateTime(validation.recorded_at))}
          </p>
        </>
      ) : (
        <>
          <Buttons>
            <Button onClick={() => void check()} disabled={busy} className="elster-wide">
              {busy ? t.checking : t.check}
            </Button>
          </Buttons>
          <p className="elster-note">{t.checkLine}</p>
        </>
      )}
      {errors.length > 0 ? (
        <div className="elster-box elster-bad" data-testid="elster-validation-errors">
          <p className="elster-strong">{t.validationRejected}</p>
          <ul>
            {errors.map((m, i) => (
              <li key={i}>{m.text}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {hints.length > 0 ? (
        <div className="elster-box elster-warn">
          <p className="elster-strong">{t.validationHints}</p>
          <ul>
            {hints.map((m, i) => (
              <li key={i}>{m.text}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <ErrorNotice error={error} />
      {groups.map((group) => {
        const [icon, tone] = GROUP_ICON[group.form] ?? ["W", "muted"];
        return (
          <Card key={group.id} variant="top" tone={tone} label={group.title} className="elster-group">
            <CardHead icon={icon} aside={String(group.entries.length)}>
              {group.title}
            </CardHead>
            <FoldList
              items={group.entries.map((entry) => (
                <FieldRow key={entry.index} entry={entry} link={fieldLink(`${year}.${entry.index}`)} t={t} />
              ))}
              more={t.allFields}
              fewer={t.fewerFields}
            />
          </Card>
        );
      })}
    </>
  );
}

function FieldRow({ entry, link, t }: { entry: Entry; link: ReturnType<ReturnType<typeof useChildLink>>; t: T }) {
  const where = [entry.line != null ? t.line(entry.line) : null, entry.edaten ? t.edatenSub : entry.sub].filter(Boolean).join(" · ");
  return (
    <li className="elster-field" data-testid="elster-field">
      <span className="elster-field-head">
        <span className="elster-field-t">
          {entry.title}
          {entry.edaten ? (
            <>
              {" "}
              <Chip neutral>{t.edaten}</Chip>
            </>
          ) : null}
        </span>
        <b className="elster-field-v">{entry.value}</b>
      </span>
      <span className="k-sub">
        {where}
        {where ? " · " : ""}
        <a {...link} className="elster-whence">
          {t.whence} ›
        </a>
      </span>
    </li>
  );
}

function FieldPanel({ year, index }: { year: number; index: number }) {
  const t = useT(messages);
  const view = useReturnView(year);
  const owners = useOwners();
  const v = view.data;
  return v ? <FieldPanelBody view={v} year={year} index={index} owners={owners.data} /> : (
    <DetailPanel title={t.whence} onClose={closeDetail}>
      {view.error ? <ErrorNotice error={view.error} /> : <LoadingLine />}
    </DetailPanel>
  );
}

function FieldPanelBody({ view, year, index, owners }: { view: ReturnView; year: number; index: number; owners: readonly Owner[] | undefined }) {
  const t = useT(messages);
  const groups = useGroups(view, owners, year);
  const record = useRecordLink();
  const group = groups.find((g) => g.entries.some((e) => e.index === index));
  const entry = group?.entries.find((e) => e.index === index);
  return (
    <DetailPanel title={entry?.title ?? t.whence} onClose={closeDetail}>
      <PanelHead eyebrow={group ? `${t.partPreview} · ${group.title}` : t.partPreview} />
      {entry && group ? (
        <div className="k-panel-body elster">
          <Card variant="top" tone="up" label={t.theValue}>
            <CardHead icon="W">{t.theValue}</CardHead>
            <span className="k-big2" data-testid="elster-field-value">
              {entry.value}
            </span>
            <p className="k-oneline">{t.whereLine(group.title, [entry.line != null ? t.line(entry.line) : null, entry.title].filter(Boolean).join(", "))}</p>
            {entry.edaten ? <p className="elster-note">{entry.sendEdaten ? t.edatenSent : t.edatenSub}</p> : null}
          </Card>
          <Card variant="top" tone="kb" label={t.whereFrom}>
            <CardHead icon="Q" aside={String(entry.sources.length)}>
              {t.whereFrom}
            </CardHead>
            <ul className="k-rows tax-k-rows elster-sources">
              {entry.sources.map((source, i) => {
                const name =
                  source.kind === "elster_mapping"
                    ? t.sourceMapping
                    : source.kind === "filer_identity"
                      ? t.sourceIdentity
                      : source.kind === "owner"
                        ? t.sourceOwner
                        : (TAX_SOURCE_KIND as Record<string, string>)[source.kind] ?? source.kind;
                const kind = source.kind === "document" ? DOCUMENT : source.kind === "transaction" ? PAYMENT : null;
                return (
                  <li key={`${source.kind}-${source.id ?? i}`} className="elster-source">
                    <span>{name}</span>
                    {kind && source.id ? (
                      <a {...record(kind, source.id, name)} className="elster-whence">
                        {t.open_}
                      </a>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          </Card>
        </div>
      ) : (
        <LoadingLine />
      )}
    </DetailPanel>
  );
}

// --- Senden (frame 42) ---------------------------------------------------------------------------

function SendBody({ view, year, owners }: { view: ReturnView; year: number; owners: readonly Owner[] | undefined }) {
  const t = useT(messages);
  const f = useFormat();
  const c = useTextContext(view, owners, year);
  const status = useElsterStatus();
  const sender = useSender(year, view);
  const [ticked, setTicked] = useState(false);
  const missing = missingIssues(view).length;
  const validated = view.validation != null && view.validation.outcome === "ok";
  const other = c.name("B");
  const me = c.name("A");
  const otherConfirmation = view.other_owner_confirmed
    ? [...view.confirmations].reverse().find((x) => x.role === "other_owner" && x.xml_sha256 === view.xml_sha256)
    : undefined;
  const certificate = status.data?.certificates.find((x) => x.owner_id === view.person_a);
  const why = missing > 0 ? t.whyMissing : !validated ? t.whyCheck : !view.other_owner_confirmed ? t.whyOther(other) : null;
  const canSend = why === null && ticked && sender.pin !== "" && sender.busy === null && Boolean(view.xml_sha256);
  return (
    <>
      <Card variant="top" tone="cmo" label={other}>
        <CardHead icon={other.slice(0, 1)}>{other}</CardHead>
        <label className="elster-tick">
          <input
            type="checkbox"
            checked={view.other_owner_confirmed}
            disabled={view.other_owner_confirmed || !validated || sender.busy !== null}
            onChange={() => void sender.confirmOther()}
            data-testid="elster-other-tick"
          />
          <span>{t.otherOwnerTick(other)}</span>
        </label>
        <p className="elster-note">
          {otherConfirmation ? t.otherOwnerNoted(me, f.dateTime(otherConfirmation.recorded_at)) : validated ? t.otherOwnerLine : t.whyCheck}
        </p>
      </Card>
      <Card variant="top" tone="kb" label={t.certificateOf(me)}>
        <CardHead icon="Z">{certificate ? t.certificateOf(me) : t.noCertificate}</CardHead>
        <PinField id={`elster-pin-${year}`} sender={sender} label={t.pin} note={t.pinNotKept} />
        <label className="elster-tick">
          <input type="checkbox" checked={ticked} onChange={(event) => setTicked(event.target.checked)} data-testid="elster-checked-all" />
          <span>{t.checkedAll}</span>
        </label>
        <Buttons>
          <Button onClick={() => void sender.sendReal()} disabled={!canSend} className="elster-wide">
            {sender.busy === "real" ? t.sending : t.sendReal}
          </Button>
        </Buttons>
        {why ? <p className="elster-note elster-why">{why}</p> : null}
        <p className="elster-note">{t.sendNote}</p>
      </Card>
      <SendOutcome sender={sender} c={c} />
      {view.test_send_offered ? <TestCard view={view} sender={sender} c={c} /> : null}
    </>
  );
}

// --- sent (frame 43) and unknown (frame 44) -------------------------------------------------------------

function SentBody({ view, year }: { view: ReturnView; year: number }) {
  const t = useT(messages);
  const f = useFormat();
  const record = useRecordLink();
  const fileRef = useRef<HTMLInputElement | null>(null);
  const inFlight = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const filed = view.filed;
  if (!filed) return null;
  const when = f.dateTime(filed.recorded_at);
  const originals: { id: string | null | undefined; letter: string; title: string; sub: string }[] = [
    { id: filed.xml_document_id, letter: "X", title: t.originalXml, sub: t.originalXmlSub(when) },
    { id: filed.answer_document_id, letter: "A", title: t.originalAnswer, sub: t.originalAnswerSub },
    { id: filed.receipt_document_id, letter: "P", title: t.originalPrint, sub: t.originalPrintSub },
    { id: view.signed_copy_document_id, letter: "U", title: t.originalSigned, sub: t.originalSignedSub },
  ];
  const present = originals.filter((o) => o.id);
  const changedAfter = Boolean(filed.xml_sha256 && view.xml_sha256 !== filed.xml_sha256);

  async function onPick(event: ChangeEvent<HTMLInputElement>) {
    const picked = event.target.files?.[0];
    event.target.value = "";
    if (!picked || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    const form = new FormData();
    form.append("file", picked, picked.name);
    try {
      const next = await ok(
        api.POST("/api/tax/{tax_year}/elster/signed-copy", {
          params: { path: { tax_year: year } },
          body: form as unknown as { file: string },
        }),
      );
      returnChanged(year, next);
    } catch (caught) {
      setError(caught);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <>
      <Card variant="top" tone="up" label={t.sentTitle}>
        <CardHead icon="A">{t.sentTitle}</CardHead>
        <p className="elster-box elster-good elster-strong" data-testid="elster-sent">
          {t.sentOk}
        </p>
        {changedAfter ? (
          <p className="elster-box elster-warn" data-testid="elster-changed-after-filing">
            {t.changedAfterFiling}
          </p>
        ) : null}
        <div className="elster-kv">
          <span>{t.sentOn}</span>
          <b>{when}</b>
        </div>
        {filed.transfer_ticket ? (
          <div className="elster-kv elster-kv-stack">
            <span>{t.ticket}</span>
            <b data-testid="elster-ticket">{filed.transfer_ticket}</b>
          </div>
        ) : null}
      </Card>
      {present.length > 0 ? (
        <Card variant="top" tone="kb" label={t.originals}>
          <CardHead icon="O" aside={String(present.length)}>
            {t.originals}
          </CardHead>
          <TaxRows label={t.originals}>
            {present.map((o) => (
              <TaxRow key={o.letter} link={record(DOCUMENT, o.id ?? "", o.title)} letter={o.letter} tone="kb" title={o.title} sub={o.sub} state={t.openWord} />
            ))}
          </TaxRows>
        </Card>
      ) : null}
      {!view.signed_copy_document_id ? (
        <Card variant="top" tone="warn" label={t.signedTodoTitle} data-testid="elster-signed-todo">
          <CardHead icon="!" aside="1">
            {t.signedTodoTitle}
          </CardHead>
          <p className="elster-text">{filed.receipt_document_id ? t.signedTodoText : t.signedTodoTextNoReceipt}</p>
          <Buttons>
            {filed.receipt_document_id ? (
              <a
                className="k-btn"
                href={`/api/documents/${filed.receipt_document_id}/original?disposition=attachment`}
                download
                data-testid="elster-signed-download"
              >
                {t.signedDownload}
              </a>
            ) : null}
            <Button secondary onClick={() => fileRef.current?.click()} disabled={busy} data-testid="elster-signed-upload">
              {busy ? t.signedUploading : t.signedUpload}
            </Button>
          </Buttons>
          <input
            ref={fileRef}
            type="file"
            hidden
            accept=".pdf,.jpg,.jpeg,.png,.webp,application/pdf,image/jpeg,image/png,image/webp"
            onChange={(event) => void onPick(event)}
            data-testid="elster-signed-file"
          />
          <ErrorNotice error={error} />
        </Card>
      ) : null}
    </>
  );
}

function UnknownBody({ view, year }: { view: ReturnView; year: number }) {
  const t = useT(messages);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function answer(arrived: boolean) {
    setBusy(true);
    setError(null);
    try {
      const next = await ok(api.POST("/api/tax/{tax_year}/elster/resolve-unknown", { params: { path: { tax_year: year } }, body: { arrived } }));
      returnChanged(year, next);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Card variant="top" tone="warn" label={t.unknownCard}>
        <CardHead icon="?">{t.unknownCard}</CardHead>
        <p className="elster-box elster-warn elster-strong" data-testid="elster-unknown-todo">
          {view.unknown_todo}
        </p>
        <div className="elster-full">
          <Button onClick={() => void answer(true)} disabled={busy}>
            {t.arrived}
          </Button>
          <Button secondary onClick={() => void answer(false)} disabled={busy}>
            {t.notArrived}
          </Button>
        </div>
        <p className="elster-note">{t.unknownNote}</p>
        <ErrorNotice error={error} />
      </Card>
      <Card variant="top" tone="muted" label={t.thenTitle}>
        <CardHead icon="i">{t.thenTitle}</CardHead>
        <div className="elster-kv elster-kv-stack">
          <span>{t.arrived}</span>
          <b>{t.thenArrived}</b>
        </div>
        <div className="elster-kv elster-kv-stack">
          <span>{t.notArrived}</span>
          <b>{t.thenNotArrived}</b>
        </div>
      </Card>
    </>
  );
}
