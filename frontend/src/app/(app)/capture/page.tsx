"use client";

// Beleg fotografieren (docs/phases/phase-2.md §9, docs/mockups/06-mobile-capture.png; phase 10
// §7.37 (12), mockup 35c frames 13–15): the phone capture page, reached from the review page
// (Zu prüfen), from Dokumente („Dokument fotografieren“, `?von=dokumente`, whose back link then
// reads „‹ Dokumente“) and from the home-screen shortcut (app/manifest.ts). The screen itself is
// components/capture.tsx.
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { CaptureScreen } from "@/components/capture";
import { useT } from "@/i18n";
import { capture } from "@/i18n/documentPage";
import { shell } from "@/i18n/shell";

import "@/app/(app)/documents/documents.css";

export default function CapturePage() {
  return (
    <Suspense fallback={<p className="muted">…</p>}>
      <Capture />
    </Suspense>
  );
}

function Capture() {
  const nav = useT(shell);
  const t = useT(capture);
  const fromDocuments = useSearchParams().get("von") === "dokumente";
  return (
    <section className="dk-capture">
      <div className="page-head">
        <h1>{t.title}</h1>
      </div>
      <p className="eyebrow dk-back">
        {fromDocuments ? <Link href="/documents">‹ {nav.documents}</Link> : <Link href="/inbox">‹ {nav.inbox}</Link>}
      </p>
      <CaptureScreen />
    </section>
  );
}
