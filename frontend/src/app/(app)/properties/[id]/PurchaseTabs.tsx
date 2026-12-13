"use client";

// Nebenkosten (Anschaffungsnebenkosten, itemised so the AfA basis is traceable) and
// Kaufpreisaufteilung (building/land split candidates, one selected as the AfA basis).
// A Nebenkosten row can be edited (PATCH, e.g. to attach its Beleg later) or removed when it
// was entered by mistake; each change is an event in the Protokoll. Split candidates stay
// append-only (D8): a wrong split is replaced by a new candidate that is then selected.
// Phase 10 §7.38 (mockup 35d): the rows and their panels live in the Kauf & Nebenkosten panel on
// the Immobilien list (components/propertyAreaPanels.tsx); this file keeps the forms, the AfA
// line and the reads they share.
import { useCallback, useState, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import type { AcquisitionCost, AcquisitionCostKind, Document, PriceSplitSource, Property, PurchaseSummary } from "@/api/schemas";
import { DocumentPicker, documentLabel } from "@/components/documents";
import { collector, Field, FormBanner, Submit, useFormErrors } from "@/components/form";
import { blankToNull, decimalInput, toMoneyString, toRate } from "@/components/input";
import { ACQUISITION_COST_KIND, options, PRICE_SPLIT_SOURCE } from "@/components/labels";
import { useLoad } from "@/components/useLoad";
import { OnTopLink } from "@/components/RecordPanels";
import { useFormat, useT } from "@/i18n";
import { propertyPage } from "@/i18n/propertyPage";

import "@/components/pageRows.css";

export const loadDocuments = () => ok(api.GET("/api/documents"));

/** The Nebenkosten's Summe and the AfA line of the selected split, as the server computes
 * them from the Anlage V draft's own facts (phase 10, mockup 25); nothing is summed here. */
export function usePurchaseSummary(propertyId: string) {
  const load = useCallback(
    () => ok(api.GET("/api/properties/{property_id}/purchase-summary", { params: { path: { property_id: propertyId } } })),
    [propertyId],
  );
  return useLoad(load);
}

export function DocumentRef({ id, documents }: { id: string | null | undefined; documents: Document[] | undefined }) {
  const t = useT(propertyPage);
  if (!id) return <>–</>;
  const document = documents?.find((d) => d.id === id);
  return <OnTopLink href={`/documents/${id}`}>{document ? documentLabel(document) : t.document}</OnTopLink>;
}

// --- Nebenkosten ------------------------------------------------------------------------

const COST_KEYS = ["kind", "amount", "paid_on", "document_id", "note"] as const;

/** Add a row, or with `cost` edit it (every field, including the Beleg: pick, swap or
 * "– kein Dokument –" to clear it). */
export function CostForm({ propertyId, cost, onDone }: { propertyId: string; cost?: AcquisitionCost; onDone: () => void }) {
  const t = useT(propertyPage);
  const [kind, setKind] = useState<AcquisitionCostKind>(cost?.kind ?? "real_estate_transfer_tax");
  const [amount, setAmount] = useState(decimalInput(cost?.amount));
  const [paidOn, setPaidOn] = useState(cost?.paid_on ?? "");
  const [documentId, setDocumentId] = useState<string | null>(cost?.document_id ?? null);
  const [note, setNote] = useState(cost?.note ?? "");
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(COST_KEYS);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = collector();
    const money = values.take("amount", toMoneyString(amount));
    if (!values.ok || money === undefined) return form.invalid(values.messages);
    setBusy(true);
    form.clear();
    const fields = { kind, amount: money, paid_on: paidOn || null, document_id: documentId, note: blankToNull(note) };
    try {
      if (cost) {
        await ok(api.PATCH("/api/acquisition-costs/{cost_id}", { params: { path: { cost_id: cost.id } }, body: fields }));
      } else {
        await ok(api.POST("/api/acquisition-costs", { body: { property_id: propertyId, ...fields } }));
      }
      onDone();
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <Field
        id="cost-kind"
        label={t.costKind}
        description={t.fKindDesc}
        errors={form.of("kind")}
      >
        <select value={kind} onChange={(e) => setKind(e.target.value as AcquisitionCostKind)}>
          {options(ACQUISITION_COST_KIND).map(([value, text]) => (
            <option key={value} value={value}>
              {text}
            </option>
          ))}
        </select>
      </Field>
      <Field
        id="cost-amount"
        label={t.fAmount}
        description={t.fAmountDesc}
        errors={form.of("amount")}
      >
        <input type="text" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} required autoComplete="off" />
      </Field>
      <Field
        id="cost-paid"
        label={t.fPaid}
        description={t.fPaidDesc}
        errors={form.of("paid_on")}
      >
        <input type="date" value={paidOn} onChange={(e) => setPaidOn(e.target.value)} />
      </Field>
      <Field
        id="cost-document"
        label={t.receipt}
        description={t.fReceiptDesc}
        errors={form.of("document_id")}
      >
        <DocumentPicker value={documentId} onChange={setDocumentId} />
      </Field>
      <Field
        id="cost-note"
        label={t.fNote}
        description={t.fCostNoteDesc}
        errors={form.of("note")}
      >
        <input type="text" value={note} onChange={(e) => setNote(e.target.value)} autoComplete="off" />
      </Field>
      <Submit busy={busy}>{cost ? t.save : t.add}</Submit>
      <FormBanner errors={form.errors} />
    </form>
  );
}

// --- Kaufpreisaufteilung ----------------------------------------------------------------

const SPLIT_KEYS = ["source", "building_share", "evidence_document_id", "note", "inputs"] as const;

/** The AfA line under the splits: its basis and rate from the month of the handover, or the
 * Gutachten's useful life; without a selected split a to-do naming the buttons, never 0 €. */
export function AfaFigures({ summary, property }: { summary: PurchaseSummary; property: Property }) {
  const t = useT(propertyPage);
  const f = useFormat();
  const afa = summary.afa;
  if (!afa) return null;
  if (afa.basis === null) return <p className="muted">{t.afaNoSplit(t.addSplit, t.choose)}</p>;
  const from = property.purchase_date ? f.month(property.purchase_date) : null;
  return (
    <div className="stack">
      <dl className="page-figs">
        <dt>{t.afaBasisAmount}</dt>
        <dd>{f.money(afa.basis)}</dd>
        {afa.method === "useful_life" && afa.useful_life_years ? (
          <>
            <dt>{t.afaUsefulLife}</dt>
            <dd>{t.afaYears(afa.useful_life_years)}</dd>
          </>
        ) : afa.rate !== null ? (
          <>
            <dt>{t.afaRate}</dt>
            <dd>{t.afaRateFrom(f.percent(afa.rate), from)}</dd>
          </>
        ) : null}
      </dl>
      {Number(afa.movable_deducted) !== 0 ? <p className="muted">{t.afaKitchen(f.money(afa.movable_deducted))}</p> : null}
    </div>
  );
}

export function SplitForm({ propertyId, onDone }: { propertyId: string; onDone: () => void }) {
  const t = useT(propertyPage);
  const [source, setSource] = useState<PriceSplitSource>("purchase_contract");
  const [share, setShare] = useState("");
  const [documentId, setDocumentId] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(SPLIT_KEYS);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = collector();
    const buildingShare = values.take("building_share", toRate(share, 6));
    if (!values.ok || buildingShare === undefined) return form.invalid(values.messages);
    setBusy(true);
    form.clear();
    try {
      await ok(
        api.POST("/api/price-splits", {
          body: { property_id: propertyId, source, building_share: buildingShare, evidence_document_id: documentId, note: blankToNull(note) },
        }),
      );
      onDone();
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <Field
        id="split-source"
        label={t.source}
        description={t.sSourceDesc}
        errors={form.of("source")}
      >
        <select value={source} onChange={(e) => setSource(e.target.value as PriceSplitSource)}>
          {options(PRICE_SPLIT_SOURCE).map(([value, text]) => (
            <option key={value} value={value}>
              {text}
            </option>
          ))}
        </select>
      </Field>
      <Field
        id="split-share"
        label={t.sShare}
        hint={t.sShareHint}
        description={t.sShareDesc}
        errors={form.of("building_share")}
      >
        <input type="text" inputMode="decimal" value={share} onChange={(e) => setShare(e.target.value)} required autoComplete="off" />
      </Field>
      <Field
        id="split-document"
        label={t.sEvidence}
        description={t.sEvidenceDesc}
        errors={form.of("evidence_document_id")}
      >
        <DocumentPicker value={documentId} onChange={setDocumentId} />
      </Field>
      <Field
        id="split-note"
        label={t.fNote}
        description={t.sNoteDesc}
        errors={form.of("note")}
      >
        <input type="text" value={note} onChange={(e) => setNote(e.target.value)} autoComplete="off" />
      </Field>
      <Submit busy={busy}>{t.add}</Submit>
      <FormBanner errors={form.errors} />
    </form>
  );
}
