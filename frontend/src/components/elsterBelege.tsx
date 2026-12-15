"use client";

// „Daten von ELSTER“ (phase 12 §11, mockup 35e frame 40): the Belegabruf, the certificates ELSTER
// holds per person compared with the app's. Its API is step 4, not on main yet, so the card shows
// only that it is not available; the fetch button („Daten von ELSTER abrufen“) is hidden. Step 4
// wires this component to GET /tax/{year}/elster/belege and the permission, unlock and fetch
// calls, replacing the line below.
import { useT } from "@/i18n";
import { elster as messages } from "@/i18n/elster";

import { Card, CardHead } from "./kit";

export function ElsterBelegeCard({ year }: { year: number }) {
  const t = useT(messages);
  return (
    <Card variant="top" tone="cmo" label={t.partData} className="elster-belege">
      <CardHead icon="D">{t.partData}</CardHead>
      <p className="k-oneline" data-testid="elster-belege-unavailable" data-year={year}>
        {t.dataNotYet}
      </p>
    </Card>
  );
}
