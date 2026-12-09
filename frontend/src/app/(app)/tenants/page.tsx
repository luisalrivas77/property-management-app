"use client";

// Mieter: every tenant of the workspace (erased ones flagged), and "Mieter anlegen".
// Phase 10 (mockup 25): one row per tenant (name, then e-mail and phone, the masked IBAN) that
// opens the tenant's page, so nothing scrolls sideways on a phone.
import Link from "next/link";

import { api, ok } from "@/api/client";
import { tenantName } from "@/components/entities";
import { Card, CardHead, LinkRow, RowList } from "@/components/kit";
import { Letter } from "@/components/propertyAreaRows";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { tenants as messages } from "@/i18n/tenants";

const loadTenants = () => ok(api.GET("/api/tenants"));

export default function TenantsPage() {
  const t = useT(messages);
  const f = useFormat();
  const tenants = useLoad(loadTenants);
  return (
    <section>
      <div className="page-head">
        <h1>{t.list}</h1>
        <span className="spacer" />
        <Link href="/tenants/new" className="button-link">
          {t.create}
        </Link>
      </div>
      {/* Mockup 35d frame 31 (§7.44 (c)): the tenants as one card of rows; a row opens the tenant's page. */}
      <Loading state={tenants}>
        {(list) =>
          list.length === 0 ? (
            <p className="muted">{t.empty}</p>
          ) : (
            <Card variant="top" tone="cs" label={t.list}>
              <CardHead icon="M" aside={String(list.length)}>
                {t.list}
              </CardHead>
              <RowList label={t.list}>
                {list.map((tenant) => {
                  const contact = [tenant.email, tenant.phone].filter(Boolean).join(" · ");
                  return (
                    <LinkRow
                      key={tenant.id}
                      link={{ href: `/tenants/${tenant.id}` }}
                      lead={<Letter tone="m">{tenantName(tenant).slice(0, 1).toUpperCase()}</Letter>}
                      label={
                        <>
                          {tenantName(tenant)}
                          {tenant.erased_at ? <span className="muted">{t.erasedOn(f.date(tenant.erased_at))}</span> : null}
                        </>
                      }
                      sub={contact || undefined}
                      figure={tenant.iban_masked ?? "–"}
                    />
                  );
                })}
              </RowList>
            </Card>
          )
        }
      </Loading>
    </section>
  );
}
