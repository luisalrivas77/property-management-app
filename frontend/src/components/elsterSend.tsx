"use client";

// The send of Über ELSTER abgeben (phase 12 step 5, §10 (4); mockup 35e frame 42), shared by the
// panel „Senden“ and the test send opened from Einstellungen › ELSTER: the PIN field (a password
// field kept only until its request leaves, never in the URL, storage or a log), the two sends
// with their literal `test` flag, and what came back. A request whose answer is lost (no API body:
// the proxy's 502/504, a broken connection) is never called failed and never repeated: the view is
// read again and says what ELSTER got.
import { useRef, useState } from "react";

import { api, ok } from "@/api/client";
import { ApiError } from "@/api/errors";
import { useLocale, useT } from "@/i18n";
import { elster as messages } from "@/i18n/elster";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { issueText, type Owner, personName, returnChanged, type ReturnView, type SendResult, type TextContext } from "./elsterData";
import { Button, Buttons, Card, CardHead } from "./kit";

export function useTextContext(view: ReturnView | undefined, owners: readonly Owner[] | undefined, year: number): TextContext {
  const t = useT(messages);
  const locale = useLocale();
  return { t, locale, year, name: (person) => personName(person, view?.person_a, owners, t) };
}

/** The send's state: the PIN (only until its request leaves), the answer, a refusal. */
export function useSender(year: number, view: ReturnView) {
  const [pin, setPin] = useState("");
  const [busy, setBusy] = useState<"real" | "test" | "confirm" | null>(null);
  const [result, setResult] = useState<SendResult | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [lost, setLost] = useState(false);
  // Synchronous re-entrancy guard: blocks a second click before React commits `busy` and clears `pin`.
  const inFlight = useRef(false);
  const sha = view.xml_sha256 ?? "";

  function failed(caught: unknown) {
    // No body (the proxy's 502/504, a broken connection): whether ELSTER got it is not known
    // here; the view read again says it. Never „fehlgeschlagen“, never sent again.
    if (caught instanceof ApiError && caught.body) setError(caught);
    else setLost(true);
  }

  function start(kind: "real" | "test"): string | null {
    if (inFlight.current) return null;
    inFlight.current = true;
    const typed = pin;
    setPin("");
    setBusy(kind);
    setResult(null);
    setError(null);
    setLost(false);
    return typed;
  }

  async function sendTest() {
    const typed = start("test");
    if (typed === null) return;
    try {
      setResult(await ok(api.POST("/api/tax/{tax_year}/elster/send", { params: { path: { tax_year: year } }, body: { xml_sha256: sha, pin: typed, test: true } })));
    } catch (caught) {
      failed(caught);
    } finally {
      inFlight.current = false;
      setBusy(null);
      returnChanged(year);
    }
  }

  async function sendReal() {
    const typed = start("real");
    if (typed === null) return;
    try {
      if (!view.sender_confirmed) {
        await ok(api.POST("/api/tax/{tax_year}/elster/confirm", { params: { path: { tax_year: year } }, body: { xml_sha256: sha, role: "sender" } }));
      }
      setResult(await ok(api.POST("/api/tax/{tax_year}/elster/send", { params: { path: { tax_year: year } }, body: { xml_sha256: sha, pin: typed, test: false } })));
    } catch (caught) {
      failed(caught);
    } finally {
      inFlight.current = false;
      setBusy(null);
      returnChanged(year);
    }
  }

  async function confirmOther() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy("confirm");
    setError(null);
    try {
      const next = await ok(api.POST("/api/tax/{tax_year}/elster/confirm", { params: { path: { tax_year: year } }, body: { xml_sha256: sha, role: "other_owner" } }));
      returnChanged(year, next);
    } catch (caught) {
      setError(caught);
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  return { pin, setPin, busy, result, error, lost, sendTest, sendReal, confirmOther };
}

export type Sender = ReturnType<typeof useSender>;

export function PinField({ id, sender, label, note }: { id: string; sender: Sender; label: string; note: string }) {
  return (
    <div className="elster-pin">
      <label htmlFor={id}>{label}</label>
      <span className="elster-pin-box">
        <input
          id={id}
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={sender.pin}
          onChange={(event) => sender.setPin(event.target.value)}
          maxLength={128}
          data-testid="elster-pin"
        />
        <span className="elster-pin-note">{note}</span>
      </span>
    </div>
  );
}

/** The answer of the last send in this panel (a refusal is ErrorNotice's). */
export function SendOutcome({ sender, c }: { sender: Sender; c: TextContext }) {
  const { t } = c;
  const r = sender.result;
  return (
    <>
      {sender.lost ? <p className="elster-box elster-warn">{t.lostConnection}</p> : null}
      <ErrorNotice error={sender.error} />
      {r && r.test_mark ? (
        <p
          className={`elster-box ${r.outcome === "ok" ? "elster-good" : r.outcome === "unknown" ? "elster-warn" : "elster-bad"}`}
          data-testid="elster-test-result"
        >
          {r.outcome === "ok" ? t.testPassed : r.outcome === "unknown" ? t.testUnknown : t.testFailed}
        </p>
      ) : null}
      {r && !r.test_mark && (r.outcome === "rejected" || r.outcome === "failed") ? (
        <p className="elster-box elster-bad" data-testid="elster-send-refused">
          {r.outcome === "rejected" ? t.rejected : t.failed}
        </p>
      ) : null}
      {r && r.outcome !== "ok" && (r.messages ?? []).length > 0 ? (
        <ul className="elster-messages">
          {(r.messages ?? []).map((m, i) => (
            <li key={i}>{m.text}</li>
          ))}
        </ul>
      ) : null}
    </>
  );
}

export function TestCard({ view, sender, c }: { view: ReturnView; sender: Sender; c: TextContext }) {
  const { t } = c;
  const blocked = view.test_blockers;
  return (
    <Card variant="top" tone="muted" label={t.testTitle}>
      <CardHead icon="T">{t.testTitle}</CardHead>
      <p className="elster-strong elster-text">{t.testLine}</p>
      {blocked.length > 0 ? (
        <ul className="elster-messages">
          {blocked.map((issue) => (
            <li key={`${issue.code}|${JSON.stringify(issue.params ?? {})}`}>{issueText(issue, c)}</li>
          ))}
        </ul>
      ) : null}
      <Buttons>
        <Button secondary onClick={() => void sender.sendTest()} disabled={sender.busy !== null || sender.pin === "" || blocked.length > 0 || !view.xml_sha256}>
          {sender.busy === "test" ? t.sending : t.sendTest}
        </Button>
      </Buttons>
    </Card>
  );
}

