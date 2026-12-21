"use client";

// Einstellungen (§9.1, §6.7; phase 10 mockup 24, redesigned as mockup 35f, §7.40): the household as
// a card on top (members, passkeys, open invitations), then one card per group with its rows, the
// state of each on the right („an“, „Deutsch“, „2 von 3 an“, „1 · 2“), and the bank connections
// and access keys as cards. Every row opens its panel beside the list (D267): Darstellung and
// Sprache (D283, D284), the passkeys and members (invite → one-time enrollment link), the AI
// switches (docs/phases/phase-2.md D42), the reminder email switch (docs/phases/phase-5.md D123),
// the email-in address (docs/phases/phase-5.md §5.2), the bank connections (§7.40 D557) and the
// provider keys typed in the app (docs/phases/phase-6.md D260), each key opening its own panel.
// „Hinweis-Modus“ is gone from the screen (D556). Phase 12 step 5 (mockup 35f section 8): a row
// „ELSTER ›“ opens Einstellungen › ELSTER (components/elsterSettings.tsx), whose forms open on top. What the first page shows is read once, here,
// and handed to the panels, so a change in a panel moves the state on the right at once. The old
// anchors `#ki` and `#zugangsschluessel` (links from Zu prüfen and Planung) open their group's
// panel and keep their URL; closing that panel drops the anchor.
import { useState, useSyncExternalStore, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { EmergencyFolderSummary, Invite, PushConfigResponse, WorkspaceSettings } from "@/api/schemas";
import { useAuth } from "@/auth/AuthGate";
import { DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
import { ElsterSettingsBody } from "@/components/elsterSettings";
import { Button, Chip, MainCard } from "@/components/kit";
import { AI_SETTINGS_ANCHOR, APP_SECRETS_ANCHOR } from "@/components/labels";
import { useLoad, type Loaded } from "@/components/useLoad";
import { useLocale, useT } from "@/i18n";
import { elsterSettings } from "@/i18n/elster";
import { emergencyFolder as emergencyMessages } from "@/i18n/emergencyFolder";
import { pushSettingsMessages } from "@/i18n/pushSettings";
import { settings as messages } from "@/i18n/settings";
import { settingsForms } from "@/i18n/settingsForms";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { openChildDetail } from "@/lib/detailHash";
import { useTheme } from "@/lib/theme";

import { AiSettings } from "./AiSettings";
import { AppearanceSettings } from "./AppearanceSettings";
import { AppSecrets, SecretPanel, secretPanelId, unreadableKeys } from "./AppSecrets";
import { BanksCard, BanksPanel } from "./BankConnections";
import { EmergencyFolderPanel } from "./EmergencyFolder";
import { InboxAddress } from "./InboxAddress";
import { InvitationPanel, MembersPanel } from "./Members";
import { Panel, StateRow } from "./parts";
import { PasskeysPanel } from "./Passkeys";
import { activePushCategoryCount, PushSettings } from "./PushSettings";
import { ReminderSettings } from "./ReminderSettings";

const loadSettings = () => ok(api.GET("/api/workspace/settings"));
const loadMembers = () => ok(api.GET("/api/auth/members"));
const loadPasskeys = () => ok(api.GET("/api/auth/passkeys"));
const loadInvites = () => ok(api.GET("/api/auth/invites"));
const loadSecrets = () => ok(api.GET("/api/app-secrets"));
const loadInbox = () => ok(api.GET("/api/inbound-mail/address"));
const loadBanks = () => ok(api.GET("/api/bank-connections"));
const loadEmergencyFolder = () => ok(api.GET("/api/emergency-folder"));
const loadPushConfig = () => ok(api.GET("/api/push/config"));

type Group =
  | "theme"
  | "language"
  | "passkeys"
  | "members"
  | "invitation"
  | "ai"
  | "reminders"
  | "push"
  | "inbox"
  | "banks"
  | "secrets"
  | "elster"
  | "emergency_folder";
const GROUPS: readonly Group[] = [
  "theme",
  "language",
  "passkeys",
  "members",
  "invitation",
  "ai",
  "reminders",
  "push",
  "inbox",
  "banks",
  "secrets",
  "elster",
  "emergency_folder",
];
const KEY_PREFIX = "key-";

/** The old in-page anchors, which other screens still link to. */
const LEGACY: Record<string, Group> = { [AI_SETTINGS_ANCHOR]: "ai", [APP_SECRETS_ANCHOR]: "secrets" };

function subscribeHash(listener: () => void): () => void {
  window.addEventListener("hashchange", listener);
  window.addEventListener("popstate", listener);
  return () => {
    window.removeEventListener("hashchange", listener);
    window.removeEventListener("popstate", listener);
  };
}

function legacyGroup(): Group | null {
  return LEGACY[window.location.hash.replace(/^#/, "")] ?? null;
}

function useLegacyGroup(): Group | null {
  return useSyncExternalStore(subscribeHash, legacyGroup, () => null);
}

function dropLegacyAnchor(): void {
  window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

export default function SettingsPage() {
  const t = useT(messages);
  const forms = useT(settingsForms);
  const e = useT(elsterSettings);
  const ef = useT(emergencyMessages);
  const ps = useT(pushSettingsMessages);
  const { signOut } = useAuth();
  const theme = useTheme();
  const locale = useLocale();
  const detail = useDetail("setting");
  const legacy = useLegacyGroup();
  const [signOutError, setSignOutError] = useState<unknown>(null);
  const [created, setCreated] = useState<Invite | null>(null);

  // What the first page shows, read once (seven small reads in parallel) and handed to the panels.
  const settingsLoad = useLoad(loadSettings);
  const [savedSettings, setSavedSettings] = useState<WorkspaceSettings | null>(null);
  const settings: Loaded<WorkspaceSettings> = { ...settingsLoad, data: savedSettings ?? settingsLoad.data };
  const members = useLoad(loadMembers);
  const passkeys = useLoad(loadPasskeys);
  const invites = useLoad(loadInvites);
  const secrets = useLoad(loadSecrets);
  const inbox = useLoad(loadInbox);
  const banks = useLoad(loadBanks);
  const emergencyLoad = useLoad(loadEmergencyFolder);
  const [savedEmergency, setSavedEmergency] = useState<EmergencyFolderSummary | null>(null);
  const emergencyFolder: Loaded<EmergencyFolderSummary> = {
    ...emergencyLoad,
    data: savedEmergency ?? emergencyLoad.data,
  };
  const pushLoad = useLoad(loadPushConfig);
  const [savedPush, setSavedPush] = useState<PushConfigResponse | null>(null);
  const pushConfig: Loaded<PushConfigResponse> = {
    ...pushLoad,
    data: savedPush ?? pushLoad.data,
  };

  const secretRows = secrets.data?.secrets;
  const selectedKey = detail.id?.startsWith(KEY_PREFIX) ? detail.id.slice(KEY_PREFIX.length) : null;
  const keyRow = selectedKey ? secretRows?.find((row) => row.name === selectedKey) : undefined;
  const fromDetail = (GROUPS as readonly string[]).includes(detail.id ?? "") ? (detail.id as Group) : null;
  // The invitation's link exists only in this page view (it is shown once): after a reload the
  // panel is the members' again.
  const selected: Group | "key" | null = keyRow ? "key" : fromDetail === "invitation" && !created ? "members" : (fromDetail ?? legacy);
  const close = legacy && !detail.id ? dropLegacyAnchor : detail.close;

  const enrolled = members.data?.filter((member) => member.has_passkey);
  const aiOn = settings.data
    ? [settings.data.ai_tenant_documents, settings.data.auto_accept_llm, settings.data.ai_private_accounts_active].filter(Boolean).length
    : null;
  const unreadable = secretRows ? unreadableKeys(secretRows).length : 0;
  const themeLabel = theme === "light" ? t.themeLight : theme === "dark" ? t.themeDark : t.themeSystem;
  const emergencyAccounts = emergencyFolder.data
    ? emergencyFolder.data.bank_accounts_count + emergencyFolder.data.depots_count + emergencyFolder.data.crypto_accounts_count
    : null;
  const emergencyState =
    emergencyFolder.data && emergencyAccounts !== null
      ? ef.rowState(emergencyAccounts, emergencyFolder.data.properties_count)
      : undefined;
  const pushSubs = pushConfig.data?.subscriptions ?? [];
  const pushState = pushConfig.data
    ? pushSubs.length > 0
      ? ps.rowState(pushSubs.length, activePushCategoryCount(pushConfig.data))
      : ps.rowStateOff
    : undefined;

  const titles: Record<Group, string> = {
    theme: t.appearanceGroup,
    language: t.appearanceGroup,
    passkeys: t.passkeys,
    members: forms.members,
    invitation: forms.invitation,
    ai: t.aiSwitches,
    reminders: t.reminders,
    push: ps.rowTitle,
    inbox: t.inbox,
    banks: t.banksTitle,
    secrets: t.secretsTitle,
    elster: e.title,
    emergency_folder: ef.title,
  };
  // Panels opened from inside a panel stack on it; their „‹ …“ names this panel.
  const child = (id: string, parent: string) => detail.childLinkProps(id, parent);

  let title: ReactNode = "";
  let body: ReactNode = null;
  switch (selected) {
    case "theme":
    case "language":
      title = titles[selected];
      body = <AppearanceSettings />;
      break;
    case "passkeys":
      title = titles.passkeys;
      body = <PasskeysPanel passkeys={passkeys} members={members} onInvite={() => openChildDetail("setting", "members", titles.passkeys)} />;
      break;
    case "members":
      title = titles.members;
      body = (
        <MembersPanel
          members={members}
          invites={invites}
          onInvited={(invite) => {
            setCreated(invite);
            invites.reload();
            members.reload();
            openChildDetail("setting", "invitation", titles.members);
          }}
        />
      );
      break;
    case "invitation":
      title = titles.invitation;
      body = created ? (
        <InvitationPanel
          invite={created}
          onHide={() => {
            setCreated(null);
            detail.back();
          }}
        />
      ) : null;
      break;
    case "ai":
      title = titles.ai;
      body = (
        <div id={AI_SETTINGS_ANCHOR}>
          <AiSettings settings={settings} members={members} onChanged={setSavedSettings} />
        </div>
      );
      break;
    case "reminders":
      title = titles.reminders;
      body = <ReminderSettings settings={settings} secretsLink={child("secrets", titles.reminders)} onChanged={setSavedSettings} />;
      break;
    case "push":
      title = titles.push;
      body = <PushSettings config={pushConfig} onChanged={setSavedPush} />;
      break;
    case "inbox":
      title = titles.inbox;
      body = <InboxAddress inbox={inbox} secretsLink={child("secrets", titles.inbox)} />;
      break;
    case "banks":
      title = titles.banks;
      body = <BanksPanel banks={banks} />;
      break;
    case "secrets":
      title = titles.secrets;
      body = <AppSecrets secrets={secrets} keyLink={(name) => child(secretPanelId(name), titles.secrets)} />;
      break;
    case "elster":
      title = titles.elster;
      body = <ElsterSettingsBody />;
      break;
    case "emergency_folder":
      title = titles.emergency_folder;
      body = <EmergencyFolderPanel folder={emergencyFolder} onSaved={setSavedEmergency} />;
      break;
    case "key":
      title = keyRow?.label ?? "";
      body = keyRow ? <SecretPanel row={keyRow} onSaved={secrets.reload} onClose={detail.back} /> : null;
      break;
  }
  const panel =
    selected && body ? (
      <DetailPanel title={title} backLabel={t.title} onClose={close}>
        {body}
      </DetailPanel>
    ) : null;

  const link = (id: Group) => detail.linkProps(id);

  return (
    <section>
      <h1>{t.title}</h1>
      <DetailLayout panel={panel}>
        <div className="st-wrap">
          <div className="st-list">
            <div className="st-col">
              <MainCard
                title={t.householdTitle}
                icon="H"
                tone="cmo"
                number={enrolled ? t.members(enrolled.length) : "–"}
                chips={
                  <>
                    {passkeys.data ? <Chip nb>{t.passkeyCount(passkeys.data.length)}</Chip> : null}
                    {invites.data && invites.data.length > 0 ? <Chip tone="warn">{t.invitesOpen(invites.data.length)}</Chip> : null}
                  </>
                }
                sub={t.householdLine}
                link={link("passkeys")}
              />
              <Panel tone="kf" letter="D" title={t.appearanceGroup}>
                <div className="st-rows">
                  <StateRow link={link("theme")} tone="kf" letter="☼" title={t.appearance} hint={t.appearanceHint} state={themeLabel} />
                  <StateRow
                    link={link("language")}
                    tone="kf"
                    letter="A"
                    title={t.language}
                    hint={t.deviceOnly}
                    state={locale === "de" ? t.languageGerman : t.languageEnglish}
                  />
                </div>
              </Panel>
              <Panel tone="cmo" letter="A" title={t.signInGroup}>
                <div className="st-rows">
                  <StateRow
                    link={link("passkeys")}
                    tone="cmo"
                    letter="P"
                    title={t.passkeys}
                    hint={t.passkeysHint}
                    state={enrolled && passkeys.data ? `${enrolled.length} · ${passkeys.data.length}` : undefined}
                  />
                </div>
              </Panel>
            </div>
            <div className="st-col">
              <Panel tone="kb" letter="K" title={t.aiGroup}>
                <div className="st-rows">
                  <StateRow
                    link={link("ai")}
                    tone="kb"
                    letter="S"
                    title={t.aiSwitches}
                    hint={t.aiSwitchesHint}
                    state={aiOn === null ? undefined : t.aiState(aiOn, 3)}
                  />
                </div>
              </Panel>
              <Panel tone="ckl" letter="E" title={t.mailGroup}>
                <div className="st-rows">
                  <StateRow
                    link={link("reminders")}
                    tone="ckl"
                    letter="R"
                    title={t.reminders}
                    hint={t.remindersHint}
                    state={settings.data ? (settings.data.reminder_emails ? t.stateOn : t.stateOff) : undefined}
                  />
                  <StateRow
                    link={link("push")}
                    tone="ckl"
                    letter="B"
                    title={ps.rowTitle}
                    hint={ps.rowHint}
                    state={pushState}
                  />
                  <StateRow
                    link={link("inbox")}
                    tone="ckl"
                    letter="P"
                    title={t.inbox}
                    state={inbox.data ? (inbox.data.configured ? t.stateOn : t.stateOff) : undefined}
                  />
                </div>
              </Panel>
              <BanksCard banks={banks} link={link("banks")} />
              <Panel tone="cdr" letter="S" title={e.group}>
                <div className="st-rows">
                  <StateRow link={link("elster")} tone="cdr" letter="E" title={e.title} hint={e.rowHint} />
                </div>
              </Panel>
              <Panel tone="accent" letter="N" title={ef.group}>
                <div className="st-rows">
                  <StateRow
                    link={link("emergency_folder")}
                    tone="accent"
                    letter="N"
                    title={ef.title}
                    hint={ef.rowHint}
                    state={emergencyState}
                  />
                </div>
              </Panel>
              <Panel tone="kp" letter="Z" title={t.secretsGroup}>
                <div className="st-rows">
                  <StateRow
                    link={link("secrets")}
                    tone="kp"
                    letter="Z"
                    title={t.secrets}
                    hint={`${t.secretsHint}${unreadable > 0 ? t.secretsUnreadable(unreadable) : ""}`}
                    warn={unreadable > 0}
                  />
                </div>
              </Panel>
              <div className="st-signout">
                <Button secondary onClick={() => signOut().catch(setSignOutError)}>
                  {t.signOut}
                </Button>
                <Button secondary onClick={() => signOut(true).catch(setSignOutError)}>
                  {t.signOutEverywhere}
                </Button>
              </div>
              <p className="st-plain">{t.signOutNote}</p>
              <ErrorNotice error={signOutError} />
            </div>
          </div>
        </div>
      </DetailLayout>
    </section>
  );
}
