"use client";

// Dokumente (§9.1, phase 10 §7.37, mockup 35c): the vault as one card per section, newest first
// inside each, with a search. The head holds the two ways in: „Dokumente hochladen“ (the upload
// box in a panel, `#d-hochladen-neu`) and „Dokument fotografieren“ (/capture). Upload by file
// picker or drag and drop; the same bytes a second time are not stored twice (200: "bereits
// vorhanden", D9). The search runs in the server (`GET /documents?q=`, every word, case- and
// umlaut-insensitive over title, kind, file name, issuer, date and amount); the main card counts
// its hits. The search lives in the URL (`/documents?q=…`); `?bereich=<section>` (Anlagen › ETF
// links to it) opens that card and scrolls to it. A tapped document opens in the detail panel
// (D267) with its original, its explanation and its suggestion to „Übernehmen“; typing, links,
// retention and deleting stay on its own page (/documents/<id>).
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

import { api, ok } from "@/api/client";
import { DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
import { DocumentPanel } from "@/components/documentPanel";
import { DocumentsMainCard, SECTIONS, SectionCards, sectionLabel } from "@/components/documentCards";
import { documentLabel, UploadControl, type Uploaded } from "@/components/documents";
import { loadDirectory } from "@/components/entities";
import { Card, PanelHead } from "@/components/kit";
import { Loading, Notice } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { ZpIcon } from "@/components/zuPruefenIcons";
import { OnTopLink } from "@/components/RecordPanels";
import { useT } from "@/i18n";
import { documents as messages } from "@/i18n/documents";
import { Icon } from "@/lib/icons";

import "@/components/accountCards.css";
import "./documents.css";

/** The upload panel has one id: `#d-hochladen-neu`. */
const UPLOAD = "neu";

export default function DocumentsPage() {
  return (
    <Suspense fallback={<p className="muted">…</p>}>
      <Documents />
    </Suspense>
  );
}

function Documents() {
  const t = useT(messages);
  const search = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const urlQuery = search.get("q") ?? "";
  const slug = search.get("bereich");
  const openSection = SECTIONS.find((s) => s.slug === slug)?.section ?? null;
  const [typed, setTyped] = useState(urlQuery);

  // The URL keeps the open panel's hash (the detail panel's state) and a `?bereich=` link.
  const navigate = useCallback(
    (q: string) => {
      const params = new URLSearchParams();
      if (slug) params.set("bereich", slug);
      if (q.trim()) params.set("q", q.trim());
      const query = params.toString();
      router.replace(`${pathname}${query ? `?${query}` : ""}${window.location.hash}`, { scroll: false });
    },
    [pathname, router, slug],
  );

  // Typing waits a moment before it searches, so each key does not start a request.
  useEffect(() => {
    if (typed.trim() === urlQuery.trim()) return;
    const timer = window.setTimeout(() => navigate(typed), 250);
    return () => window.clearTimeout(timer);
  }, [typed, urlQuery, navigate]);

  const load = useCallback(() => ok(api.GET("/api/documents", { params: { query: urlQuery ? { q: urlQuery } : {} } })), [urlQuery]);
  const list = useLoad(load);
  const directory = useLoad(loadDirectory);
  const [uploads, setUploads] = useState<Uploaded[]>([]);
  const detail = useDetail("document");
  const upload = useDetail("hochladen");
  const uploadOpen = upload.id === UPLOAD;

  const selected = list.data?.find((item) => item.id === detail.id);
  const notices = uploads.map(({ document, existed, proposalId, aiUnavailable }) => (
    <Notice key={`${document.id}-${existed}-${proposalId ?? ""}`}>
      {existed ? t.existed : t.uploaded}
      <OnTopLink href={`/documents/${document.id}`}>{documentLabel(document)}</OnTopLink>
      {proposalId ? t.reading : document.typing ? null : t.typeIt}
      {aiUnavailable ? t.aiOff : null}
    </Notice>
  ));

  const panel = uploadOpen ? (
    <DetailPanel key="upload" title={t.uploadPanelTitle} backLabel={t.title} onClose={upload.close}>
      <PanelHead eyebrow={t.title} />
      <div className="stack dk-upload">
        <UploadControl
          card
          label={t.uploadBox}
          prefill
          onUploaded={(result) => {
            setUploads((previous) => [result, ...previous].slice(0, 5));
            list.reload();
          }}
        />
        {notices}
      </div>
    </DetailPanel>
  ) : selected ? (
    <DetailPanel key="document" title={documentLabel(selected)} backLabel={t.title} onClose={detail.close}>
      <PanelHead eyebrow={t.eyebrow(sectionLabel(selected.section, t))} />
      <DocumentPanel id={selected.id} listItem={selected} directory={directory.data ?? null} onChanged={list.reload} />
    </DetailPanel>
  ) : null;

  return (
    <section>
      <div className="page-head zp-head dk-head">
        <h1>{t.title}</h1>
        <div className="dk-head-actions">
          <button type="button" className="dk-head-button" onClick={() => upload.open(UPLOAD)}>
            <ZpIcon name="upload" size={16} />
            {t.upload}
          </button>
          <Link className="dk-head-button secondary" href="/capture?von=dokumente">
            <Icon name="camera" size={16} />
            {t.photograph}
          </Link>
        </div>
      </div>
      <DetailLayout panel={panel}>
        {(() => {
          const items = list.data;
          return (
            <div className="dk-wrap">
            <div className="zp-list dk-list">
              <div className="dk-main">
                {items ? <DocumentsMainCard items={items} query={urlQuery} /> : <Loading state={list}>{() => null}</Loading>}
              </div>
              {uploadOpen ? null : <div className="dk-notices stack">{notices}</div>}
              <form
                role="search"
                className="dk-search"
                onSubmit={(event) => {
                  event.preventDefault();
                  navigate(typed);
                }}
              >
                <label htmlFor="documents-search" className="visually-hidden">
                  {t.search}
                </label>
                <span className="zp-search">
                  <ZpIcon name="search" />
                  <input
                    id="documents-search"
                    type="search"
                    autoComplete="off"
                    placeholder={t.searchPlaceholder}
                    value={typed}
                    onChange={(event) => setTyped(event.target.value)}
                  />
                </span>
                {typed ? (
                  <button
                    type="button"
                    className="secondary"
                    aria-label={t.clearSearch}
                    onClick={() => {
                      setTyped("");
                      navigate("");
                    }}
                  >
                    <Icon name="close" size={18} />
                  </button>
                ) : null}
              </form>
              <div className="dk-cards inbox-sections">
                {items ? (
                  <SectionCards
                    items={items}
                    searching={urlQuery.trim() !== ""}
                    openSection={openSection}
                    linkProps={detail.linkProps}
                    selected={detail.id}
                    empty={
                      <Card>
                        <p className="dk-empty-title">{urlQuery ? t.noHits : t.emptyTitle}</p>
                        <p className="muted">{urlQuery ? t.searchedWhere : t.emptyText}</p>
                      </Card>
                    }
                  />
                ) : null}
              </div>
            </div>
            </div>
          );
        })()}
      </DetailLayout>
    </section>
  );
}
