"use client";

// A payee's name (phase 10 §7.55 3, D660; mockup 33a v17 frames 17.3, 17.4): the card „Name“ in
// a fixed payment's panel and in the payment panel. The name in force is the server's (a
// person's, else the AI's suggestion, `name_source`); the AI's reads „Vorschlag: …“ with
// „Übernehmen“ (the same name sent as the person's, POST /household/payee-names) and „Name
// ändern“; a person's name or none offers „Name ändern“, which opens the field filled with the
// name. The bank text stays under it, so the payment can always be traced. Nothing here adds
// money.
import { type KeyboardEvent, useId, useState } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { Button, Buttons, Card, CardHead, Chip } from "@/components/kit";
import { useT } from "@/i18n";
import { fixedBudget } from "@/i18n/fixedBudget";
import { ErrorNotice } from "@/lib/ErrorNotice";

import "./payeeName.css";

type NameSource = components["schemas"]["NameSource"];

/** Where the name is written: a payee group by a payee key (a series' `key`) or by one of its
 * payments (`allocation_id`). */
export type NameTarget = { key: string } | { allocation_id: string };

export async function postPayeeName(target: NameTarget, name: string): Promise<void> {
  await ok(api.POST("/api/household/payee-names", { body: { ...target, name } }));
}

export function PayeeNameCard({
  name,
  source,
  bankText,
  target,
  onSaved,
}: {
  name: string | null | undefined;
  source: NameSource | null | undefined;
  /** What the bank statement says (the payee's words), shown under the name. */
  bankText: string;
  target: NameTarget;
  /** After a name was stored: the caller reads its lists again. */
  onSaved: () => void;
}) {
  const t = useT(fixedBudget);
  const fieldId = useId();
  const [editing, setEditing] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const ai = source === "ai" && Boolean(name);

  async function save(next: string) {
    const value = next.trim();
    if (value === "") return;
    setBusy(true);
    setError(null);
    try {
      await postPayeeName(target, value);
      setEditing(false);
      onSaved();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  // Enter saves the name and nothing else: the card can sit inside the payment panel's form,
  // whose submit is „Bestätigen“, so the field is no form of its own and Enter never submits.
  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key !== "Enter") return;
    event.preventDefault();
    event.stopPropagation();
    void save(typed);
  }

  return (
    <Card variant="top" tone="up" label={t.nameTitle} className="payee-name">
      <CardHead icon="Aa" aside={ai && !editing ? <Chip tone="up">{t.nameAiChip}</Chip> : undefined}>
        {t.nameTitle}
      </CardHead>
      {editing ? (
        <div className="payee-name-form">
          <label className="visually-hidden" htmlFor={fieldId}>
            {t.nameTitle}
          </label>
          <input
            id={fieldId}
            type="text"
            className="payee-name-input"
            value={typed}
            maxLength={80}
            autoComplete="off"
            autoFocus
            onKeyDown={onKeyDown}
            onChange={(event) => setTyped(event.target.value)}
          />
          <Buttons>
            <Button disabled={busy || typed.trim() === ""} onClick={() => void save(typed)}>
              {t.nameSave}
            </Button>
            <Button secondary disabled={busy} onClick={() => setEditing(false)}>
              {t.nameCancel}
            </Button>
          </Buttons>
        </div>
      ) : (
        <>
          <p className={name ? "payee-name-value" : "payee-name-value is-none"} data-testid="payee-name">
            {ai ? t.nameProposal(name ?? "") : name || t.nameNone}
          </p>
          <Buttons>
            {ai ? (
              <Button disabled={busy} onClick={() => void save(name ?? "")}>
                {t.nameTake}
              </Button>
            ) : null}
            <Button
              secondary
              disabled={busy}
              onClick={() => {
                setTyped(name ?? "");
                setEditing(true);
              }}
            >
              {t.nameChange}
            </Button>
          </Buttons>
        </>
      )}
      <p className="payee-name-bank">{t.onStatement(bankText)}</p>
      {error != null ? <ErrorNotice error={error} /> : null}
    </Card>
  );
}
