// API helpers for the "Woher nehmen" proportional per-account investment split.
import { api, ok } from "./client";
import type { components } from "./types";

export type AccountInvestmentSplit = components["schemas"]["AccountInvestmentSplit"];
export type AccountSplitRow = components["schemas"]["AccountSplitRow"];
export type Account = components["schemas"]["Account"];

/** Fetch the live proportional investment split, optionally previewing a custom amount. */
export function fetchAccountSplit(amount?: string): Promise<AccountInvestmentSplit | null> {
  return ok(
    api.GET("/api/health/account-split", {
      params: { query: amount !== undefined ? { amount } : undefined },
    }),
  );
}

/** Persist an updated non-negative minimum operating buffer for one account. */
export function updateAccountMinBuffer(accountId: string, minBuffer: string): Promise<Account> {
  return ok(
    api.PATCH("/api/accounts/{account_id}", {
      params: { path: { account_id: accountId } },
      body: { min_buffer: minBuffer },
    }),
  );
}
