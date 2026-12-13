"use client";

// KI (docs/phases/phase-2.md D16, D26, D42; phase 10 §7.40 D559, mockup 35f frame 6): the
// workspace's AI switches, one card each with the switch in its head and its explanation. GET
// /workspace/settings reads them (once, on the page); a switch sends PATCH with only its own
// setting, and the API records the change as a workspace.settings_changed event. All start off.
// Phase 6 D168 adds „Private Konten mit KI zuordnen“: switching it on counts as the switching
// member's consent, the other member consents by their own click (POST
// /workspace/settings/ai-consent), and the switch takes effect only once every member consented.
// Phase 10 §7.59 1 (D666): „Anbieter“, Claude or Gemini über Google Cloud, one at a time; a
// change is its own workspace.ai_provider_changed event and clears the „KI ist aus“ streak.
import { useState } from "react";

import { api, ok } from "@/api/client";
import type { Member, WorkspaceSettings } from "@/api/schemas";
import { useAuth } from "@/auth/AuthGate";
import { Button, PanelBody, PanelHead, Toggle } from "@/components/kit";
import { Loading } from "@/components/ui";
import type { Loaded } from "@/components/useLoad";
import { useT } from "@/i18n";
import { settingsForms } from "@/i18n/settingsForms";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { Letter, Panel } from "./parts";

type Setting = "ai_tenant_documents" | "auto_accept_llm" | "ai_private_accounts" | "ai_provider"; // reminder_emails: ReminderSettings
type Provider = WorkspaceSettings["ai_provider"];
const PROVIDERS: readonly NonNullable<Provider>[] = ["anthropic", "gemini_vertex"];

export function AiSettings({
  settings,
  members,
  onChanged,
}: {
  settings: Loaded<WorkspaceSettings>;
  members: Loaded<Member[]>;
  /** The saved settings, so the first page's „2 von 3 an“ follows at once. */
  onChanged: (saved: WorkspaceSettings) => void;
}) {
  const t = useT(settingsForms);
  const { me } = useAuth();
  const [busy, setBusy] = useState<Setting | "consent" | null>(null);
  const [error, setError] = useState<unknown>(null);

  async function save(token: Setting | "consent", request: Promise<WorkspaceSettings>) {
    setBusy(token);
    setError(null);
    try {
      onChanged(await request);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Loading state={settings}>
      {(current) => (
        <>
          <PanelHead eyebrow={t.eyebrowAi} />
          <PanelBody>
            <Panel
              tone="kb"
              letter="K"
              title={t.provider}
              aside={
                <select
                  aria-label={t.provider}
                  value={current.ai_provider ?? "anthropic"}
                  disabled={busy !== null}
                  onChange={(e) =>
                    void save("ai_provider", ok(api.PATCH("/api/workspace/settings", { body: { ai_provider: e.target.value as Provider } })))
                  }
                >
                  {PROVIDERS.map((value) => (
                    <option key={value} value={value}>
                      {value === "anthropic" ? t.providerAnthropic : t.providerGemini}
                    </option>
                  ))}
                </select>
              }
            >
              <p className="st-text">{t.providerText}</p>
            </Panel>
            {(
              [
                { setting: "ai_tenant_documents", letter: "M", label: t.tenantDocuments, text: t.tenantDocumentsText(current.ai_provider === "gemini_vertex") },
                { setting: "auto_accept_llm", letter: "A", label: t.autoAccept, text: t.autoAcceptText },
              ] as const
            ).map(({ setting, letter, label, text }) => (
              <Panel
                key={setting}
                tone="kb"
                letter={letter}
                title={label}
                aside={
                  <Toggle
                    on={current[setting]}
                    label={label}
                    tone="kb"
                    disabled={busy !== null}
                    onChange={(value) => void save(setting, ok(api.PATCH("/api/workspace/settings", { body: { [setting]: value } })))}
                  />
                }
              >
                <p className="st-text">{text}</p>
              </Panel>
            ))}
            <PrivateAccounts
              settings={current}
              members={members.data ?? []}
              meId={me.user.id}
              busy={busy !== null}
              onSwitch={(value) => void save("ai_private_accounts", ok(api.PATCH("/api/workspace/settings", { body: { ai_private_accounts: value } })))}
              onConsent={() => void save("consent", ok(api.POST("/api/workspace/settings/ai-consent")))}
            />
            <ErrorNotice error={error} />
          </PanelBody>
        </>
      )}
    </Loading>
  );
}

/** „Private Konten mit KI zuordnen“ (phase 6 D168): the switch, who has consented, and the
 * signed-in member's own „Ich stimme zu“ while the switch is on and their consent is missing. */
function PrivateAccounts({
  settings,
  members,
  meId,
  busy,
  onSwitch,
  onConsent,
}: {
  settings: WorkspaceSettings;
  members: Member[];
  meId: string;
  busy: boolean;
  onSwitch: (value: boolean) => void;
  onConsent: () => void;
}) {
  const t = useT(settingsForms);
  const on = settings.ai_private_accounts;
  const consented = new Set(settings.ai_private_accounts_consented_by ?? []);
  const enrolled = members.filter((member) => member.has_passkey);
  const status = !on ? null : settings.ai_private_accounts_active ? t.privateActive : t.privateNoConsent;
  return (
    <Panel
      tone="kb"
      letter="P"
      title={t.privateAccounts}
      aside={<Toggle on={on} label={t.privateAccounts} tone="kb" disabled={busy} onChange={onSwitch} />}
    >
      <p className="st-text">{t.privateAccountsText(settings.ai_provider === "gemini_vertex")}</p>
      {on ? (
        <div className="st-items">
          {enrolled.map((member) => {
            const done = consented.has(member.user.id);
            return (
              <div key={member.user.id} className={done ? "st-row" : "st-row st-warn"}>
                <div className="k-row k-two">
                  <span className="k-label">
                    <Letter tone="kb" warn={!done}>
                      {done ? "✓" : "!"}
                    </Letter>
                    <span>
                      {member.user.display_name}
                      {member.user.id === meId ? t.youFormal : ""}
                      <span className="k-sub">{done ? t.consented : t.consentMissing}</span>
                    </span>
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      ) : null}
      {on && !consented.has(meId) ? (
        <div>
          <Button disabled={busy} onClick={onConsent}>
            {t.iConsent}
          </Button>
        </div>
      ) : null}
      {status ? <p className="st-plain">{status}</p> : null}
    </Panel>
  );
}
