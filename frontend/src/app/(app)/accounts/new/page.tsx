"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { LoadingLine } from "@/components/ui";
import { useT } from "@/i18n";
import { accountForms } from "@/i18n/accountForms";

import "@/components/accountScreens.css";
import "@/components/accountCards.css";

import { AccountForm } from "../AccountForm";

export default function NewAccountPage() {
  return (
    <Suspense fallback={<LoadingLine />}>
      <NewAccount />
    </Suspense>
  );
}

/** `?kind=credit_card` or `?kind=depot` pre-selects the Kontoart (phase 6 D176 (3)). */
function NewAccount() {
  const kind = useSearchParams().get("kind");
  const t = useT(accountForms);
  return (
    <section>
      <div className="page-head">
        <h1>{t.createAccount}</h1>
      </div>
      <div className="lines-back-row">
        <Link href="/accounts" className="lines-back">
          ‹ {t.breadcrumbAccounts}
        </Link>
      </div>
      <AccountForm initialKind={kind} />
    </section>
  );
}
