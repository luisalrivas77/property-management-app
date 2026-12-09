"use client";

// Eigentümer (§9.1): list with inline create and edit (Name, Steuer-ID-Referenz,
// Kirchensteuer, Bundesland). The typed Grenzsteuersatz is gone (phase 4 D90, migration 0016):
// the rate is derived per year from income inputs (phase-4.md §9). Since phase 10 D281 the
// income inputs, Kinder und Haushalt are typed under Steuern › Eure Angaben; the section
// „Einkommen“ here (#einkommen, #kinder, #haushalt kept for old links) points there.
import { useState, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import type { Owner, StateCode } from "@/api/schemas";
import { collector, Field, FormBanner, Submit, useFormErrors } from "@/components/form";
import { DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
import { Buttons, Card, CardHead, LinkRow, PanelHead, RowList } from "@/components/kit";
import { Letter } from "@/components/propertyAreaRows";
import Link from "next/link";

import { blankToNull } from "@/components/input";
import { options, STATE_CODE } from "@/components/labels";
import { taxFormHref } from "@/components/taxYear";
import { Loading, Notice } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useT } from "@/i18n";
import { owners as ownersText } from "@/i18n/owners";

const loadOwners = () => ok(api.GET("/api/owners"));
const KEYS = ["full_name", "tax_id_ref", "church_tax", "tax_state"] as const;

export default function OwnersPage() {
  const t = useT(ownersText);
  const owners = useLoad(loadOwners);
  const detail = useDetail("eigentuemer");
  const [saved, setSaved] = useState<string | null>(null);
  const open = detail.id ? owners.data?.find((owner) => owner.id === detail.id) : undefined;

  // Mockup 35d frames 29 and 30 (§7.44 (c)): the owners as one card of rows; a row opens the same
  // form (same fields, same save) in a panel. The create form keeps its place and its anchor.
  const panel = open ? (
    <DetailPanel title={open.full_name} backLabel={t.back} onClose={detail.close}>
      <PanelHead eyebrow={t.editEyebrow} />
      <OwnerForm
        key={open.id}
        owner={open}
        onDone={(message) => {
          detail.close();
          setSaved(message);
          owners.reload();
        }}
        onCancel={detail.close}
      />
    </DetailPanel>
  ) : null;

  return (
    <DetailLayout panel={panel}>
      <section>
        <div className="page-head">
          <h1>{t.title}</h1>
          <span className="spacer" />
          <a href="#eigentuemer-anlegen" className="button-link">
            {t.createOwner}
          </a>
        </div>
        <p className="muted">{t.intro}</p>
        {saved ? <Notice>{saved}</Notice> : null}
        <div className="k-stack">
          <Loading state={owners}>
            {(list) =>
              list.length === 0 ? (
                <p className="muted">
                  {t.noneYetBefore}
                  <a href="#eigentuemer-anlegen">{t.createOwner}</a>
                  {t.noneYetAfter}
                </p>
              ) : (
                <Card variant="top" tone="kb" label={t.title}>
                  <CardHead icon="E" aside={String(list.length)}>
                    {t.title}
                  </CardHead>
                  <RowList label={t.title}>
                    {list.map((owner) => (
                      <LinkRow
                        key={owner.id}
                        link={detail.linkProps(owner.id)}
                        lead={<Letter tone="e">{owner.full_name.slice(0, 1).toUpperCase()}</Letter>}
                        label={owner.full_name}
                        sub={t.rowSub(
                          owner.tax_id_ref ?? "–",
                          owner.church_tax && owner.tax_state ? t.churchTaxYes(STATE_CODE[owner.tax_state]) : t.churchTaxNo,
                        )}
                      />
                    ))}
                  </RowList>
                </Card>
              )
            }
          </Loading>
          <Card variant="top" tone="cfe" label={t.income}>
            <CardHead icon="E">
              <span id="einkommen">{t.income}</span>
            </CardHead>
            <p id="kinder" className="k-oneline">
              {t.incomeMoved}
            </p>
            <p id="haushalt">
              <Link className="button-link" href={taxFormHref("angaben", { year: new Date().getFullYear(), propertyId: null, ownerId: null })}>
                {t.openYourDetails}
              </Link>
            </p>
          </Card>
          <h2 id="eigentuemer-anlegen">{t.createOwner}</h2>
          <OwnerForm
            key={owners.data?.length ?? 0}
            onDone={(message) => {
              setSaved(message);
              owners.reload();
            }}
          />
        </div>
      </section>
    </DetailLayout>
  );
}

function OwnerForm({ owner, onDone, onCancel }: { owner?: Owner; onDone: (message: string) => void; onCancel?: () => void }) {
  const t = useT(ownersText);
  const prefix = owner ? `owner-${owner.id}` : "owner-new";
  const [fullName, setFullName] = useState(owner?.full_name ?? "");
  const [taxIdRef, setTaxIdRef] = useState(owner?.tax_id_ref ?? "");
  const [churchTax, setChurchTax] = useState(owner?.church_tax ?? false);
  const [taxState, setTaxState] = useState<StateCode | "">(owner?.tax_state ?? "");
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(KEYS);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = collector();
    if (churchTax && taxState === "") {
      values.take("tax_state", { ok: false, message: t.churchTaxNeedsState });
    }
    if (!values.ok) return form.invalid(values.messages);
    const body = {
      full_name: fullName.trim(),
      tax_id_ref: blankToNull(taxIdRef),
      church_tax: churchTax,
      tax_state: taxState === "" ? null : taxState,
    };
    setBusy(true);
    form.clear();
    try {
      if (owner) {
        await ok(api.PATCH("/api/owners/{owner_id}", { params: { path: { owner_id: owner.id } }, body }));
        onDone(t.saved);
      } else {
        await ok(api.POST("/api/owners", { body }));
        onDone(t.created);
      }
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <Card variant="top">
        <div className="grid">
          <Field
            id={`${prefix}-name`}
            label={t.colName}
            description={t.nameDescription}
            errors={form.of("full_name")}
          >
            <input type="text" value={fullName} onChange={(e) => setFullName(e.target.value)} required autoComplete="off" />
          </Field>
          <Field
            id={`${prefix}-tax`}
            label={t.colTaxIdRef}
            hint={t.taxIdRefHint}
            description={t.taxIdRefDescription}
            errors={form.of("tax_id_ref")}
          >
            <input type="text" value={taxIdRef} onChange={(e) => setTaxIdRef(e.target.value)} autoComplete="off" />
          </Field>
          <Field
            id={`${prefix}-state`}
            label={t.state}
            description={t.stateDescription}
            errors={form.of("tax_state")}
          >
            <select value={taxState} onChange={(e) => setTaxState(e.target.value as StateCode | "")}>
              <option value="">–</option>
              {options(STATE_CODE).map(([value, text]) => (
                <option key={value} value={value}>
                  {text}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <label className="inline">
          <input type="checkbox" checked={churchTax} onChange={(e) => setChurchTax(e.target.checked)} />
          {t.paysChurchTax}
        </label>
      </Card>
      <Buttons>
        <Submit busy={busy}>{owner ? t.save : t.create}</Submit>
        {onCancel ? (
          <button type="button" className="secondary" onClick={onCancel}>
            {t.cancel}
          </button>
        ) : null}
      </Buttons>
      <FormBanner errors={form.errors} />
    </form>
  );
}
