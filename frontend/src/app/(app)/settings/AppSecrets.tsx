"use client";

// Zugangsschlüssel (API keys) (docs/phases/phase-6.md D260; phase 10 §7.40 D561, mockup 35f frames
// 10 to 12): the provider keys, addresses and mail settings a member may type in the app instead
// of the server configuration (Scaleway). GET /app-secrets lists each name with where its value
// comes from now; PUT stores a value encrypted, DELETE falls back to the server's variable. A
// secret is typed into a password field, sent once and never shown again: the API never returns
// it. A name that is not secret (the sender address, the inbox's user, address and label, the TEM
// project) is shown back. What is not readable comes first; per key the place of the value and the
// buttons „Ändern“ / „Löschen“ or „Eintragen“; „Ändern“ and „Eintragen“ open the key's panel.
import { useEffect, useState, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import type { AppSecretGroup, AppSecretSource, AppSecretState } from "@/api/schemas";
import { Field } from "@/components/form";
import { Button, Buttons, Chip, Fold, PanelBody, PanelHead, type CardLink } from "@/components/kit";
import { APP_SECRETS_ANCHOR } from "@/components/labels";
import { Loading } from "@/components/ui";
import type { Loaded } from "@/components/useLoad";
import { localized, useT } from "@/i18n";
import { common } from "@/i18n/common";
import { settingsForms } from "@/i18n/settingsForms";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { Panel, PlainCard } from "./parts";

export type SecretList = { secrets: AppSecretState[] };

/** The id of a key's panel (`#d-setting-key-<name>`). */
export const secretPanelId = (name: string) => `key-${name}`;

/** The keys the server's own key can no longer decrypt: the page counts them on its row. */
export function unreadableKeys(list: AppSecretState[]): AppSecretState[] {
  return list.filter((row) => row.source === "unreadable");
}

const groupNames = (t: typeof settingsForms.de): Record<AppSecretGroup, string> => ({
  ai: t.groupAi,
  chains: t.groupChains,
  bank: t.groupBank,
  mail: t.groupMail,
  elster: t.groupElster,
});

const GROUPS = localized(groupNames(settingsForms.de), groupNames(settingsForms.en));

const sourceTexts = (t: typeof settingsForms.de): Record<AppSecretSource, string> => ({
  app: t.sourceApp,
  container: t.sourceContainer,
  none: t.sourceNone,
  unreadable: t.sourceUnreadable,
});

const SOURCE_TEXT = localized(sourceTexts(settingsForms.de), sourceTexts(settingsForms.en));

const FOLD_OVER = 5; // a group over five keys shows four and folds the rest (frame 11)
const FOLD_SHOWN = 4;

const typedInApp = (row: AppSecretState) => row.source === "app" || row.source === "unreadable";

export function AppSecrets({ secrets, keyLink }: { secrets: Loaded<SecretList>; keyLink: (name: string) => CardLink }) {
  return <Loading state={secrets}>{(fetched) => <SecretList rows={fetched.secrets} keyLink={keyLink} onChanged={secrets.reload} />}</Loading>;
}

function SecretList({ rows, keyLink, onChanged }: { rows: AppSecretState[]; keyLink: (name: string) => CardLink; onChanged: () => void }) {
  const t = useT(settingsForms);
  const [error, setError] = useState<unknown>(null);

  // Zu prüfen's „Zugangsschlüssel öffnen“ (D260 amended (9)) links to the heading; the cards
  // above it load at their own pace, so the jump is made again once this list is shown.
  useEffect(() => {
    if (window.location.hash === `#${APP_SECRETS_ANCHOR}`) {
      document.getElementById(APP_SECRETS_ANCHOR)?.scrollIntoView({ block: "start" });
    }
  }, []);

  const broken = unreadableKeys(rows);
  const groups = (Object.keys(GROUPS) as AppSecretGroup[]).filter((group) => rows.some((row) => row.group === group));

  async function remove(row: AppSecretState) {
    if (!window.confirm(t.deleteSecret(row.label))) return;
    setError(null);
    try {
      await ok(api.DELETE("/api/app-secrets/{name}", { params: { path: { name: row.name } } }));
      onChanged();
    } catch (caught) {
      setError(caught);
    }
  }

  return (
    <>
      <PanelHead eyebrow={t.eyebrowSettings} />
      <PanelBody>
        <PlainCard title={t.secretsHowTitle}>
          <p className="st-text">{t.secretsIntro}</p>
        </PlainCard>
        {broken.length > 0 ? (
          <Panel tone="warn" letter="!" title={t.unreadableTitle(broken.length)}>
            <p className="st-text">{t.unreadableText(broken.map((row) => row.label).join(", "))}</p>
          </Panel>
        ) : null}
        {groups.map((group) => {
          // what is not readable first, then the order the server lists
          const inGroup = rows.filter((row) => row.group === group);
          const ordered = [...inGroup.filter((row) => row.source === "unreadable"), ...inGroup.filter((row) => row.source !== "unreadable")];
          const cards = ordered.map((row) => <SecretRow key={row.name} row={row} keyLink={keyLink} onRemove={() => void remove(row)} />);
          return (
            <Panel key={group} tone="kp" letter={GROUPS[group].slice(0, 1)} title={GROUPS[group]} aside={inGroup.length}>
              {cards.length > FOLD_OVER ? (
                <Fold more={cards.slice(FOLD_SHOWN)} openLabel={`${t.allKeys(cards.length)} ▾`} closeLabel={`${t.fewerKeys} ▴`}>
                  {cards.slice(0, FOLD_SHOWN)}
                </Fold>
              ) : (
                cards
              )}
            </Panel>
          );
        })}
        <ErrorNotice error={error} />
      </PanelBody>
    </>
  );
}

/** The word for where a key's value comes from, as a chip (frame 10). */
function SourceChip({ source }: { source: AppSecretSource }) {
  if (source === "app") return <Chip tone="up">{SOURCE_TEXT[source]}</Chip>;
  if (source === "unreadable") return <Chip tone="warn">{SOURCE_TEXT[source]}</Chip>;
  if (source === "none") return <Chip neutral>{SOURCE_TEXT[source]}</Chip>;
  return <Chip nb>{SOURCE_TEXT[source]}</Chip>;
}

function SecretRow({ row, keyLink, onRemove }: { row: AppSecretState; keyLink: (name: string) => CardLink; onRemove: () => void }) {
  const t = useT(settingsForms);
  const typed = typedInApp(row);
  return (
    <div className={row.source === "unreadable" ? "st-key st-warn" : "st-key"} data-testid={`app-secret-${row.name}`}>
      <p className="st-key-name">{row.label}</p>
      <SourceChip source={row.source} />
      <p className="st-key-purpose">{row.purpose}</p>
      {!row.secret && row.value ? <p className="st-key-value">{row.value}</p> : null}
      <Buttons>
        <Button link={keyLink(row.name)}>{typed ? t.change : t.enter}</Button>
        {typed ? (
          <Button secondary onClick={onRemove}>
            {t.delete}
          </Button>
        ) : null}
      </Buttons>
    </div>
  );
}

/** The panel of one key (frame 12): its state, the way to type it, and the field. The value is
 * sent once and never shown again. */
export function SecretPanel({ row, onSaved, onClose }: { row: AppSecretState; onSaved: () => void; onClose: () => void }) {
  const t = useT(settingsForms);
  const c = useT(common);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const inputId = `app-secret-${row.name}`;
  const unreadable = row.source === "unreadable";
  const title = unreadable ? t.enterAgain : typedInApp(row) ? t.newValue : t.enterValue;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await ok(api.PUT("/api/app-secrets/{name}", { params: { path: { name: row.name } }, body: { value } }));
      setValue("");
      onSaved();
      onClose();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PanelHead
        eyebrow={t.eyebrowKey(GROUPS[row.group])}
        tone={unreadable ? "kp" : "accent"}
        number={unreadable ? t.notReadable : SOURCE_TEXT[row.source]}
        chips={
          <>
            <Chip nb>{row.label}</Chip>
            <Chip nb>{GROUPS[row.group]}</Chip>
          </>
        }
        sub={row.purpose}
      />
      <PanelBody>
        {unreadable ? (
          <Panel tone="warn" letter="!" title={t.unreadableShort}>
            <p className="st-text">{t.unreadable}</p>
          </Panel>
        ) : null}
        <form className="st-form" onSubmit={save}>
          <PlainCard title={title}>
            <Field id={inputId} label={row.label}>
              <input
                type={row.secret ? "password" : "text"}
                value={value}
                onChange={(event) => setValue(event.target.value)}
                autoComplete={row.secret ? "new-password" : "off"}
                spellCheck={false}
                required
              />
            </Field>
            {row.secret ? <p className="st-plain">{t.sentOnce}</p> : null}
            <p className="st-plain">{t.orVariable(row.variable)}</p>
          </PlainCard>
          <Buttons>
            <Button type="submit" disabled={busy || value.trim() === ""}>
              {busy ? t.saving : c.save}
            </Button>
            <Button secondary onClick={onClose} disabled={busy}>
              {c.cancel}
            </Button>
          </Buttons>
          <ErrorNotice error={error} />
        </form>
      </PanelBody>
    </>
  );
}
