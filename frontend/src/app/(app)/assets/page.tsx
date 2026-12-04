"use client";

// Anlagen (phase 10 mockup 20, §7.6): four sections as chips, ?tab=… links (etf, krypto,
// immobilie). Übersicht (./Overview.tsx) is the total, large, with the split of the assets inside
// it, and one card per kind; no fund or coin is listed there (Luis, 23 Nov 2026). `?kurs=<asset
// id>` opens a price form in the detail panel. The tab also holds what Übersicht showed of the
// net worth over time (components/healthFigures.tsx, AssetsHealthSection): `?month_end=YYYY-MM-DD`
// opens the card „Monatsabschluss festhalten“ for that month-end, and „Vermögen im Verlauf“
// follows. Under it since phase 10 wave 3 (a) (§7.9 (a), D288): what was Planung › Vermögen, the
// net worth in some years on the rates the household typed (`#annahme`), its rates changed in place
// with „Rendite ändern“ (`#rendite`, §7.10 (a)), components/householdPlan.tsx.
//
// Anlagen › ETF (phase 6 step 4, §13; phase 10 §7.6): „ETF gesamt“, the depots' gain since the
// start (./Performance.tsx, GET /assets/performance), this year's distributions, the savings plans
// into a depot (GET /household-plan's detected plans), one card per depot whose panel lists its
// payments in and out and its funds (GET /assets/etf), and the depots' documents.
// Since phase 10 D280 Anteile, Kurs and Wert are the Übersicht's (the net worth's valuation,
// D167): the newest stored daily price with its source and day; a fund whose report disagrees
// with the booked trades has no value (D165 (3)), and a fund no daily source prices shows „Kurs
// aus dem Bericht vom …“ with the badge „kein Tageskurs“ (D174 (4)). The report's own price and
// value appear only as „Zur Kontrolle“ in the position's panel (D267, `#d-fonds-<account>~<asset>`).
// Einstand is the plain sum of the purchases while a fund was only bought (lots are phase 7).
// The Sparer-Pauschbetrag and Vorabpauschale cards (phase 8, D170, no figure) are gone (§7.6).
//
// Anlagen › Krypto (phase 7 step 6, ./Crypto.tsx): lots and the holding period; its „Kurs
// eintragen“ opens Übersicht's price forms with `?kurs=<asset>&tag=<day>`.
//
// Anlagen › Immobilie (./Property.tsx): the property's Planung, moved here from Planung; an old
// /planning link that names a property lands here (lib/planningRoutes.ts).
import "./assets.css";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { api, ok } from "@/api/client";
import { todayIso } from "@/components/format";
import { AssetsHealthSection } from "@/components/healthFigures";
import { HouseholdProjection, PlanProvider, useStaleAssumptionsRedirect } from "@/components/householdPlan";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { common } from "@/i18n/common";
import { assets } from "@/i18n/assets";

import { CryptoTab } from "./Crypto";
import { EtfTab } from "./EtfTab";
import { OverviewTab } from "./Overview";
import { PropertyTab } from "./Property";


type TabKey = "uebersicht" | "etf" | "krypto" | "immobilie";
const TABS: readonly string[] = ["etf", "krypto", "immobilie"];

export default function AssetsPage() {
  return (
    <Suspense fallback={<Fallback />}>
      <Assets />
    </Suspense>
  );
}

/** Whether the household has a property; null while unknown or when the read failed. */
const loadHasProperty = (): Promise<boolean | null> =>
  ok(api.GET("/api/properties")).then(
    (rows) => rows.length > 0,
    () => null,
  );

function Fallback() {
  const c = useT(common);
  return <p className="muted">{c.loading}</p>;
}

function Assets() {
  const t = useT(assets);
  useStaleAssumptionsRedirect("/assets");
  const f = useFormat();
  const search = useSearchParams();
  const priceFor = search.get("kurs");
  const priceDay = search.get("tag");
  const asked = search.get("tab");
  const monthEnd = search.get("month_end");
  const tab: TabKey = priceFor || monthEnd ? "uebersicht" : asked && TABS.includes(asked) ? (asked as TabKey) : "uebersicht";
  const tabs: { key: TabKey; label: string; href: string }[] = [
    { key: "uebersicht", label: t.tabOverview, href: "/assets" },
    { key: "etf", label: t.tabEtf, href: "/assets?tab=etf" },
    { key: "krypto", label: t.tabCrypto, href: "/assets?tab=krypto" },
    { key: "immobilie", label: t.tabProperty, href: "/assets?tab=immobilie" },
  ];
  // 33f frame 4: a household without a property has no Immobilie tab; it shows while that is
  // unknown, and while it is the tab open (an old link).
  const hasProperty = useLoad(loadHasProperty).data;
  const shown = hasProperty === false && tab !== "immobilie" ? tabs.filter((item) => item.key !== "immobilie") : tabs;
  return (
    <section>
      <div className="page-head">
        <div>
          <h1>{t.title}</h1>
          <p className="muted">{t.asOf(f.date(todayIso()))}</p>
        </div>
      </div>
      <nav className="asset-chips" aria-label={t.sections}>
        {shown.map((item) => (
          <Link key={item.key} href={item.href} aria-current={item.key === tab ? "page" : undefined}>
            {item.label}
          </Link>
        ))}
      </nav>
      {tab === "etf" ? (
        <EtfTab />
      ) : tab === "krypto" ? (
        <CryptoTab />
      ) : tab === "immobilie" ? (
        <PropertyTab />
      ) : (
        <PlanProvider page="/assets" backLabel={t.tabOverview}>
          <AssetsHealthSection after={<HouseholdProjection />}>
            <OverviewTab priceFor={priceFor} priceDay={priceDay} />
          </AssetsHealthSection>
        </PlanProvider>
      )}
    </section>
  );
}
