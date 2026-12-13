"use client";

// An upload where it is tapped (phase 10 §7.58, D664/D665; Luis, 13 Dec 2026): the button opens
// the file picker right there, the file is stored and read as „Dokumente hochladen“ does
// (UploadControl with its default ticks, POST /documents), and the result stays on the page with
// the document opening on top, where its suggestion (a depot, an exchange export, a purchase
// contract) is checked and applied. Nothing changes page.
import { useState } from "react";

import { useT } from "@/i18n";
import { recordPanels as messages } from "@/i18n/recordPanels";

import { documentLabel, UploadControl, type Uploaded } from "./documents";
import { DOCUMENT, useRecordLink } from "./RecordPanels";
import { Notice } from "./ui";

export function InPlaceUpload({ label }: { label: string }) {
  const t = useT(messages);
  const record = useRecordLink();
  const [results, setResults] = useState<Uploaded[]>([]);
  return (
    <div className="stack in-place-upload">
      <div>
        <UploadControl button prefill label={label} onUploaded={(result) => setResults((previous) => [result, ...previous].slice(0, 5))} />
      </div>
      {results.map(({ document, existed, proposalId, aiUnavailable }) => {
        const name = documentLabel(document);
        return (
          <Notice key={`${document.id}-${existed}-${proposalId ?? ""}`}>
            {existed ? t.existed(name) : t.uploaded(name)} {proposalId ? t.reading : aiUnavailable ? t.aiOff : null}{" "}
            <a {...record(DOCUMENT, document.id, name)}>{t.open}</a>
          </Notice>
        );
      })}
    </div>
  );
}
