"use client";

// Anlagen › Immobilie (phase 10 §7.6, D288; redesign §7.14, mockup 33j): the property's Planung in
// the kit's cards (PropertyScreen.tsx): „Bei Verkauf“, Eigenkapital, „Geld zurück“, „Eure
// Annahmen“ and the year so far, each opening a panel. This file loads what the page needs
// (the properties, GET /assets/performance, GET /properties/payback) and picks the property; with
// none it offers the purchase contract; after a new estimate it reads them again. Every figure is
// the server's. The old links (/planning?section=immobilie, ?immobilie=<id>) land here with their
// levers.
import { useSearchParams } from "next/navigation";
import { useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import { Button, Card, CardHead, CardStack, OneLine } from "@/components/kit";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useT } from "@/i18n";
import { assets } from "@/i18n/assets";
import { assetsProperty } from "@/i18n/assetsProperty";

import { loadPerformance } from "./Performance";
import { PropertyScreen } from "./PropertyScreen";

import "./assetsParts.css";

export function PropertyTab() {
  const search = useSearchParams();
  const requested = search.get("immobilie");
  const load = useCallback(async () => {
    const [properties, performance, payback] = await Promise.all([
      ok(api.GET("/api/properties")),
      loadPerformance(),
      ok(api.GET("/api/properties/payback")).catch(() => null),
    ]);
    return { properties, performance, payback };
  }, []);
  const state = useLoad(load);
  // A saved estimate changes the equity, the net worth and the projection: read everything again
  // and mount the screen afresh so its own reads (scenarios, projection) follow.
  const [version, setVersion] = useState(0);
  const o = useT(assetsProperty);
  const a = useT(assets);
  return (
    <Loading state={state}>
      {({ properties, performance, payback }) => {
        const property = properties.find((p) => p.id === requested) ?? properties[0];
        if (!property) {
          return (
            <CardStack>
              <Card variant="top" tone="up" label={o.noProperty}>
                <CardHead icon="I">{a.tabProperty}</CardHead>
                <span className="k-big2">{o.noProperty}</span>
                <OneLine>{o.noPropertyLine}</OneLine>
                <div className="asset-empty-action">
                  <Button link={{ href: "/properties/new" }}>{o.uploadContract}</Button>
                </div>
              </Card>
            </CardStack>
          );
        }
        const perProperty = payback?.properties ?? [];
        return (
          <PropertyScreen
            key={`${property.id}-${version}`}
            property={property}
            properties={properties}
            performance={performance}
            payback={properties.length > 1 ? (perProperty.find((row) => row.property_id === property.id) ?? null) : payback}
            perProperty={perProperty}
            onEstimateSaved={() => {
              setVersion((n) => n + 1);
              state.reload();
            }}
          />
        );
      }}
    </Loading>
  );
}
