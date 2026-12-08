"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback } from "react";

import { api, ok } from "@/api/client";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useT } from "@/i18n";
import { pages } from "@/i18n/pages";

import "@/components/accountScreens.css";
import "@/components/accountCards.css";

import { AccountForm } from "../../AccountForm";

export default function EditAccountPage() {
  const { id } = useParams<{ id: string }>();
  const load = useCallback(() => ok(api.GET("/api/accounts/{account_id}", { params: { path: { account_id: id } } })), [id]);
  const account = useLoad(load);
  const p = useT(pages);
  return (
    <section>
      <Loading state={account}>
        {(data) => (
          <>
            <div className="page-head">
              <h1>{p.editAccount}</h1>
            </div>
            <div className="lines-back-row">
              <Link href={`/accounts/${data.id}`} className="lines-back">
                ‹ {data.label}
              </Link>
            </div>
            <AccountForm account={data} />
          </>
        )}
      </Loading>
    </section>
  );
}
