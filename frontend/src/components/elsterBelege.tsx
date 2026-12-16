"use client";

// „Daten von ELSTER“ (phase 12 §11, §12, mockup 35e frame 40): the Belegabruf, fetching the
// certificates ELSTER holds per owner and comparing them with the app's entries.
//
// - Every call carrying the PIN (permission, permission-list, unlock, fetch) clears the PIN
//   immediately before leaving, uses a synchronous ref guard against double-submits, and is in
//   api/serverError.ts NO_RETRY_PATH so it is never cloned or retried (D691, D695).
// - Every euro figure and comparison difference comes from the server (principle 1).
import { useRef, useState } from "react";

import { api, ok } from "@/api/client";
import { ApiError } from "@/api/errors";
import { useFormat, useT } from "@/i18n";
import { elster as messages, elsterSettings as settingsMessages } from "@/i18n/elster";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { useChildLink, useDetail } from "./DetailPanel";
import {
  type BelegDecision,
  type BelegDifference,
  type BelegeResult,
  type BelegeView,
  type BelegItem,
  belegeChanged,
  ELSTER_SETTINGS,
  type ElsterPermission,
  type ElsterStatus,
  identityChanged,
  type Owner,
  ownerName,
  personIds,
  type T,
  useBelegeView,
  useElsterStatus,
  useOwners,
} from "./elsterData";
import { Button, Buttons, Card, CardHead, Chip } from "./kit";
import { DOCUMENT, useRecordLink } from "./RecordPanels";
import { LoadingLine } from "./ui";

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const MONEY_NUM = /^-?\d+\.\d{2}$/;

const BENEFIT_LABEL: Record<string, { de: string; en: string }> = {
  elterngeld: { de: "Elterngeld", en: "Elterngeld (parental allowance)" },
  mutterschaftsgeld: { de: "Mutterschaftsgeld", en: "Mutterschaftsgeld (maternity pay)" },
  krankengeld: { de: "Krankengeld", en: "Krankengeld (sickness benefit)" },
  arbeitslosengeld: { de: "Arbeitslosengeld", en: "Arbeitslosengeld (unemployment benefit)" },
  kurzarbeitergeld: { de: "Kurzarbeitergeld", en: "Kurzarbeitergeld (short-time allowance)" },
  other: { de: "Lohnersatzleistung", en: "Wage-replacement benefit" },
};

function formatBelegScalar(value: string | null | undefined, f: ReturnType<typeof useFormat>, t: T): string {
  if (value == null || value === "") return t.belegeEmptyValue;
  if (value === "true" || value === "True") return t.yes;
  if (value === "false" || value === "False") return t.no;
  if (ISO_DATE.test(value)) return f.date(value);
  if (MONEY_NUM.test(value)) return f.money(value);
  return value;
}

/** Normalize the 12-character letter code to XXXX-XXXX-XXXX while typing. */
function normalizeCode(raw: string): string {
  const alnum = raw.toUpperCase().replace(/[^0-9A-Z]/g, "").slice(0, 12);
  const parts = [alnum.slice(0, 4), alnum.slice(4, 8), alnum.slice(8, 12)].filter(Boolean);
  return parts.join("-");
}

export function ElsterBelegeCard({ year }: { year: number }) {
  const t = useT(messages);
  const st = useT(settingsMessages);
  const status = useElsterStatus();
  const owners = useOwners();
  const belege = useBelegeView(year);
  const settings = useChildLink(useDetail(ELSTER_SETTINGS));

  if (!status.data || !owners.data || !belege.data) {
    return status.error ? (
      <ErrorNotice error={status.error} />
    ) : owners.error ? (
      <ErrorNotice error={owners.error} />
    ) : belege.error ? (
      <ErrorNotice error={belege.error} />
    ) : (
      <LoadingLine />
    );
  }

  const s = status.data;
  if (!s.available) {
    return (
      <Card variant="top" tone="cmo" label={t.partData} className="elster-belege">
        <CardHead icon="D">{t.partData}</CardHead>
        <p className="elster-box elster-warn" data-testid="elster-belege-unavailable" data-year={year}>
          {st.unavailable}
        </p>
      </Card>
    );
  }

  if (s.certificates.length === 0) {
    return (
      <Card variant="top" tone="cmo" label={t.partData} className="elster-belege">
        <CardHead icon="D">{t.partData}</CardHead>
        <p className="k-oneline">{t.belegeNeedCert}</p>
        <Buttons>
          <Button link={settings("1")} className="elster-wide">
            {t.openSettings}
          </Button>
        </Buttons>
      </Card>
    );
  }

  return <BelegeBody year={year} status={s} owners={owners.data} view={belege.data} />;
}

interface CallFeedback {
  ownerId: string;
  action: "permission" | "permission_list" | "unlock" | "fetch";
  result: BelegeResult;
}

function BelegeBody({
  year,
  status,
  owners,
  view,
}: {
  year: number;
  status: ElsterStatus;
  owners: readonly Owner[];
  view: BelegeView;
}) {
  const t = useT(messages);
  const [pin, setPin] = useState("");
  const [busyOwner, setBusyOwner] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [lost, setLost] = useState(false);
  const [pinMissing, setPinMissing] = useState(false);
  const [feedback, setFeedback] = useState<CallFeedback | null>(null);
  const inFlight = useRef(false);

  const ids = personIds(status.person_a, owners);
  const ordered = [
    ...owners.filter((o) => o.id === ids.A),
    ...owners.filter((o) => o.id !== ids.A),
  ];
  const testMode = !status.live || status.library_beta;
  const personalCerts = status.certificates.filter((c) => c.holder_kind === "personal_idnr");
  const singleCertOwner = personalCerts.length === 1 ? ownerName(owners, personalCerts[0]?.owner_id) : null;

  async function runPinCall(
    ownerId: string,
    action: "permission" | "permission_list" | "unlock" | "fetch",
    exec: (typedPin: string) => Promise<BelegeResult>,
    beforeSend?: () => void,
  ): Promise<boolean> {
    if (inFlight.current) return false;
    if (pin === "") {
      setPinMissing(true);
      return false;
    }
    inFlight.current = true;
    const typed = pin;
    setPin("");
    beforeSend?.();
    setPinMissing(false);
    setBusyOwner(ownerId);
    setBusyAction(action);
    setError(null);
    setLost(false);
    setFeedback(null);
    try {
      const result = await exec(typed);
      setFeedback({ ownerId, action, result });
      belegeChanged(year, result.view);
      return true;
    } catch (caught) {
      if (caught instanceof ApiError && caught.body) {
        setError(caught);
      } else {
        setLost(true);
        belegeChanged(year);
      }
      return false;
    } finally {
      inFlight.current = false;
      setBusyOwner(null);
      setBusyAction(null);
    }
  }

  async function decide(item: BelegItem, decision: BelegDecision) {
    if (inFlight.current) return;
    const fetchedIds = item.fetched_ids ?? [];
    const appIds = item.app_ids ?? [];
    const values = item.values ?? {};
    const belegId = fetchedIds[0];
    if (!belegId) return;
    inFlight.current = true;
    setBusyOwner(item.owner);
    setBusyAction(`decide:${belegId}:${decision}`);
    setError(null);
    const benefitRaw = item.kind === "benefit" ? values.benefit : undefined;
    const benefit =
      benefitRaw === "elterngeld" ||
      benefitRaw === "mutterschaftsgeld" ||
      benefitRaw === "krankengeld" ||
      benefitRaw === "arbeitslosengeld" ||
      benefitRaw === "kurzarbeitergeld" ||
      benefitRaw === "other"
        ? benefitRaw
        : null;
    try {
      const next = await ok(
        api.POST("/api/tax/{tax_year}/elster/belege/decide", {
          params: { path: { tax_year: year } },
          body: {
            beleg_id: belegId,
            decision,
            return_input_id: appIds[0] ?? null,
            benefit,
          },
        }),
      );
      belegeChanged(year, next);
      if (decision === "identity") identityChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      inFlight.current = false;
      setBusyOwner(null);
      setBusyAction(null);
    }
  }

  const belegeRows = view.belege ?? [];
  const permissions = view.permissions ?? [];
  const fetchedMap = view.fetched ?? {};
  const allItems = view.items ?? [];
  const docByBelegId = new Map(belegeRows.map((b) => [b.id, b.document_id]));

  return (
    <div className="elster" data-testid="elster-belege-body">
      {testMode ? (
        <Card variant="top" tone="warn" label={t.belegeTestModeChip}>
          <span className="k-chips">
            <Chip tone="warn">{t.belegeTestModeChip}</Chip>
          </span>
          <p className="elster-text">{t.belegeTestModeNote}</p>
        </Card>
      ) : null}

      <Card variant="top" tone="kb" label={t.pin}>
        <CardHead icon="Z">{singleCertOwner ? t.belegePinTitle(singleCertOwner) : t.pin}</CardHead>
        <div className="elster-pin">
          <label htmlFor={`elster-belege-pin-${year}`}>{t.pin}</label>
          <span className="elster-pin-box">
            <input
              id={`elster-belege-pin-${year}`}
              type="password"
              autoComplete="off"
              spellCheck={false}
              value={pin}
              maxLength={128}
              onChange={(event) => {
                setPin(event.target.value);
                if (pinMissing) setPinMissing(false);
              }}
              data-testid="elster-belege-pin"
            />
            <span className="elster-pin-note">{t.pinNotKept}</span>
          </span>
        </div>
        {pinMissing ? <p className="elster-box elster-warn">{t.belegePinRequired}</p> : null}
        <p className="elster-note">{t.belegePinMultiNote}</p>
      </Card>

      {lost ? (
        <p className="elster-box elster-warn" data-testid="elster-belege-lost">
          {t.belegeCallLost}
        </p>
      ) : null}
      {error ? <ErrorNotice error={error} /> : null}

      {ordered.map((owner) => {
        const hasOwnCert = personalCerts.some((c) => c.owner_id === owner.id);
        const fetcherId = hasOwnCert ? owner.id : ids.A;
        const isOwn = hasOwnCert;
        const perm =
          permissions.find((p) => p.data_owner_id === owner.id && p.fetcher_owner_id === fetcherId) ??
          permissions.find((p) => p.data_owner_id === owner.id) ??
          null;
        const lastFetched = fetchedMap[owner.id] ?? null;
        const ownerItems = allItems.filter((i) => i.owner === owner.id);
        const ownerFeedback = feedback?.ownerId === owner.id ? feedback : null;
        return (
          <OwnerBelegeCard
            key={owner.id}
            year={year}
            owner={owner}
            isOwn={isOwn}
            testMode={testMode}
            perm={perm}
            lastFetched={lastFetched}
            items={ownerItems}
            docByBelegId={docByBelegId}
            busy={busyOwner !== null}
            busyHere={busyOwner === owner.id ? busyAction : null}
            feedback={ownerFeedback}
            onPermission={(testEmail) =>
              runPinCall(owner.id, "permission", (typed) =>
                ok(
                  api.POST("/api/tax/{tax_year}/elster/belege/permission", {
                    params: { path: { tax_year: year } },
                    body: {
                      owner_id: owner.id,
                      pin: typed,
                      test: testMode,
                      ...(testMode && !isOwn && testEmail ? { test_email: testEmail } : {}),
                    },
                  }),
                ),
              )
            }
            onCheckStatus={() =>
              runPinCall(owner.id, "permission_list", (typed) =>
                ok(
                  api.POST("/api/tax/{tax_year}/elster/belege/permission-list", {
                    params: { path: { tax_year: year } },
                    body: { owner_id: owner.id, pin: typed, test: testMode },
                  }),
                ),
              )
            }
            onUnlock={(code, clearCode) =>
              runPinCall(
                owner.id,
                "unlock",
                (typed) =>
                  ok(
                    api.POST("/api/tax/{tax_year}/elster/belege/unlock", {
                      params: { path: { tax_year: year } },
                      body: { owner_id: owner.id, code, pin: typed, test: testMode },
                    }),
                  ),
                clearCode,
              )
            }
            onFetch={() =>
              runPinCall(owner.id, "fetch", (typed) =>
                ok(
                  api.POST("/api/tax/{tax_year}/elster/belege/fetch", {
                    params: { path: { tax_year: year } },
                    body: { owner_id: owner.id, pin: typed, test: testMode },
                  }),
                ),
              )
            }
            onDecide={decide}
          />
        );
      })}
    </div>
  );
}

function OwnerBelegeCard({
  year,
  owner,
  isOwn,
  testMode,
  perm,
  lastFetched,
  items,
  docByBelegId,
  busy,
  busyHere,
  feedback,
  onPermission,
  onCheckStatus,
  onUnlock,
  onFetch,
  onDecide,
}: {
  year: number;
  owner: Owner;
  isOwn: boolean;
  testMode: boolean;
  perm: ElsterPermission | null;
  lastFetched: string | null;
  items: readonly BelegItem[];
  docByBelegId: ReadonlyMap<string, string>;
  busy: boolean;
  busyHere: string | null;
  feedback: CallFeedback | null;
  onPermission: (testEmail: string) => Promise<boolean>;
  onCheckStatus: () => Promise<boolean>;
  onUnlock: (code: string, clearCode: () => void) => Promise<boolean>;
  onFetch: () => Promise<boolean>;
  onDecide: (item: BelegItem, decision: BelegDecision) => Promise<void>;
}) {
  const t = useT(messages);
  const f = useFormat();
  const [code, setCode] = useState("");
  const [testEmail, setTestEmail] = useState("");
  const [showLetterFallback, setShowLetterFallback] = useState(false);

  const approved = perm?.status === "genehmigt";
  const open = perm?.status === "offen";
  const needsLetterCode = open && (perm.route === "letter" || showLetterFallback);
  const validCode = /^[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}$/.test(code);

  async function submitUnlock() {
    if (!validCode) return;
    const typed = code;
    await onUnlock(typed, () => setCode(""));
  }

  async function submitPermission() {
    const email = testEmail.trim();
    const okSent = await onPermission(email);
    if (okSent) setTestEmail("");
  }

  return (
    <Card variant="top" tone="cmo" label={owner.full_name} className="elster-belege-owner" data-testid={`elster-belege-owner-${owner.id}`}>
      <CardHead icon={owner.full_name.slice(0, 1).toUpperCase()} aside={items.length > 0 ? String(items.length) : undefined}>
        {owner.full_name}
      </CardHead>

      <p className="elster-note">
        {lastFetched ? t.belegeLastFetched(f.dateTime(lastFetched)) : t.belegeNeverFetched}
      </p>

      {feedback ? <FeedbackBanner feedback={feedback} /> : null}

      {approved ? (
        <div className="elster-beleg-actions">
          <p className="elster-note">{isOwn ? t.belegeApprovedOwn : t.belegeApprovedOther}</p>
          <Buttons>
            <Button onClick={() => void onFetch()} disabled={busy} className="elster-wide" data-testid="elster-belege-fetch">
              {busyHere === "fetch" ? t.belegeFetching : lastFetched ? t.belegeRefetch : t.belegeFetch}
            </Button>
            <Button secondary onClick={() => void onCheckStatus()} disabled={busy} data-testid="elster-belege-check-status">
              {busyHere === "permission_list" ? t.belegeCheckingStatus : t.belegeCheckStatus}
            </Button>
          </Buttons>
        </div>
      ) : open ? (
        <div className="elster-box elster-warn" data-testid="elster-belege-pending">
          <p className="elster-strong">
            {perm.route === "letter"
              ? t.belegeWaitingLetterTitle(owner.full_name)
              : t.belegeWaitingMeinElsterTitle(owner.full_name)}
          </p>
          <p className="elster-note">
            {perm.route === "letter" ? t.belegeWaitingLetterSub : t.belegeWaitingMeinElsterSub}
          </p>
          <p>
            {perm.route === "letter"
              ? t.belegeWaitingLetterBody(perm.approve_by ? f.date(perm.approve_by) : null)
              : t.belegeWaitingMeinElsterBody(owner.full_name)}
          </p>
          {needsLetterCode ? (
            <div className="elster-field-input">
              <label htmlFor={`elster-unlock-${owner.id}`}>{t.belegeUnlockCodeLabel}</label>
              <input
                id={`elster-unlock-${owner.id}`}
                type="text"
                autoComplete="off"
                spellCheck={false}
                value={code}
                maxLength={14}
                placeholder={t.belegeUnlockCodePlaceholder}
                onChange={(event) => setCode(normalizeCode(event.target.value))}
                data-testid="elster-belege-code"
              />
            </div>
          ) : null}
          <Buttons>
            {needsLetterCode ? (
              <Button onClick={() => void submitUnlock()} disabled={busy || !validCode} data-testid="elster-belege-unlock">
                {busyHere === "unlock" ? t.belegeUnlocking : t.belegeUnlock}
              </Button>
            ) : null}
            <Button secondary onClick={() => void onCheckStatus()} disabled={busy} data-testid="elster-belege-check-status">
              {busyHere === "permission_list" ? t.belegeCheckingStatus : t.belegeCheckStatus}
            </Button>
            {perm.route !== "letter" && !showLetterFallback ? (
              <Button secondary onClick={() => setShowLetterFallback(true)} disabled={busy}>
                {t.belegeLetterFallback}
              </Button>
            ) : null}
          </Buttons>
        </div>
      ) : (
        <div className="elster-beleg-actions">
          {perm ? (
            <span className="k-chips">
              <Chip neutral>{t.belegePermState(perm.status)}</Chip>
            </span>
          ) : null}
          {testMode && !isOwn ? (
            <div className="elster-field-input">
              <label htmlFor={`elster-test-email-${owner.id}`}>{t.belegeTestEmailLabel}</label>
              <input
                id={`elster-test-email-${owner.id}`}
                type="email"
                autoComplete="off"
                value={testEmail}
                placeholder={t.belegeTestEmailPlaceholder}
                onChange={(event) => setTestEmail(event.target.value)}
                data-testid="elster-belege-test-email"
              />
            </div>
          ) : null}
          <Buttons>
            <Button
              onClick={() => void submitPermission()}
              disabled={busy || (testMode && !isOwn && testEmail.trim().length < 3)}
              className="elster-wide"
              data-testid="elster-belege-permission"
            >
              {busyHere === "permission"
                ? t.belegeApplying
                : isOwn
                  ? t.belegeActivateOwn
                  : t.belegeApplyOther}
            </Button>
            <Button secondary onClick={() => void onCheckStatus()} disabled={busy} className="elster-small" data-testid="elster-belege-check-status">
              {busyHere === "permission_list" ? t.belegeCheckingStatus : t.belegeCheckStatus}
            </Button>
          </Buttons>
        </div>
      )}

      {items.length > 0 ? (
        <ul className="elster-beleg-list">
          {items.map((item, idx) => {
            const fetchedIds = item.fetched_ids ?? [];
            const appIds = item.app_ids ?? [];
            return (
              <BelegItemRow
                key={`${item.kind}-${item.outcome}-${fetchedIds.join(",")}-${appIds.join(",")}-${idx}`}
                year={year}
                item={item}
                documentId={fetchedIds[0] ? docByBelegId.get(fetchedIds[0]) : undefined}
                busy={busy}
                onDecide={onDecide}
              />
            );
          })}
        </ul>
      ) : lastFetched ? (
        <p className="elster-note">{t.belegeNoItemsYet}</p>
      ) : null}
    </Card>
  );
}

function FeedbackBanner({ feedback }: { feedback: CallFeedback }) {
  const t = useT(messages);
  const { action, result } = feedback;
  if (result.outcome === "ok") {
    const text =
      action === "fetch"
        ? t.belegeCallOkFetched(result.fetched)
        : action === "permission"
          ? t.belegeCallOkPermission
          : action === "unlock"
            ? t.belegeCallOkUnlock
            : t.belegeCallOkList;
    return (
      <p className="elster-box elster-good" data-testid="elster-belege-feedback">
        {text}
      </p>
    );
  }
  if (result.outcome === "unknown") {
    return (
      <p className="elster-box elster-warn" data-testid="elster-belege-feedback">
        {t.belegeCallUnknown}
      </p>
    );
  }
  return (
    <p className="elster-box elster-bad" data-testid="elster-belege-feedback">
      {t.belegeCallFailed}
      {result.server_code ? ` (${result.server_code})` : result.eric_code != null ? ` (ERiC ${result.eric_code})` : ""}
    </p>
  );
}

function BelegItemRow({
  year,
  item,
  documentId,
  busy,
  onDecide,
}: {
  year: number;
  item: BelegItem;
  documentId: string | undefined;
  busy: boolean;
  onDecide: (item: BelegItem, decision: BelegDecision) => Promise<void>;
}) {
  const t = useT(messages);
  const st = useT(settingsMessages);
  const f = useFormat();
  const recordLink = useRecordLink();
  const en = f.locale === "en";

  const values = item.values ?? {};
  const fetchedIds = item.fetched_ids ?? [];
  const appIds = item.app_ids ?? [];
  const differences = item.differences ?? [];
  const identityFields = item.identity_fields ?? [];
  const benefitKey = values.benefit;
  const title =
    item.label ||
    (benefitKey ? (BENEFIT_LABEL[benefitKey]?.[en ? "en" : "de"] ?? benefitKey) : null) ||
    t.belegeKind(item.kind, year);
  const sub = t.belegeKind(item.kind, year);
  const flagged = item.outcome === "differs" || item.outcome === "proposed" || item.outcome === "identity_proposed";

  return (
    <li className={flagged ? "elster-beleg-row elster-beleg-flag" : "elster-beleg-row"} data-testid={`elster-beleg-${item.outcome}`}>
      <div className="elster-beleg-head">
        <span className="elster-beleg-title">
          <b>{title}</b>
          {title !== sub ? <span className="k-sub">{sub}</span> : null}
        </span>
        {documentId ? (
          <a {...recordLink(DOCUMENT, documentId, title)} className="elster-whence">
            {t.belegeViewOriginal}
          </a>
        ) : null}
      </div>

      {item.outcome === "confirmed" ? (
        <span className="k-chips">
          <Chip tone="up">{t.belegeConfirmedChip}</Chip>
        </span>
      ) : null}

      {item.outcome === "differs" ? (
        <>
          <ul className="elster-diffs">
            {differences.map((d: BelegDifference) => (
              <li key={d.field}>
                {t.belegeDiffLine(
                  t.belegeField(d.field),
                  formatBelegScalar(d.app, f, t),
                  formatBelegScalar(d.elster, f, t),
                )}
              </li>
            ))}
          </ul>
          {item.kept ? (
            <>
              <span className="k-chips">
                <Chip neutral>{t.belegeKeptChip}</Chip>
              </span>
              <p className="elster-note">{t.belegeKeptNote}</p>
            </>
          ) : null}
          {item.negative ? <p className="elster-note">{t.belegeNegativeNote}</p> : null}
          <Buttons>
            {!item.negative && fetchedIds.length > 0 ? (
              <Button onClick={() => void onDecide(item, "take_over")} disabled={busy} data-testid="elster-beleg-take-over">
                {t.belegeTakeElster}
              </Button>
            ) : null}
            {!item.kept && fetchedIds.length > 0 && appIds.length > 0 ? (
              <Button secondary onClick={() => void onDecide(item, "keep")} disabled={busy} data-testid="elster-beleg-keep">
                {t.belegeKeepMine}
              </Button>
            ) : null}
          </Buttons>
          {!item.kept ? <p className="elster-note">{t.belegeDiffNote}</p> : null}
        </>
      ) : null}

      {item.outcome === "proposed" ? (
        <>
          <ValueList values={values} f={f} t={t} />
          {item.negative ? (
            <p className="elster-note">{t.belegeNegativeNote}</p>
          ) : fetchedIds.length > 0 ? (
            <Buttons>
              <Button onClick={() => void onDecide(item, "take_over")} disabled={busy} data-testid="elster-beleg-take-over">
                {t.belegeTakeNew}
              </Button>
            </Buttons>
          ) : null}
        </>
      ) : null}

      {item.outcome === "identity_proposed" ? (
        <>
          <p className="elster-text">
            {t.belegeIdentityDiff(
              identityFields.map((k) => st.field(k) || t.identity(k) || k).join(", "),
            )}
          </p>
          {fetchedIds.length > 0 ? (
            <Buttons>
              <Button onClick={() => void onDecide(item, "identity")} disabled={busy} data-testid="elster-beleg-take-identity">
                {t.belegeTakeIdentity}
              </Button>
            </Buttons>
          ) : null}
        </>
      ) : null}

      {item.outcome === "missing_at_elster" ? <p className="elster-note">{t.belegeMissingAtElster}</p> : null}

      {item.outcome === "shown" ? (
        <>
          <ValueList values={values} f={f} t={t} />
          <p className="elster-note">{t.belegeShownNote}</p>
        </>
      ) : null}

      {item.outcome === "kept_unparsed" ? <p className="elster-note">{t.belegeUnparsedNote}</p> : null}
    </li>
  );
}

function ValueList({
  values,
  f,
  t,
}: {
  values: Record<string, string>;
  f: ReturnType<typeof useFormat>;
  t: T;
}) {
  const entries = Object.entries(values).filter(([k, v]) => v !== "" && k !== "benefit");
  if (entries.length === 0) return null;
  return (
    <div className="elster-beleg-values">
      {entries.map(([k, v]) => (
        <div key={k} className="elster-kv">
          <span>{t.belegeField(k)}</span>
          <b>{formatBelegScalar(v, f, t)}</b>
        </div>
      ))}
    </div>
  );
}
