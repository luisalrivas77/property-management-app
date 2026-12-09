"use client";

// „Passkeys und Mitglieder“ (phase 10 §7.40 D558, mockup 35f frames 3 and 13): the household's
// passkeys as one card with „Umbenennen“ and „Entfernen“ (the last one cannot be removed), the
// members as a card, „Passkey hinzufügen“ and „Mitglied einladen“ (which opens the panel
// „Mitglieder“ on top). The page reads the lists once and passes them in; a change here reloads
// the passkeys, so the first page's count follows.
import { useState } from "react";

import { api, ok } from "@/api/client";
import type { Member, Passkey } from "@/api/schemas";
import { useAuth } from "@/auth/AuthGate";
import { addPasskey, defaultPasskeyLabel } from "@/auth/passkeys";
import { Button, Buttons, Chip, PanelBody, PanelHead } from "@/components/kit";
import type { Loaded } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { settingsForms } from "@/i18n/settingsForms";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { Panel } from "./parts";
import { RenamePasskey } from "./RenamePasskey";
import { MemberRows } from "./Members";

const MAX_LABEL_LENGTH = 100; // auth_passkey.label CHECK

export function PasskeysPanel({
  passkeys,
  members,
  onInvite,
}: {
  passkeys: Loaded<Passkey[]>;
  members: Loaded<Member[]>;
  onInvite: () => void;
}) {
  const t = useT(settingsForms);
  return (
    <>
      <PanelHead eyebrow={t.eyebrowSignIn} />
      <PanelBody>
        <PasskeyList passkeys={passkeys} />
        <MemberCard members={members} />
        <AddPasskey onAdded={passkeys.reload} />
        <Buttons>
          <Button secondary onClick={onInvite}>
            {t.inviteMember}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

function PasskeyList({ passkeys }: { passkeys: Loaded<Passkey[]> }) {
  const t = useT(settingsForms);
  const f = useFormat();
  const { me } = useAuth();
  const [rowError, setRowError] = useState<unknown>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const list = passkeys.data;

  async function remove(passkey: Passkey) {
    const current = passkey.id === me.session.passkey_id;
    const question = current ? t.removeCurrent(passkey.label) : t.removeOther(passkey.label);
    if (!window.confirm(question)) return;
    setRemoving(passkey.id);
    setRowError(null);
    try {
      await ok(api.DELETE("/api/auth/passkeys/{passkey_id}", { params: { path: { passkey_id: passkey.id } } }));
      passkeys.reload(); // a 401 here (it was this session's passkey) goes to /login
    } catch (error) {
      setRowError(error);
    } finally {
      setRemoving(null);
    }
  }

  return (
    <>
      <Panel tone="cmo" letter="P" title={t.yourPasskeys} aside={list ? list.length : undefined}>
        <ErrorNotice error={passkeys.error} />
        {list?.map((passkey) => (
          <div key={passkey.id} className="st-item" data-testid={`passkey-${passkey.id}`}>
            {renaming === passkey.id ? (
              <RenamePasskey
                passkey={passkey}
                onDone={async (changed) => {
                  setRenaming(null);
                  if (changed) passkeys.reload();
                }}
              />
            ) : (
              <>
                <p className="st-item-title">
                  {passkey.label}
                  {passkey.id === me.session.passkey_id ? <Chip tone="up">{t.thisSession}</Chip> : null}
                </p>
                <p className="st-item-meta">{t.passkeyMeta(f.dateTime(passkey.created_at), passkey.backed_up, f.dateTime(passkey.last_used_at))}</p>
                <Buttons>
                  <Button secondary onClick={() => setRenaming(passkey.id)} disabled={renaming !== null || removing !== null}>
                    {t.rename}
                  </Button>
                  <Button
                    secondary
                    onClick={() => void remove(passkey)}
                    disabled={removing !== null || list.length === 1}
                    title={list.length === 1 ? t.lastPasskey : undefined}
                  >
                    {removing === passkey.id ? t.removing : t.remove}
                  </Button>
                </Buttons>
              </>
            )}
          </div>
        ))}
      </Panel>
      <ErrorNotice error={rowError} />
      <p className="st-plain">{t.lastPasskeyHint}</p>
    </>
  );
}

function MemberCard({ members }: { members: Loaded<Member[]> }) {
  const t = useT(settingsForms);
  const enrolled = members.data?.filter((member) => member.has_passkey);
  return (
    <Panel tone="cmo" letter="M" title={t.members} aside={enrolled ? enrolled.length : undefined}>
      <ErrorNotice error={members.error} />
      {enrolled ? <MemberRows members={enrolled} /> : null}
    </Panel>
  );
}

function AddPasskey({ onAdded }: { onAdded: () => void }) {
  const t = useT(settingsForms);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function add() {
    setBusy(true);
    setError(null);
    try {
      await addPasskey(defaultPasskeyLabel().slice(0, MAX_LABEL_LENGTH));
      onAdded();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="st-full">
      <Button onClick={() => void add()} disabled={busy}>
        {busy ? t.waitingForPasskey : t.addPasskey}
      </Button>
      <ErrorNotice error={error} />
    </div>
  );
}
