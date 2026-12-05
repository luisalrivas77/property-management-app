"use client";

// A payment's one-off part in its detail panel (phase 10 §7.12 (b), §7.18 (f), (g), (i); mockup
// 33a v16 frames 15–18). The server decides every part by itself (D334: a person's answer, an
// everyday code, a series, the payee set to normal, the AI's kind at its threshold, the size
// rule) and says which step decided it (GET /household/one-off-marks?transaction_id=); this
// shows that as „automatisch erkannt“ / „zählt normal“ / „feste Zahlung“ with „Warum einmalig“
// or „Warum nicht einmalig“ and the AI's reason, and offers the answers of (g):
//
// - „Doch normal zählen“ on a part the AI or the size rule made one-off: `payee_regular`
//   (POST /household/payee-marks), so the app marks nothing from that payee again;
// - „Doch normal zählen“ on a part a person marked: `regular` on the part alone;
// - „Wieder automatisch erkennen“ after either: `payee_auto`, or `auto` on the part;
// - „Als einmalig markieren“: `one_off`, offered on any part an everyday code does not decide.
//
// A part the AI judged below its threshold („Einmalig?“, „Ein Abo?“ in Zu prüfen) shows the AI's
// reason as unsure and both answers; „Ein Abo?“ also „Ja, ein Abo“ (§7.18 (f) 3, amended 5 Dec
// 2026: POST /household/subscription-marks, `shown` on the payee and the judgement's interval,
// read by the server), which makes it a fixed payment. Nothing here adds money.
import { useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { Button, Buttons, Card, CardHead, Chip } from "@/components/kit";
import { SourceChip } from "@/components/oneOffSheet";
import { useT } from "@/i18n";
import { monthText } from "@/i18n/householdMonth";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { ALLOCATION_CATEGORY } from "./labels";
import { usePlanFormat } from "./planFormat";
import { useLoad } from "./useLoad";

import "./oneOffs.css";

type PaymentOneOff = components["schemas"]["PaymentOneOff"];
type AllocationCategory = components["schemas"]["AllocationCategory"];
type Answer = "one_off" | "regular" | "auto" | "payee_regular" | "payee_auto" | "subscription";

function categoryName(code: AllocationCategory): string {
  return ALLOCATION_CATEGORY[code] ?? code;
}

type Texts = (typeof monthText)["de"];

function kindWord(m: Texts, kind: string): string {
  return kind === "one_off_purchase" ? m.kindOneOff : kind === "subscription" ? m.kindSubscription : m.kindRunning;
}

/** The state chip under the amount (frames 15–18). */
function stateChip(m: Texts, part: PaymentOneOff) {
  const { one_off: oneOff, step } = part.decision;
  if (oneOff) return step === "mark" ? <Chip nb>{m.markedByYou}</Chip> : <Chip neutral>{m.autoFound}</Chip>;
  if (step === "series") return <Chip tone="up">{m.fixedPayment}</Chip>;
  if (step === "payee" || (step === "mark" && !part.marked)) return <Chip nb>{m.setRegularByYou}</Chip>;
  return <Chip nb>{m.countsNormal}</Chip>;
}

/** „Warum einmalig“ / „Warum nicht einmalig“: the step that decided, in words. */
function Why({ part }: { part: PaymentOneOff }) {
  const m = useT(monthText);
  const { one_off: oneOff, step } = part.decision;
  const judgement = part.judgement ?? null;
  let row;
  if (step === "ai" && judgement) {
    row = (
      <>
        <SourceChip source="ai" />
        <span>{judgement.reason || kindWord(m, judgement.kind)}</span>
      </>
    );
  } else if (step === "mark" || step === "payee") {
    row = (
      <>
        <SourceChip source="mark" />
        <span>{step === "payee" ? m.payeeReason : oneOff ? m.markedByYou : m.setRegularByYou}</span>
      </>
    );
  } else if (judgement?.below_minimum && step === "none") {
    // §7.18 (n) 3: the AI's one-off on a payment under 150 € decides nothing and is not asked.
    row = (
      <>
        <SourceChip source="ai" />
        <span>
          {kindWord(m, judgement.kind)}, {m.belowMinimum}
        </span>
      </>
    );
  } else if (judgement && step === "none") {
    // Below its threshold the AI's kind decides nothing; it waits as a question (Q-O204).
    row = (
      <>
        <SourceChip source="ai" />
        <span>
          {kindWord(m, judgement.kind)}, {m.unsure}: {judgement.reason}
        </span>
      </>
    );
  } else {
    const words =
      step === "everyday"
        ? m.everydayReason
        : step === "category"
          ? m.categoryReason
          : step === "series"
          ? m.seriesReason
          : step === "size"
            ? m.ruleReason
            : part.decision.size_checked === false
              ? m.sizeTooEarly
              : m.sizeNotReason;
    row = (
      <>
        <SourceChip source="rule" />
        <span>{words}</span>
      </>
    );
  }
  return (
    <Card label={oneOff ? m.whyOneOff : m.whyNotOneOff}>
      <CardHead>{oneOff ? m.whyOneOff : m.whyNotOneOff}</CardHead>
      <div className="one-off-src">{row}</div>
    </Card>
  );
}

/** The answers a part offers, each with the write it makes. */
function answersOf(m: Texts, part: PaymentOneOff): { label: string; answer: Answer }[] {
  const { one_off: oneOff, step, payee_regular: payeeRegular } = part.decision;
  if (step === "everyday") return [];
  // „Ein Abo?“: an unsure subscription the size rule, nothing or its category decided (Zu prüfen's
  // item, §7.18 (n) 4: a phone plan's category recurs by nature, the question stays).
  const yes =
    (step === "none" || step === "size" || step === "category") &&
    part.judgement?.kind === "subscription" &&
    !part.judgement.counts
      ? [{ label: m.yesSubscription, answer: "subscription" as const }]
      : [];
  if (oneOff) return [...yes, { label: m.countRegular, answer: step === "mark" ? "regular" : "payee_regular" }];
  const out: { label: string; answer: Answer }[] = [...yes];
  if (step === "payee" || payeeRegular) out.push({ label: m.autoAgainShort, answer: "payee_auto" });
  else if (step === "mark") out.push({ label: m.autoAgainShort, answer: "auto" });
  out.push({ label: m.markOneOff, answer: "one_off" });
  // An unsure judgement asked in Zu prüfen: „normal“ is an answer too, which ends the question
  // (a person's mark decides from then on). Also when the payment's category decided it (§7.18 (n)
  // 4: „Ein Abo?“ is still asked there), else „Ein Abo?“ on a phone top-up had no „no“.
  if ((step === "none" || step === "category") && part.judgement && !part.judgement.counts)
    out.push({ label: m.countRegular, answer: "regular" });
  return out;
}

async function post(part: PaymentOneOff, answer: Answer): Promise<void> {
  if (answer === "subscription") {
    await ok(api.POST("/api/household/subscription-marks", { body: { allocation_id: part.allocation_id } }));
  } else if (answer === "payee_regular" || answer === "payee_auto") {
    await ok(api.POST("/api/household/payee-marks", { body: { allocation_id: part.allocation_id, answer } }));
  } else {
    await ok(api.POST("/api/household/one-off-marks", { body: { allocation_id: part.allocation_id, answer } }));
  }
}

export function OneOffMark({ transactionId, onChanged }: { transactionId: string; onChanged?: () => void }) {
  const m = useT(monthText);
  const f = usePlanFormat();
  const load = useCallback(
    () => ok(api.GET("/api/household/one-off-marks", { params: { query: { transaction_id: transactionId } } })),
    [transactionId],
  );
  const state = useLoad(load);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);
  const parts: PaymentOneOff[] = state.data ?? [];
  // Nothing to decide (a rental line, a transfer, income) or not read yet: no space.
  if (parts.length === 0) return error != null ? <ErrorNotice error={error} /> : null;
  const several = parts.length > 1;

  async function answer(part: PaymentOneOff, next: Answer) {
    setBusy(part.allocation_id);
    setError(null);
    setDone(null);
    try {
      await post(part, next);
      if (next === "payee_regular") setDone(m.regularDone(categoryName(part.category)));
      state.reload();
      onChanged?.();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="stack one-off-mark" aria-label={m.oneOffs}>
      {error != null ? <ErrorNotice error={error} /> : null}
      {done ? (
        <p className="one-off-notice" role="status">
          {done}
        </p>
      ) : null}
      {parts.map((part) => {
        const name = categoryName(part.category);
        const answers = answersOf(m, part);
        return (
          <div key={part.allocation_id} className="stack" data-testid="one-off-part">
            <span className="k-chips">
              {several ? (
                <Chip nb>
                  {name}, {f.euro(part.amount)}
                </Chip>
              ) : null}
              {stateChip(m, part)}
            </span>
            <Why part={part} />
            {answers.length > 0 ? (
              <Buttons>
                {answers.map(({ label, answer: next }) => (
                  <Button
                    key={next}
                    secondary
                    disabled={busy !== null}
                    aria-busy={busy === part.allocation_id}
                    onClick={() => void answer(part, next)}
                  >
                    {several ? `${label}: ${name}` : label}
                  </Button>
                ))}
              </Buttons>
            ) : null}
          </div>
        );
      })}
    </section>
  );
}
