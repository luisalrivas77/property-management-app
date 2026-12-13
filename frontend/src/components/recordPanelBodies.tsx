"use client";

// The bodies of the records opened on top (phase 10 §7.58, components/RecordPanels.tsx), loaded
// only when one is opened. A payment is Zu prüfen's payment panel as Konten shows it (the
// allocation panel with „So zählt die Zahlung“); a document is Dokumente's document panel. Each
// loads its record by id; saving a payment leads back to the panel it was opened from.
import "@/app/(app)/documents/documents.css";

import { useState } from "react";

import { backDetail } from "@/lib/detailHash";

import { AllocationPanel } from "./allocations";
import { DocumentPanel } from "./documentPanel";
import { loadDirectory } from "./entities";
import { PaymentKindCard, type PaymentKind } from "./paymentKind";
import { useLoad } from "./useLoad";

export function PaymentBody({ id }: { id: string }) {
  const [held, setHeld] = useState<PaymentKind>("normal");
  return (
    <AllocationPanel
      key={id}
      transactionId={id}
      inbox
      onSaved={() => backDetail()}
      kindSlot={<PaymentKindCard key={`kind-${id}`} transactionId={id} privatePayment={false} held={held} onHold={setHeld} />}
    />
  );
}

export function DocumentBody({ id }: { id: string }) {
  const directory = useLoad(loadDirectory);
  return <DocumentPanel key={id} id={id} directory={directory.data ?? null} onChanged={() => undefined} />;
}
