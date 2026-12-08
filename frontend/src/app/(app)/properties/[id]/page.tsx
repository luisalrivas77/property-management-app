"use client";

// The property's own page is gone (phase 10 §7.38, D523–D524; mockup 35d, Luis 8 Dec 2026: „We can
// fold all of these as side panels there“): every area is a side panel on the Immobilien list.
// An old link (a reminder, a to-do, a bookmark: `?tab=<section or former tab>`, `#card-…`,
// `#nebenkostenpauschalen`, `?neu=1`, an old row hash `#d-cost-<id>`) replaces itself with the
// list and the panel it names (components/propertyAreas.ts `oldPropertyTarget`); `darlehen` goes
// to the loan's page when the flat has exactly one loan, else to the flat's panel.
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";

import { api, ok } from "@/api/client";
import { areaHref, flatHref, oldPropertyTarget } from "@/components/propertyAreas";
import { useT } from "@/i18n";
import { propertyPage } from "@/i18n/propertyPage";

export default function PropertyPage() {
  const t = useT(propertyPage);
  return (
    <Suspense fallback={<p className="muted">{t.loading}</p>}>
      <Redirect />
    </Suspense>
  );
}

function Redirect() {
  const t = useT(propertyPage);
  const { id } = useParams<{ id: string }>();
  const search = useSearchParams();
  const router = useRouter();
  const tab = search.get("tab");
  const created = search.get("neu") === "1";

  useEffect(() => {
    let cancelled = false;
    const target = oldPropertyTarget(id, tab, window.location.hash, created);
    async function go() {
      if (target.kind === "area") return router.replace(areaHref(id, target.area));
      if (target.kind === "item") return router.replace(`/properties${target.hash}`);
      if (target.loan) {
        const loans = await ok(api.GET("/api/properties/{property_id}/loans", { params: { path: { property_id: id } } })).catch(() => []);
        if (cancelled) return;
        if (loans.length === 1 && loans[0]) return router.replace(`/loans/${loans[0].id}`);
      }
      router.replace(flatHref(id));
    }
    void go();
    return () => {
      cancelled = true;
    };
  }, [id, tab, created, router]);

  return <p className="muted">{t.loading}</p>;
}
