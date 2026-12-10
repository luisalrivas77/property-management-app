"use client";

// „IBAN aus der Mietzahlung vom … übernehmen?“ (phase 10 §7.38 (e), D536–D537; mockup 35d frame
// 32): on every tenant not erased (§7.45 1: also one with an IBAN, whose rent may come from a second
// account), the latest rent payment booked to their tenancy whose IBAN no tenant has yet
// (GET /tenants/{id}/iban-proposal; only the mask is served). „Übernehmen“
// stores it through the tenant update (POST …/iban-from-payment with the line the card showed;
// 409 tenant.iban_proposal_stale when it is no longer the proposal, then the card reads again).
import { useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import { Button, Buttons, Card, CardHead, OneLine } from "@/components/kit";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { tenants } from "@/i18n/tenants";
import { ErrorNotice } from "@/lib/ErrorNotice";

export function IbanProposal({ tenantId, onTaken }: { tenantId: string; onTaken: () => void }) {
  const t = useT(tenants);
  const f = useFormat();
  const load = useCallback(
    () => ok(api.GET("/api/tenants/{tenant_id}/iban-proposal", { params: { path: { tenant_id: tenantId } } })),
    [tenantId],
  );
  const proposal = useLoad(load);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const shown = proposal.data;
  // A refused take (409 when the proposal went stale) keeps its notice even when the card's
  // read then finds no proposal; nothing to show only with neither.
  if (!shown && !error) return null;

  async function take(transactionId: string) {
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/tenants/{tenant_id}/iban-from-payment", {
          params: { path: { tenant_id: tenantId } },
          body: { transaction_id: transactionId },
        }),
      );
      onTaken();
      proposal.reload();
    } catch (caught) {
      setError(caught);
      onTaken(); // the tenant may have an IBAN by now (another tab, another person)
      proposal.reload();
    } finally {
      setBusy(false);
    }
  }

  if (!shown) return <ErrorNotice error={error} />;
  const day = f.date(shown.booking_date);
  return (
    <Card variant="top" tone="warn" label={t.ibanProposalTitle(day)}>
      <CardHead icon="!">{t.ibanProposalTitle(day)}</CardHead>
      <OneLine>{t.ibanProposalText(day, f.money(shown.amount), shown.iban_masked)}</OneLine>
      <ErrorNotice error={error} />
      <Buttons>
        <Button type="button" onClick={() => void take(shown.transaction_id)} disabled={busy}>
          {busy ? t.ibanProposalTaking : t.ibanProposalTake}
        </Button>
      </Buttons>
    </Card>
  );
}
