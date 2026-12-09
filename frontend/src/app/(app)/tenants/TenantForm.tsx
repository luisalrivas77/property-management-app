"use client";

// Mieter form (§9.1; cards since phase 10 §7.41 (c)): Name, E-Mail, Telefon, then the tenant's
// IBANs (§7.41 (a), D575): each IBAN in force is a row with its mask and its own „Entfernen“
// (DELETE /tenants/{id}/ibans/{row}, a correction on the record), and one field adds another
// (POST /tenants/{id}/ibans). The IBAN is write-only: the API never returns it, only the mask
// (DE12 **** 3456). A new tenant takes one IBAN with the rest. Personal data: messages never
// repeat what was typed.
import { useState, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import type { Tenant } from "@/api/schemas";
import { Field, FormBanner, Submit, useFormErrors } from "@/components/form";
import { blankToNull } from "@/components/input";
import { Button, Buttons, Card, CardHead, PanelNote } from "@/components/kit";
import { useT } from "@/i18n";
import { tenants } from "@/i18n/tenants";

const KEYS = ["full_name", "email", "phone", "iban"] as const;
const CODE_FIELDS = { "iban.": "iban" };

export function TenantForm({
  tenant,
  idPrefix = "tenant",
  onSaved,
  onIbansChanged,
  submitLabel,
}: {
  tenant?: Tenant;
  idPrefix?: string;
  onSaved: (tenant: Tenant) => void;
  /** After one IBAN was removed: the form stays open (onSaved would close a sheet). */
  onIbansChanged?: (tenant: Tenant) => void;
  submitLabel?: string;
}) {
  const t = useT(tenants);
  const [fullName, setFullName] = useState(tenant?.full_name ?? "");
  const [email, setEmail] = useState(tenant?.email ?? "");
  const [phone, setPhone] = useState(tenant?.phone ?? "");
  const [iban, setIban] = useState("");
  const [ibans, setIbans] = useState(tenant?.ibans ?? []);
  const [removing, setRemoving] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const form = useFormErrors(KEYS, CODE_FIELDS);

  async function submit(event: FormEvent<HTMLFormElement>) {
    // An inline tenant form sits inside the tenancy form's dialog: keep the event here.
    event.preventDefault();
    event.stopPropagation();
    setBusy(true);
    form.clear();
    try {
      const base = { full_name: fullName.trim(), email: blankToNull(email), phone: blankToNull(phone) };
      if (tenant) {
        const path = { params: { path: { tenant_id: tenant.id } } };
        let saved = await ok(api.PATCH("/api/tenants/{tenant_id}", { ...path, body: base }));
        if (iban.trim() !== "") saved = await ok(api.POST("/api/tenants/{tenant_id}/ibans", { ...path, body: { iban: iban.trim() } }));
        setIban("");
        setIbans(saved.ibans ?? []);
        onSaved(saved);
      } else {
        const saved = await ok(api.POST("/api/tenants", { body: { ...base, iban: blankToNull(iban) } }));
        onSaved(saved);
      }
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  async function remove(rowId: string) {
    if (!tenant) return;
    setRemoving(rowId);
    form.clear();
    try {
      const saved = await ok(
        api.DELETE("/api/tenants/{tenant_id}/ibans/{tenant_iban_id}", { params: { path: { tenant_id: tenant.id, tenant_iban_id: rowId } } }),
      );
      setIbans(saved.ibans ?? []);
      onIbansChanged?.(saved);
    } catch (error) {
      form.fail(error);
    } finally {
      setRemoving(null);
    }
  }

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <Card variant="top" label={t.contactCard}>
        <CardHead>{t.contactCard}</CardHead>
        <Field id={`${idPrefix}-name`} label={t.name} description={t.nameDescription} errors={form.of("full_name")}>
          <input type="text" value={fullName} onChange={(e) => setFullName(e.target.value)} required autoComplete="off" />
        </Field>
        <Field id={`${idPrefix}-email`} label={t.emailField} description={t.contactDescription} errors={form.of("email")}>
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="off" />
        </Field>
        <Field id={`${idPrefix}-phone`} label={t.phoneField} description={t.contactDescription} errors={form.of("phone")}>
          <input type="tel" value={phone} onChange={(e) => setPhone(e.target.value)} autoComplete="off" />
        </Field>
      </Card>
      <Card variant="top" label={t.ibansCard}>
        <CardHead>{t.ibansCard}</CardHead>
        {tenant ? (
          ibans.length === 0 ? (
            <PanelNote>{t.ibansNone}</PanelNote>
          ) : (
            <ul className="k-rows" aria-label={t.ibansCard}>
              {ibans.map((row) => (
                <li key={row.id} className="k-row k-two">
                  <span className="k-label">
                    <span>{row.iban_masked}</span>
                  </span>
                  <Button secondary disabled={removing !== null} onClick={() => void remove(row.id)} aria-label={t.ibanRemoveOne(row.iban_masked)}>
                    {removing === row.id ? t.ibanRemoving : t.ibanRemove}
                  </Button>
                </li>
              ))}
            </ul>
          )
        ) : null}
        <Field
          id={`${idPrefix}-iban`}
          label={tenant ? t.ibanAdd : t.ibanField}
          hint={tenant ? t.ibanAddHint : t.ibanHint}
          description={t.ibanDescription}
          errors={form.of("iban")}
        >
          <input type="text" value={iban} onChange={(e) => setIban(e.target.value)} autoComplete="off" spellCheck={false} />
        </Field>
      </Card>
      <Buttons>
        <Submit busy={busy}>{submitLabel ?? (tenant ? t.save : t.create)}</Submit>
      </Buttons>
      <FormBanner errors={form.errors} />
    </form>
  );
}
