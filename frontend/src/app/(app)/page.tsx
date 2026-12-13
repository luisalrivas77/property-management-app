"use client";

// Übersicht as mockup 33k v3 (phase 10 §7.14, approved 29 Nov 2026): the top cards first (the net
// worth of 33h, „Finanzielle Gesundheit“ with its three figures, „Eure Bereiche“ with one row per
// section, Zu prüfen, „Jetzt dran“ with the household's to-dos (phase-3.md D136,
// components/overviewTodos.tsx) and „Nächste Termine“ (phase-5.md §11, GET /reminders);
// components/overviewTiles.tsx, overviewAreas.tsx and overviewNow.tsx), in two columns on the
// computer (frame 14), a tapped card's panel beside or over the page. Before
// §7.14 the page was mockup 15-B2's tiles (D268); the tiles Anlegbar, Cashflow, Immobilie, Depot,
// Krypto, Bank and the goal tile left it.
// The phase 9 block (components/healthFigures.tsx) left the page for the sections it is about
// (§7.6, Luis 23 Nov 2026): the reserve, the limits and the Kennzahlen to Haushalt, the month-end
// card, the split of the assets and „Vermögen im Verlauf“ to Anlagen › Übersicht; an old link
// `/?month_end=…` is forwarded there. The property cards and the head buttons „Mieter“ and
// „Neue Immobilie“ left the page; Immobilien shows the same cards, its „Immobilie hinzufügen“
// and the Mieter row. With no property yet the page keeps its hint, with the links to Eigentümer
// and „Immobilie anlegen“.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import { useAuth } from "@/auth/AuthGate";
import { DetailLayout, useDetail } from "@/components/DetailPanel";
import { todayIso } from "@/components/format";
import { loadGoal } from "@/components/householdGoal";
import { loadParts } from "@/components/overviewNetWorth";
import { OverviewTiles, TilePanel, isOverviewPanelId, loadBudget, loadHealthOnly, loadInbox, loadNetWorthToday } from "@/components/overviewTiles";
import { NowPanel, isNowPanelId } from "@/components/overviewNow";
import { useOverviewTodos } from "@/components/overviewTodos";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { overview as catalogue } from "@/i18n/overview";

/** Once every tile's read has settled, or after this long at the latest, the page's other reads
 * start (below). */
const TILES_FIRST_MAX_MS = 20_000;

interface Gate {
  promise: Promise<void>;
  open: () => void;
}

function createGate(): Gate {
  let open = () => {};
  const promise = new Promise<void>((resolve) => {
    open = resolve;
  });
  return { promise, open };
}

/** The household's properties: the empty state and the tiles' panels read them. The to-do list
 * reads /properties at the same moment, so it is sent once (fetchShared). */
function loadProperties() {
  return ok(api.GET("/api/properties"));
}

/** A month-end to-do's old link (`/?month_end=YYYY-MM-DD`, as rules/health and rules/plan
 * still write it) opens its card on Anlagen › Übersicht since phase 10 §7.6. Read from the
 * location, not useSearchParams, so the page needs no Suspense boundary. */
function useForwardMonthEnd() {
  const router = useRouter();
  useEffect(() => {
    const day = new URLSearchParams(window.location.search).get("month_end");
    if (day) router.replace(`/assets?month_end=${encodeURIComponent(day)}`);
  }, [router]);
}

export default function OverviewPage() {
  useForwardMonthEnd();
  const { me } = useAuth();
  const t = useT(catalogue);
  const f = useFormat();
  const netWorth = useLoad(loadNetWorthToday);
  const health = useLoad(loadHealthOnly);
  const goal = useLoad(loadGoal);
  const inbox = useLoad(loadInbox);
  const budget = useLoad(loadBudget);
  const parts = useLoad(loadParts);
  // Tiles first (21 Nov 2026): one load sent about 27 reads at once to a container with a quarter
  // of a CPU, so the tiles waited behind the to-do list's drafts. The to-do list, the coming
  // dates and the property list start once every tile's read
  // has settled, with or without an error, and after TILES_FIRST_MAX_MS at the latest, so none
  // waits forever. The property list and the to-do list then read /properties together, so it
  // is sent once (fetchShared).
  const [gate] = useState(createGate);
  const tilesSettled = [netWorth, health, goal, inbox, budget, parts].every((state) => !state.loading);
  useEffect(() => {
    if (tilesSettled) gate.open();
  }, [tilesSettled, gate]);
  useEffect(() => {
    const timer = window.setTimeout(gate.open, TILES_FIRST_MAX_MS);
    return () => window.clearTimeout(timer);
  }, [gate]);
  const loadReminders = useCallback(() => gate.promise.then(() => ok(api.GET("/api/reminders"))), [gate]);
  const reminders = useLoad(loadReminders);
  const loadList = useCallback(() => gate.promise.then(loadProperties), [gate]);
  const propertyList = useLoad(loadList);
  const todos = useOverviewTodos(reminders, gate.promise);
  const detail = useDetail("kachel");
  const today = todayIso();
  const tiles = { netWorth, health, goal, inbox, budget, parts };
  const properties = (propertyList.data ?? []).map((property) => ({ id: property.id, label: property.label }));

  let panel: ReactNode = null;
  if (isNowPanelId(detail.id)) panel = <NowPanel id={detail.id} todos={todos} reminders={reminders} detail={detail} />;
  else if (isOverviewPanelId(detail.id)) panel = <TilePanel id={detail.id} data={tiles} detail={detail} properties={properties} />;

  return (
    <DetailLayout panel={panel}>
      <section>
        <div className="page-head">
          <h1>{t.title}</h1>
          <span className="muted">
            {t.household(me.workspace.name)} · {t.asOf(f.date(today))}
          </span>
        </div>
        <OverviewTiles data={tiles} detail={detail} todos={todos} reminders={reminders} />
        <Loading state={propertyList}>
          {(list) =>
            list.length === 0 ? (
              <div className="card stack">
                <p>{t.noProperty}</p>
                <p className="muted">{t.noPropertyHint}</p>
                <p className="row" data-back="none">
                  <Link href="/owners">{t.owners}</Link>
                  <Link href="/properties/new">{t.newProperty}</Link>
                </p>
              </div>
            ) : null
          }
        </Loading>
      </section>
    </DetailLayout>
  );
}
