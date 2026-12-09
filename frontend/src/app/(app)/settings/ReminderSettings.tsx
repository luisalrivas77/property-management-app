"use client";

// Erinnerungen (docs/phases/phase-5.md D123; phase 10 §7.40 D560, mockup 35f frames 7a and 7b):
// the workspace's `reminder_emails` switch. When it is on, each member gets one digest email on a
// day a deadline is due: the kind of deadline, its date and the property or unit label, never an
// amount or a tenant's name. The switch rides PATCH /workspace/settings like the KI switches (one
// workspace.settings_changed event). `reminder_emails_available` says whether the server can send
// mail at all; until it can, the status card and a warning card say so, with the way to
// „Zugangsschlüssel“, and the switch only stores the household's choice.
import { useState } from "react";

import { api, ok } from "@/api/client";
import type { WorkspaceSettings } from "@/api/schemas";
import { Button, Chip, PanelBody, PanelHead, Toggle, type CardLink } from "@/components/kit";
import { Loading } from "@/components/ui";
import type { Loaded } from "@/components/useLoad";
import { useT } from "@/i18n";
import { settingsForms } from "@/i18n/settingsForms";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { Panel } from "./parts";

export function ReminderSettings({
  settings,
  secretsLink,
  onChanged,
}: {
  settings: Loaded<WorkspaceSettings>;
  /** The link to the access keys' panel (frame 7b's button). */
  secretsLink: CardLink;
  onChanged: (saved: WorkspaceSettings) => void;
}) {
  const t = useT(settingsForms);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function change(value: boolean) {
    setBusy(true);
    setError(null);
    try {
      onChanged(await ok(api.PATCH("/api/workspace/settings", { body: { reminder_emails: value } })));
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Loading state={settings}>
      {(current) => (
        <>
          {current.reminder_emails_available ? (
            <PanelHead eyebrow={t.eyebrowMail} />
          ) : (
            <PanelHead
              eyebrow={t.eyebrowMail}
              tone="ckl"
              number={current.reminder_emails ? t.stateAnShort : t.stateAusShort}
              chips={<Chip tone="warn">{t.sendingMissing}</Chip>}
              sub={t.remindersLine}
            />
          )}
          <PanelBody>
            <Panel tone="ckl" letter="R" title={t.reminders}>
              <div className="st-switch-row">
                <strong>{current.reminder_emails ? t.on : t.off}</strong>
                <Toggle on={current.reminder_emails} label={t.reminders} tone="ckl" disabled={busy} onChange={(value) => void change(value)} />
              </div>
              <p className="st-text">{t.remindersText}</p>
            </Panel>
            <Panel tone="ckl" letter="W" title={t.remindersContentTitle}>
              <p className="st-text">{t.remindersContentText}</p>
            </Panel>
            {current.reminder_emails_available ? null : (
              <Panel tone="warn" letter="!" title={t.sendingNotSetUp}>
                <p className="st-text" data-testid="reminder-emails-unavailable">
                  {t.remindersUnavailable}
                </p>
              </Panel>
            )}
            <ErrorNotice error={error} />
            {current.reminder_emails_available ? null : (
              <div className="st-full">
                <Button link={secretsLink}>{t.openSecrets}</Button>
              </div>
            )}
          </PanelBody>
        </>
      )}
    </Loading>
  );
}
