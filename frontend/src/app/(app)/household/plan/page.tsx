"use client";

// „Euer Plan“ had a page of its own here (phase 10 §7.11 (h), D306) until 4 Dec 2026, when Luis
// folded it into Haushalt › Ziel and dropped its share view („Zum Teilen“). An old link (a
// bookmark) now lands on Ziel, with the panel it had open where Ziel has the same one.
import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { GOAL_DETAIL, GOAL_PAGE } from "@/components/householdGoal";
import { ZIEL_IDS } from "@/components/householdGoalScreen";
import { LoadingLine } from "@/components/ui";
import { detailHref, detailIdOf } from "@/lib/detailHash";

/** The old page's panels (detail kind „plan“) and Ziel's matching ones. */
const SAME_PANEL: Record<string, string> = {
  ziel: ZIEL_IDS.words,
  weg: ZIEL_IDS.plan,
  annahmen: ZIEL_IDS.assumptions,
  risiken: ZIEL_IDS.risks,
};

function target(hash: string): string {
  const old = detailIdOf(hash, "plan");
  const panel = old == null ? undefined : SAME_PANEL[old];
  return panel ? `${GOAL_PAGE}${detailHref(GOAL_DETAIL, panel)}` : GOAL_PAGE;
}

export default function HouseholdPlanPage() {
  const router = useRouter();
  useEffect(() => {
    router.replace(target(window.location.hash));
  }, [router]);
  return <LoadingLine />;
}
