"use client";

// A record opened on top from anywhere (phase 10 §7.58, D664): a payment or a document tapped
// in a panel or on a page of another section opens as a panel over the place it was tapped in,
// with „‹ <that panel>“ back to it, instead of jumping to Zu prüfen or Dokumente. The host is
// mounted once in the app layout and answers its own hash kinds (`#d-zahlung-<transaction id>`,
// `#d-dokument-<document id>`), which no page uses, so a page's own panels (`umsatz`, `document`)
// are never shown twice. A link opens it through useRecordLink: inside a panel the record
// stacks on that panel (lib/detailHash.ts openChildDetail), on a page it is a panel of its own.
//
// The kinds with a panel that loads from an id alone are these two. An account, a statement, a
// flat's panels, a coin or a price panel need their page's data, so a tap on them is a page
// change with the back bar (components/BackBar.tsx) that brings the panel here back.
import "./recordPanels.css";

import Link from "next/link";
import { type AnchorHTMLAttributes, lazy, type MouseEvent, type ReactNode, Suspense } from "react";

import { useT } from "@/i18n";
import { recordPanels as messages } from "@/i18n/recordPanels";
import { closeDetail, detailHref, detailIdOf, openChildDetail, openDetail, useDetailHash } from "@/lib/detailHash";

import { DetailPanel, type DetailLinkProps, usePanelTitle } from "./DetailPanel";
import { LoadingLine } from "./ui";

export const PAYMENT = "zahlung";
export const DOCUMENT = "dokument";
export type RecordKind = typeof PAYMENT | typeof DOCUMENT;

// The bodies load only when a record is opened, so no page carries the payment panel's code.
const PaymentBody = lazy(() => import("./recordPanelBodies").then((m) => ({ default: m.PaymentBody })));
const DocumentBody = lazy(() => import("./recordPanelBodies").then((m) => ({ default: m.DocumentBody })));

const TITLES = "hausbuch:record-titles";

/** The name the tapped row shows (the payee, the file), kept per hash for the panel's title. */
function keepTitle(hash: string, title: string | undefined): void {
  if (!title) return;
  try {
    const titles = JSON.parse(window.sessionStorage.getItem(TITLES) ?? "{}") as Record<string, string>;
    titles[hash] = title;
    const keys = Object.keys(titles);
    for (const key of keys.slice(0, Math.max(0, keys.length - 50))) delete titles[key];
    window.sessionStorage.setItem(TITLES, JSON.stringify(titles));
  } catch {
    // the panel falls back to „Zahlung“ / „Dokument“
  }
}

function keptTitle(hash: string): string | undefined {
  try {
    return (JSON.parse(window.sessionStorage.getItem(TITLES) ?? "{}") as Record<string, string>)[hash];
  } catch {
    return undefined;
  }
}

/** Props for a link that opens a payment or a document on top of where it is tapped. `title` is
 * what the row shows, used as the panel's title until a reload. */
export function useRecordLink(): (kind: RecordKind, id: string, title?: string) => DetailLinkProps {
  const parent = usePanelTitle();
  return (kind, id, title) => {
    const href = detailHref(kind, id);
    return {
      href,
      onClick: (event: MouseEvent<HTMLAnchorElement>) => {
        if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        keepTitle(href, title);
        if (parent === undefined) openDetail(kind, id);
        else openChildDetail(kind, id, parent);
      },
      "aria-current": undefined,
    };
  };
}

/** The record a plain in-app href names, when it is one that opens on top: Zu prüfen's line
 * (`/inbox?umsatz=<id>`) or a document's page (`/documents/<id>`, without an anchor: a link to
 * one of the page's sections stays a page change with the back bar). */
export function recordOf(href: string): { kind: RecordKind; id: string } | null {
  let url: URL;
  try {
    url = new URL(href, "http://app.invalid");
  } catch {
    return null;
  }
  if (url.origin !== "http://app.invalid" || url.hash) return null;
  const line = url.pathname === "/inbox" ? url.searchParams.get("umsatz") : null;
  if (line) return { kind: PAYMENT, id: line };
  const document = /^\/documents\/([0-9A-Za-z-]+)$/.exec(url.pathname)?.[1];
  if (document && document !== "new" && !url.search) return { kind: DOCUMENT, id: document };
  return null;
}

/** A link that opens a payment or a document on top when its href names one (recordOf), and is
 * an ordinary link otherwise (a page change, which the back bar covers). For actions whose href
 * comes from a table or the server. `title` names the record's panel. */
export function OnTopLink({
  href,
  title,
  children,
  ...rest
}: Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "href" | "title"> & { href: string; title?: string; children: ReactNode }) {
  const record = useRecordLink();
  const found = recordOf(href);
  if (found) {
    return (
      <a {...rest} {...record(found.kind, found.id, title)}>
        {children}
      </a>
    );
  }
  return (
    <Link href={href} {...rest}>
      {children}
    </Link>
  );
}

export function RecordPanels() {
  const t = useT(messages);
  const hash = useDetailHash();
  const payment = detailIdOf(hash, PAYMENT);
  const document = detailIdOf(hash, DOCUMENT);
  if (!payment && !document) return null;
  const title = keptTitle(hash) ?? (payment ? t.payment : t.document);
  return (
    <div className="record-panels">
      <DetailPanel key={hash} title={title} onClose={closeDetail}>
        <Suspense fallback={<LoadingLine />}>
          {payment ? <PaymentBody id={payment} /> : document ? <DocumentBody id={document} /> : null}
        </Suspense>
      </DetailPanel>
    </div>
  );
}
