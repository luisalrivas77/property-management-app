"use client";

// „Zur Wohnung“ (phase 10 §7.38, D522; mockup 35d frames 1, 2, 5): the flat's areas as rows on
// its card in the list and in the flat's panel. Each row is its area's name and its one number
// or line; a row opens its area as a side panel (`#d-area-<id>.<area>`), „Darlehen“ goes to the
// loan's own page. Darlehen, Kauf & Nebenkosten, Steuer-Checkliste and Einheiten are shown, the
// other areas behind „Alle N Bereiche ▾“; the lines of the folded rows that need their own read
// (Nebenkostenpauschalen, Dokumente, Verlauf, Protokoll) are asked when the fold opens, never
// before (`onOpen`). A row that needs something (a document missing, a Pauschale that can rise or
// waits for its share) wears the warning edge. Every figure is a served one: the card read
// (D535), the purchase summary, the checklist, the flat-rate check; only rows are counted here.
import Link from "next/link";
import { Fragment, type ReactNode, useState } from "react";

import type {
  DocumentChecklist,
  Event,
  FlatRateCheck,
  Loan,
  Owner,
  Property,
  PropertyCardFigures,
  PropertyOwnership,
  PurchaseSummary,
  RelatedDocument,
  Tenancy,
  Tenant,
  TimelineEntry,
  Unit,
} from "@/api/schemas";
import { useChildLink, useDetail, type DetailLinkProps } from "@/components/DetailPanel";
import { documentLabel } from "@/components/documents";
import { blockingGroups } from "@/components/flatRate";
import { formatSharePercent } from "@/components/format";
import { CardHead } from "@/components/kit";
import { EVENT_TYPE } from "@/components/labels";
import { requirementGuide } from "@/components/todos";
import { useFormat, useT } from "@/i18n";
import { properties as listText } from "@/i18n/properties";
import { propertyAreas } from "@/i18n/propertyAreas";

import { type AreaKey, areaId } from "./propertyAreas";

import "./propertyAreas.css";

/** What the list loaded for one flat (the card read, D535, and the context reads). */
export interface Flat {
  property: Property;
  units: Unit[];
  loans: Loan[];
  tenancies: Tenancy[];
  tenants: Tenant[];
  card: PropertyCardFigures;
  ownership: PropertyOwnership | null;
}

/** The reads the visible rows need beyond the list's own (loaded after the cards). */
export interface FlatExtras {
  purchase: PurchaseSummary | null;
  checklist: DocumentChecklist | null;
}

/** The reads of the folded rows, asked when the fold opens. */
export interface FlatFolded {
  flatRate: FlatRateCheck | null;
  documents: RelatedDocument[] | null;
  history: TimelineEntry[] | null;
  events: Event[] | null;
}

/** How many checklist items are missing (due and not there), and the first one's title. */
export function checklistMissing(checklist: DocumentChecklist): { missing: DocumentChecklist["items"]; present: number } {
  const missing = checklist.items.filter((item) => item.status === "missing");
  const present = checklist.items.filter((item) => item.status === "present").length;
  return { missing, present };
}

/** A Pauschale that waits for something: one to raise or lower, or a plan's share unknown. */
export function openFlatRates(check: FlatRateCheck): number {
  const verdicts = (check.tenancies ?? []).filter((t) => t.verdict === "raise" || t.verdict === "lower").length;
  return verdicts + blockingGroups(check).length;
}

/** The letter square before a row's or a card's title (the mockup's „D“, „K“, …). */
export function Letter({ children, tone }: { children: ReactNode; tone?: string }) {
  return (
    <span className={`k-ic pa-letter${tone ? ` pa-${tone}` : ""}`} aria-hidden="true">
      {children}
    </span>
  );
}

/** One row: a letter, the area's name, its line; „›“. A route or a panel's link props. */
export function AreaRow({
  link,
  letter,
  tone,
  title,
  line,
  figure,
  warn,
}: {
  link: { href: string } & Partial<DetailLinkProps>;
  letter: string;
  tone?: string;
  title: ReactNode;
  line?: ReactNode;
  figure?: ReactNode;
  warn?: boolean;
}) {
  const body = (
    <>
      <span className="k-label">
        <Letter tone={tone}>{letter}</Letter>
        <span>
          {title}
          {line ? <span className="k-sub">{line}</span> : null}
        </span>
      </span>
      <span className="k-fig">{figure}</span>
      <span className="k-more" aria-hidden="true">
        ›
      </span>
    </>
  );
  const className = `k-row pa-row${warn ? " pa-warn" : ""}`;
  const { href, ...rest } = link;
  return href.startsWith("#") ? (
    <a href={href} {...rest} className={className}>
      {body}
    </a>
  ) : (
    <Link href={href} {...rest} className={className}>
      {body}
    </Link>
  );
}

interface Row {
  key: string;
  node: ReactNode;
}

/** „Zur Wohnung“: the four shown rows and the rest behind the fold. `child`: the rows sit in a
 * panel (the flat's), so an area opens on top of it. */
export function ZurWohnung({
  flat,
  owners,
  extras,
  folded,
  onOpen,
  child = false,
}: {
  flat: Flat;
  owners: Owner[];
  extras: FlatExtras | undefined;
  folded: FlatFolded | undefined;
  onOpen: () => void;
  child?: boolean;
}) {
  const t = useT(propertyAreas);
  const l = useT(listText);
  const f = useFormat();
  const detail = useDetail("area");
  const childLink = useChildLink(detail);
  const [open, setOpen] = useState(false);
  const { property, card } = flat;
  const link = (area: AreaKey) => (child ? childLink(areaId(property.id, area)) : detail.linkProps(areaId(property.id, area)));
  const bold = (text: string) => <b>{text}</b>;

  const loanRows: Row[] =
    card.loans.length === 0
      ? [
          {
            key: "loan-new",
            node: <AreaRow link={{ href: `/loans/new?property=${property.id}` }} letter="D" tone="d" title={t.loanNone} line={t.loanNoneLine} />,
          },
        ]
      : card.loans.map((loan) => ({
          key: `loan-${loan.loan_id}`,
          node: (
            <AreaRow
              link={{ href: `/loans/${loan.loan_id}` }}
              letter="D"
              tone="d"
              title={card.loans.length > 1 ? `${t.loan} · ${loan.lender}` : t.loan}
              line={
                loan.balance_today === null ? (
                  t.loanNotPaidOut
                ) : (
                  <>
                    {bold(f.money(loan.balance_today))}
                    {t.loanRest(loan.fixed_until ? loan.fixed_until.slice(0, 4) : null)}
                  </>
                )
              }
            />
          ),
        }));

  const purchase = extras?.purchase;
  const kaufLine =
    property.purchase_price === null || property.purchase_price === undefined ? (
      "–"
    ) : (
      <>
        {bold(f.money(property.purchase_price))}
        {purchase && purchase.acquisition_cost_count > 0 ? ` · ${t.plusCostsChip(f.money(purchase.acquisition_costs_total))}` : ""}
      </>
    );

  const checklist = extras?.checklist;
  const missing = checklist ? checklistMissing(checklist).missing : [];
  const first = missing[0];
  const checklistLine = !checklist ? (
    t.loading
  ) : first ? (
    <>
      {bold(t.checklistMain(missing.length))} · <span className="pa-warn-text">{requirementGuide(first.code).title(first, checklist.tax_year)}</span>
    </>
  ) : checklist.items.length === 0 ? (
    t.checklistNone(checklist.tax_year)
  ) : (
    t.checklistAllThere(checklist.tax_year)
  );

  const shown = flat.card.tenancies;
  const rented = shown.filter((entry) => !entry.upcoming).length;
  const unitsLine = (
    <>
      {bold(String(flat.units.length))}
      {t.unitsRest(rented, flat.units.length - rented)}
    </>
  );

  const ownerName = new Map(owners.map((owner) => [owner.id, owner.full_name]));
  const shares = flat.ownership?.shares ?? [];
  const sharesLine =
    shares.length === 0 ? (
      t.sharesNone
    ) : (
      <>
        {bold(String(shares.length))} · {shares.map((s) => `${ownerName.get(s.owner_id) ?? "–"} ${formatSharePercent(s.share)}`).join(" · ")}
      </>
    );

  const running = shown.filter((entry) => !entry.upcoming);
  const unitLabel = new Map(flat.units.map((unit) => [unit.id, unit.label]));
  const tenanciesLine =
    running.length === 0 ? (
      t.tenanciesLine(0, "")
    ) : (
      <>
        {bold(String(running.length))} · {t.and(running.map((entry) => unitLabel.get(entry.unit_id) ?? "–"))}
      </>
    );

  const flatRate = folded?.flatRate;
  const openRates = flatRate ? openFlatRates(flatRate) : 0;
  const pauschalenLine =
    folded === undefined ? (
      t.loading
    ) : !flatRate ? (
      "–" // the read failed: nothing is known, so no claim that none is agreed
    ) : (flatRate.tenancies ?? []).length === 0 ? (
      t.pauschalenNone
    ) : (
      <>
        {bold(f.money(flatRate.pauschalen_total))}
        {t.pauschalenRest(openRates)}
      </>
    );

  const documents = folded?.documents;
  const latestDocument = documents?.length
    ? [...documents].sort((a, b) => (a.document.received_at < b.document.received_at ? 1 : -1))[0]
    : undefined;
  const documentsLine = !documents ? (
    t.loading
  ) : (
    <>
      {bold(String(documents.length))}
      {latestDocument ? ` · ${t.latest(documentLabel(latestDocument.document))}` : ""}
    </>
  );

  const history = folded?.history;
  const latestEntry = history?.length ? [...history].sort((a, b) => (a.effective_date < b.effective_date ? 1 : -1))[0] : undefined;
  const historyLine = !history ? (
    t.loading
  ) : (
    <>
      {bold(String(history.length))}
      {latestEntry ? ` · ${t.latest(`${EVENT_TYPE[latestEntry.type]} · ${f.date(latestEntry.effective_date)}`)}` : ""}
    </>
  );

  const events = folded?.events;
  const auditLine = !events ? (
    t.loading
  ) : (
    <>
      {bold(String(events.length))}
      {t.auditRest}
    </>
  );

  const rows: Row[] = [
    ...loanRows,
    { key: "kauf", node: <AreaRow link={link("kauf")} letter="K" tone="k" title={t.kauf} line={kaufLine} /> },
    {
      key: "checkliste",
      node: <AreaRow link={link("checkliste")} letter="S" tone="s" title={t.checkliste} line={checklistLine} warn={missing.length > 0} />,
    },
    { key: "einheiten", node: <AreaRow link={link("einheiten")} letter="E" tone="e" title={t.einheiten} line={unitsLine} /> },
  ];
  const more: Row[] = [
    {
      key: "stammdaten",
      node: (
        <AreaRow
          link={link("stammdaten")}
          letter="S"
          tone="st"
          title={t.stammdaten}
          line={t.stammLine(f.area(property.living_area_m2), l.kind(property.kind), property.build_year)}
        />
      ),
    },
    { key: "anteile", node: <AreaRow link={link("anteile")} letter="E" tone="o" title={t.anteile} line={sharesLine} /> },
    { key: "mietverhaeltnisse", node: <AreaRow link={link("mietverhaeltnisse")} letter="M" tone="m" title={t.mietverhaeltnisse} line={tenanciesLine} /> },
    {
      key: "pauschalen",
      node: <AreaRow link={link("pauschalen")} letter="N" tone="n" title={t.pauschalen} line={pauschalenLine} warn={openRates > 0} />,
    },
    { key: "dokumente", node: <AreaRow link={link("dokumente")} letter="D" tone="doc" title={t.dokumente} line={documentsLine} /> },
    { key: "verlauf", node: <AreaRow link={link("verlauf")} letter="V" tone="v" title={t.verlauf} line={historyLine} /> },
    { key: "protokoll", node: <AreaRow link={link("protokoll")} letter="P" tone="p" title={t.protokoll} line={auditLine} /> },
  ];
  const total = rows.length + more.length;

  return (
    <section className="k-card k-top k-tone-kb pa-zur" aria-label={t.zurWohnung}>
      <CardHead icon="Z">{t.zurWohnung}</CardHead>
      <div className="k-rows" role="list" aria-label={t.zurWohnung}>
        {rows.map((row) => (
          <Fragment key={row.key}>{row.node}</Fragment>
        ))}
      </div>
      <details
        className="k-fold pa-fold"
        onToggle={(event) => {
          const isOpen = (event.currentTarget as HTMLDetailsElement).open;
          setOpen(isOpen);
          if (isOpen) onOpen();
        }}
      >
        <summary className="k-fold-toggle">
          <span className="k-fold-o">{t.allAreas(total)}</span>
          <span className="k-fold-c">{t.fewer}</span>
        </summary>
        {open ? (
          <div className="k-rows">
            {more.map((row) => (
              <Fragment key={row.key}>{row.node}</Fragment>
            ))}
          </div>
        ) : null}
      </details>
    </section>
  );
}
