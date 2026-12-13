"use client";

// A document's panel on Dokumente (phase 10 §7.37 (9), mockup 35c frames 4–10): the main card with
// the amount the reading holds (or the kind), the kind, the day and the state; the AI's
// explanation, where the statement went, and the suggestion with „Übernehmen“ and „Verwerfen“
// (ProposalSection, unchanged: every value stays editable before it is applied); the original
// with its facts and „Original öffnen“ and „Herunterladen“ side by side; and the way to the
// document's own page for typing, links, retention and deleting. Every figure is the API's.
import Link from "next/link";
import { useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import type { DocumentDetail, Proposal } from "@/api/schemas";
import { useFormat, useT } from "@/i18n";
import { documents as messages } from "@/i18n/documents";

import { StateChip, type ListItem } from "./documentCards";
import { rowDay, stateOf, type RowFacts } from "./documentRows";
import { DocumentExplanationBox, StatementImportsNotice } from "./documents";
import { Card, CardHead, Chip, FigureRow, PanelHead } from "./kit";
import { DOCUMENT_TYPE } from "./labels";
import { isPendingReview, ProposalSection } from "./proposals";
import { Loading } from "./ui";
import { useLoad } from "./useLoad";


/** The amount a waiting suggestion read (its typing record's `amount_total`), as the API's string. */
export function readAmount(proposal: Proposal | null | undefined): string | undefined {
  const read =
    proposal && isPendingReview(proposal)
      ? (proposal.records ?? []).find((record) => record.key === "typing")?.fields?.amount_total?.value
      : undefined;
  return typeof read === "string" && /^-?\d+(\.\d+)?$/.test(read) ? read : undefined;
}

/** `directory` is the one the proposal's pickers read; `listItem` is the row the panel was
 * opened from, so its card and chips show at once. Opened on top from another place (phase 10
 * §7.58, components/RecordPanels.tsx) there is no row: the loaded document stands in for it, and
 * the state chip comes from the served proposal alone. */
export function DocumentPanel({
  id,
  listItem,
  directory,
  onChanged,
}: {
  id: string;
  listItem?: ListItem;
  directory: Parameters<typeof ProposalSection>[0]["directory"];
  onChanged: () => void;
}) {
  const t = useT(messages);
  const f = useFormat();
  const load = useCallback(() => ok(api.GET("/api/documents/{document_id}", { params: { path: { document_id: id } } })), [id]);
  const detail = useLoad(load);
  const [pending, setPending] = useState<boolean | undefined>(undefined);
  const [proposal, setProposal] = useState<Proposal | null | undefined>(undefined);
  // The amount: what the document's reading holds, else what a waiting suggestion read (it sits
  // under the „Vorschlag bereit“ chip, as frame 4 draws it).
  const amount = detail.data?.hand_fields.values.amount_total ?? readAmount(proposal);
  // A read that failed or was held back is the card's headline (frame 9), else the amount or the kind.
  // The chip „Vorschlag bereit“ also shows when the served proposal is waiting (frame 4), before the list knows.
  const row: RowFacts | undefined = listItem ?? detail.data?.document;
  const typing = (listItem ?? detail.data?.document)?.typing;
  const state = (row ? stateOf(row) : null) ?? (proposal && isPendingReview(proposal) ? "ready" : null);
  const headline = amount ? f.money(amount) : state === "unreadable" ? t.stateUnreadable : state === "blocked" ? t.stateBlocked : undefined;
  const tone = state === "unreadable" ? "down" : state === "blocked" ? "warn" : "cre";

  return (
    <>
      <PanelHead
        number={headline}
        label={headline ? undefined : typing ? DOCUMENT_TYPE[typing.type] : row ? t.untyped : undefined}
        tone={tone}
        chips={
          <>
            {headline && typing ? <Chip neutral>{DOCUMENT_TYPE[typing.type]}</Chip> : null}
            {row && typing ? <Chip neutral>{f.date(rowDay(row))}</Chip> : row ? <Chip neutral>{t.untyped}</Chip> : null}
            {state === "unreadable" || state === "blocked" ? null : <StateChip state={state} />}
          </>
        }
      />
      <Loading state={detail}>
        {(data: DocumentDetail) => {
          const base = `/api/documents/${data.document.id}/original`;
          return (
            <div className="stack dk-panel dk-scope">
              <StatementImportsNotice imports={data.statement_imports} />
              {pending === false ? <DocumentExplanationBox explanation={data.explanation} /> : null}
              <ProposalSection
                detail={data}
                directory={directory}
                readFirst
                onApplied={() => {
                  detail.reload();
                  onChanged();
                }}
                onPendingChange={setPending}
                onProposalChange={setProposal}
              />
              <Card>
                <CardHead>{t.original}</CardHead>
                <div className="k-rows">
                  <FigureRow label={t.file} figure={<span className="dk-fact">{data.document.original_filename ?? "–"}</span>} />
                  <FigureRow
                    label={t.fileType}
                    figure={<span className="dk-fact">{`${data.media_type} · ${t.received(f.dateTime(data.document.received_at))}`}</span>}
                  />
                  <FigureRow label={t.taxYear} figure={<span className="dk-fact">{data.document.typing?.tax_year ?? "–"}</span>} />
                </div>
                <div className="dk-pair">
                  {data.opens_inline ? (
                    <a href={`${base}?disposition=inline`} target="_blank" rel="noopener" className="button-link secondary">
                      {t.open}
                    </a>
                  ) : null}
                  <a href={`${base}?disposition=attachment`} className="button-link secondary">
                    {t.download}
                  </a>
                </div>
                {data.opens_inline ? null : <p className="muted dk-note">{t.downloadOnly}</p>}
              </Card>
              <Link href={`/documents/${data.document.id}`} className="button-link secondary dk-full">
                {t.fullPage} ›
              </Link>
            </div>
          );
        }}
      </Loading>
    </>
  );
}
