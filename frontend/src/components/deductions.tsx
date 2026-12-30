"use client";

// Steuern › Absetzbares (phase 11 step 4, docs/phases/phase-11.md §12; mockup 35e frames 30–36,
// 35a frame 20): the deduction candidates the app found in the accounts and documents.
//
// - The card „Absetzbares“ on Eure Angaben (AbsetzbaresCard): the year's open count from the
//   guide the page already reads (TaxGuide.deductions_open), one line, „›“.
// - Its panel „Absetzbares <year>“ (`#d-absetzbar-<year>`): „Absetzbares suchen“ (POST …/scan),
//   or while „Private Konten mit KI zuordnen“ is off the sentence of §7 with „Einstellung
//   öffnen“ (the switch opens on top, `#d-kischalter-1`); the count with its chips; the open
//   cards by group (GET /tax/{year}/deductions, read when the panel opens); „Übernommen“ and
//   „Nicht absetzbar“ folded, with „Zurückholen“.
// - A card opened on top (`#d-abzug-<year>.<key>`): the question, one pre-filled form with only
//   the fields of `needs`, what it comes to, the room left and the effect, each the server's
//   (POST …/{key}/preview while the form is filled, principle 1: this screen computes no euro
//   figure), and „Übernehmen“ (POST /return-inputs or /properties/{id}/tax-inputs with
//   `from_candidate`; a 409 deduction.candidate_stale reloads), „Nicht absetzbar“ with its five
//   reasons as chips, „Zahlung ansehen“ / „Beleg ansehen“ (the record on top). A card that may be
//   counted already asks „Ist das derselbe Eintrag?“ (POST …/link, or take it over in addition).
//
// The host (DeductionPanels) is mounted once in the app layout, like RecordPanels, so Zu prüfen
// opens the same panel on top of its list and nothing leaves the page it was opened from.
import "./deductions.css";

import { usePathname } from "next/navigation";
import { type ReactNode, useCallback, useEffect, useMemo, useState } from "react";

import { api, ok } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { components } from "@/api/types";
import { useFormat, useLocale, useT } from "@/i18n";
import { deductions as messages } from "@/i18n/deductions";
import { closeDetail, detailIdOf, backDetail, useDetailHash } from "@/lib/detailHash";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { notifyInboxChanged } from "@/lib/inboxCount";
import { differsFromBank } from "@/lib/payee";

import { AiSettings } from "@/app/(app)/settings/AiSettings";

import { DetailPanel, type Detail, useChildLink, useDetail } from "./DetailPanel";
import { ReadUpload } from "./documents";
import { Button, Buttons, Calc, Card, CardHead, Chip, PanelHead, type Tone } from "./kit";
import { EQUIPMENT_CLASS, HOUSEHOLD_SERVICE_CLASS, PRIVATE_COST_CLASS } from "./labels";
import { DOCUMENT, PAYMENT, useRecordLink } from "./RecordPanels";
import { TaxRow, TaxRows } from "./taxRows";
import { LoadingLine } from "./ui";
import { useLoad } from "./useLoad";

type Overview = components["schemas"]["DeductionOverview"];
type CandidateCard = components["schemas"]["CandidateCard"];
type RoomLeft = components["schemas"]["RoomLeft"];
type PreviewBody = components["schemas"]["PreviewBody"];
type ReturnInputCreate = components["schemas"]["ReturnInputCreate"];
type TaxInputCreate = components["schemas"]["TaxInputCreate"];
type DismissReason = NonNullable<CandidateCard["dismiss_reason"]>;
type T = (typeof messages)["de"];

/** The panels' hash kinds (lib/detailHash.ts): the year's list, one card, the AI switch. */
export const DEDUCTIONS_PANEL = "absetzbar";
export const CANDIDATE_PANEL = "abzug";
export const AI_SWITCH_PANEL = "kischalter";
/** Fired after every write here, so the page under the panel reads its count again. */
export const DEDUCTIONS_CHANGED = "hausbuch:deductions-changed";
export const CANDIDATE_STALE = "deduction.candidate_stale";

const REASONS: readonly DismissReason[] = ["private", "reimbursed", "already_claimed", "not_ours", "other"];
const INSURANCE_TYPES = ["liability", "car_liability", "accident", "disability", "term_life", "supplementary_health", "other"] as const;
const OPEN_ANSWER = ["needs_input", "maybe_covered", "needs_update"];
const GROUP_TONE: Record<string, Tone> = {
  arbeit: "cmo",
  haushalt: "cre",
  spenden: "cfr",
  versicherung: "cdr",
  kinder: "cre",
  vermietung: "kp",
};
/** Groups after the first two fold (frame 31); a group's rows after five fold (the cards rule). */
const OPEN_GROUPS = 2;
const ROWS_SHOWN = 5;

// --- the data --------------------------------------------------------------------------------

/** The year's overview read in flight, shared by the panels that ask it at once (the list and a
 * card opened from it on a reload); never kept after its answer: every panel that mounts reads
 * again, and the server's kept answer makes that cheap until a write (api/kept_answers.py). */
const overviews = new Map<number, Promise<Overview>>();

function loadOverview(year: number): Promise<Overview> {
  let pending = overviews.get(year);
  if (!pending) {
    const read = ok(api.GET("/api/tax/{tax_year}/deductions", { params: { path: { tax_year: year } } }));
    pending = read;
    overviews.set(year, read);
    const drop = () => {
      if (overviews.get(year) === read) overviews.delete(year);
    };
    read.then(drop, drop);
  }
  return pending;
}

/** After a write: the overview is read again, and the pages listening (Eure Angaben's guide, Zu
 * prüfen's list) read their counts again. */
export function deductionsChanged(year: number): void {
  overviews.delete(year);
  window.dispatchEvent(new CustomEvent(DEDUCTIONS_CHANGED, { detail: year }));
  notifyInboxChanged();
}

/** Calls `onChange` after every write here (a page's reload). */
export function useDeductionsChanged(onChange: () => void): void {
  useEffect(() => {
    window.addEventListener(DEDUCTIONS_CHANGED, onChange);
    return () => window.removeEventListener(DEDUCTIONS_CHANGED, onChange);
  }, [onChange]);
}

function useOverview(year: number) {
  const load = useCallback(() => loadOverview(year), [year]);
  const state = useLoad(load);
  useDeductionsChanged(state.reload);
  return state;
}

/** A card's id in the hash: its year and key. */
function candidateId(card: CandidateCard): string {
  return `${card.tax_year}.${card.key}`;
}

// --- the card on Eure Angaben (frame 30) -----------------------------------------------------

/** „Absetzbares“: the open count (the guide's), one line, „›“; a tap opens the panel. */
export function AbsetzbaresCard({ year, count }: { year: number; count: number }) {
  const t = useT(messages);
  const detail = useDetail(DEDUCTIONS_PANEL);
  return (
    <Card variant="top" tone="warn" link={detail.linkProps(String(year))} className="deductions-card">
      <CardHead icon="A" more>
        {t.cardTitle}
      </CardHead>
      <span className="k-big3" data-testid="deductions-count">
        {count}
      </span>
      <p className="k-oneline">{count > 0 ? t.cardLine : t.cardLineNone}</p>
    </Card>
  );
}

// --- the host ----------------------------------------------------------------------------------

export function DeductionPanels() {
  const hash = useDetailHash();
  const year = detailIdOf(hash, DEDUCTIONS_PANEL);
  const candidate = detailIdOf(hash, CANDIDATE_PANEL);
  const aiSwitch = detailIdOf(hash, AI_SWITCH_PANEL);
  if (year && /^\d{4}$/.test(year)) {
    return (
      <div className="record-panels">
        <OverviewPanel key={hash} year={Number(year)} />
      </div>
    );
  }
  const match = candidate ? /^(\d{4})\.([0-9a-f-]{36})$/.exec(candidate) : null;
  if (match) {
    return (
      <div className="record-panels">
        <CandidatePanel key={hash} year={Number(match[1])} cardKey={match[2] ?? ""} />
      </div>
    );
  }
  if (aiSwitch) {
    return (
      <div className="record-panels">
        <AiSwitchPanel key={hash} />
      </div>
    );
  }
  return null;
}

/** The page a panel opened from directly is named in its „‹ …“ on the phone. */
function usePageName(): string | undefined {
  const path = usePathname();
  if (path.startsWith("/tax")) return "Eure Angaben";
  if (path.startsWith("/inbox")) return "Zu prüfen";
  return undefined;
}

// --- the panel „Absetzbares <year>“ (frames 31, 36) -----------------------------------------

function OverviewPanel({ year }: { year: number }) {
  const t = useT(messages);
  const back = usePageName();
  const state = useOverview(year);
  return (
    <DetailPanel title={t.panelTitle(year)} backLabel={back} onClose={closeDetail}>
      <PanelHead eyebrow={t.eyebrow} />
      {state.data ? (
        <OverviewBody overview={state.data} year={year} />
      ) : state.error ? (
        <ErrorNotice error={state.error} />
      ) : (
        <LoadingLine />
      )}
    </DetailPanel>
  );
}

function OverviewBody({ overview, year }: { overview: Overview; year: number }) {
  const t = useT(messages);
  const detail = useDetail(CANDIDATE_PANEL);
  const child = useChildLink(detail);
  const counts = overview.counts ?? {};
  const answer = OPEN_ANSWER.reduce((n, s) => n + (counts[s] ?? 0), 0);
  const ready = counts.ready ?? 0;
  const groups = overview.groups ?? [];
  const confirmed = overview.confirmed ?? [];
  const dismissed = overview.dismissed ?? [];
  return (
    <div className="k-panel-body deductions">
      <SearchBlock overview={overview} year={year} />
      <section className="k-card k-top k-tone-warn k-panel-head" aria-label={t.proposals(overview.open)}>
        <p className="k-panel-main" data-testid="deductions-open">
          {t.proposals(overview.open)}
        </p>
        {answer > 0 || ready > 0 ? (
          <span className="k-chips k-panel-chips">
            {answer > 0 ? <Chip tone="warn">{t.needAnswer(answer)}</Chip> : null}
            {ready > 0 ? <Chip tone="up">{t.ready(ready)}</Chip> : null}
          </span>
        ) : null}
        <p className="k-panel-sub">{overview.ai_private_active ? t.foundLine : t.foundLineNoAi}</p>
      </section>
      {groups.length === 0 ? <p className="k-oneline">{t.noneOpen}</p> : null}
      {groups.map((group, index) => (
        <GroupCard key={group.group} group={group.group} cards={group.cards} folded={index >= OPEN_GROUPS} link={(c) => child(candidateId(c))} />
      ))}
      {confirmed.length > 0 ? <DecidedCard title={t.taken} icon="✓" tone="up" cards={confirmed} year={year} /> : null}
      {dismissed.length > 0 ? <DecidedCard title={t.dismissed} icon="–" tone="muted" cards={dismissed} year={year} /> : null}
      {overview.unreadable > 0 ? <p className="deductions-note">{t.unreadable(overview.unreadable)}</p> : null}
    </div>
  );
}

/** „Absetzbares suchen“, or the reason the model may not look (§7). */
function SearchBlock({ overview, year }: { overview: Overview; year: number }) {
  const t = useT(messages);
  const f = useFormat();
  const ai = useDetail(AI_SWITCH_PANEL);
  const aiLink = useChildLink(ai);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  if (!overview.ai_private_active) {
    return (
      <section className="k-card k-top k-tone-warn deductions-consent" aria-label={t.consentOffTitle} data-testid="deductions-consent-off">
        <CardHead icon="!">{t.consentOffTitle}</CardHead>
        <p className="k-oneline">{t.consentOff}</p>
        <p className="deductions-note">{t.consentOffWhere}</p>
        <Buttons>
          <Button link={aiLink("1")}>{t.openSetting}</Button>
        </Buttons>
      </section>
    );
  }
  if (overview.held_back_reason === "provider_not_evaluated") {
    return (
      <section className="k-card k-top k-tone-warn deductions-consent" aria-label={t.providerTitle}>
        <CardHead icon="!">{t.providerTitle}</CardHead>
        <p className="k-oneline">{t.provider}</p>
      </section>
    );
  }
  async function search() {
    setBusy(true);
    setError(null);
    try {
      const got = await ok(api.POST("/api/tax/{tax_year}/deductions/scan", { params: { path: { tax_year: year } } }));
      setAnswer(got.queued > 0 ? t.queued(got.queued) : t.nothingQueued);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="deductions-search">
      <Button className="k-full" disabled={busy} onClick={() => void search()}>
        {busy ? t.searching : t.search}
      </Button>
      <p className="deductions-note">
        {answer ?? (overview.last_scan_at ? t.lastSearch(f.dateTime(overview.last_scan_at)) : t.neverSearched)}
      </p>
      <ErrorNotice error={error} />
    </div>
  );
}

/** A card's one line in the list (frame 31): what it waits for, or why it counts. */
function rowLine(card: CandidateCard, t: T, en: boolean): string {
  const base = (() => {
    if (card.state === "maybe_covered") return t.sameEntry;
    if (card.state === "needs_update") return t.sumChanged;
    const stated = card.state_code ? t.state(card.state_code, card.state_params ?? {}) : "";
    if (card.state === "not_deductible") return stated;
    if (card.state === "ready") {
      const label = (en ? card.label_en : card.label_de) ?? card.deduction_key;
      return t.countsAs(label);
    }
    return stated || ((en ? card.question_en : card.question_de) ?? "");
  })();
  const cap =
    card.effect_code === "deduction.cap_full"
      ? t.capFullShort
      : card.effect_code === "deduction.cap_likely_full"
        ? t.capLikelyFullShort
        : "";
  const parts: string[] = [];
  const count = card.sources?.length ?? 0;
  if (count > 1) parts.push(t.paymentsCount(count));
  if (cap) parts.push(cap);
  if (base) parts.push(base);
  return parts.join(" · ");
}

function cardTitle(card: CandidateCard, en: boolean): string {
  return card.payee_name ?? card.payee ?? (en ? card.label_en : card.label_de) ?? card.deduction_key;
}

function GroupCard({
  group,
  cards,
  folded,
  link,
}: {
  group: string;
  cards: CandidateCard[];
  folded: boolean;
  link: (card: CandidateCard) => ReturnType<Detail["linkProps"]>;
}) {
  const t = useT(messages);
  const f = useFormat();
  const en = useLocale() === "en";
  const name = t.group(group);
  const rows = cards.map((card) => (
    <TaxRow
      key={card.key}
      link={link(card)}
      letter={cardTitle(card, en).slice(0, 1).toUpperCase()}
      tone={GROUP_TONE[group]}
      title={cardTitle(card, en)}
      sub={rowLine(card, t, en)}
      figure={f.money(card.paid)}
      warn={card.state !== "ready"}
    />
  ));
  const body = (
    <TaxRows label={name}>
      {rows.slice(0, ROWS_SHOWN)}
      {rows.length > ROWS_SHOWN ? (
        <details className="k-fold">
          <summary className="k-fold-toggle">
            <span className="k-fold-o">{t.fold(rows.length)}</span>
            <span className="k-fold-c">{t.fewer}</span>
          </summary>
          {rows.slice(ROWS_SHOWN)}
        </details>
      ) : null}
    </TaxRows>
  );
  const tone = GROUP_TONE[group] ?? "cmo";
  if (folded) {
    return (
      <details className={`k-card k-top k-tone-${tone} deductions-fold`} data-group={group}>
        <summary className="k-head">
          <span className="k-title">
            <span className="k-ic" aria-hidden="true">
              {name.slice(0, 1)}
            </span>
            {name}
          </span>
          <span className="k-more">
            <span className="k-aside">{cards.length}</span>
            <span className="deductions-chev" aria-hidden="true" />
          </span>
        </summary>
        {body}
      </details>
    );
  }
  return (
    <section className={`k-card k-top k-tone-${tone}`} aria-label={name} data-group={group}>
      <CardHead icon={name.slice(0, 1)} aside={String(cards.length)}>
        {name}
      </CardHead>
      {body}
    </section>
  );
}

/** „Übernommen“ and „Nicht absetzbar“ (folded): a dismissed or linked card comes back with
 * „Zurückholen“ (POST …/reopen), and a confirmed card can be reversed in one click with
 * „Rückgängig machen“ (POST …/undo), withdrawing its created tax entry and reopening it. */
function DecidedCard({ title, icon, tone, cards, year }: { title: string; icon: string; tone: Tone; cards: CandidateCard[]; year: number }) {
  const t = useT(messages);
  const f = useFormat();
  const en = useLocale() === "en";
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  async function reopen(card: CandidateCard) {
    setBusy(card.key);
    setError(null);
    try {
      await ok(api.POST("/api/deduction-candidates/{key}/reopen", { params: { path: { key: card.key } } }));
      deductionsChanged(year);
    } catch (caught) {
      setError(caught);
      setBusy(null);
    }
  }
  async function undo(card: CandidateCard) {
    setBusy(card.key);
    setError(null);
    try {
      await ok(api.POST("/api/deduction-candidates/{key}/undo", { params: { path: { key: card.key } } }));
      deductionsChanged(year);
    } catch (caught) {
      setError(caught);
      setBusy(null);
    }
  }
  return (
    <details className={`k-card k-top k-tone-${tone} deductions-fold deductions-decided`}>
      <summary className="k-head">
        <span className="k-title">
          <span className="k-ic" aria-hidden="true">
            {icon}
          </span>
          {title}
        </span>
        <span className="k-more">
          <span className="k-aside">{cards.length}</span>
          <span className="deductions-chev" aria-hidden="true" />
        </span>
      </summary>
      <ul className="deductions-decided-rows">
        {cards.map((card) => {
          const base =
            card.state === "dismissed"
              ? t.reason(card.dismiss_reason ?? "other")
              : card.state === "linked"
                ? t.linkedSub
                : ((en ? card.label_en : card.label_de) ?? "");
          const count = card.sources?.length ?? 0;
          const sub = count > 1 ? (base ? `${t.paymentsCount(count)} · ${base}` : t.paymentsCount(count)) : base;
          const back = card.state === "dismissed" || card.state === "linked";
          return (
            <li key={card.key} className="deductions-decided-row">
              <span className="deductions-decided-n">
                <b>{cardTitle(card, en)}</b>
                <span className="k-sub">{sub}</span>
              </span>
              {back ? (
                <Button secondary disabled={busy === card.key} onClick={() => void reopen(card)}>
                  {t.reopen}
                </Button>
              ) : (
                <span className="deductions-decided-actions">
                  <b className="deductions-decided-fig">{f.money(card.paid)}</b>
                  <Button secondary disabled={busy === card.key} onClick={() => void undo(card)}>
                    {t.undo}
                  </Button>
                </span>
              )}
            </li>
          );
        })}
      </ul>
      <ErrorNotice error={error} />
    </details>
  );
}

// --- one card on top (frames 32–35) ---------------------------------------------------------

function CandidatePanel({ year, cardKey }: { year: number; cardKey: string }) {
  const t = useT(messages);
  const en = useLocale() === "en";
  const state = useOverview(year);
  const card = useMemo(() => (state.data?.groups ?? []).flatMap((g) => g.cards).find((c) => c.key === cardKey), [state.data, cardKey]);
  const title = card ? cardTitle(card, en) : t.back;
  return (
    <DetailPanel title={title} onClose={closeDetail}>
      {card ? (
        <CandidateBody key={card.key} card={card} year={year} />
      ) : state.data ? (
        <p className="k-oneline">{t.stale}</p>
      ) : state.error ? (
        <ErrorNotice error={state.error} />
      ) : (
        <LoadingLine />
      )}
    </DetailPanel>
  );
}

/** The fields this screen can show, by `needs` name; any other is a text field. */
type FieldKind = "percent" | "money" | "text" | "select";

interface FieldSpec {
  name: string;
  kind: FieldKind;
  unit?: string;
  options?: [string, string][];
}

type Lists = { owners: [string, string][]; properties: [string, string][]; children: [string, string][] };

function fieldSpec(name: string, card: CandidateCard, t: T, lists: Lists): FieldSpec {
  switch (name) {
    case "professional_share":
    case "share":
      return { name, kind: "percent", unit: "%" };
    case "labour_cost":
      return { name, kind: "money", unit: "€" };
    case "item_class":
      return { name, kind: "select", options: Object.entries(EQUIPMENT_CLASS) };
    case "insurance_type":
      return { name, kind: "select", options: INSURANCE_TYPES.map((c) => [c, t.insurance(c)]) };
    case "cost_class":
      return { name, kind: "select", options: Object.entries(PRIVATE_COST_CLASS).filter(([c]) => c !== "travel") };
    case "service_class":
      return { name, kind: "select", options: Object.entries(HOUSEHOLD_SERVICE_CLASS).filter(([c]) => c !== "minijob" || card.deduction_key === "services_minijob") };
    case "paid_to_account":
      return { name, kind: "select", options: [["true", t.yes], ["false", t.no]] };
    case "owner_id":
      return { name, kind: "select", options: lists.owners };
    case "property_id":
      return { name, kind: "select", options: lists.properties };
    case "child_id":
      return { name, kind: "select", options: lists.children };
    case "tax_year":
      return { name, kind: "select", options: [[String(card.tax_year), String(card.tax_year)]] };
    default:
      return { name, kind: "text" };
  }
}

/** The fields the form shows: `needs` without the ones answered by a button or an upload. */
const NOT_A_FIELD = new Set(["document_id", "membership_fee_deductible"]);

function valueOf(card: CandidateCard): Record<string, unknown> {
  const value = (card.proposal as Record<string, unknown> | null | undefined)?.value;
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

/** The text a field starts with: the finder's pre-fill. */
function initialText(name: string, card: CandidateCard, en: boolean): string {
  const proposal = (card.proposal ?? {}) as Record<string, unknown>;
  const value = valueOf(card);
  switch (name) {
    case "owner_id":
    case "property_id":
      return typeof proposal[name] === "string" ? (proposal[name] as string) : "";
    case "tax_year":
      return String(card.tax_year);
    case "insurance_type": {
      const items = value.items as { insurance_type?: string }[] | undefined;
      return items?.[0]?.insurance_type ?? "";
    }
    case "professional_share": {
      const share = value.professional_share as { numerator?: number; denominator?: number } | undefined;
      if (!share?.numerator || !share.denominator) return "";
      return String(Math.round((share.numerator * 100) / share.denominator));
    }
    case "share": {
      const share = value.share as { numerator?: number; denominator?: number } | undefined;
      if (!share?.numerator || !share.denominator) return "100";
      return String(Math.round((share.numerator * 100) / share.denominator));
    }
    case "labour_cost": {
      const raw = value.labour_cost;
      if (typeof raw !== "string") return "";
      return en ? raw : raw.replace(".", ",");
    }
    default: {
      const raw = value[name];
      return raw == null ? "" : String(raw);
    }
  }
}

/** A typed amount („730,00“, „730.5“) as the API's decimal string, or null. */
function moneyString(text: string): string | null {
  const plain = text.trim().replace(/\s|€/g, "");
  const normalised = /,\d{1,2}$/.test(plain) ? plain.replace(/\./g, "").replace(",", ".") : plain.replace(/,/g, "");
  return /^\d+(\.\d{1,2})?$/.test(normalised) ? normalised : null;
}

interface Typed {
  ok: boolean;
  /** The value fields, laid over the pre-fill. */
  value: Record<string, unknown>;
  owner_id?: string;
  property_id?: string;
  tax_year?: number;
  errors: Record<string, string>;
}

function typedOf(fields: FieldSpec[], texts: Record<string, string>, card: CandidateCard, t: T): Typed {
  const out: Typed = { ok: true, value: {}, errors: {} };
  const base = valueOf(card);
  for (const field of fields) {
    const text = (texts[field.name] ?? "").trim();
    if (text === "") {
      out.ok = false;
      continue;
    }
    switch (field.name) {
      case "owner_id":
        out.owner_id = text;
        break;
      case "property_id":
        out.property_id = text;
        break;
      case "tax_year":
        out.tax_year = Number(text);
        break;
      case "professional_share":
      case "share": {
        const n = /^\d{1,3}$/.test(text) ? Number(text) : NaN;
        if (!(n >= 1 && n <= 100)) {
          out.ok = false;
          out.errors[field.name] = t.notPercent;
        } else {
          out.value[field.name] = { numerator: n, denominator: 100 };
        }
        break;
      }
      case "labour_cost": {
        const money = moneyString(text);
        if (money == null) {
          out.ok = false;
          out.errors[field.name] = t.notMoney;
        } else {
          out.value.labour_cost = money;
        }
        break;
      }
      case "insurance_type": {
        const items = (base.items as Record<string, unknown>[] | undefined) ?? [];
        out.value.items = items.length > 0 ? [{ ...items[0], insurance_type: text }, ...items.slice(1)] : items;
        break;
      }
      case "paid_to_account":
        out.value.paid_to_account = text === "true";
        break;
      default:
        out.value[field.name] = text;
    }
  }
  return out;
}

function previewBody(typed: Typed, targetOverride?: "return_input" | "tax_input"): PreviewBody {
  return {
    value: typed.value as PreviewBody["value"],
    ...(typed.owner_id ? { owner_id: typed.owner_id } : {}),
    ...(typed.property_id ? { property_id: typed.property_id } : {}),
    ...(typed.tax_year ? { tax_year: typed.tax_year } : {}),
    ...(targetOverride ? { target: targetOverride } : {}),
  };
}

/** The create body „Übernehmen“ posts: the card's proposal with what was typed, or a rental
 * private_cost payload when the user switched an allow_property_target card to Anlage V. */
function createBody(
  card: CandidateCard,
  typed: Typed,
  effectiveTarget: CandidateCard["target"],
  en: boolean,
): Record<string, unknown> {
  if (effectiveTarget === "tax_input" && card.target !== "tax_input") {
    const label = (card.payee_name ?? card.payee ?? (en ? card.label_en : card.label_de) ?? card.deduction_key).slice(0, 120);
    const documentId = card.document_ids?.[0];
    return {
      property_id: typed.property_id,
      kind: "private_cost",
      tax_year: card.tax_year,
      ...(documentId ? { document_id: documentId } : {}),
      value: {
        label,
        amount: card.paid,
        cost_class: typed.value.cost_class ?? "software",
        share: typed.value.share ?? { numerator: 1, denominator: 1 },
      },
      from_candidate: card.key,
    };
  }
  const proposal = (card.proposal ?? {}) as Record<string, unknown>;
  return {
    ...proposal,
    value: { ...valueOf(card), ...typed.value },
    ...(typed.owner_id ? { owner_id: typed.owner_id } : {}),
    ...(typed.property_id ? { property_id: typed.property_id } : {}),
    ...(typed.tax_year ? { tax_year: typed.tax_year } : {}),
  };
}

function useLists(fields: readonly string[], year: number, allowProperty: boolean): Lists {
  const owners = useLoad(useCallback(() => (fields.includes("owner_id") ? ok(api.GET("/api/owners")) : Promise.resolve([])), [fields]));
  const properties = useLoad(
    useCallback(
      () => (fields.includes("property_id") || allowProperty ? ok(api.GET("/api/properties")) : Promise.resolve([])),
      [fields, allowProperty],
    ),
  );
  const children = useLoad(
    useCallback(
      () =>
        fields.includes("child_id")
          ? ok(api.GET("/api/return-inputs", { params: { query: { tax_year: year, kind: "child" } } }))
          : Promise.resolve([]),
      [fields, year],
    ),
  );
  const t = useT(messages);
  const f = useFormat();
  return {
    owners: (owners.data ?? []).map((o) => [o.id, o.full_name]),
    properties: (properties.data ?? []).map((p) => [p.id, p.label]),
    children: (children.data ?? []).map((row, index) => [
      row.id,
      t.child(index + 1, f.month(String((row.value as { born_on?: string }).born_on ?? ""))),
    ]),
  };
}

function CandidateBody({ card, year }: { card: CandidateCard; year: number }) {
  const t = useT(messages);
  const f = useFormat();
  const en = useLocale() === "en";
  const record = useRecordLink();
  const [mode, setMode] = useState<"form" | "chips">("form");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [stale, setStale] = useState(false);

  const askOnly = card.state_code === "deduction.no_rules_for_year";
  const isUpdate = card.state === "needs_update";
  const baseNames = useMemo(() => (askOnly || isUpdate ? [] : (card.needs ?? []).filter((n) => !NOT_A_FIELD.has(n))), [card.needs, askOnly, isUpdate]);
  const lists = useLists(baseNames, year, Boolean(card.allow_property_target) && !isUpdate);
  const canSwitchTarget =
    Boolean(card.allow_property_target) && lists.properties.length > 0 && card.state !== "not_deductible" && !isUpdate && !askOnly;
  const [chosenTarget, setChosenTarget] = useState<"return_input" | "tax_input">("return_input");
  const effectiveTarget: CandidateCard["target"] = canSwitchTarget ? chosenTarget : card.target;
  const switchedToProperty = effectiveTarget === "tax_input" && card.target !== "tax_input";

  const isTelecom =
    card.deduction_key === "telecom" && card.state !== "not_deductible" && !isUpdate && !askOnly;
  const [telecomMode, setTelecomMode] = useState<"flat" | "custom">(() =>
    valueOf(card).professional_share ? "custom" : "flat",
  );

  const names = useMemo(() => {
    if (askOnly || isUpdate) return [];
    if (switchedToProperty) return ["property_id", "cost_class", "share"];
    const out = [...baseNames];
    if (card.target === "tax_input" && !out.includes("share")) out.push("share");
    if (isTelecom && telecomMode === "custom" && !out.includes("professional_share")) out.push("professional_share");
    return out;
  }, [askOnly, isUpdate, switchedToProperty, baseNames, card.target, isTelecom, telecomMode]);

  const fields = names.map((n) => fieldSpec(n, card, t, lists));
  const [texts, setTexts] = useState<Record<string, string>>(() => {
    const init: Record<string, string> = {};
    for (const n of baseNames) init[n] = initialText(n, card, en);
    if (card.target === "tax_input" && !("share" in init)) init.share = initialText("share", card, en);
    if (isTelecom && !("professional_share" in init)) init.professional_share = initialText("professional_share", card, en);
    return init;
  });
  const prefilled = useMemo(() => new Set(names.filter((n) => initialText(n, card, en) !== "")), [names, card, en]);
  const typed = typedOf(fields, texts, card, t);
  if (isTelecom && telecomMode === "flat") {
    typed.value.professional_share = null;
  }

  function switchTarget(next: "return_input" | "tax_input") {
    setChosenTarget(next);
    if (next === "tax_input") {
      setTexts((old) => ({
        ...old,
        property_id: old.property_id || (lists.properties.length === 1 ? (lists.properties[0]?.[0] ?? "") : ""),
        cost_class: old.cost_class || "software",
        share: old.share || "100",
      }));
    }
  }

  // The rule's figures for what is typed (principle 1), read after a pause in typing; a ready
  // card that nobody changed shows its own.
  const [preview, setPreview] = useState<{ body: string; card: CandidateCard } | null>(null);
  const bodyKey = JSON.stringify(previewBody(typed, switchedToProperty ? "tax_input" : undefined));
  const untouched =
    !switchedToProperty &&
    !(isTelecom && telecomMode === "custom") &&
    names.every((n) => (texts[n] ?? "") === initialText(n, card, en));
  const wantsPreview = typed.ok && !(card.state === "ready" && untouched) && card.state !== "not_deductible" && !isUpdate && effectiveTarget !== "rebook";
  useEffect(() => {
    if (!wantsPreview) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      ok(
        api.POST("/api/tax/{tax_year}/deductions/{key}/preview", {
          params: { path: { tax_year: card.tax_year, key: card.key } },
          body: JSON.parse(bodyKey) as PreviewBody,
        }),
      ).then(
        (got) => {
          if (!cancelled) setPreview({ body: bodyKey, card: got });
        },
        () => undefined, // the card's own figures stay; „Übernehmen“ answers for itself
      );
    }, 450);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [bodyKey, wantsPreview, card.key, card.tax_year]);
  // Only the answer for what is typed now: an older one is never shown.
  const shown = wantsPreview && preview?.body === bodyKey ? preview.card : card;

  function done() {
    deductionsChanged(year);
    backDetail();
  }

  function failed(caught: unknown) {
    if (caught instanceof ApiError && caught.status === 409 && caught.body?.constraint === CANDIDATE_STALE) {
      setStale(true);
      deductionsChanged(year);
      return;
    }
    setError(caught);
  }

  async function takeOver() {
    setBusy(true);
    setError(null);
    try {
      const body = isUpdate
        ? ((card.proposal ?? {}) as Record<string, unknown>)
        : createBody(card, typed, effectiveTarget, en);
      const postTarget = isUpdate && card.tax_input_id != null ? "tax_input" : effectiveTarget;
      if (postTarget === "tax_input") {
        const property = String(body.property_id ?? "");
        await ok(
          api.POST("/api/properties/{property_id}/tax-inputs", {
            params: { path: { property_id: property } },
            body: body as unknown as TaxInputCreate,
          }),
        );
      } else {
        await ok(api.POST("/api/return-inputs", { body: body as unknown as ReturnInputCreate }));
      }
      done();
    } catch (caught) {
      failed(caught);
      setBusy(false);
    }
  }

  async function dismiss(reason: DismissReason) {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/deduction-candidates/{key}/dismiss", { params: { path: { key: card.key } }, body: { reason } }));
      done();
    } catch (caught) {
      failed(caught);
      setBusy(false);
    }
  }

  async function link() {
    const fact = card.maybe_covered_by?.[0];
    if (!fact) return;
    setBusy(true);
    setError(null);
    try {
      const body = card.target === "tax_input" ? { tax_input_id: fact } : { return_input_id: fact };
      await ok(api.POST("/api/deduction-candidates/{key}/link", { params: { path: { key: card.key } }, body }));
      done();
    } catch (caught) {
      failed(caught);
      setBusy(false);
    }
  }

  const sources = card.sources ?? [];
  const source = sources[0];
  const documentId = card.document_ids?.[0];
  const view =
    sources.length === 1 && source?.transaction_id ? (
      <Button secondary className="k-full" link={record(PAYMENT, source.transaction_id, card.payee_name ?? card.payee ?? undefined)}>
        {t.viewPayment}
      </Button>
    ) : sources.length === 0 && documentId ? (
      <Button secondary className="k-full" link={record(DOCUMENT, documentId, card.payee_name ?? card.payee ?? undefined)}>
        {t.viewDocument}
      </Button>
    ) : null;

  const groupName = t.group(card.group);
  const statement = isStatement(card);
  const question = card.state_code ? t.state(card.state_code, card.state_params ?? {}) : "";
  const kindQuestion = (en ? card.question_en : card.question_de) ?? "";
  const headLine = card.state === "maybe_covered" ? kindQuestion : question || kindQuestion;

  if (stale) {
    return (
      <div className="k-panel-body deductions">
        <PanelHead eyebrow={t.groupEyebrow(groupName)} />
        <p className="k-oneline">{t.stale}</p>
      </div>
    );
  }

  if (mode === "chips") {
    return (
      <div className="k-panel-body deductions">
        <PanelHead
          eyebrow={t.groupEyebrow(groupName)}
          number={f.money(card.paid)}
          tone="warn"
          chips={<HeadChips card={card} />}
          sub={[card.payee_name ?? card.payee, (en ? card.label_en : card.label_de) ?? ""].filter(Boolean).join(" · ")}
        />
        <section className="k-card deductions-chips-card" aria-label={t.whyNot}>
          <p className="deductions-q">{t.whyNot}</p>
          <div className="deductions-chips" role="group" aria-label={t.whyNot}>
            {REASONS.map((r) => (
              <button key={r} type="button" className="deductions-chip" disabled={busy} onClick={() => void dismiss(r)}>
                {t.reason(r)}
              </button>
            ))}
          </div>
          <p className="deductions-note">{t.chipsNote}</p>
        </section>
        <ErrorNotice error={error} />
      </div>
    );
  }

  const membership = card.state_code === "deduction.membership_fee";
  const receiptMissing = (card.missing ?? []).includes("document_id");
  const canTake =
    !askOnly &&
    effectiveTarget !== "rebook" &&
    card.state !== "not_deductible" &&
    !receiptMissing &&
    typed.ok &&
    (switchedToProperty || card.proposal != null);
  const statementNumber = statement && shown.state === "ready" && shown.amount != null;
  const customTelecomPct =
    isTelecom && telecomMode === "custom" && /^\d{1,3}$/.test((texts.professional_share ?? "").trim())
      ? Number((texts.professional_share ?? "").trim())
      : 0;
  const showFormCard = fields.length > 0 || receiptMissing || canSwitchTarget || isTelecom;

  return (
    <div className="k-panel-body deductions">
      <PanelHead
        eyebrow={t.groupEyebrow(groupName)}
        number={statementNumber ? f.money(shown.amount) : f.money(card.paid)}
        tone={statementNumber ? "up" : "warn"}
        chips={
          statementNumber ? (
            <>
              <Chip tone="up">{t.credit}</Chip>
              <Chip nb>{t.estimated}</Chip>
            </>
          ) : (
            <HeadChips card={card} />
          )
        }
        sub={
          statementNumber && shown.room_left?.rate != null && typed.value.labour_cost
            ? t.creditLine(f.percent(String(shown.room_left.rate)), f.money(String(typed.value.labour_cost)))
            : headLine || undefined
        }
      />
      {statement ? <StatementPositions card={card} counted /> : null}
      {card.state === "maybe_covered" ? <SameEntry card={card} /> : null}
      {showFormCard ? (
        <section className="k-card deductions-form" aria-label={cardTitle(card, en)}>
          {statement ? (
            <CardHead>{t.state("deduction.labour_to_confirm", {})}</CardHead>
          ) : (
            <CardHead>{[card.payee_name ?? card.payee, (en ? card.label_en : card.label_de) ?? ""].filter(Boolean).join(" · ")}</CardHead>
          )}
          {canSwitchTarget ? (
            <div className="deductions-choice" role="radiogroup" aria-label={t.targetLabel}>
              <span className="deductions-field-label">{t.targetLabel}</span>
              <div className="deductions-seg">
                <button
                  type="button"
                  role="radio"
                  aria-checked={effectiveTarget === "return_input"}
                  className={effectiveTarget === "return_input" ? "deductions-seg-btn is-active" : "deductions-seg-btn"}
                  onClick={() => switchTarget("return_input")}
                >
                  {t.targetWork}
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={effectiveTarget === "tax_input"}
                  className={effectiveTarget === "tax_input" ? "deductions-seg-btn is-active" : "deductions-seg-btn"}
                  onClick={() => switchTarget("tax_input")}
                >
                  {t.targetProperty}
                </button>
              </div>
            </div>
          ) : null}
          {isTelecom ? (
            <div className="deductions-choice" role="radiogroup" aria-label={t.telecomModeLabel}>
              <span className="deductions-field-label">{t.telecomModeLabel}</span>
              <div className="deductions-seg deductions-seg-col">
                <button
                  type="button"
                  role="radio"
                  aria-checked={telecomMode === "flat"}
                  className={telecomMode === "flat" ? "deductions-seg-btn is-active" : "deductions-seg-btn"}
                  onClick={() => setTelecomMode("flat")}
                >
                  {t.telecomFlat}
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={telecomMode === "custom"}
                  className={telecomMode === "custom" ? "deductions-seg-btn is-active" : "deductions-seg-btn"}
                  onClick={() => setTelecomMode("custom")}
                >
                  {t.telecomCustom}
                </button>
              </div>
            </div>
          ) : null}
          {fields.map((field) => (
            <FieldRow
              key={field.name}
              field={field}
              card={card}
              text={texts[field.name] ?? ""}
              prefilled={prefilled.has(field.name)}
              error={typed.errors[field.name]}
              onChange={(text) => setTexts((old) => ({ ...old, [field.name]: text }))}
            />
          ))}
          {customTelecomPct > 20 ? <p className="deductions-note">{t.telecomProofNote}</p> : null}
          {card.state_code === "deduction.year_unknown" ? <p className="deductions-note">{t.otherYear}</p> : null}
          {statement && fields.some((x) => x.name === "labour_cost") ? <p className="deductions-note">{t.labourNote}</p> : null}
          {receiptMissing ? <ReadUpload label={t.receiptUpload} onUploaded={() => deductionsChanged(year)} /> : null}
          {!statement && shown.state === "ready" && shown.amount != null ? (
            <AmountCalc card={card} shown={shown} target={effectiveTarget} />
          ) : null}
        </section>
      ) : !statement && shown.state === "ready" && shown.amount != null ? (
        <section className="k-card deductions-form">
          <AmountCalc card={card} shown={shown} target={effectiveTarget} />
        </section>
      ) : null}
      {statement ? <StatementPositions card={card} counted={false} /> : null}
      <Figures card={shown} waiting={fields.length > 0 && shown.state !== "ready" && card.state !== "not_deductible"} />
      <div className="deductions-buttons">
        {membership ? (
          <>
            <Button className="k-full" disabled={busy || !typed.ok} onClick={() => void takeOver()}>
              {t.yes}
            </Button>
            <Button secondary className="k-full" disabled={busy} onClick={() => void dismiss("other")}>
              {t.no}
            </Button>
          </>
        ) : card.state === "maybe_covered" ? (
          <>
            <Button className="k-full" disabled={busy || !card.maybe_covered_by?.length} onClick={() => void link()}>
              {t.yesSame}
            </Button>
            <Button secondary className="k-full" disabled={busy || !canTake} onClick={() => void takeOver()}>
              {t.noExtra}
            </Button>
          </>
        ) : card.state === "needs_update" ? (
          <Button className="k-full" disabled={busy || card.proposal == null} onClick={() => void takeOver()}>
            {t.update}
          </Button>
        ) : canTake || (card.target !== "rebook" && card.state !== "not_deductible" && !askOnly) ? (
          <Button className="k-full" disabled={busy || !canTake} onClick={() => void takeOver()}>
            {t.takeOver}
          </Button>
        ) : null}
        {/* Frame 34: „Ja, schon drin“ already answers it; no third way out. */}
        {!membership && card.state !== "needs_update" && card.state !== "maybe_covered" ? (
          <Button secondary className="k-full" disabled={busy} onClick={() => setMode("chips")}>
            {t.notDeductible}
          </Button>
        ) : null}
        {view}
      </div>
      <IncludedPayments card={card} />
      <ErrorNotice error={error} />
    </div>
  );
}

/** An own-home statement's class (frame 35): its positions and the class's labour. */
function isStatement(card: CandidateCard): boolean {
  return (card.reason as { code?: string } | undefined)?.code === "deduction.own_home_statement";
}

function HeadChips({ card }: { card: CandidateCard }) {
  const t = useT(messages);
  const f = useFormat();
  const sources = card.sources ?? [];
  const source = sources[0];
  if (source) {
    return (
      <>
        <Chip nb>{f.date(source.booking_date)}</Chip>
        {source.account_label ? <Chip nb>{source.account_label}</Chip> : null}
        {sources.length > 1 ? <Chip nb>{t.paymentsCount(sources.length)}</Chip> : null}
      </>
    );
  }
  return card.document_ids?.length ? <Chip nb>{t.document}</Chip> : null;
}

function IncludedPayments({ card }: { card: CandidateCard }) {
  const t = useT(messages);
  const f = useFormat();
  const record = useRecordLink();
  const sources = card.sources ?? [];
  if (sources.length <= 1) return null;
  return (
    <details className="k-card deductions-fold deductions-sources" open data-testid="deductions-sources">
      <summary className="k-head">
        <span className="k-title">{t.includedPayments}</span>
        <span className="k-more">
          <span className="k-aside">{sources.length}</span>
          <span className="deductions-chev" aria-hidden="true" />
        </span>
      </summary>
      <TaxRows label={t.includedPayments}>
        {sources.map((s) => (
          <TaxRow
            key={s.allocation_id}
            link={s.transaction_id ? record(PAYMENT, s.transaction_id, s.payee_name ?? s.payee ?? card.payee_name ?? card.payee ?? undefined) : undefined}
            plain={!s.transaction_id}
            title={f.date(s.booking_date)}
            sub={[s.account_label, s.payee_name ?? s.payee, differsFromBank(s.payee_name, s.payee) ? s.payee : null].filter(Boolean).join(" · ") || undefined}
            figure={f.money(s.amount)}
          />
        ))}
      </TaxRows>
    </details>
  );
}

function StatementPositions({ card, counted }: { card: CandidateCard; counted: boolean }) {
  const t = useT(messages);
  const f = useFormat();
  const items = counted
    ? ((valueOf(card).items as { label?: string; amount?: string }[] | undefined) ?? []).map((i) => ({ label: i.label ?? "", amount: i.amount ?? null }))
    : (card.never_items ?? []).map((i) => ({ label: i.label, amount: i.amount }));
  if (items.length === 0) return null;
  const sub = counted ? (card.state_code === "deduction.labour_to_confirm" ? t.labourToConfirm : undefined) : t.notLabour;
  return (
    <section className="k-card deductions-positions" aria-label={counted ? t.counts : t.neverCounts}>
      <CardHead aside={String(items.length)}>{counted ? t.counts : t.neverCounts}</CardHead>
      <ul>
        {items.map((item, index) => (
          <li key={`${item.label}-${index}`}>
            <span>
              <b>{item.label}</b>
              {sub ? <span className="k-sub">{sub}</span> : null}
            </span>
            <b className="deductions-fig">{f.money(item.amount)}</b>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** „Ist das derselbe Eintrag?“ (frame 34): the typed sum the card may be part of. */
function SameEntry({ card }: { card: CandidateCard }) {
  const t = useT(messages);
  const f = useFormat();
  const typed = card.state_params?.typed;
  return (
    <>
      {typed ? (
        <section className="k-card k-top k-tone-cmo" aria-label={t.typed}>
          <CardHead icon="E" aside={f.money(typed)}>
            {t.typed}
          </CardHead>
          <p className="k-oneline">{t.typedLine}</p>
        </section>
      ) : null}
      <section className="k-card k-top k-tone-warn" aria-label={t.sameEntry} data-testid="deductions-same-entry">
        <CardHead icon="?">{t.sameEntry}</CardHead>
        <p className="k-oneline">{typed ? t.sameQuestion(f.money(typed)) : t.sameQuestionPlain}</p>
        {card.deduction_key === "other_insurance" ? <p className="deductions-note">{t.sameNote}</p> : null}
      </section>
    </>
  );
}

/** The room left and the effect (frame 32), as the server computed them. */
/** What the rule took (frame 32): what was paid, the work share when the value has one, then
 * the server's amount (the rule's, which may differ from paid × share: the line's own figure
 * is never computed here). */
function AmountCalc({ card, shown, target }: { card: CandidateCard; shown: CandidateCard; target: CandidateCard["target"] }) {
  const t = useT(messages);
  const f = useFormat();
  const en = useLocale() === "en";
  const val = valueOf(shown);
  const shareField = target === "tax_input" ? "share" : "professional_share";
  const share = val[shareField] as { numerator?: number; denominator?: number } | undefined;
  const pct = share?.numerator != null && share.denominator ? f.decimal(String(Math.round((share.numerator * 10000) / share.denominator) / 100), 0) : null;
  const label = (en ? shown.label_en : shown.label_de) ?? shown.deduction_key;
  return (
    <Calc
      lines={[
        { op: "" as const, label: t.paidOn, value: f.money(card.paid) },
        ...(pct != null ? [{ op: "" as const, label: t.field(shareField), value: `${pct} %` }] : []),
        { op: "=", label, value: f.money(shown.amount) },
      ]}
    />
  );
}

function Figures({ card, waiting }: { card: CandidateCard; waiting: boolean }) {
  const t = useT(messages);
  const f = useFormat();
  const isCapWarn = card.effect_code === "deduction.cap_full" || card.effect_code === "deduction.cap_likely_full";
  const isCar = (card.reason as { params?: { category?: string } } | undefined)?.params?.category === "hh_ins_car";
  if (card.state !== "ready" && !isCapWarn) {
    return waiting ? <p className="deductions-note">{t.effectWaits}</p> : null;
  }
  const room = card.room_left;
  const effect = card.effect;
  const params = card.effect_params ?? {};
  const capNote = isCar ? t.carInsuranceNote : undefined;
  return (
    <>
      {room && card.effect_code !== "deduction.cap_likely_full" ? <RoomCard room={room} /> : null}
      {card.effect_code === "deduction.below_allowance" ? (
        <EffectCard line={t.belowAllowance(f.money(params.allowance ?? null), f.money(params.itemised ?? null))} />
      ) : card.effect_code === "deduction.cap_full" ? (
        <EffectCard tone="warn" line={t.capFull} note={capNote} />
      ) : card.effect_code === "deduction.cap_likely_full" ? (
        <EffectCard tone="warn" line={t.capLikelyFull} note={capNote} />
      ) : effect != null ? (
        <EffectCard
          figure={`≈ ${f.money(effect.replace(/^-/, ""))}`}
          line={Number(effect) > 0 ? t.effectLine(f.money(effect)) : Number(effect) < 0 ? t.effectUp(f.money(effect.replace(/^-/, ""))) : t.effectNone}
        />
      ) : null}
    </>
  );
}

function RoomCard({ room }: { room: RoomLeft }) {
  const t = useT(messages);
  const f = useFormat();
  const rate = room.rate != null ? f.percent(String(room.rate)) : "";
  const line =
    room.unit === "credit"
      ? t.roomCredit(rate, f.money(room.cap), f.money(room.left))
      : room.unit === "monthly"
        ? t.roomMonthly(rate, f.money(room.cap), f.money(room.left))
        : t.roomDeduction(f.money(room.cap), f.money(room.left));
  return (
    <section className="k-card k-top k-tone-warn" aria-label={t.room} data-testid="deductions-room">
      <CardHead icon="G" aside={<b>{f.money(room.left)}</b>}>
        {t.room}
      </CardHead>
      <p className="k-oneline">{line}</p>
    </section>
  );
}

/** The server's effect; with an effect code (below the allowance, the cap full) it sends no
 * figure, so none is shown, only its sentence. */
function EffectCard({ figure, line, note, tone = "up" }: { figure?: string; line: string; note?: string; tone?: Tone }) {
  const t = useT(messages);
  return (
    <section className={`k-card k-top k-tone-${tone}`} aria-label={t.effect} data-testid="deductions-effect">
      <CardHead icon="W" aside={figure ? <b>{figure}</b> : undefined}>
        {t.effect}
      </CardHead>
      <p className="k-oneline">{line}</p>
      {note ? <p className="deductions-note">{note}</p> : null}
    </section>
  );
}

function FieldRow({
  field,
  card,
  text,
  prefilled,
  error,
  onChange,
}: {
  field: FieldSpec;
  card: CandidateCard;
  text: string;
  prefilled: boolean;
  error?: string;
  onChange: (text: string) => void;
}) {
  const t = useT(messages);
  const id = `deduction-${card.key}-${field.name}`;
  return (
    <div className="deductions-field">
      <div className="deductions-field-label">
        <label htmlFor={id}>{t.field(field.name)}</label>
        {prefilled ? <Chip nb>{t.prefilled}</Chip> : null}
      </div>
      {field.kind === "select" ? (
        <select id={id} value={text} onChange={(event) => onChange(event.target.value)} aria-invalid={error ? "true" : undefined}>
          {text === "" ? <option value="">{t.pleaseChoose}</option> : null}
          {(field.options ?? []).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      ) : (
        <div className="deductions-input">
          <input
            id={id}
            type="text"
            inputMode={field.kind === "text" ? "text" : "decimal"}
            value={text}
            onChange={(event) => onChange(event.target.value)}
            aria-invalid={error ? "true" : undefined}
          />
          {field.unit ? <span aria-hidden="true">{field.unit}</span> : null}
        </div>
      )}
      {error ? <span className="k-sub k-error">{error}</span> : null}
    </div>
  );
}

// --- the AI switch on top (frame 36's „Einstellung öffnen“) ---------------------------------

function AiSwitchPanel() {
  const t = useT(messages);
  const settings = useLoad(useCallback(() => ok(api.GET("/api/workspace/settings")), []));
  const members = useLoad(useCallback(() => ok(api.GET("/api/auth/members")), []));
  const reload = settings.reload;
  return (
    <DetailPanel title={t.aiSwitchTitle} onClose={closeDetail}>
      <AiSettings
        settings={settings}
        members={members}
        onChanged={() => {
          reload();
          // The panel underneath reads its consent state again when it comes back.
          overviews.clear();
          window.dispatchEvent(new CustomEvent(DEDUCTIONS_CHANGED));
        }}
      />
    </DetailPanel>
  );
}

/** The guide's point `deduction.candidates_open` (one per group): its title and the link that
 * opens the panel on top. */
export function useDeductionPoint(): (group: string, count: number) => { title: string; text: string } {
  const t = useT(messages);
  return (group, count) => ({ title: t.pointTitle(t.group(group), count), text: t.pointText });
}

export function DeductionsOpenLink({ year, children }: { year: number; children: ReactNode }) {
  const detail = useDetail(DEDUCTIONS_PANEL);
  const link = useChildLink(detail)(String(year));
  return (
    <a {...link} className="k-btn">
      {children}
    </a>
  );
}
