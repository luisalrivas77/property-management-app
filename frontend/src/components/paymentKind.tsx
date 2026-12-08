"use client";

// „So zählt die Zahlung“ (phase 10 §7.35 (a), D455; mockup 35a frames 4, 9, 10, 18, 19): on every
// private payment, one card per part the server's one-off reading decides (GET
// /household/one-off-marks), three answers: Abo, Einmalig, Normal. The selected one is the
// server's decision (Einmalig when one-off, Abo when a series of the person's „Abo“ or the AI's
// holds it, else Normal); the chip says who decided. Each tap writes at once:
//
// - Abo: `payee_subscription` on the payee (POST /household/payee-marks), the server narrowing it
//   to the amount when the payee is too broad (D457; the card names the scope it will write);
// - Einmalig: `one_off` on the part (POST /household/one-off-marks);
// - Normal: `payee_regular` on a part the person's „Abo“ covers (in its scope, D458) or the AI or
//   the size made one-off, `regular` on one a person marked or the AI asks about;
// - „Wieder automatisch erkennen“: `payee_auto` or `auto`, as before.
//
// A payment not confirmed yet has no part the reading decides: the card holds the choice and the
// inbox page writes it after „Bestätigen“ (applyHeldKind). Nothing here adds money.
import { useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { Button, Buttons, Card, CardHead, Chip } from "@/components/kit";
import { useT } from "@/i18n";
import { zuPruefen } from "@/i18n/zuPruefen";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { ALLOCATION_CATEGORY } from "./labels";
import { usePlanFormat } from "./planFormat";
import { useLoad } from "./useLoad";

type PaymentOneOff = components["schemas"]["PaymentOneOff"];
export type PaymentKind = "abo" | "one_off" | "normal";
type Write =
  | { route: "payee"; answer: "payee_subscription" | "payee_regular" | "payee_auto" }
  | { route: "part"; answer: "one_off" | "regular" | "auto" };
type Texts = (typeof zuPruefen)["de"];

const KINDS: PaymentKind[] = ["abo", "one_off", "normal"];

export function kindOf(part: PaymentOneOff): PaymentKind {
  if (part.decision.one_off) return "one_off";
  return part.decision.abo ? "abo" : "normal";
}

function unsure(part: PaymentOneOff): boolean {
  const j = part.judgement ?? null;
  return j !== null && !j.counts && (part.decision.step === "none" || part.decision.step === "category");
}

function chip(z: Texts, part: PaymentOneOff) {
  const { step, abo } = part.decision;
  if (abo === "mark") return <Chip nb>{z.markedByYou}</Chip>;
  if (abo === "ai") return <Chip neutral>{z.autoFound}</Chip>;
  if (part.decision.one_off) return step === "mark" ? <Chip nb>{z.markedByYou}</Chip> : <Chip neutral>{z.autoFound}</Chip>;
  if (step === "everyday") return <Chip nb>{z.everyday}</Chip>;
  if (step === "series") return <Chip tone="up">{z.fixedPayment}</Chip>;
  if (step === "payee" || step === "mark") return <Chip nb>{z.markedByYou}</Chip>;
  if (unsure(part)) return <Chip tone="warn">{z.open}</Chip>;
  return <Chip nb>{z.countsNormal}</Chip>;
}

/** The write a tap on `target` makes on `part`; null when it is selected already or not offered. */
export function writeFor(part: PaymentOneOff, target: PaymentKind): Write | null {
  const { step, abo, one_off: oneOff } = part.decision;
  if (kindOf(part) === target && !(target === "normal" && unsure(part))) return null;
  if (target === "abo") return part.payee ? { route: "payee", answer: "payee_subscription" } : null;
  if (target === "one_off") return { route: "part", answer: "one_off" };
  if (abo === "ai") return null; // the AI's series: „Kein Abo“ in Haushalt › Monat (Q-O303)
  if (abo === "mark") return { route: "payee", answer: "payee_regular" };
  if (oneOff && step !== "mark") return { route: "payee", answer: "payee_regular" };
  return { route: "part", answer: "regular" };
}

function undoFor(part: PaymentOneOff): Write | null {
  const { step, abo, payee_regular: payeeRegular } = part.decision;
  if (abo === "mark" || step === "payee" || payeeRegular) return { route: "payee", answer: "payee_auto" };
  if (step === "mark") return { route: "part", answer: "auto" };
  return null;
}

async function post(part: PaymentOneOff, write: Write): Promise<void> {
  const body = { allocation_id: part.allocation_id };
  if (write.route === "payee") {
    await ok(api.POST("/api/household/payee-marks", { body: { ...body, answer: write.answer } }));
  } else {
    await ok(api.POST("/api/household/one-off-marks", { body: { ...body, answer: write.answer } }));
  }
}

function readParts(transactionId: string) {
  return ok(api.GET("/api/household/one-off-marks", { params: { query: { transaction_id: transactionId } } }));
}

/** After „Bestätigen“ (D455): the held choice written on every part the reading now decides. */
export async function applyHeldKind(transactionId: string, kind: PaymentKind): Promise<void> {
  const parts = await readParts(transactionId);
  for (const part of parts) {
    const write = writeFor(part, kind);
    if (write !== null) await post(part, write);
  }
}

function label(z: Texts, kind: PaymentKind): string {
  return kind === "abo" ? z.abo : kind === "one_off" ? z.oneOff : z.normal;
}

function Choice({
  selected,
  offered,
  busy,
  onPick,
}: {
  selected: PaymentKind;
  offered: (kind: PaymentKind) => boolean;
  busy: boolean;
  onPick: (kind: PaymentKind) => void;
}) {
  const z = useT(zuPruefen);
  return (
    <Buttons>
      {KINDS.map((kind) => (
        <Button
          key={kind}
          secondary={kind !== selected}
          aria-pressed={kind === selected}
          disabled={busy || (kind !== selected && !offered(kind))}
          onClick={() => onPick(kind)}
        >
          {label(z, kind)}
        </Button>
      ))}
    </Buttons>
  );
}

export function PaymentKindCard({
  transactionId,
  privatePayment,
  held,
  onHold,
  onChanged,
}: {
  transactionId: string;
  /** A private payment not confirmed yet gets the card holding its choice. */
  privatePayment: boolean;
  held: PaymentKind;
  onHold: (kind: PaymentKind) => void;
  onChanged?: () => void;
}) {
  const z = useT(zuPruefen);
  const f = usePlanFormat();
  const load = useCallback(() => readParts(transactionId), [transactionId]);
  const state = useLoad(load);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const parts: PaymentOneOff[] = state.data ?? [];

  if (parts.length === 0) {
    if (!privatePayment || state.data === undefined) return null;
    return (
      <Card label={z.kindTitle}>
        <CardHead>{z.kindTitle}</CardHead>
        <Choice selected={held} offered={() => true} busy={false} onPick={onHold} />
        <p className="muted zp-line">{z.heldUntilConfirm}</p>
      </Card>
    );
  }

  async function write(part: PaymentOneOff, next: Write | null) {
    if (next === null) return;
    setBusy(true);
    setError(null);
    try {
      await post(part, next);
      state.reload();
      onChanged?.();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const several = parts.length > 1;
  return (
    <>
      {error != null ? <ErrorNotice error={error} /> : null}
      {parts.map((part) => {
        const selected = kindOf(part);
        const undo = undoFor(part);
        const payee = part.payee ?? null;
        const line =
          part.decision.abo === "ai"
            ? z.aboFromAi
            : payee === null
              ? z.aboNoPayee
              : part.abo_amount != null
                ? z.aboScope(payee, f.euro(part.abo_amount))
                : z.aboPayee(payee);
        return (
          <Card key={part.allocation_id} label={z.kindTitle}>
            <CardHead aside={chip(z, part)}>
              {several
                ? `${z.kindTitle} · ${ALLOCATION_CATEGORY[part.category] ?? part.category}, ${f.euro(part.amount)}`
                : z.kindTitle}
            </CardHead>
            <div data-testid="payment-kind">
              <Choice
                selected={selected}
                offered={(kind) => writeFor(part, kind) !== null}
                busy={busy}
                onPick={(kind) => void write(part, writeFor(part, kind))}
              />
            </div>
            <p className="muted zp-line">{line}</p>
            {undo !== null ? (
              <button type="button" className="link" disabled={busy} onClick={() => void write(part, undo)}>
                {z.autoAgain}
              </button>
            ) : null}
          </Card>
        );
      })}
    </>
  );
}
