"use client";

// Einstellungen › Notfallordner: current overview of accounts, wallets, properties, loans and
// fixed contracts as a print-ready PDF (masked IBANs & wallet addresses, never PINs or seeds),
// with optional emergency contacts and storage-location notes persisted on the workspace.
import { useState, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import { ApiError, readErrorBody } from "@/api/errors";
import type { EmergencyFolderSummary } from "@/api/schemas";
import { Field, FormBanner, useFormErrors, type FieldMessages } from "@/components/form";
import { Button, Buttons, Chip, PanelBody, PanelHead } from "@/components/kit";
import { Loading, Notice } from "@/components/ui";
import type { Loaded } from "@/components/useLoad";
import { getLocale, useFormat, useT } from "@/i18n";
import { emergencyFolder as messages } from "@/i18n/emergencyFolder";

import { PlainCard } from "./parts";

const MAX_CHARS = 4000;
const KEYS = ["emergency_contacts", "emergency_notes"] as const;

function parseFilename(disposition: string | null, fallback: string): string {
  const star = disposition ? /filename\*=UTF-8''([^;]+)/i.exec(disposition) : null;
  if (star?.[1]) {
    try {
      return decodeURIComponent(star[1]);
    } catch {
      // fall through to ASCII filename
    }
  }
  const plain = disposition ? /filename="([^"]+)"/i.exec(disposition) : null;
  return plain?.[1] ?? fallback;
}

function triggerDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function EmergencyFolderPanel({
  folder,
  onSaved,
}: {
  folder: Loaded<EmergencyFolderSummary>;
  onSaved: (saved: EmergencyFolderSummary) => void;
}) {
  const t = useT(messages);
  const f = useFormat();
  const [draftContacts, setDraftContacts] = useState<string | null>(null);
  const [draftNotes, setDraftNotes] = useState<string | null>(null);
  const [busy, setBusy] = useState<"save" | "pdf" | null>(null);
  const [savedNotice, setSavedNotice] = useState(false);
  const form = useFormErrors(KEYS);

  function validateNotes(contacts: string, notes: string): boolean {
    const errors: FieldMessages = {};
    if (contacts.trim().length > MAX_CHARS) errors.emergency_contacts = [t.maxCharsError(MAX_CHARS)];
    if (notes.trim().length > MAX_CHARS) errors.emergency_notes = [t.maxCharsError(MAX_CHARS)];
    if (Object.keys(errors).length > 0) {
      form.invalid(errors);
      return false;
    }
    return true;
  }

  async function saveNotes(contacts: string, notes: string): Promise<EmergencyFolderSummary> {
    const saved = await ok(
      api.PATCH("/api/emergency-folder/notes", {
        body: { emergency_contacts: contacts, emergency_notes: notes },
      }),
    );
    onSaved(saved);
    setDraftContacts(null);
    setDraftNotes(null);
    return saved;
  }

  async function handleSave(event: FormEvent<HTMLFormElement>, contacts: string, notes: string) {
    event.preventDefault();
    form.clear();
    setSavedNotice(false);
    if (!validateNotes(contacts, notes)) return;
    setBusy("save");
    try {
      await saveNotes(contacts, notes);
      setSavedNotice(true);
    } catch (caught) {
      form.fail(caught);
    } finally {
      setBusy(null);
    }
  }

  async function handleDownload(current: EmergencyFolderSummary, contacts: string, notes: string, dirty: boolean) {
    form.clear();
    setSavedNotice(false);
    if (dirty && !validateNotes(contacts, notes)) return;
    setBusy("pdf");
    try {
      let latest = current;
      if (dirty) {
        latest = await saveNotes(contacts, notes);
      }
      const response = await fetch("/api/emergency-folder/pdf", {
        credentials: "include",
        headers: {
          "X-Request-Id": crypto.randomUUID(),
          "Accept-Language": getLocale(),
        },
      });
      if (!response.ok) {
        throw new ApiError(
          response.status,
          await readErrorBody(response),
          response.headers.get("X-Request-Id"),
        );
      }
      const blob = await response.blob();
      const filename = parseFilename(
        response.headers.get("Content-Disposition"),
        `Notfallordner_${latest.generated_on}.pdf`,
      );
      triggerDownload(blob, filename);
    } catch (caught) {
      form.fail(caught);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Loading state={folder}>
      {(current) => {
        const contacts = draftContacts ?? current.emergency_contacts;
        const notes = draftNotes ?? current.emergency_notes;
        const dirty =
          (draftContacts !== null && draftContacts.trim() !== current.emergency_contacts) ||
          (draftNotes !== null && draftNotes.trim() !== current.emergency_notes);
        const totalItems =
          current.bank_accounts_count +
          current.depots_count +
          current.crypto_accounts_count +
          current.properties_count +
          current.loans_count +
          current.contracts_count;

        return (
          <>
            <PanelHead
              eyebrow={t.eyebrow}
              tone="accent"
              icon="N"
              label={t.subtitle}
              chips={
                <>
                  <Chip tone="accent">{t.noSecretsChip}</Chip>
                  {current.bank_accounts_count > 0 ? <Chip nb>{t.bankAccountsChip(current.bank_accounts_count)}</Chip> : null}
                  {current.depots_count > 0 ? <Chip nb>{t.depotsChip(current.depots_count)}</Chip> : null}
                  {current.crypto_accounts_count > 0 ? <Chip nb>{t.cryptoAccountsChip(current.crypto_accounts_count)}</Chip> : null}
                  {current.properties_count > 0 ? <Chip nb>{t.propertiesChip(current.properties_count)}</Chip> : null}
                  {current.loans_count > 0 ? <Chip nb>{t.loansChip(current.loans_count)}</Chip> : null}
                  {current.contracts_count > 0 ? <Chip nb>{t.contractsChip(current.contracts_count)}</Chip> : null}
                </>
              }
              sub={totalItems === 0 ? t.emptyNote : undefined}
            />
            <PanelBody>
              <PlainCard>
                <form className="st-form" onSubmit={(e) => void handleSave(e, contacts, notes)} noValidate>
                  <Field id="emergency-contacts" label={t.contactsLabel} errors={form.of("emergency_contacts")}>
                    <textarea
                      id="emergency-contacts"
                      rows={3}
                      maxLength={MAX_CHARS}
                      value={contacts}
                      disabled={busy !== null}
                      placeholder={t.contactsPlaceholder}
                      autoComplete="off"
                      onChange={(e) => {
                        setDraftContacts(e.target.value);
                        setSavedNotice(false);
                      }}
                    />
                  </Field>
                  <Field id="emergency-notes" label={t.notesLabel} errors={form.of("emergency_notes")}>
                    <textarea
                      id="emergency-notes"
                      rows={4}
                      maxLength={MAX_CHARS}
                      value={notes}
                      disabled={busy !== null}
                      placeholder={t.notesPlaceholder}
                      autoComplete="off"
                      onChange={(e) => {
                        setDraftNotes(e.target.value);
                        setSavedNotice(false);
                      }}
                    />
                  </Field>
                  <FormBanner errors={form.errors} />
                  {savedNotice ? <Notice>{t.saved}</Notice> : null}
                  <Buttons>
                    <Button
                      type="button"
                      disabled={busy !== null}
                      onClick={() => void handleDownload(current, contacts, notes, dirty)}
                    >
                      {busy === "pdf" ? t.downloading : t.downloadPdf}
                    </Button>
                    <Button secondary type="submit" disabled={busy !== null}>
                      {busy === "save" ? t.saving : t.save}
                    </Button>
                  </Buttons>
                  <p className="st-plain">{t.footerNote(f.date(current.generated_on))}</p>
                </form>
              </PlainCard>
            </PanelBody>
          </>
        );
      }}
    </Loading>
  );
}
