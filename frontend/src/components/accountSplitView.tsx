// Proportional per-account investment split („Woher nehmen“) card row and Step 1 panel view.
// Every euro number and rounding result is computed by the server (D269); this component only
// renders server answers, edits minimum buffers via PATCH /accounts/{id}, and previews custom
// totals via GET /health/account-split?amount=...
"use client";

import Link from "next/link";
import { useRef, useState } from "react";

import {
  fetchAccountSplit,
  updateAccountMinBuffer,
  type AccountInvestmentSplit,
  type AccountSplitRow,
} from "@/api/accountSplit";
import {
  changedBufferPatches,
  formatEuroInput,
  isPositiveDecimal,
  parseNonNegativeEuro,
  shareBarPercent,
  splitSummaryMode,
} from "@/components/accountSplit";
import type { DetailLinkProps } from "@/components/DetailPanel";
import { Chip, useKitFormat } from "@/components/kit";
import { useFormat, useT } from "@/i18n";
import { monthText } from "@/i18n/householdMonth";
import { ErrorNotice } from "@/lib/ErrorNotice";

type MonthMessages = typeof monthText.de;

function cardSubtitle(
  split: AccountInvestmentSplit,
  monthName: string,
  fmt: ReturnType<typeof useFormat>,
  m: MonthMessages,
): string {
  const mode = splitSummaryMode(split);
  if (mode === "done") return m.splitRowSubDone(monthName);
  if (mode === "custom") return m.splitRowSubCustom(fmt.money(split.target_amount));
  const hasBudget = isPositiveDecimal(split.budget_remaining);
  const hasSlice = isPositiveDecimal(split.reserve_slice_remaining);
  if (hasBudget && hasSlice) {
    return m.splitRowSubCombined(fmt.money(split.budget_remaining), fmt.money(split.reserve_slice_remaining));
  }
  if (hasSlice) return m.splitRowSubSliceOnly(fmt.money(split.reserve_slice_remaining));
  return m.splitRowSubBudgetOnly(fmt.money(split.budget_remaining));
}

/** Compact „Woher nehmen“ row at the bottom of MonthFreeCard (Slides 1 & 3). */
export function AccountSplitCardRow({
  split,
  monthName,
  link,
}: {
  split: AccountInvestmentSplit;
  monthName: string;
  link: DetailLinkProps;
}) {
  const m = useT(monthText);
  const fmt = useFormat();
  const mode = splitSummaryMode(split);
  const done = mode === "done";
  const rows = split.accounts ?? [];
  const accountCount = rows.filter((row) => row.tier === "primary").length || rows.length;

  return (
    <a {...link} className="account-split-card-row">
      <div className="account-split-card-left">
        <span className="account-split-card-title-line">
          <span className="account-split-card-title">{m.splitRowTitle}</span>
          <Chip tone={done ? "up" : "accent"}>{done ? m.splitDoneBadge : m.splitProportional}</Chip>
        </span>
        <span className="account-split-card-sub">{cardSubtitle(split, monthName, fmt, m)}</span>
      </div>
      <div className="account-split-card-right">
        <span className={done ? "account-split-card-amount is-done" : "account-split-card-amount"}>
          {fmt.money(split.target_amount)}
        </span>
        <span className="account-split-card-count">{m.splitAccountsCount(accountCount)}</span>
      </div>
    </a>
  );
}

/** Step 1 „Woher nehmen“ inside FreePanel (Slides 1, 2, 3 & 4). */
export function AccountSplitStep({
  initialSplit,
  monthName,
  stepId,
  onBuffersSaved,
}: {
  initialSplit: AccountInvestmentSplit;
  monthName: string;
  stepId: string;
  onBuffersSaved?: () => void;
}) {
  const m = useT(monthText);
  const kf = useKitFormat();
  const fmt = useFormat();

  const requestSeqRef = useRef(0);
  const [overrideSplit, setOverrideSplit] = useState<AccountInvestmentSplit | null>(null);
  const [editing, setEditing] = useState(false);
  const [customActive, setCustomActive] = useState(initialSplit.custom_total != null);
  const [customInput, setCustomInput] = useState(
    initialSplit.custom_total != null ? formatEuroInput(initialSplit.custom_total) : "",
  );
  const [bufferDrafts, setBufferDrafts] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<unknown>(null);

  const split = overrideSplit ?? initialSplit;
  const mode = splitSummaryMode(split);
  const rows = split.accounts ?? [];
  const primaryRows = rows.filter((row) => row.tier === "primary");
  const reserveRows = rows.filter((row) => row.tier === "reserve");
  const sliceOffset = isPositiveDecimal(split.reserve_slice_invested);

  const openEditor = (focusCustom = false) => {
    const nextDrafts: Record<string, string> = {};
    for (const row of primaryRows) {
      nextDrafts[row.account_id] = formatEuroInput(row.min_buffer);
    }
    setBufferDrafts(nextDrafts);
    if (focusCustom) {
      setCustomActive(true);
      setCustomInput(
        split.custom_total != null ? formatEuroInput(split.custom_total) : formatEuroInput(split.combined_remaining),
      );
    }
    setFormError(null);
    setApiError(null);
    setEditing(true);
  };

  const cancelEditor = () => {
    setEditing(false);
    setFormError(null);
    setApiError(null);
  };

  const applyCustomAmount = async () => {
    const parsed = parseNonNegativeEuro(customInput);
    if (parsed === null) {
      setFormError(m.splitInvalidAmount);
      return;
    }
    const seq = ++requestSeqRef.current;
    setFormError(null);
    setApiError(null);
    setPreviewing(true);
    try {
      const next = await fetchAccountSplit(parsed);
      if (seq !== requestSeqRef.current) return;
      if (next === null) {
        setFormError(m.splitPreviewFailed);
        return;
      }
      setOverrideSplit(next);
      setCustomActive(true);
    } catch (err) {
      if (seq !== requestSeqRef.current) return;
      setApiError(err);
    } finally {
      if (seq === requestSeqRef.current) setPreviewing(false);
    }
  };

  const resetCustomAmount = () => {
    requestSeqRef.current += 1;
    setPreviewing(false);
    setFormError(null);
    setApiError(null);
    setOverrideSplit(null);
    setCustomActive(false);
    setCustomInput("");
  };

  const saveBuffers = async () => {
    let customAmount: string | undefined;
    if (customActive) {
      const parsed = parseNonNegativeEuro(customInput);
      if (parsed === null) {
        setFormError(m.splitInvalidAmount);
        return;
      }
      customAmount = parsed;
    }
    const diff = changedBufferPatches(primaryRows, bufferDrafts);
    if (!diff.ok) {
      setFormError(m.splitInvalidAmount);
      return;
    }
    setFormError(null);
    setApiError(null);
    setSaving(true);
    let anySaved = false;
    try {
      for (const patch of diff.patches) {
        await updateAccountMinBuffer(patch.account_id, patch.min_buffer);
        anySaved = true;
      }
      if (customActive && customAmount !== undefined) {
        const seq = ++requestSeqRef.current;
        const refreshed = await fetchAccountSplit(customAmount);
        if (seq === requestSeqRef.current) {
          if (refreshed === null) {
            setFormError(m.splitPreviewFailed);
          } else {
            setOverrideSplit(refreshed);
          }
        }
      } else {
        requestSeqRef.current += 1;
        setOverrideSplit(null);
      }
      setEditing(false);
    } catch (err) {
      setApiError(err);
    } finally {
      if (anySaved) onBuffersSaved?.();
      setSaving(false);
    }
  };

  const renderRow = (row: AccountSplitRow, showBufferInput: boolean) => {
    const hasPull = isPositiveDecimal(row.pull);
    const barWidth = shareBarPercent(row.share_percent);
    return (
      <div
        key={row.account_id}
        className={`account-split-row${row.at_or_below_buffer ? " is-buffer" : ""}${row.stale ? " is-stale" : ""}`}
      >
        <div className="account-split-row-head">
          <div className="account-split-row-title">
            <span className="account-split-row-name">{row.label}</span>
            {row.at_or_below_buffer ? <Chip tone="warn">{m.splitBelowBuffer}</Chip> : null}
            {row.stale ? (
              <>
                <Chip tone="warn">{m.splitStaleBadge(kf.numDay(row.as_of))}</Chip>
                <Link href={row.sync_href} className="account-split-sync-link">
                  {m.splitSyncLink}
                </Link>
              </>
            ) : null}
          </div>
          <span className={hasPull ? "account-split-row-pull" : "account-split-row-pull is-zero"}>
            {fmt.money(row.pull)}
          </span>
        </div>

        <div className="account-split-row-meta">
          <span>
            {fmt.money(row.balance)} → {fmt.money(row.after_balance)}
          </span>
          <span>{m.splitBufferShareMeta(fmt.money(row.min_buffer), fmt.decimal(row.share_percent, 1))}</span>
        </div>

        <div className="account-split-bar" aria-hidden="true">
          <div className="account-split-bar-fill" style={{ width: `${barWidth}%` }} />
        </div>

        {showBufferInput ? (
          <label className="account-split-buffer-field">
            <span>{m.splitBufferInputLabel}</span>
            <input
              type="text"
              inputMode="decimal"
              value={bufferDrafts[row.account_id] ?? formatEuroInput(row.min_buffer)}
              onChange={(event) => {
                const value = event.target.value;
                setBufferDrafts((prev) => ({ ...prev, [row.account_id]: value }));
              }}
              aria-label={`${row.label} ${m.splitBufferInputLabel}`}
            />
          </label>
        ) : null}
      </div>
    );
  };

  return (
    <section className="k-panel-step account-split-step" id={stepId}>
      <div className="account-split-header">
        <h3 className="k-panel-step-title">{m.splitStepNumbered(1, m.splitRowTitle)}</h3>
        {!editing ? (
          <button type="button" className="account-split-edit-btn" onClick={() => openEditor(false)}>
            {m.splitEditBuffers}
          </button>
        ) : null}
      </div>

      {apiError != null ? <ErrorNotice error={apiError} /> : null}
      {formError ? <p className="account-split-error">{formError}</p> : null}

      {editing ? (
        <div className="account-split-custom-box">
          <label className="account-split-buffer-field">
            <span>{m.splitCustomInputLabel}</span>
            <div className="account-split-custom-controls">
              <input
                type="text"
                inputMode="decimal"
                placeholder={formatEuroInput(split.combined_remaining)}
                value={customInput}
                onChange={(event) => setCustomInput(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    void applyCustomAmount();
                  }
                }}
              />
              <button
                type="button"
                className="account-split-btn"
                disabled={previewing}
                onClick={() => void applyCustomAmount()}
              >
                {m.splitApplyCustom}
              </button>
              {customActive ? (
                <button
                  type="button"
                  className="account-split-btn is-ghost"
                  disabled={previewing}
                  onClick={resetCustomAmount}
                >
                  {m.splitCustomReset}
                </button>
              ) : null}
            </div>
          </label>
        </div>
      ) : null}

      {mode === "done" && !editing ? (
        <div className="account-split-done">
          <div className="account-split-done-title">✓ {m.splitDoneBannerTitle(monthName)}</div>
          <div className="account-split-done-sub">
            {m.splitDoneBannerSub(fmt.money(split.combined_invested), fmt.money(split.combined_target))}
          </div>
          <button type="button" className="account-split-edit-btn" onClick={() => openEditor(true)}>
            {m.splitManualAction}
          </button>
        </div>
      ) : (
        <>
          <div className="account-split-combo">
            {mode === "custom" ? (
              <div className="account-split-combo-row is-total">
                <span>{m.splitComboCustom}</span>
                <span>{fmt.money(split.target_amount)}</span>
              </div>
            ) : (
              <>
                <div className="account-split-combo-row">
                  <span>{m.splitComboBudget}</span>
                  <span>{fmt.money(split.budget_remaining)}</span>
                </div>
                {isPositiveDecimal(split.reserve_slice_target) ? (
                  <>
                    <div className="account-split-combo-row">
                      <span>{m.splitComboSlice(split.reserve_slice_months ?? null)}</span>
                      <span>{fmt.money(split.reserve_slice_remaining)}</span>
                    </div>
                    {sliceOffset ? (
                      <div className="account-split-combo-note">
                        {m.splitComboSliceReduced(fmt.money(split.reserve_slice_invested))}
                      </div>
                    ) : null}
                  </>
                ) : null}
                <div className="account-split-combo-row is-total">
                  <span>{m.splitComboTotal}</span>
                  <span>{fmt.money(split.target_amount)}</span>
                </div>
              </>
            )}
            {mode === "custom" && !editing ? (
              <button
                type="button"
                className="account-split-reset-inline"
                disabled={previewing}
                onClick={resetCustomAmount}
              >
                {m.splitCustomReset}
              </button>
            ) : null}
          </div>

          <div className="account-split-list">
            {primaryRows.map((row) => renderRow(row, editing))}
          </div>

          {reserveRows.length > 0 ? (
            <div className="account-split-reserve-box">
              <div className="account-split-reserve-head">
                {isPositiveDecimal(split.tier2_pull_total)
                  ? m.splitReserveTierActive(fmt.money(split.reserve_target))
                  : m.splitReserveProtectedTitle(fmt.money(split.reserve_target))}
              </div>
              {reserveRows.map((row) => {
                const active = isPositiveDecimal(row.pull);
                return active ? (
                  renderRow(row, false)
                ) : (
                  <div key={row.account_id} className="account-split-reserve-row">
                    <div>
                      <span className="account-split-row-name">{row.label}</span>
                      <span className="account-split-reserve-bal">{fmt.money(row.balance)}</span>
                    </div>
                    <Chip tone="muted">{fmt.money(row.pull)}</Chip>
                  </div>
                );
              })}
            </div>
          ) : null}

          {isPositiveDecimal(split.shortfall) ? (
            <div className="household-month-callout">
              <span>{m.splitShortfallNotice(fmt.money(split.shortfall), fmt.money(split.reserve_target))}</span>
            </div>
          ) : null}
        </>
      )}

      {editing ? (
        <div className="account-split-actions">
          <button type="button" className="account-split-btn is-ghost" disabled={saving} onClick={cancelEditor}>
            {m.splitCancel}
          </button>
          <button type="button" className="account-split-btn is-primary" disabled={saving} onClick={() => void saveBuffers()}>
            {saving ? m.splitSavingBuffers : m.splitSaveBuffers}
          </button>
        </div>
      ) : null}
    </section>
  );
}
