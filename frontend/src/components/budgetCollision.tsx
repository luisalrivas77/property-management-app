// „Welcher Betrag gilt?“ (phase 10 §7.15 ruling 3): every write of the fixed budget (POST
// /household-budget/fixed, …/fixed/adopt-changes, /household-goal/path/adopt) is refused with
// household_scenario.budget_collision while a lasting spending change plans a category the
// budget has a line for. The dialog asks per category which amount applies, „Budget“ or
// „Änderung“, and sends the write again with `resolutions`. Every figure is the server's
// (BudgetCollision.budget, .change); nothing here adds money.
"use client";

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { ApiError } from "@/api/errors";
import type { components } from "@/api/types";
import { Button, Buttons, useKitFormat } from "@/components/kit";
import { ALLOCATION_CATEGORY } from "@/components/labels";
import { useT } from "@/i18n";
import { budgetCollision } from "@/i18n/budgetCollision";
import { ErrorNotice } from "@/lib/ErrorNotice";

import "./budgetCollision.css";

type BudgetCollision = components["schemas"]["BudgetCollision"];
type BudgetResolution = components["schemas"]["BudgetResolution"];
export type Resolutions = Record<string, BudgetResolution>;

const COLLISION = "household_scenario.budget_collision";

/** The collisions of a refused write, or null for any other failure. */
export function collisionsOf(error: unknown): BudgetCollision[] | null {
  if (!(error instanceof ApiError) || error.body == null) return null;
  const codes = [...(error.body.codes ?? []), ...(error.body.code ? [error.body.code] : [])];
  if (!codes.includes(COLLISION)) return null;
  return error.body.collisions ?? [];
}

/**
 * A budget write that asks on a collision. `run(write)` calls `write()` (no resolutions); a
 * refusal with collisions opens the dialog, and its „Speichern“ calls `write(resolutions)`
 * again. `run` resolves with the write's answer once it went through, or null when the person
 * cancelled; any other failure is thrown to the caller. Render `dialog` once in the screen.
 */
export function useBudgetWrite<T>(): {
  run: (write: (resolutions?: Resolutions) => Promise<T>) => Promise<T | null>;
  dialog: ReactNode;
} {
  const [asked, setAsked] = useState<{
    collisions: BudgetCollision[];
    write: (resolutions?: Resolutions) => Promise<T>;
    done: (value: T | null) => void;
    fail: (error: unknown) => void;
  } | null>(null);
  const run = useCallback(
    (write: (resolutions?: Resolutions) => Promise<T>) =>
      write().catch((error: unknown) => {
        const collisions = collisionsOf(error);
        if (collisions === null || collisions.length === 0) throw error;
        return new Promise<T | null>((done, fail) => setAsked({ collisions, write, done, fail }));
      }),
    [],
  );
  const dialog = asked ? (
    <CollisionDialog
      collisions={asked.collisions}
      onSave={async (resolutions) => {
        const answer = await asked.write(resolutions);
        setAsked(null);
        asked.done(answer);
      }}
      onCancel={() => {
        setAsked(null);
        asked.done(null);
      }}
    />
  ) : null;
  return { run, dialog };
}

function CollisionDialog({
  collisions,
  onSave,
  onCancel,
}: {
  collisions: BudgetCollision[];
  onSave: (resolutions: Resolutions) => Promise<void>;
  onCancel: () => void;
}) {
  const t = useT(budgetCollision);
  const kf = useKitFormat();
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const name = useId();
  const [chosen, setChosen] = useState<Resolutions>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);
  const complete = collisions.every((c) => chosen[c.key] != null);
  return createPortal(
    <dialog ref={ref} aria-labelledby={titleId} onClose={onCancel} className="dialog budget-collision">
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          if (!complete || busy) return;
          setBusy(true);
          setError(null);
          onSave(chosen).catch((e: unknown) => {
            setError(e);
            setBusy(false);
          });
        }}
      >
        <h2 id={titleId}>{t.title}</h2>
        <p className="muted">{t.lead}</p>
        {collisions.map((c) => (
          <fieldset key={c.key} className="budget-collision-row">
            <legend>{ALLOCATION_CATEGORY[c.key] ?? c.key}</legend>
            {(["budget", "change"] as const).map((side) => (
              <label key={side} className="budget-collision-choice">
                <input
                  type="radio"
                  name={`${name}-${c.key}`}
                  value={side}
                  checked={chosen[c.key] === side}
                  onChange={() => setChosen((now) => ({ ...now, [c.key]: side }))}
                />
                {side === "budget" ? t.budgetOption(kf.euro(c.budget)) : t.changeOption(kf.euro(c.change))}
              </label>
            ))}
          </fieldset>
        ))}
        {error ? <ErrorNotice error={error} /> : null}
        <Buttons>
          <Button type="submit" disabled={!complete || busy}>
            {busy ? t.saving : t.save}
          </Button>
          <Button secondary onClick={onCancel} disabled={busy}>
            {t.cancel}
          </Button>
        </Buttons>
      </form>
    </dialog>,
    document.body,
  );
}
