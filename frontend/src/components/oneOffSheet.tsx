"use client";

// „So erkennt die App Einmaliges“ (phase 10 §7.18 (f), D334; mockup 33a v16 frame 14). The
// category switches of „Was als einmalig zählt“ (§7.12 (a), D307) are gone: the server decides
// each payment by itself (a person's mark, the AI's kind, the size rule), so this explains how,
// and a wrong one is undone on the payment („Doch normal zählen“). The card stands at the foot of
// Monat's one-offs panel; the sheet is what the Budget's old link „Was als einmalig zählt ›“
// (still in the budget panels) opens now.
import { Card, CardHead } from "@/components/kit";
import { useT } from "@/i18n";
import { monthText } from "@/i18n/householdMonth";
import { monthBudget } from "@/i18n/monthBudget";
import { planning } from "@/i18n/planning";

import { DetailPanel } from "./DetailPanel";

import "./oneOffs.css";

/** The source's small chip: „KI“ filled, „Regel“ and „von euch markiert“ dashed. */
export function SourceChip({ source }: { source: "ai" | "rule" | "mark" }) {
  const m = useT(monthText);
  if (source === "ai") return <span className="one-off-chip one-off-ki">{m.sourceAi}</span>;
  return <span className="one-off-chip one-off-neu">{source === "rule" ? m.sourceRule : m.sourceMarked}</span>;
}

/** Frame 14's last card: how a payment becomes one-off. */
export function OneOffHow() {
  const m = useT(monthText);
  return (
    <Card label={m.howTitle}>
      <CardHead>{m.howTitle}</CardHead>
      <div className="one-off-src">
        <SourceChip source="ai" />
        <span>{m.howAi}</span>
      </div>
      <div className="one-off-src">
        <SourceChip source="rule" />
        <span>{m.howRule}</span>
      </div>
      <ul className="one-off-legend">
        <li>{m.howWins}</li>
        <li>{m.howWrong}</li>
      </ul>
    </Card>
  );
}

/** The Budget's link „Was als einmalig zählt ›“ opens this: the explanation, no switches. */
export function OneOffSheet({ onClose }: { onClose: () => void }) {
  const t = useT(planning);
  const b = useT(monthBudget);
  return (
    <DetailPanel title={b.oneOffTitle} backLabel={t.back} onClose={onClose}>
      <div className="stack">
        <OneOffHow />
      </div>
    </DetailPanel>
  );
}
