"use client";

// Einstellungen › ELSTER (phase 12 step 5, docs/phases/phase-12.md §12, §13; mockup 35f frames
// 17a–c, approved 15 Dec 2026): the certificate (none, or its holder, „gültig bis“, Ersetzen,
// Entfernen), Person A (the owner who sends, Q-O433 (a)), Personen (the identity values, masked to
// their last three characters; a person or the household opens its form on top), Hinweise (the
// notices of D699, marked seen), Testübertragung (the last test send and a test send on top) and
// the switch „Echte Abgabe erlauben“ with its one-sentence consequence and a confirm step before
// it goes on. The body is shown in Einstellungen' own panel and, on top of „Was noch fehlt“, by
// the host in components/elster.tsx (`#d-elstereinst-1`); its forms open on top of either.
//
// The certificate's PIN is typed in a password field for its one check and cleared when the
// request leaves; identity values are written whole (PUT …/identity/{subject}), so a masked value
// (Steuer-ID, Steuernummer, IBAN) is typed again in full when the form is saved.
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";

import { api, ok } from "@/api/client";
import { useFormat, useT } from "@/i18n";
import { elster as elsterMessages, elsterSettings as messages } from "@/i18n/elster";
import { closeDetail } from "@/lib/detailHash";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { DetailPanel, useChildLink, useDetail } from "./DetailPanel";
import {
  ELSTER_NOTICES,
  ELSTER_PERSON,
  ELSTER_TEST,
  ELSTER_UPLOAD,
  HOUSEHOLD,
  type IdentityRow,
  lastTest,
  ownerName,
  personIds,
  returnChanged,
  statusChanged,
  useElsterStatus,
  useOwners,
  useReturnView,
} from "./elsterData";
import { SendOutcome, TestCard, useSender, useTextContext, PinField } from "./elsterSend";
import { Button, Buttons, Card, CardHead, Chip, PanelHead, Toggle } from "./kit";
import { TaxRow, TaxRows } from "./taxRows";
import { LoadingLine } from "./ui";
import { useLoad } from "./useLoad";

const IDENTITY_CHANGED = "hausbuch:elster-identity";

function identityChanged(): void {
  window.dispatchEvent(new Event(IDENTITY_CHANGED));
  returnChanged(null);
}

function useIdentities(subject: "owner" | "household") {
  const load = useCallback(() => ok(api.GET("/api/elster/identity/{subject}", { params: { path: { subject } } })), [subject]);
  const state = useLoad(load);
  const { reload } = state;
  useEffect(() => {
    window.addEventListener(IDENTITY_CHANGED, reload);
    return () => window.removeEventListener(IDENTITY_CHANGED, reload);
  }, [reload]);
  return state;
}

/** „…921“ → „921“. */
function lastThree(masked: string | undefined): string {
  return (masked ?? "").replace(/^…/, "");
}

/** „2029-06-30“ → „06.2029“ (de) / „06/2029“ (en): the month the certificate runs out. */
function monthOf(iso: string, locale: "de" | "en"): string {
  const [y, m] = iso.split("-");
  return locale === "de" ? `${m}.${y}` : `${m}/${y}`;
}

// --- the body (frames 17a, 17b) ------------------------------------------------------------------

export function ElsterSettingsBody() {
  const t = useT(messages);
  const f = useFormat();
  const status = useElsterStatus();
  const owners = useOwners();
  const people = useIdentities("owner");
  const household = useIdentities("household");
  const upload = useChildLink(useDetail(ELSTER_UPLOAD));
  const person = useChildLink(useDetail(ELSTER_PERSON));
  const notices = useChildLink(useDetail(ELSTER_NOTICES));
  const test = useChildLink(useDetail(ELSTER_TEST));
  const s = status.data;
  const year = s?.form_years[s.form_years.length - 1]?.tax_year ?? null;
  const loadTransmissions = useCallback(
    () => (year ? ok(api.GET("/api/tax/{tax_year}/elster/transmissions", { params: { path: { tax_year: year } } })) : Promise.resolve([])),
    [year],
  );
  const transmissions = useLoad(loadTransmissions);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [confirmLive, setConfirmLive] = useState(false);

  async function act(call: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await call();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const setLive = (enabled: boolean) =>
    act(async () => {
      statusChanged(await ok(api.PUT("/api/elster/live", { body: { enabled } })));
      setConfirmLive(false);
    });
  const setSender = (owner: string) => act(async () => statusChanged(await ok(api.PUT("/api/elster/sender", { body: { owner_id: owner } }))));
  const remove = (owner: string) =>
    act(async () => {
      await ok(api.DELETE("/api/elster/certificate/{owner_id}", { params: { path: { owner_id: owner } } }));
      setRemoving(null);
      statusChanged();
    });

  if (!s || !owners.data) {
    return (
      <>
        <PanelHead eyebrow={t.eyebrow} />
        {status.error ? <ErrorNotice error={status.error} /> : owners.error ? <ErrorNotice error={owners.error} /> : <LoadingLine />}
      </>
    );
  }
  const list = owners.data;
  const ids = personIds(s.person_a, list);
  const unseen = s.notices.filter((n) => !s.notices_seen.includes(n));
  const last = lastTest(transmissions.data);
  const householdRow: IdentityRow | undefined = household.data?.[0];
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} />
      <div className="k-panel-body elster">
        {!s.available ? (
          <p className="elster-box elster-warn" data-testid="elster-unavailable">
            {t.unavailable}
          </p>
        ) : null}
        {s.library_beta ? <p className="elster-box elster-warn">{t.beta}</p> : null}
        <Card variant="top" tone="kb" label={t.certificate}>
          <CardHead icon="Z">{t.certificate}</CardHead>
          {s.certificates.length === 0 ? (
            <>
              <span className="k-chips">
                <Chip neutral>{t.notUploaded}</Chip>
              </span>
              <p className="k-oneline">{t.noCertificateLine}</p>
              <Buttons>
                <Button link={upload("neu")} className="elster-wide">
                  {t.upload}
                </Button>
              </Buttons>
            </>
          ) : (
            s.certificates.map((cert) => (
              <div key={cert.owner_id} className="elster-cert" data-testid="elster-certificate">
                <span className="k-chips">
                  {!cert.readable ? (
                    <Chip tone="warn">{t.unreadable}</Chip>
                  ) : cert.expired ? (
                    <Chip tone="warn">{t.expired}</Chip>
                  ) : (
                    <Chip tone="up">{t.validUntil(monthOf(cert.valid_until, f.locale))}</Chip>
                  )}
                </span>
                <div className="elster-kv elster-kv-stack">
                  <span>{t.holder}</span>
                  <b>{ownerName(list, cert.owner_id) ?? "–"}</b>
                </div>
                <div className="elster-kv elster-kv-stack">
                  <span>{t.validUntilLabel}</span>
                  <b>{monthOf(cert.valid_until, f.locale)}</b>
                </div>
                <div className="elster-kv elster-kv-stack">
                  <span>{t.stored}</span>
                  <b>{t.encrypted}</b>
                </div>
                {removing === cert.owner_id ? (
                  <div className="elster-box elster-warn">
                    <p>{t.removeConfirm}</p>
                    <Buttons>
                      <Button onClick={() => void remove(cert.owner_id)} disabled={busy}>
                        {t.removeYes}
                      </Button>
                      <Button secondary onClick={() => setRemoving(null)} disabled={busy}>
                        {t.cancel}
                      </Button>
                    </Buttons>
                  </div>
                ) : (
                  <Buttons>
                    <Button secondary link={upload("neu")} className="elster-small">
                      {t.replace}
                    </Button>
                    <Button secondary onClick={() => setRemoving(cert.owner_id)} className="elster-small">
                      {t.remove}
                    </Button>
                  </Buttons>
                )}
              </div>
            ))
          )}
        </Card>
        <Card variant="top" tone="kb" label={t.personA}>
          <CardHead icon="A" aside={s.certificates.length > 0 ? (ownerName(list, ids.A) ?? undefined) : undefined}>
            {t.personA}
          </CardHead>
          {s.certificates.length === 0 ? (
            <p className="k-oneline">{t.personANone}</p>
          ) : (
            <>
              <TaxRows label={t.personA}>
                {list.map((owner) => {
                  const isA = owner.id === ids.A;
                  const hasCert = s.certificates.some((c) => c.owner_id === owner.id);
                  return (
                    <div key={owner.id} className="k-row tax-k-row tax-k-lead tax-k-plain elster-choose">
                      <span className="tax-k-ic k-tone-kb" aria-hidden="true">
                        {owner.full_name.slice(0, 1)}
                      </span>
                      <span className="tax-k-n">
                        <span className="tax-k-t">{owner.full_name}</span>
                        <span className="k-sub">{[isA ? t.sends : t.personBShort, hasCert ? t.hasCertificate : t.hasNoCertificate].join(" · ")}</span>
                      </span>
                      {isA ? (
                        <b className="tax-k-fig" aria-label={t.personA}>
                          ✓
                        </b>
                      ) : (
                        <Button secondary onClick={() => void setSender(owner.id)} disabled={busy} className="elster-small">
                          {t.choose}
                        </Button>
                      )}
                    </div>
                  );
                })}
              </TaxRows>
              <p className="elster-note">{t.personALine}</p>
            </>
          )}
        </Card>
        <Card variant="top" tone="cfr" label={t.persons}>
          <CardHead icon="P" aside={String(list.length)}>
            {t.persons}
          </CardHead>
          <TaxRows label={t.persons}>
            {list.map((owner) => {
              const idnr = people.data?.find((r) => r.owner_id === owner.id)?.masked?.idnr;
              return (
                <TaxRow
                  key={owner.id}
                  link={person(owner.id)}
                  letter={owner.full_name.slice(0, 1)}
                  tone="cfr"
                  title={owner.full_name}
                  sub={idnr ? t.idnrShown(lastThree(idnr)) : t.idnrMissing}
                  state={idnr ? undefined : t.enter}
                />
              );
            })}
            <TaxRow
              link={person(HOUSEHOLD)}
              letter="H"
              tone="cfr"
              title={t.household}
              sub={t.householdSub}
              state={householdRow && Object.keys(householdRow.masked ?? {}).length > 0 ? t.householdSet : t.enter}
            />
          </TaxRows>
          <p className="elster-note">{t.maskedLine}</p>
        </Card>
        <Card variant="top" tone={unseen.length > 0 ? "warn" : "up"} label={t.notices}>
          <CardHead icon="H" aside={String(s.notices.length)}>
            {t.notices}
          </CardHead>
          {unseen.length > 0 ? (
            <>
              <span className="k-chips">
                <Chip tone="warn">{t.unseen(unseen.length)}</Chip>
              </span>
              <Buttons>
                <Button secondary link={notices("1")} className="elster-small">
                  {t.readNotices}
                </Button>
              </Buttons>
            </>
          ) : (
            <TaxRows label={t.notices}>
              {s.notices.map((n) => (
                <TaxRow key={n} link={notices("1")} letter="✓" tone="up" title={t.notice(n) || n} sub={t.seen} />
              ))}
            </TaxRows>
          )}
        </Card>
        <Card variant="top" tone="muted" label={t.test}>
          <CardHead icon="T">{t.test}</CardHead>
          {s.certificates.length === 0 ? (
            <p className="k-oneline">{t.testNeedsCertificate}</p>
          ) : (
            <>
              <span className="k-chips" data-testid="elster-last-test">
                {last ? (
                  <Chip tone={last.outcome === "ok" ? "up" : "warn"}>
                    {last.outcome === "ok" ? t.lastTestOk(f.date(last.recorded_at.slice(0, 10))) : t.lastTestFailed(f.date(last.recorded_at.slice(0, 10)))}
                  </Chip>
                ) : (
                  <Chip neutral>{t.noTestYet}</Chip>
                )}
              </span>
              {s.test_send_offered && year ? (
                <Buttons>
                  <Button secondary link={test(String(year))} className="elster-small">
                    {t.sendTest}
                  </Button>
                </Buttons>
              ) : (
                <p className="elster-note">{t.testOffLive}</p>
              )}
            </>
          )}
        </Card>
        <Card variant="top" tone="cdr" label={t.live}>
          <CardHead icon="E">{t.live}</CardHead>
          <div className="elster-switch">
            <span>
              <b>{t.liveSwitch}</b>
              <span className="elster-text">{t.liveLine}</span>
            </span>
            <Toggle
              on={s.live}
              label={t.liveSwitch}
              tone="accent"
              disabled={busy || confirmLive}
              onChange={(on) => {
                if (on) setConfirmLive(true);
                else void setLive(false);
              }}
            />
          </div>
          {confirmLive ? (
            <div className="elster-box elster-warn" data-testid="elster-live-confirm">
              <p className="elster-strong">{t.liveConfirm}</p>
              <p>{t.liveLine}</p>
              <Buttons>
                <Button onClick={() => void setLive(true)} disabled={busy}>
                  {t.liveOn}
                </Button>
                <Button secondary onClick={() => setConfirmLive(false)} disabled={busy}>
                  {t.cancel}
                </Button>
              </Buttons>
            </div>
          ) : null}
        </Card>
        <ErrorNotice error={error} />
      </div>
    </>
  );
}

/** Einstellungen › ELSTER on top of another panel (from „Was noch fehlt“). */
export function ElsterSettingsPanel() {
  const t = useT(messages);
  return (
    <DetailPanel title={t.title} onClose={closeDetail}>
      <ElsterSettingsBody />
    </DetailPanel>
  );
}

// --- the certificate form (frame 17c) ---------------------------------------------------------------

export function UploadPanel() {
  const t = useT(messages);
  const status = useElsterStatus();
  const owners = useOwners();
  const back = useDetail(ELSTER_UPLOAD).back;
  const [file, setFile] = useState<File | null>(null);
  const [owner, setOwner] = useState<string>("");
  const [pin, setPin] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const inFlight = useRef(false);
  const list = owners.data ?? [];
  const ids = personIds(status.data?.person_a, list);
  const chosen = owner || ids.A || "";

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlight.current || !file || !chosen || pin === "") return;
    inFlight.current = true;
    const typed = pin;
    setPin("");
    setBusy(true);
    setError(null);
    const form = new FormData();
    form.append("file", file, file.name);
    form.append("owner_id", chosen);
    form.append("pin", typed);
    try {
      await ok(
        api.PUT("/api/elster/certificate", {
          body: form as unknown as { file: string; owner_id: string; pin: string },
        }),
      );
      statusChanged();
      back();
    } catch (caught) {
      setError(caught);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <DetailPanel title={t.uploadTitle} onClose={closeDetail}>
      <PanelHead eyebrow={t.eyebrow} />
      <form className="k-panel-body elster" onSubmit={(event) => void save(event)}>
        <Card variant="top" tone="kb" label={t.certificateFile}>
          <CardHead icon="Z">{t.certificateFile}</CardHead>
          <label className="elster-label" htmlFor="elster-cert-file">
            {t.file}
          </label>
          <label className="elster-file" htmlFor="elster-cert-file">
            <b>{file ? file.name : t.chooseFile}</b>
            {file ? <span>{t.kb(Math.max(1, Math.round(file.size / 1024)))}</span> : null}
            <input id="elster-cert-file" type="file" accept=".pfx,.p12,application/x-pkcs12" onChange={(event) => setFile(event.target.files?.[0] ?? null)} data-testid="elster-cert-file" />
          </label>
          <label className="elster-label" htmlFor="elster-cert-owner">
            {t.holder}
          </label>
          <span className="elster-select-box">
            <select id="elster-cert-owner" value={chosen} onChange={(event) => setOwner(event.target.value)}>
              {list.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.full_name}
                </option>
              ))}
            </select>
            <span className="elster-pin-note">{chosen === ids.A ? t.personA : t.personBShort}</span>
          </span>
          <div className="elster-pin">
            <label htmlFor="elster-cert-pin">{t.pin}</label>
            <span className="elster-pin-box">
              <input
                id="elster-cert-pin"
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={pin}
                maxLength={128}
                onChange={(event) => setPin(event.target.value)}
                data-testid="elster-pin"
              />
              <span className="elster-pin-note">{t.pinNotKept}</span>
            </span>
          </div>
          <p className="elster-note">{t.uploadLine}</p>
          <div className="elster-full">
            <Button type="submit" disabled={busy || !file || !chosen || pin === ""}>
              {busy ? t.saving : t.save}
            </Button>
            <Button secondary onClick={back} disabled={busy}>
              {t.cancel}
            </Button>
          </div>
          <ErrorNotice error={error} />
        </Card>
      </form>
    </DetailPanel>
  );
}

// --- the identity forms -------------------------------------------------------------------------------

const OWNER_FIELDS = ["first_name", "last_name", "title", "idnr", "birth_date", "religion", "occupation"] as const;
const HOUSEHOLD_FIELDS = ["street", "house_number", "house_number_suffix", "address_extra", "postcode", "city", "married_since", "tax_number", "tax_office", "iban", "account_holder", "phone"] as const;
const MASKED = new Set(["idnr", "tax_number", "iban"]);
const DATES = new Set(["birth_date", "married_since"]);
const RELIGIONS = ["11", "02", "03"];

export function PersonPanel({ subject }: { subject: string }) {
  const t = useT(messages);
  const owners = useOwners();
  const isHousehold = subject === HOUSEHOLD;
  const rows = useIdentities(isHousehold ? "household" : "owner");
  const name = ownerName(owners.data, subject) ?? "";
  const title = isHousehold ? t.householdTitle : t.personTitle(name);
  const row = isHousehold ? rows.data?.[0] : rows.data?.find((r) => r.owner_id === subject);
  return (
    <DetailPanel title={title} onClose={closeDetail}>
      <PanelHead eyebrow={t.eyebrow} />
      {rows.data && owners.data ? (
        <IdentityForm key={row?.id ?? "new"} subject={subject} row={row} />
      ) : rows.error ? (
        <ErrorNotice error={rows.error} />
      ) : (
        <LoadingLine />
      )}
    </DetailPanel>
  );
}

function IdentityForm({ subject, row }: { subject: string; row: IdentityRow | undefined }) {
  const t = useT(messages);
  const back = useDetail(ELSTER_PERSON).back;
  const isHousehold = subject === HOUSEHOLD;
  const fields: readonly string[] = isHousehold ? HOUSEHOLD_FIELDS : OWNER_FIELDS;
  const masked = row?.masked ?? {};
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map((k) => [k, MASKED.has(k) ? "" : (masked[k] ?? "")])),
  );
  const [otherReligion, setOtherReligion] = useState(() => Boolean(masked.religion && !RELIGIONS.includes(masked.religion)));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [retype, setRetype] = useState(false);
  const set = (key: string, value: string) => setValues((v) => ({ ...v, [key]: value }));

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // Written whole: a stored masked value left empty would be dropped.
    if (fields.some((k) => MASKED.has(k) && masked[k] && values[k]?.trim() === "")) {
      setRetype(true);
      return;
    }
    setRetype(false);
    setBusy(true);
    setError(null);
    const body = Object.fromEntries(
      Object.entries(values).flatMap(([k, v]) => {
        const clean = MASKED.has(k) ? v.replace(/\s+/g, "").toUpperCase() : v.trim();
        return clean === "" ? [] : [[k, clean]];
      }),
    );
    try {
      await ok(
        api.PUT("/api/elster/identity/{subject}", {
          params: { path: { subject: isHousehold ? "household" : "owner" } },
          body: { subject_id: isHousehold ? null : subject, values: body },
        }),
      );
      identityChanged();
      back();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="k-panel-body elster" onSubmit={(event) => void save(event)}>
      <Card variant="top" tone="cfr" label={isHousehold ? t.householdTitle : t.persons}>
        {fields.map((key) => {
          const id = `elster-id-${key}`;
          const label = t.field(key) || key;
          if (key === "religion") {
            return (
              <div key={key} className="elster-field-input">
                <label htmlFor={id}>{label}</label>
                <select
                  id={id}
                  value={otherReligion ? "other" : values.religion}
                  onChange={(event) => {
                    const choice = event.target.value;
                    setOtherReligion(choice === "other");
                    set("religion", choice === "other" ? "" : choice);
                  }}
                >
                  <option value="">{t.notSet}</option>
                  <option value="11">{t.religionNone}</option>
                  <option value="02">{t.religionEv}</option>
                  <option value="03">{t.religionRk}</option>
                  <option value="other">{t.religionOther}</option>
                </select>
                {otherReligion ? (
                  <input aria-label={t.religionCode} value={values.religion} inputMode="numeric" maxLength={2} onChange={(event) => set("religion", event.target.value)} />
                ) : null}
              </div>
            );
          }
          if (key === "account_holder") {
            return (
              <div key={key} className="elster-field-input">
                <label htmlFor={id}>{label}</label>
                <select id={id} value={values.account_holder} onChange={(event) => set("account_holder", event.target.value)}>
                  <option value="">{t.notSet}</option>
                  <option value="A">{t.holderA}</option>
                  <option value="B">{t.holderB}</option>
                  <option value="AB">{t.holderAB}</option>
                </select>
              </div>
            );
          }
          return (
            <div key={key} className="elster-field-input">
              <label htmlFor={id}>{label}</label>
              <input
                id={id}
                type={DATES.has(key) ? "date" : "text"}
                value={values[key] ?? ""}
                autoComplete="off"
                spellCheck={false}
                inputMode={key === "idnr" || key === "tax_number" || key === "tax_office" || key === "postcode" ? "numeric" : undefined}
                placeholder={MASKED.has(key) && masked[key] ? t.storedAs(masked[key] ?? "") : undefined}
                onChange={(event) => set(key, event.target.value)}
                data-testid={id}
              />
            </div>
          );
        })}
        <p className="elster-note">{t.identityLine}</p>
        {retype ? <p className="elster-box elster-warn">{t.retype}</p> : null}
        <div className="elster-full">
          <Button type="submit" disabled={busy}>
            {busy ? t.savingDetails : t.saveDetails}
          </Button>
          <Button secondary onClick={back} disabled={busy}>
            {t.cancel}
          </Button>
        </div>
        <ErrorNotice error={error} />
      </Card>
    </form>
  );
}

// --- the notices (D699) ---------------------------------------------------------------------------------

export function NoticesPanel() {
  const t = useT(messages);
  const status = useElsterStatus();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const s = status.data;
  const unseen = s ? s.notices.filter((n) => !s.notices_seen.includes(n)) : [];

  async function seen() {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/elster/notices/seen", { body: { notices: unseen } }));
      statusChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <DetailPanel title={t.noticesTitle} onClose={closeDetail}>
      <PanelHead eyebrow={t.eyebrow} />
      {s ? (
        <div className="k-panel-body elster">
          {s.notices.map((n) => (
            <Card key={n} variant="top" tone={s.notices_seen.includes(n) ? "up" : "warn"} label={t.notice(n) || n}>
              <CardHead icon={s.notices_seen.includes(n) ? "✓" : "H"} aside={s.notices_seen.includes(n) ? t.seen : undefined}>
                {t.notice(n) || n}
              </CardHead>
              <p className="elster-text">{t.noticeText(n)}</p>
            </Card>
          ))}
          {unseen.length > 0 ? (
            <Buttons>
              <Button onClick={() => void seen()} disabled={busy} className="elster-wide">
                {t.markSeen}
              </Button>
            </Buttons>
          ) : (
            <p className="k-oneline" data-testid="elster-notices-seen">
              {t.allSeen}
            </p>
          )}
          <ErrorNotice error={error} />
        </div>
      ) : status.error ? (
        <ErrorNotice error={status.error} />
      ) : (
        <LoadingLine />
      )}
    </DetailPanel>
  );
}

// --- the test send from Einstellungen --------------------------------------------------------------------

export function TestPanel({ year }: { year: number }) {
  const t = useT(messages);
  const view = useReturnView(year);
  return (
    <DetailPanel title={t.testTitle(year)} onClose={closeDetail}>
      <PanelHead eyebrow={t.eyebrow} />
      {view.data ? <TestBody year={year} view={view.data} /> : view.error ? <ErrorNotice error={view.error} /> : <LoadingLine />}
    </DetailPanel>
  );
}

function TestBody({ year, view }: { year: number; view: NonNullable<ReturnType<typeof useReturnView>["data"]> }) {
  const e = useT(elsterMessages);
  const t = useT(messages);
  const status = useElsterStatus();
  const owners = useOwners();
  const c = useTextContext(view, owners.data, year);
  const sender = useSender(year, view);
  return (
    <div className="k-panel-body elster">
      {view.test_send_offered ? (
        <>
          <Card variant="top" tone="kb" label={e.pin}>
            <CardHead icon="Z">{e.certificateOf(c.name("A"))}</CardHead>
            <PinField id={`elster-test-pin-${year}`} sender={sender} label={e.pin} note={e.pinNotKept} />
          </Card>
          <TestCard view={view} sender={sender} c={c} />
          <SendOutcome sender={sender} c={c} />
        </>
      ) : (
        <p className="k-oneline">{status.data?.live ? t.testOffLive : t.testNoCase}</p>
      )}
    </div>
  );
}
