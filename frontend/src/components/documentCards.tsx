"use client";

// Dokumente as cards (phase 10 §7.37, mockup 35c frames 1, 2, 17, D1): the main card with what
// the list holds, and one card per section with its documents newest first. The rows, the order,
// the fold and the counts are the rules of documentRows.ts over the one list answer; nothing is
// requested per row. A section card folds (▾ / ▴ in its head) and remembers it in this browser;
// a long card shows four rows and every flagged one, the rest under „Alle N Dokumente ▾“.
// The classes are Zu prüfen's (`inbox-section`, `zp-section`, `zp-row`, inbox.css) with the
// stylesheet of Dokumente (documents.css) beside them.
import { useEffect, useId, useMemo, useState, type ReactNode } from "react";

import type { components } from "@/api/types";
import { useFormat, useLocale, useT, type Formatter, type Locale, type Translation } from "@/i18n";
import { DOCUMENT_SUBTYPE_EN, DOCUMENT_TYPE_EN, documents as messages } from "@/i18n/documents";

import { documentLabel } from "./documents";
import { type DetailLinkProps } from "./DetailPanel";
import { Chip, MainCard, type Tone } from "./kit";
import { toneClass } from "./kit/tone";
import { DOCUMENT_SUBTYPE, DOCUMENT_TYPE } from "./labels";
import { ZpIcon } from "./zuPruefenIcons";
import { newestFirst, rowDay, shownRows, startsOpen, stateCounts, stateOf, type RowState } from "./documentRows";

import "@/app/(app)/inbox/inbox.css";
import "@/app/(app)/documents/documents.css";

export type ListItem = components["schemas"]["DocumentListItem"];
export type Section = components["schemas"]["DocumentSection"];
type T = Translation<(typeof messages)["de"]>;

/** The sections in D282's order, each with its German URL word and its colour (mockup 35c). */
export const SECTIONS: { section: Section; slug: string; label: (t: T) => string; tone: Tone }[] = [
  { section: "property", slug: "immobilie", label: (t) => t.property, tone: "cs" },
  { section: "tax", slug: "steuern", label: (t) => t.tax, tone: "cn" },
  { section: "accounts", slug: "konten", label: (t) => t.accounts, tone: "ckl" },
  { section: "investments", slug: "anlagen", label: (t) => t.investments, tone: "cmo" },
  { section: "other", slug: "sonstiges", label: (t) => t.other, tone: "cre" },
];

export function sectionLabel(section: Section, t: T): string {
  return SECTIONS.find((s) => s.section === section)?.label(t) ?? t.other;
}

/** „Vertrag · Mietvertrag · 12.10.2026“, the kind in the screen's language, ending in the day the
 * row shows (D504); an untyped document says „nicht typisiert“ and no day. */
export function kindText(document: ListItem, locale: Locale, f: Formatter, t: T): string {
  const typing = document.typing;
  if (!typing) return t.untyped;
  const parts = [locale === "en" ? DOCUMENT_TYPE_EN[typing.type] : DOCUMENT_TYPE[typing.type]];
  if (typing.subtype) parts.push(locale === "en" ? DOCUMENT_SUBTYPE_EN[typing.subtype] : DOCUMENT_SUBTYPE[typing.subtype]);
  parts.push(f.date(rowDay(document)));
  return parts.join(" · ");
}

/** The state chip's words and tone (D506). */
export function StateChip({ state }: { state: RowState }) {
  const t = useT(messages);
  switch (state) {
    case "ready":
      return <Chip tone="warn">{t.stateReady}</Chip>;
    case "unreadable":
      return <Chip tone="down">{t.stateUnreadable}</Chip>;
    case "blocked":
      return <Chip tone="warn">{t.stateBlocked}</Chip>;
    case "import":
      return <Chip tone="warn">{t.stateImport}</Chip>;
    case "reading":
      return <Chip neutral>{t.stateReading}</Chip>;
    default:
      return null;
  }
}

const SECTIONS_KEY = "hausbuch.documents.sections";
type Choices = Partial<Record<Section, boolean>>;

function rememberedChoices(): Choices {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(SECTIONS_KEY) ?? "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const choices: Choices = {};
    for (const { section } of SECTIONS) {
      const value = (parsed as Record<string, unknown>)[section];
      if (typeof value === "boolean") choices[section] = value;
    }
    return choices;
  } catch {
    return {};
  }
}

function rememberChoices(choices: Choices): void {
  try {
    window.localStorage.setItem(SECTIONS_KEY, JSON.stringify(choices));
  } catch {
    // Storage blocked: the choice holds until the page reloads.
  }
}

/** The main card: the count of the list (or of a search's hits) and the three states counted
 * from the same answer (D509). */
export function DocumentsMainCard({ items, query }: { items: ListItem[]; query: string }) {
  const t = useT(messages);
  const f = useFormat();
  const counts = useMemo(() => stateCounts(items), [items]);
  return (
    <MainCard
      title={<h2 id="documents-main-title">{query ? t.hitsFor(query) : t.title}</h2>}
      icon={<ZpIcon name="document" />}
      tone="cre"
      variant="top"
      number={f.count(items.length)}
      chips={
        <>
          {counts.ready > 0 ? <Chip tone="warn">{t.chipReady(counts.ready)}</Chip> : null}
          {counts.unreadable > 0 ? <Chip tone="down">{t.chipUnreadable(counts.unreadable)}</Chip> : null}
          {counts.toImport > 0 ? <Chip tone="warn">{t.chipImport(counts.toImport)}</Chip> : null}
          {counts.open > 0 ? <Chip neutral>{t.chipOpen(counts.open)}</Chip> : null}
        </>
      }
    />
  );
}

/** One card per section that holds a document; `openSlug` is a `?bereich=` link's section (D515):
 * it opens that card and scrolls to it. `linkProps` opens a document's panel. */
export function SectionCards({
  items,
  searching,
  openSection,
  linkProps,
  selected,
  empty,
}: {
  items: ListItem[];
  searching: boolean;
  openSection: Section | null;
  linkProps: (id: string) => DetailLinkProps;
  selected: string | null;
  empty: ReactNode;
}) {
  const t = useT(messages);
  const f = useFormat();
  const locale = useLocale();
  // SectionCards mounts only once the list has loaded in the browser, so this read never runs on the server.
  const [choices, setChoices] = useState<Choices>(() => (typeof window === "undefined" ? {} : rememberedChoices()));
  const [unfolded, setUnfolded] = useState<Partial<Record<Section, boolean>>>({});
  const idBase = useId();

  const bySection = useMemo(() => {
    const groups = new Map<Section, ListItem[]>();
    for (const item of newestFirst(items)) groups.set(item.section, [...(groups.get(item.section) ?? []), item]);
    return groups;
  }, [items]);

  useEffect(() => {
    if (!openSection) return;
    document.getElementById(`${idBase}-${openSection}`)?.scrollIntoView({ block: "start" });
  }, [openSection, idBase, bySection]);

  if (items.length === 0) return <>{empty}</>;

  return (
    <>
      {SECTIONS.map(({ section, label, tone }) => {
        const rows = bySection.get(section);
        if (!rows) return null;
        const title = label(t);
        // D508: a card with something waiting starts open; a search or a `?bereich=` link opens it;
        // otherwise the person's own choice, remembered, decides.
        const open = searching || section === openSection || (choices[section] ?? startsOpen(rows));
        const all = unfolded[section] === true;
        const shown = shownRows(rows);
        const foldable = shown.length < rows.length;
        const visible = all ? rows : shown;
        const bodyId = `${idBase}-${section}-body`;
        const toggle = () => {
          const next = { ...choices, [section]: !open };
          setChoices(next);
          rememberChoices(next);
        };
        return (
          <section
            key={section}
            id={`${idBase}-${section}`}
            className={`inbox-section k-card k-top zp-section dk-section ${toneClass(tone)}`}
            aria-labelledby={`${idBase}-${section}-title`}
          >
            <h3 className="inbox-section-head">
              <button
                type="button"
                className="inbox-section-toggle"
                aria-expanded={open}
                aria-controls={bodyId}
                aria-label={open ? t.foldCard(title) : t.unfoldCard(title)}
                onClick={toggle}
              >
                <span id={`${idBase}-${section}-title`}>
                  <span className="zp-ic" aria-hidden="true">
                    <ZpIcon name="list" />
                  </span>
                  {title}
                </span>{" "}
                <span className="inbox-section-count zp-count">{f.count(rows.length)}</span>
                <span className="inbox-section-chevron" aria-hidden="true" />
              </button>
            </h3>
            <div id={bodyId} hidden={!open}>
              <ul className="inbox-list" aria-label={title}>
                {visible.map((item) => (
                  <li key={item.id}>
                    <DocumentRow item={item} link={linkProps(item.id)} pressed={selected === item.id} locale={locale} />
                  </li>
                ))}
              </ul>
              {foldable ? (
                <button type="button" className="link inbox-more" onClick={() => setUnfolded({ ...unfolded, [section]: !all })}>
                  {all ? t.fewerDocuments : t.allDocuments(rows.length)}
                </button>
              ) : null}
            </div>
          </section>
        );
      })}
    </>
  );
}

function DocumentRow({ item, link, pressed, locale }: { item: ListItem; link: DetailLinkProps; pressed: boolean; locale: Locale }) {
  const t = useT(messages);
  const f = useFormat();
  const state = stateOf(item);
  return (
    <a {...link} className="inbox-entry zp-row dk-row" aria-pressed={undefined} data-pressed={pressed ? "" : undefined}>
      <span className="zp-row-text">
        <strong className="zp-row-title dk-title">{documentLabel(item)}</strong>
        <span className="zp-row-sub dk-sub">
          <span>{kindText(item, locale, f, t)}</span>
          <span className="dk-year">{item.typing?.tax_year ?? t.noYear}</span>
          <StateChip state={state} />
        </span>
      </span>
      <span />
      <span className="zp-more" aria-hidden="true">
        ›
      </span>
    </a>
  );
}
