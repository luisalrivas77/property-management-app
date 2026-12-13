"use client";

// A record's „Dokumente“ card in the card style (phase 10 §7.38, mockup 35d frames 14 and 32):
// the documents linked to a tenant or a loan as rows, newest first (four, the rest folded), the
// count in the head; linking another one and unlinking stay in today's table, folded behind
// „Verknüpfen und lösen ▾“, and a change there reloads the rows.
import { type ReactNode, useCallback } from "react";

import { api, ok } from "@/api/client";
import type { Document } from "@/api/schemas";
import { documentKind, documentLabel, LinkedDocuments } from "@/components/documents";
import { Card, CardHead, Fold, LinkRow, OneLine, RowList } from "@/components/kit";
import type { Tone } from "@/components/kit";
import { useLoad } from "@/components/useLoad";
import { useT } from "@/i18n";
import { documentRowsText } from "@/i18n/linkedDocumentRows";

import { Letter } from "./propertyAreaRows";
import { DOCUMENT, useRecordLink } from "./RecordPanels";

type Target = "tenant" | "loan";

function loadFor(target: Target, id: string): Promise<Document[]> {
  if (target === "tenant") return ok(api.GET("/api/tenants/{tenant_id}/documents", { params: { path: { tenant_id: id } } }));
  return ok(api.GET("/api/loans/{loan_id}/documents", { params: { path: { loan_id: id } } }));
}

export function DocumentRowsCard({
  target,
  id,
  tone = "accent",
  hint,
}: {
  target: Target;
  id: string;
  tone?: Tone;
  /** A row under the documents built from the same read (the loan's „Zinsbescheinigung … kommt meist im Januar“). */
  hint?: (documents: Document[]) => ReactNode;
}) {
  const t = useT(documentRowsText);
  const load = useCallback(() => loadFor(target, id), [target, id]);
  const documents = useLoad(load);
  const record = useRecordLink();
  const sorted = documents.data ? [...documents.data].sort((a, b) => (a.received_at < b.received_at ? 1 : -1)) : [];
  const row = (document: Document) => (
    <LinkRow
      key={document.id}
      link={record(DOCUMENT, document.id, documentLabel(document))}
      lead={<Letter tone="doc">{documentLabel(document).slice(0, 1).toUpperCase()}</Letter>}
      label={documentLabel(document)}
      sub={documentKind(document)}
    />
  );
  return (
    <>
      <Card variant="top" tone={tone} label={t.documents}>
        <CardHead icon={<Letter tone="doc">D</Letter>} aside={documents.data ? String(sorted.length) : undefined}>
          {t.documents}
        </CardHead>
        {documents.data && sorted.length === 0 ? <OneLine>{t.none}</OneLine> : null}
        {/* Rule 10: more than 5 rows show 4 and fold the rest. */}
        <Fold
          openLabel={t.all(sorted.length)}
          closeLabel={t.fewer}
          more={sorted.length > 5 ? <RowList label={t.all(sorted.length)}>{sorted.slice(4).map(row)}</RowList> : null}
        >
          <RowList label={t.documents}>{(sorted.length > 5 ? sorted.slice(0, 4) : sorted).map(row)}</RowList>
        </Fold>
        {hint && documents.data ? <RowList>{hint(documents.data)}</RowList> : null}
      </Card>
      <details className="k-fold">
        <summary className="k-fold-toggle">
          <span className="k-fold-o">{t.manage}</span>
          <span className="k-fold-c">{t.manageClose}</span>
        </summary>
        <LinkedDocuments targetType={target} targetId={id} onChanged={documents.reload} />
      </details>
    </>
  );
}
