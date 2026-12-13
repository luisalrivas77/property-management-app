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
import { monthText } from "@/i18n/householdMonth";
import { zuPruefen } from "@/i18n/zuPruefen";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { ALLOCATION_CATEGORY } from "./labels";
import { PayeeNameCard } from "./payeeName";
import { usePlanFormat } from "./planFormat";
import { useLoad } from "./useLoad";
import { ZpIcon } from "./zuPruefenIcons";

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
  // The part's own „Einmalig“ first: ending it never touches the payee's answer.
  if (oneOff && step === "mark") return { route: "part", answer: "regular" };
  if (abo === "ai") return null; // the AI's series: „Kein Abo“ in Haushalt › Monat (Q-O303)
  if (abo === "mark") return { route: "payee", answer: "payee_regular" };
  if (oneOff) return { route: "payee", answer: "payee_regular" };
  return { route: "part", answer: "regular" };
}

function undoFor(part: PaymentOneOff): Write | null {
  const { step, abo, payee_regular: payeeRegular } = part.decision;
  // The part's own answer first, then the payee's (an „Abo“ or „Doch normal zählen“).
  if (step === "mark") return { route: "part", answer: "auto" };
  if (abo === "mark" || step === "payee" || payeeRegular) return { route: "payee", answer: "payee_auto" };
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

/** After „Bestätigen“ (D455): the held choice written on every part the reading now decides.
 * False when no part took it (no part to decide, e.g. booked as a transfer, or no payee for
 * „Abo“), so the page can say so. */
export async function applyHeldKind(transactionId: string, kind: PaymentKind): Promise<boolean> {
  const parts = await readParts(transactionId);
  let taken = false;
  for (const part of parts) {
    const write = writeFor(part, kind);
    if (write !== null) await post(part, write);
    if (write !== null || kindOf(part) === kind) taken = true;
  }
  return taken;
}

type MonthTexts = (typeof monthText)["de"];

/** „Warum (nicht) einmalig“ in one line: the step that decided, in words (as OneOffMark). */
function reason(m: MonthTexts, part: PaymentOneOff): string {
  const { step, one_off: oneOff } = part.decision;
  const j = part.judgement ?? null;
  if (step === "ai" && j) return j.reason || m.kindOneOff;
  if (step === "mark") return oneOff ? m.markedByYou : m.setRegularByYou;
  if (step === "payee") return m.payeeReason;
  if (step === "none" && j?.below_minimum) return m.belowMinimum;
  if (step === "none" && j) return `${m.unsure}: ${j.reason}`;
  if (step === "everyday") return m.everydayReason;
  if (step === "category") return m.categoryReason;
  if (step === "series") return m.seriesReason;
  if (step === "size") return m.ruleReason;
  return part.decision.size_checked === false ? m.sizeTooEarly : m.sizeNotReason;
}

function label(z: Texts, kind: PaymentKind): string {
  return kind === "abo" ? z.abo : kind === "one_off" ? z.oneOff : z.normal;
}

/** Abo selected: what it covers (D457's scope). */
function aboLine(z: Texts, f: ReturnType<typeof usePlanFormat>, part: PaymentOneOff): string {
  const payee = part.payee ?? null;
  if (part.decision.abo === "ai") return z.aboFromAi;
  if (payee === null) return z.aboNoPayee;
  return part.abo_amount != null ? z.aboScope(payee, f.money(part.abo_amount)) : z.aboPayee(payee);
}

function Choice({
  selected,
  offered,
  busy,
  title,
  onPick,
}: {
  selected: PaymentKind;
  offered: (kind: PaymentKind) => boolean;
  busy: boolean;
  /** Why the app counts it so (the reason or the Abo's scope), on the group. */
  title?: string;
  onPick: (kind: PaymentKind) => void;
}) {
  const z = useT(zuPruefen);
  // §7.55 4 (D661, frame 17.6): three separate bordered buttons with a gap, the chosen one tinted
  // with „✓“ (inbox.css `.zp-kind-seg`); still buttons with aria-pressed, as the e2e and screen
  // readers know them.
  return (
    <div className="zp-kind-seg" title={title}>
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
    </div>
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
  const m = useT(monthText);
  const f = usePlanFormat();
  const load = useCallback(() => readParts(transactionId), [transactionId]);
  const state = useLoad(load);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const parts: PaymentOneOff[] = state.data ?? [];

  if (parts.length === 0) {
    if (!privatePayment || state.data === undefined) return null;
    return (
      <Card variant="top" tone="cs" label={z.kindTitle} className="zp-card">
        <CardHead icon={<ZpIcon name="swap" />}>{z.kindTitle}</CardHead>
        <Choice selected={held} offered={() => true} busy={false} onPick={onHold} />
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
  // §7.55 3, D660: the payee's name, once for the payment (its parts share the payee's words)
  const named = parts.find((part) => part.payee != null);
  return (
    <>
      {named?.payee != null ? (
        <PayeeNameCard
          key={`name-${named.allocation_id}`}
          name={named.name}
          source={named.name_source}
          bankText={named.payee}
          target={{ allocation_id: named.allocation_id }}
          onSaved={() => {
            state.reload();
            onChanged?.();
          }}
        />
      ) : null}
      {error != null ? <ErrorNotice error={error} /> : null}
      {parts.map((part) => {
        const selected = kindOf(part);
        const undo = undoFor(part);
        // §7.55 4 (D661, frame 17.6): no line under the three buttons; why the app counts it so
        // stays in the buttons' title, read aloud and shown on hover.
        const line = selected === "abo" ? aboLine(z, f, part) : reason(m, part);
        return (
          <Card key={part.allocation_id} variant="top" tone="cs" label={z.kindTitle} className="zp-card">
            <CardHead icon={<ZpIcon name="swap" />} aside={chip(z, part)}>
              {several
                ? `${z.kindTitle} · ${ALLOCATION_CATEGORY[part.category] ?? part.category}, ${f.money(part.amount)}`
                : z.kindTitle}
            </CardHead>
            <div data-testid="payment-kind">
              <Choice
                selected={selected}
                offered={(kind) => writeFor(part, kind) !== null}
                busy={busy}
                title={line}
                onPick={(kind) => void write(part, writeFor(part, kind))}
              />
            </div>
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
