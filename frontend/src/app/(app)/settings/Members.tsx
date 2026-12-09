"use client";

// Mitglieder und Einladungen (§6.7, §10.6; phase 10 §7.40 D558, mockup 35f frames 4 and 5): the
// household's members (GET /auth/members: enrolled or only invited), the open invitations with
// „Zurückziehen“, and inviting one. POST /auth/invites answers with the enrollment link exactly
// once; it is shown in the panel „Einladung“ with a copy button and never again (GET
// /auth/invites lists pending invites without it). The link is a bearer secret until used: hand it
// over directly, not in a group chat.
import { useState, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import type { Invite, Member } from "@/api/schemas";
import { useAuth } from "@/auth/AuthGate";
import { Field, FormBanner, useFormErrors } from "@/components/form";
import { Button, Buttons, Chip, FigureRow, PanelBody, PanelHead } from "@/components/kit";
import type { Loaded } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { settingsForms } from "@/i18n/settingsForms";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { Letter, Panel, PlainCard } from "./parts";

const KEYS = ["email", "display_name"] as const;

/** The members who signed in once: their name, their login and the state of their passkey. */
export function MemberRows({ members }: { members: Member[] }) {
  const t = useT(settingsForms);
  const { me } = useAuth();
  return (
    <div className="st-items">
      {members.map((member) => (
        <FigureRow
          key={member.user.id}
          lead={<Letter tone="cmo">{member.user.display_name.slice(0, 1).toUpperCase()}</Letter>}
          label={
            <>
              {member.user.display_name}
              {member.user.id === me.user.id ? t.you : ""}
            </>
          }
          sub={t.memberLine(member.user.email)}
        />
      ))}
    </div>
  );
}

export function MembersPanel({
  members,
  invites,
  onInvited,
}: {
  members: Loaded<Member[]>;
  invites: Loaded<Invite[]>;
  onInvited: (invite: Invite) => void;
}) {
  const t = useT(settingsForms);
  const f = useFormat();
  const [error, setError] = useState<unknown>(null);
  const enrolled = members.data?.filter((member) => member.has_passkey);

  async function revoke(invite: Invite) {
    if (!window.confirm(t.revokeQuestion(invite.user.display_name))) return;
    setError(null);
    try {
      await ok(api.DELETE("/api/auth/invites/{invite_id}", { params: { path: { invite_id: invite.id } } }));
      invites.reload();
      members.reload();
    } catch (caught) {
      setError(caught);
    }
  }

  return (
    <>
      <PanelHead eyebrow={t.eyebrowSignIn} />
      <PanelBody>
        <Panel tone="cmo" letter="M" title={t.members} aside={enrolled ? enrolled.length : undefined}>
          <ErrorNotice error={members.error} />
          {enrolled ? <MemberRows members={enrolled} /> : null}
        </Panel>
        {invites.data && invites.data.length > 0 ? (
          <Panel tone="warn" letter="✉" title={t.openInvites} aside={invites.data.length}>
            {invites.data.map((invite) => (
              <div key={invite.id} className="st-item">
                <p className="st-item-title">{invite.user.display_name}</p>
                <p className="st-item-meta">{t.invitedLine(f.dateTime(invite.user.created_at), f.dateTime(invite.expires_at))}</p>
                <Buttons>
                  <Button secondary onClick={() => void revoke(invite)}>
                    {t.revoke}
                  </Button>
                </Buttons>
              </div>
            ))}
          </Panel>
        ) : null}
        <ErrorNotice error={invites.error ?? error} />
        <InviteForm onCreated={onInvited} />
      </PanelBody>
    </>
  );
}

function InviteForm({ onCreated }: { onCreated: (invite: Invite) => void }) {
  const t = useT(settingsForms);
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(KEYS);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    form.clear();
    try {
      const invite = await ok(api.POST("/api/auth/invites", { body: { email: email.trim(), display_name: displayName.trim() } }));
      setEmail("");
      setDisplayName("");
      onCreated(invite);
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="st-form" onSubmit={submit} noValidate>
      <PlainCard title={t.inviteMember}>
        <Field id="invite-name" label={t.name} errors={form.of("display_name")}>
          <input type="text" value={displayName} onChange={(e) => setDisplayName(e.target.value)} required autoComplete="off" />
        </Field>
        <Field id="invite-email" label={t.emailLogin} errors={form.of("email")}>
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="off" />
        </Field>
        <p className="st-plain">{t.inviteHint}</p>
      </PlainCard>
      <div className="st-full">
        <Button type="submit" disabled={busy}>
          {busy ? t.inviting : t.invite}
        </Button>
      </div>
      <FormBanner errors={form.errors} />
    </form>
  );
}

/** The panel „Einladung“ (frame 5): the link, shown once, with its copy button. */
export function InvitationPanel({ invite, onHide }: { invite: Invite; onHide: () => void }) {
  const t = useT(settingsForms);
  const f = useFormat();
  const [copied, setCopied] = useState<boolean | null>(null);
  const url = invite.enrollment_url ?? "";
  const name = invite.user.display_name;

  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      setCopied(false); // e.g. no clipboard permission: the link can still be selected
    }
  }

  return (
    <>
      <PanelHead
        eyebrow={t.eyebrowMembers}
        tone="up"
        number={t.linkReady}
        chips={
          <>
            <Chip tone="up">{t.forPerson(name)}</Chip>
            <Chip nb>{t.validUntil(f.dateTime(invite.expires_at))}</Chip>
          </>
        }
        sub={t.shownOnce}
      />
      <PanelBody>
        <PlainCard title={t.inviteLinkTitle}>
          <p className="st-link" data-testid="enrollment-url">
            {url}
          </p>
          <p className="st-plain">{t.inviteLinkHint(name)}</p>
        </PlainCard>
        {copied === true ? <p className="st-plain">{t.copied}</p> : null}
        {copied === false ? (
          <PlainCard title={t.copyFailedTitle}>
            <p className="st-text">{t.copyLinkFailed}</p>
          </PlainCard>
        ) : null}
        <Buttons>
          <Button onClick={() => void copy()}>{t.copyLink}</Button>
          <Button secondary onClick={onHide}>
            {t.hide}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}
