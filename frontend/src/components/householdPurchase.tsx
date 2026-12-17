"use client";

// Haushalt › Hauskauf (Build 2): Property affordability calculator (Eigenheim & Kapitalanlage),
// Deutsche Bundesbank MFI mortgage-rate tracker, and refinancing / Sondertilgung check.
// All financial figures come from the backend (Principle 1); zero buy/wait verdicts.
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";

import { api, ok } from "@/api/client";
import type {
  HomeAffordabilityResult,
  HouseholdPurchaseSimulateRequest,
  HouseholdPurchaseSimulateResponse,
  HouseholdPurchaseView,
  LoanRefinancingResult,
  MortgageRatesBundle,
  MortgageRateSeriesView,
  MortgageSeriesKey,
  RentalPropertyResult,
  StateCode,
} from "@/api/schemas";
import { useFormat, useT } from "@/i18n";
import { purchaseText } from "@/i18n/householdPurchase";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { shiftDecimal } from "./format";
import { decimalInput, percentInput, toMoneyString, toRate, type Parsed } from "./input";
import { Button, Card, CardHead, Chip, Dot, SegSwitch, Toggle } from "./kit";
import { Loading } from "./ui";
import { useLoad } from "./useLoad";

import "./householdPurchase.css";

type PurchaseMode = "home" | "rental";

const DEBOUNCE_MS = 250;

const SERIES_ORDER: readonly MortgageSeriesKey[] = ["1_5y", "5_10y", "over_10y"];

const REPAYMENT_OPTIONS = [
  { value: "0.010000", labelDe: "1,0 %", labelEn: "1.0%" },
  { value: "0.015000", labelDe: "1,5 %", labelEn: "1.5%" },
  { value: "0.020000", labelDe: "2,0 %", labelEn: "2.0%" },
  { value: "0.025000", labelDe: "2,5 %", labelEn: "2.5%" },
  { value: "0.030000", labelDe: "3,0 %", labelEn: "3.0%" },
] as const;

function loadPurchaseView(): Promise<HouseholdPurchaseView> {
  return ok(api.GET("/api/household-purchase"));
}

function seriesLabel(t: ReturnType<typeof useT<typeof purchaseText.de>>, key: MortgageSeriesKey): string {
  if (key === "1_5y") return t.seriesLabel1_5;
  if (key === "5_10y") return t.seriesLabel5_10;
  return t.seriesLabelOver10;
}

function formatDeltaPp(delta: string | null | undefined, decimal: (v: string | null | undefined, min?: number) => string): string {
  if (delta == null) return "–";
  const shifted = shiftDecimal(delta, 2);
  if (shifted === null) return "–";
  const num = decimal(shifted, 2);
  if (shifted.startsWith("-") || /^0+(\.0+)?$/.test(shifted)) return num;
  return `+${num}`;
}

function formatSignedMoney(value: string, money: (v: string | null | undefined) => string): string {
  const formatted = money(value);
  if (value.startsWith("-") || /^0+(\.0+)?$/.test(value)) return formatted;
  return `+${formatted}`;
}

function formatFixedUntil(isoDate: string): string {
  const match = /^(\d{4})-(\d{2})/.exec(isoDate);
  return match ? `${match[2]}/${match[1]}` : isoDate;
}

function rateForSeries(bundle: MortgageRatesBundle, key: MortgageSeriesKey): string {
  return bundle.series.find((s) => s.series_key === key)?.latest_rate ?? bundle.series[0]?.latest_rate ?? "0.040000";
}

function parseCappedMoney(raw: string, maxMsg: string): Parsed<string> {
  const parsed = toMoneyString(raw);
  if (!parsed.ok) return parsed;
  const [intPart = "0", fracPart = "00"] = parsed.value.split(".");
  if (
    intPart.length > 9 ||
    (intPart.length === 9 && (intPart > "100000000" || (intPart === "100000000" && fracPart !== "00")))
  ) {
    return { ok: false, message: maxMsg };
  }
  return parsed;
}

function parseOptionalCappedMoney(raw: string, maxMsg: string): Parsed<string | null> {
  const trimmed = raw.trim();
  if (trimmed === "") return { ok: true, value: null };
  return parseCappedMoney(trimmed, maxMsg);
}

function parseInterestRate(raw: string, rangeMsg: string): Parsed<string> {
  const parsed = toRate(raw, 6);
  if (!parsed.ok) return parsed;
  if (!/^0(\.|$)/.test(parsed.value)) {
    return { ok: false, message: rangeMsg };
  }
  return parsed;
}

function fieldError<T>(parsed: Parsed<T>): string | null {
  return parsed.ok ? null : parsed.message;
}

type LastValidValues = {
  interestRate: string;
  equity: string;
  budgetOverride: string | null;
  rentalPrice: string;
  rentalRent: string;
  rentalEquity: string;
  extraRepayment: string;
};

export function HouseholdPurchaseTab() {
  const load = useCallback(() => loadPurchaseView(), []);
  const state = useLoad(load);
  return (
    <Loading state={state}>
      {(view) => <PurchaseWorkspace initial={view} />}
    </Loading>
  );
}

function PurchaseWorkspace({ initial }: { initial: HouseholdPurchaseView }) {
  const f = useFormat();
  const t = useT(purchaseText);
  const ids = useId();

  const [rates, setRates] = useState<MortgageRatesBundle>(initial.rates);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const [refreshError, setRefreshError] = useState<unknown>(null);

  const [mode, setMode] = useState<PurchaseMode>("home");
  const [stateCode, setStateCode] = useState<StateCode>(initial.default_state);
  const [selectedSeries, setSelectedSeries] = useState<MortgageSeriesKey>(initial.selected_series);
  const [interestRaw, setInterestRaw] = useState<string>(() =>
    percentInput(rateForSeries(initial.rates, initial.selected_series)),
  );
  const [rateMatchesSeries, setRateMatchesSeries] = useState(true);
  const [repaymentRate, setRepaymentRate] = useState<string>(initial.home.initial_repayment_rate);
  const [includeBroker, setIncludeBroker] = useState<boolean>(initial.home.include_broker);
  const [includeCurrentRent, setIncludeCurrentRent] = useState<boolean>(initial.home.include_current_rent);
  const [equityRaw, setEquityRaw] = useState<string>(() => decimalInput(initial.home.equity));
  const [budgetOverrideRaw, setBudgetOverrideRaw] = useState<string>("");
  const [rentalPriceRaw, setRentalPriceRaw] = useState<string>(() => decimalInput(initial.rental.purchase_price));
  const [rentalRentRaw, setRentalRentRaw] = useState<string>(() => decimalInput(initial.rental.monthly_cold_rent));
  const [rentalEquityRaw, setRentalEquityRaw] = useState<string>(() => decimalInput(initial.rental.equity));
  const [extraRepaymentRaw, setExtraRepaymentRaw] = useState<string>(() =>
    decimalInput(initial.refinancing[0]?.extra_repayment ?? "10000.00"),
  );

  // Last-valid values isolate simulation so an empty/invalid input in Card 3 or an inactive
  // mode shows an inline error on that field without blocking valid updates elsewhere.
  const [lastValid, setLastValid] = useState<LastValidValues>(() => ({
    interestRate: rateForSeries(initial.rates, initial.selected_series),
    equity: initial.home.equity,
    budgetOverride: null,
    rentalPrice: initial.rental.purchase_price,
    rentalRent: initial.rental.monthly_cold_rent,
    rentalEquity: initial.rental.equity,
    extraRepayment: initial.refinancing[0]?.extra_repayment ?? "10000.00",
  }));

  const [simResult, setSimResult] = useState<HouseholdPurchaseSimulateResponse>({
    home: initial.home,
    rental: initial.rental,
    refinancing: initial.refinancing,
  });
  const [simPending, setSimPending] = useState(false);
  const [simError, setSimError] = useState<unknown>(null);

  const dirtyRef = useRef(false);
  const requestSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const selectedSeriesRef = useRef<MortgageSeriesKey>(initial.selected_series);
  const rateMatchesSeriesRef = useRef<boolean>(true);

  const parsedInterest = useMemo(() => parseInterestRate(interestRaw, t.rateRangeError), [interestRaw, t.rateRangeError]);
  const parsedEquity = useMemo(() => parseCappedMoney(equityRaw, t.maxMoneyError), [equityRaw, t.maxMoneyError]);
  const parsedBudgetOverride = useMemo(
    () => parseOptionalCappedMoney(budgetOverrideRaw, t.maxMoneyError),
    [budgetOverrideRaw, t.maxMoneyError],
  );
  const parsedRentalPrice = useMemo(
    () => parseCappedMoney(rentalPriceRaw, t.maxMoneyError),
    [rentalPriceRaw, t.maxMoneyError],
  );
  const parsedRentalRent = useMemo(
    () => parseCappedMoney(rentalRentRaw, t.maxMoneyError),
    [rentalRentRaw, t.maxMoneyError],
  );
  const parsedRentalEquity = useMemo(
    () => parseCappedMoney(rentalEquityRaw, t.maxMoneyError),
    [rentalEquityRaw, t.maxMoneyError],
  );
  const parsedExtra = useMemo(
    () => parseCappedMoney(extraRepaymentRaw, t.maxMoneyError),
    [extraRepaymentRaw, t.maxMoneyError],
  );

  const simulatePayload = useMemo<HouseholdPurchaseSimulateRequest>(
    () => ({
      state_code: stateCode,
      selected_series: selectedSeries,
      interest_rate: lastValid.interestRate,
      initial_repayment_rate: repaymentRate,
      include_broker: includeBroker,
      include_current_rent: includeCurrentRent,
      equity_override: lastValid.equity,
      monthly_budget_override: lastValid.budgetOverride,
      rental_purchase_price: lastValid.rentalPrice,
      rental_monthly_cold_rent: lastValid.rentalRent,
      rental_equity_override: lastValid.rentalEquity,
      extra_repayment: lastValid.extraRepayment,
      refinancing_market_rate: lastValid.interestRate,
    }),
    [stateCode, selectedSeries, repaymentRate, includeBroker, includeCurrentRent, lastValid],
  );

  const cancelInFlight = useCallback(() => {
    requestSeqRef.current += 1;
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
  }, []);

  const runSimulation = useCallback(
    async (body: HouseholdPurchaseSimulateRequest) => {
      cancelInFlight();
      const seq = requestSeqRef.current;
      const controller = new AbortController();
      abortRef.current = controller;
      setSimPending(true);
      setSimError(null);
      try {
        const next = await ok(
          api.POST("/api/household-purchase/simulate", {
            body,
            signal: controller.signal,
          }),
        );
        if (seq === requestSeqRef.current && !controller.signal.aborted) {
          setSimResult(next);
        }
      } catch (err) {
        const aborted = controller.signal.aborted || (err instanceof Error && err.name === "AbortError");
        if (!aborted && seq === requestSeqRef.current) {
          setSimError(err);
        }
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null;
        }
        if (seq === requestSeqRef.current || abortRef.current === null) {
          setSimPending(false);
        }
      }
    },
    [cancelInFlight],
  );

  useEffect(() => {
    if (!dirtyRef.current) return;
    cancelInFlight();
    const handle = window.setTimeout(() => {
      void runSimulation(simulatePayload);
    }, DEBOUNCE_MS);
    return () => window.clearTimeout(handle);
  }, [simulatePayload, cancelInFlight, runSimulation]);

  useEffect(() => () => cancelInFlight(), [cancelInFlight]);

  const markDirty = () => {
    dirtyRef.current = true;
  };

  const handleSelectSeries = (series: MortgageRateSeriesView) => {
    markDirty();
    selectedSeriesRef.current = series.series_key;
    rateMatchesSeriesRef.current = true;
    setSelectedSeries(series.series_key);
    setInterestRaw(percentInput(series.latest_rate));
    setRateMatchesSeries(true);
    setLastValid((prev) =>
      prev.interestRate === series.latest_rate ? prev : { ...prev, interestRate: series.latest_rate },
    );
  };

  const handleRefreshRates = async () => {
    setRefreshBusy(true);
    setRefreshError(null);
    try {
      const fresh = await ok(api.POST("/api/household-purchase/rates/refresh"));
      setRates(fresh);
      if (rateMatchesSeriesRef.current) {
        const nextRate = rateForSeries(fresh, selectedSeriesRef.current);
        setInterestRaw(percentInput(nextRate));
        setLastValid((prev) => (prev.interestRate === nextRate ? prev : { ...prev, interestRate: nextRate }));
        markDirty();
      }
    } catch (err) {
      setRefreshError(err);
    } finally {
      setRefreshBusy(false);
    }
  };

  const { home, rental, refinancing } = simResult;
  const { baseline } = initial;

  return (
    <div className="purchase-stack">
      <CalculatorCard
        ids={ids}
        initial={initial}
        mode={mode}
        setMode={setMode}
        home={home}
        rental={rental}
        simPending={simPending}
        simError={simError}
        stateCode={stateCode}
        setStateCode={(v) => {
          markDirty();
          setStateCode(v);
        }}
        interestRaw={interestRaw}
        interestError={fieldError(parsedInterest)}
        setInterestRaw={(v) => {
          markDirty();
          rateMatchesSeriesRef.current = false;
          setRateMatchesSeries(false);
          setInterestRaw(v);
          const parsed = parseInterestRate(v, t.rateRangeError);
          if (parsed.ok) {
            setLastValid((prev) =>
              prev.interestRate === parsed.value ? prev : { ...prev, interestRate: parsed.value },
            );
          }
        }}
        rateMatchesSeries={rateMatchesSeries}
        repaymentRate={repaymentRate}
        setRepaymentRate={(v) => {
          markDirty();
          setRepaymentRate(v);
        }}
        includeBroker={includeBroker}
        setIncludeBroker={(v) => {
          markDirty();
          setIncludeBroker(v);
        }}
        includeCurrentRent={includeCurrentRent}
        setIncludeCurrentRent={(v) => {
          markDirty();
          setIncludeCurrentRent(v);
        }}
        equityRaw={equityRaw}
        equityError={fieldError(parsedEquity)}
        setEquityRaw={(v) => {
          markDirty();
          setEquityRaw(v);
          const parsed = parseCappedMoney(v, t.maxMoneyError);
          if (parsed.ok) {
            setLastValid((prev) => (prev.equity === parsed.value ? prev : { ...prev, equity: parsed.value }));
          }
        }}
        budgetOverrideRaw={budgetOverrideRaw}
        budgetOverrideError={fieldError(parsedBudgetOverride)}
        setBudgetOverrideRaw={(v) => {
          markDirty();
          setBudgetOverrideRaw(v);
          const parsed = parseOptionalCappedMoney(v, t.maxMoneyError);
          if (parsed.ok) {
            setLastValid((prev) =>
              prev.budgetOverride === parsed.value ? prev : { ...prev, budgetOverride: parsed.value },
            );
          }
        }}
        rentalPriceRaw={rentalPriceRaw}
        rentalPriceError={fieldError(parsedRentalPrice)}
        setRentalPriceRaw={(v) => {
          markDirty();
          setRentalPriceRaw(v);
          const parsed = parseCappedMoney(v, t.maxMoneyError);
          if (parsed.ok) {
            setLastValid((prev) =>
              prev.rentalPrice === parsed.value ? prev : { ...prev, rentalPrice: parsed.value },
            );
          }
        }}
        rentalRentRaw={rentalRentRaw}
        rentalRentError={fieldError(parsedRentalRent)}
        setRentalRentRaw={(v) => {
          markDirty();
          setRentalRentRaw(v);
          const parsed = parseCappedMoney(v, t.maxMoneyError);
          if (parsed.ok) {
            setLastValid((prev) =>
              prev.rentalRent === parsed.value ? prev : { ...prev, rentalRent: parsed.value },
            );
          }
        }}
        rentalEquityRaw={rentalEquityRaw}
        rentalEquityError={fieldError(parsedRentalEquity)}
        setRentalEquityRaw={(v) => {
          markDirty();
          setRentalEquityRaw(v);
          const parsed = parseCappedMoney(v, t.maxMoneyError);
          if (parsed.ok) {
            setLastValid((prev) =>
              prev.rentalEquity === parsed.value ? prev : { ...prev, rentalEquity: parsed.value },
            );
          }
        }}
        hasEnoughMonths={baseline.has_enough_months}
        reserveTarget={baseline.reserve_target}
        currentRent={baseline.current_rent}
        locale={f.locale}
      />

      <RatesCard
        rates={rates}
        selectedSeries={selectedSeries}
        onSelectSeries={handleSelectSeries}
        onRefresh={() => void handleRefreshRates()}
        refreshBusy={refreshBusy}
        refreshError={refreshError}
      />

      {refinancing.map((loan) => (
        <RefinancingCard
          key={loan.loan_id}
          ids={`${ids}-${loan.loan_id}`}
          loan={loan}
          extraRepaymentRaw={extraRepaymentRaw}
          extraError={fieldError(parsedExtra)}
          onChangeExtra={(v) => {
            markDirty();
            setExtraRepaymentRaw(v);
            const parsed = parseCappedMoney(v, t.maxMoneyError);
            if (parsed.ok) {
              setLastValid((prev) =>
                prev.extraRepayment === parsed.value ? prev : { ...prev, extraRepayment: parsed.value },
              );
            }
          }}
        />
      ))}
    </div>
  );
}

function PurchaseNumberField({
  id,
  label,
  value,
  onChange,
  error,
  placeholder,
  testId,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  error: string | null;
  placeholder?: string;
  testId?: string;
}) {
  const errorId = `${id}-error`;
  return (
    <div className="purchase-field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        inputMode="decimal"
        placeholder={placeholder}
        value={value}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? errorId : undefined}
        data-testid={testId}
        onChange={(e) => onChange(e.target.value)}
      />
      {error ? (
        <ul className="field-errors" id={errorId} role="alert">
          <li>{error}</li>
        </ul>
      ) : null}
    </div>
  );
}

function CalculatorCard({
  ids,
  initial,
  mode,
  setMode,
  home,
  rental,
  simPending,
  simError,
  stateCode,
  setStateCode,
  interestRaw,
  interestError,
  setInterestRaw,
  rateMatchesSeries,
  repaymentRate,
  setRepaymentRate,
  includeBroker,
  setIncludeBroker,
  includeCurrentRent,
  setIncludeCurrentRent,
  equityRaw,
  equityError,
  setEquityRaw,
  budgetOverrideRaw,
  budgetOverrideError,
  setBudgetOverrideRaw,
  rentalPriceRaw,
  rentalPriceError,
  setRentalPriceRaw,
  rentalRentRaw,
  rentalRentError,
  setRentalRentRaw,
  rentalEquityRaw,
  rentalEquityError,
  setRentalEquityRaw,
  hasEnoughMonths,
  reserveTarget,
  currentRent,
  locale,
}: {
  ids: string;
  initial: HouseholdPurchaseView;
  mode: PurchaseMode;
  setMode: (m: PurchaseMode) => void;
  home: HomeAffordabilityResult;
  rental: RentalPropertyResult;
  simPending: boolean;
  simError: unknown;
  stateCode: StateCode;
  setStateCode: (v: StateCode) => void;
  interestRaw: string;
  interestError: string | null;
  setInterestRaw: (v: string) => void;
  rateMatchesSeries: boolean;
  repaymentRate: string;
  setRepaymentRate: (v: string) => void;
  includeBroker: boolean;
  setIncludeBroker: (v: boolean) => void;
  includeCurrentRent: boolean;
  setIncludeCurrentRent: (v: boolean) => void;
  equityRaw: string;
  equityError: string | null;
  setEquityRaw: (v: string) => void;
  budgetOverrideRaw: string;
  budgetOverrideError: string | null;
  setBudgetOverrideRaw: (v: string) => void;
  rentalPriceRaw: string;
  rentalPriceError: string | null;
  setRentalPriceRaw: (v: string) => void;
  rentalRentRaw: string;
  rentalRentError: string | null;
  setRentalRentRaw: (v: string) => void;
  rentalEquityRaw: string;
  rentalEquityError: string | null;
  setRentalEquityRaw: (v: string) => void;
  hasEnoughMonths: boolean;
  reserveTarget: string;
  currentRent: string;
  locale: "de" | "en";
}) {
  const t = useT(purchaseText);
  const f = useFormat();

  const active = mode === "home" ? home : rental;
  const heroTitle = mode === "home" ? t.heroHome : t.heroRental;
  const heroValue =
    mode === "home"
      ? f.money(home.purchase_price)
      : formatSignedMoney(rental.monthly_cashflow_before_tax, f.money);
  const brokerPct = f.percent(initial.rental.broker_rate === "0.000000" ? "0.035700" : initial.rental.broker_rate);
  const hasRent = !/^0+(\.0+)?$/.test(currentRent);

  return (
    <Card variant="top" tone="accent" label={t.cardTitle} data-testid="purchase-calculator-card">
      <div className="purchase-head">
        <CardHead suffix={simPending ? `· ${t.simulating}` : undefined}>{t.cardTitle}</CardHead>
        <SegSwitch<PurchaseMode>
          label={t.modeLabel}
          value={mode}
          onChange={setMode}
          tone="accent"
          options={[
            { value: "home", label: t.modeHome },
            { value: "rental", label: t.modeRental },
          ]}
        />
      </div>

      {!hasEnoughMonths && mode === "home" ? (
        <p className="k-one" data-testid="purchase-no-income-note">
          {t.noIncomeBanner}
        </p>
      ) : null}

      <div className={simPending ? "purchase-hero purchase-pending" : "purchase-hero"}>
        <span className="purchase-hero-label">{heroTitle}</span>
        <div className="purchase-hero-value">
          <span className="k-xl" data-testid="purchase-hero-figure">
            {heroValue}
          </span>
        </div>
        <div className="k-chips">
          <Chip tone="accent" nb>
            {t.stateChip(active.state_code, f.percent(active.transfer_tax_rate))}
          </Chip>
          <Chip tone="muted" nb>
            {t.rateChip(f.percent(active.interest_rate), rateMatchesSeries)}
          </Chip>
        </div>
      </div>

      {mode === "home" ? (
        <>
          <div className={simPending ? "purchase-grid purchase-pending" : "purchase-grid"}>
            <div className="purchase-tile">
              <span className="purchase-tile-label">{t.tileMonthlyPayment}</span>
              <span className="purchase-tile-value" data-testid="home-monthly-payment">
                {f.money(home.monthly_payment)}
              </span>
              <span className="purchase-tile-sub">{t.tileMonthlyPaymentSub(f.percent(home.initial_repayment_rate))}</span>
            </div>
            <div className="purchase-tile">
              <span className="purchase-tile-label">{t.tileEquity}</span>
              <span className="purchase-tile-value" data-testid="home-equity">
                {f.money(home.equity)}
              </span>
              <span className="purchase-tile-sub">{t.tileEquitySub(f.money(reserveTarget))}</span>
            </div>
            <div className="purchase-tile">
              <span className="purchase-tile-label">{t.tileClosingCosts}</span>
              <span className="purchase-tile-value" data-testid="home-closing-costs">
                {f.money(home.closing_costs)}
              </span>
              <span className="purchase-tile-sub">{t.tileClosingCostsSub(f.percent(home.closing_cost_rate))}</span>
            </div>
            <div className="purchase-tile">
              <span className="purchase-tile-label">{t.tileLoanAmount}</span>
              <span className="purchase-tile-value" data-testid="home-loan-amount">
                {f.money(home.loan_amount)}
              </span>
              <span className="purchase-tile-sub">{t.tileLoanAmountSub(f.percent(home.ltv))}</span>
            </div>
          </div>

          <div className="purchase-bands" role="list" aria-label={t.bankReferenceLabel}>
            <span className="purchase-band-item" role="listitem">
              <Dot
                status={
                  home.income_share_ok === null
                    ? "none"
                    : home.income_share_ok
                      ? "good"
                      : "ok"
                }
              />
              {home.income_share !== null && home.income_share !== undefined
                ? t.bandIncomeShare(f.percent(home.income_share), f.percent(initial.max_income_share))
                : t.bandNoIncome}
            </span>
            <span className="purchase-band-item" role="listitem">
              <Dot status={home.closing_costs_covered ? "good" : "ok"} />
              {home.closing_costs_covered
                ? t.bandClosingCovered
                : t.bandClosingUncovered(f.money(home.closing_costs_buffer))}
            </span>
            <span className="purchase-band-item" role="listitem">
              <Dot status={home.ltv_under_80 ? "good" : "ok"} />
              {t.bandLtv(f.percent(home.ltv), f.percent(initial.preferred_ltv))}
            </span>
          </div>
        </>
      ) : (
        <div className={simPending ? "purchase-grid purchase-pending" : "purchase-grid"}>
          <div className="purchase-tile">
            <span className="purchase-tile-label">{t.tileGrossYield}</span>
            <span className="purchase-tile-value" data-testid="rental-gross-yield">
              {f.percent(rental.gross_yield)}
            </span>
            <span className="purchase-tile-sub">{t.tileGrossYieldSub(f.money(rental.monthly_cold_rent))}</span>
          </div>
          <div className="purchase-tile">
            <span className="purchase-tile-label">{t.tileMonthlyPayment}</span>
            <span className="purchase-tile-value" data-testid="rental-monthly-payment">
              {f.money(rental.monthly_payment)}
            </span>
            <span className="purchase-tile-sub">{t.tileLoanAmountSub(f.percent(rental.ltv))}</span>
          </div>
          <div className="purchase-tile">
            <span className="purchase-tile-label">{t.tileNonRecoverable}</span>
            <span className="purchase-tile-value" data-testid="rental-non-recoverable">
              {f.money(rental.monthly_non_recoverable)}
            </span>
            <span className="purchase-tile-sub">
              {t.tileNonRecoverableSub(f.percent(rental.non_recoverable_cost_rate))}
            </span>
          </div>
          <div className="purchase-tile">
            <span className="purchase-tile-label">{t.tileClosingCosts}</span>
            <span className="purchase-tile-value" data-testid="rental-closing-costs">
              {f.money(rental.closing_costs)}
            </span>
            <span className="purchase-tile-sub">
              {t.tileClosingBuffer(rental.closing_costs_covered)}: {f.money(rental.closing_costs_buffer)}
            </span>
          </div>
        </div>
      )}

      <div className="purchase-controls">
        {mode === "rental" ? (
          <>
            <PurchaseNumberField
              id={`${ids}-rental-price`}
              label={t.purchasePriceLabel}
              value={rentalPriceRaw}
              error={rentalPriceError}
              onChange={setRentalPriceRaw}
            />
            <PurchaseNumberField
              id={`${ids}-rental-rent`}
              label={t.coldRentLabel}
              value={rentalRentRaw}
              error={rentalRentError}
              onChange={setRentalRentRaw}
            />
            <PurchaseNumberField
              id={`${ids}-rental-equity`}
              label={t.equityLabel}
              value={rentalEquityRaw}
              error={rentalEquityError}
              onChange={setRentalEquityRaw}
            />
          </>
        ) : (
          <>
            <PurchaseNumberField
              id={`${ids}-home-equity`}
              label={t.equityLabel}
              value={equityRaw}
              error={equityError}
              onChange={setEquityRaw}
            />
            <PurchaseNumberField
              id={`${ids}-home-budget`}
              label={t.budgetOverrideLabel}
              placeholder={t.budgetAutoPlaceholder}
              value={budgetOverrideRaw}
              error={budgetOverrideError}
              onChange={setBudgetOverrideRaw}
            />
          </>
        )}

        <div className="purchase-field">
          <label htmlFor={`${ids}-state`}>{t.stateLabel}</label>
          <select
            id={`${ids}-state`}
            value={stateCode}
            onChange={(e) => setStateCode(e.target.value as StateCode)}
          >
            {initial.states.map((s) => (
              <option key={s.code} value={s.code}>
                {s.name} ({f.percent(s.transfer_tax_rate)})
              </option>
            ))}
          </select>
        </div>

        <PurchaseNumberField
          id={`${ids}-interest`}
          label={t.interestLabel}
          value={interestRaw}
          error={interestError}
          onChange={setInterestRaw}
        />

        <div className="purchase-field">
          <label htmlFor={`${ids}-repayment`}>{t.repaymentLabel}</label>
          <select
            id={`${ids}-repayment`}
            value={repaymentRate}
            onChange={(e) => setRepaymentRate(e.target.value)}
          >
            {REPAYMENT_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {locale === "de" ? opt.labelDe : opt.labelEn}
              </option>
            ))}
          </select>
        </div>

        <div className="purchase-toggles">
          <span className="purchase-toggle-item">
            <Toggle
              on={includeBroker}
              onChange={setIncludeBroker}
              label={t.brokerToggle(brokerPct)}
              tone="accent"
            />
            <span>{t.brokerToggle(brokerPct)}</span>
          </span>
          {mode === "home" && hasRent ? (
            <span className="purchase-toggle-item">
              <Toggle
                on={includeCurrentRent}
                onChange={setIncludeCurrentRent}
                label={t.currentRentToggle(f.money(currentRent))}
                tone="accent"
              />
              <span>{t.currentRentToggle(f.money(currentRent))}</span>
            </span>
          ) : null}
        </div>
      </div>

      <ErrorNotice error={simError} />
    </Card>
  );
}

function RatesCard({
  rates,
  selectedSeries,
  onSelectSeries,
  onRefresh,
  refreshBusy,
  refreshError,
}: {
  rates: MortgageRatesBundle;
  selectedSeries: MortgageSeriesKey;
  onSelectSeries: (s: MortgageRateSeriesView) => void;
  onRefresh: () => void;
  refreshBusy: boolean;
  refreshError: unknown;
}) {
  const t = useT(purchaseText);
  const f = useFormat();

  const orderedSeries = useMemo(() => {
    const byKey = new Map(rates.series.map((s) => [s.series_key, s]));
    return SERIES_ORDER.map((k) => byKey.get(k)).filter(
      (s): s is MortgageRateSeriesView => s !== undefined,
    );
  }, [rates]);

  return (
    <Card label={t.ratesTitle} data-testid="purchase-rates-card">
      <div className="purchase-head">
        <div>
          <CardHead>{t.ratesTitle}</CardHead>
          <p className="k-one" data-testid="purchase-rates-subtitle">
            {t.ratesSubtitle(f.month(rates.as_of), rates.is_fallback)}
          </p>
        </div>
        <Button secondary onClick={onRefresh} disabled={refreshBusy}>
          {refreshBusy ? t.refreshingBtn : t.refreshBtn}
        </Button>
      </div>

      <ErrorNotice error={refreshError} />

      <div className="purchase-rate-boxes">
        {orderedSeries.map((series) => {
          const title = seriesLabel(t, series.series_key);
          const rateFormatted = f.percent(series.latest_rate);
          const active = series.series_key === selectedSeries;
          return (
            <button
              key={series.series_key}
              type="button"
              className="purchase-rate-box"
              aria-pressed={active}
              aria-label={t.seriesSelectAria(title, rateFormatted)}
              data-testid={`rate-box-${series.series_key}`}
              onClick={() => onSelectSeries(series)}
            >
              <span className="purchase-rate-box-top">
                <span>{title}</span>
                {series.provisional ? <Chip tone="warn">{t.provisionalTag}</Chip> : null}
              </span>
              <span className="purchase-rate-box-val">{rateFormatted}</span>
              <span className="purchase-rate-box-delta">
                {t.deltaLabel(formatDeltaPp(series.delta, f.decimal))}
              </span>
            </button>
          );
        })}
      </div>

      <MortgageRatesChart series={orderedSeries} selectedSeries={selectedSeries} />
    </Card>
  );
}

const CHART_W = 600;
const CHART_H = 190;
const PAD_L = 46;
const PAD_R = 14;
const PAD_T = 14;
const PAD_B = 28;

function MortgageRatesChart({
  series,
  selectedSeries,
}: {
  series: MortgageRateSeriesView[];
  selectedSeries: MortgageSeriesKey;
}) {
  const t = useT(purchaseText);
  const f = useFormat();

  const allValues = series.flatMap((s) => s.points.map((p) => Number(p.rate) * 100));
  if (allValues.length === 0) return null;

  const rawMin = Math.min(...allValues);
  const rawMax = Math.max(...allValues);
  const span = Math.max(0.2, rawMax - rawMin);
  const yMin = Math.max(0, Math.floor((rawMin - span * 0.15) * 10) / 10);
  const yMax = Math.ceil((rawMax + span * 0.15) * 10) / 10;
  const yMid = (yMin + yMax) / 2;

  const maxLen = Math.max(...series.map((s) => s.points.length));
  const sx = (idx: number, len: number) =>
    len <= 1
      ? (PAD_L + (CHART_W - PAD_R)) / 2
      : PAD_L + (idx / (len - 1)) * (CHART_W - PAD_L - PAD_R);
  const sy = (pct: number) =>
    yMax === yMin
      ? (PAD_T + (CHART_H - PAD_B)) / 2
      : CHART_H - PAD_B - ((pct - yMin) / (yMax - yMin)) * (CHART_H - PAD_T - PAD_B);

  const refPoints = series.find((s) => s.points.length === maxLen)?.points ?? series[0]?.points ?? [];
  const xIndices =
    refPoints.length <= 4
      ? refPoints.map((_, i) => i)
      : [
          0,
          Math.floor((refPoints.length - 1) / 3),
          Math.floor(((refPoints.length - 1) * 2) / 3),
          refPoints.length - 1,
        ];

  const formatAxisPct = (pct: number) =>
    f.locale === "de" ? `${pct.toFixed(2).replace(".", ",")} %` : `${pct.toFixed(2)}%`;

  const yTicks = [yMin, yMid, yMax];

  return (
    <div className="purchase-chart-wrap">
      <svg
        className="purchase-chart"
        viewBox={`0 0 ${CHART_W} ${CHART_H}`}
        role="img"
        aria-label={t.chartAria}
      >
        {yTicks.map((tick, idx) => {
          const y = sy(tick);
          return (
            <g key={idx}>
              <line x1={PAD_L} y1={y} x2={CHART_W - PAD_R} y2={y} className="purchase-chart-grid" />
              <text x={PAD_L - 6} y={y + 3.5} textAnchor="end" className="purchase-chart-ylabel">
                {formatAxisPct(tick)}
              </text>
            </g>
          );
        })}

        {series.map((s) => {
          const pts = s.points.map((p, i) => ({
            cx: sx(i, s.points.length),
            cy: sy(Number(p.rate) * 100),
          }));
          const poly = pts.map((p) => `${p.cx.toFixed(1)},${p.cy.toFixed(1)}`).join(" ");
          const last = pts[pts.length - 1];
          const isActive = s.series_key === selectedSeries;
          return (
            <g key={s.series_key}>
              <polyline
                points={poly}
                className={`purchase-chart-line purchase-chart-line-${s.series_key}${isActive ? " is-active" : ""}`}
              />
              {last ? (
                <circle
                  cx={last.cx}
                  cy={last.cy}
                  r={isActive ? 4.5 : 3}
                  className={`purchase-chart-dot purchase-chart-dot-${s.series_key}`}
                />
              ) : null}
            </g>
          );
        })}

        {xIndices.map((idx, pos) => {
          const pt = refPoints[idx];
          if (!pt) return null;
          const x = sx(idx, refPoints.length);
          const anchor = pos === 0 ? "start" : pos === xIndices.length - 1 ? "end" : "middle";
          return (
            <text
              key={`${pt.period}-${idx}`}
              x={x}
              y={CHART_H - 8}
              textAnchor={anchor}
              className="purchase-chart-xlabel"
            >
              {pt.period}
            </text>
          );
        })}
      </svg>

      <div className="purchase-legend" aria-hidden="true">
        {series.map((s) => (
          <span key={s.series_key} className="purchase-legend-item">
            <span className={`purchase-swatch purchase-swatch-${s.series_key}`} />
            <span>
              {seriesLabel(t, s.series_key)}
              {s.series_key === selectedSeries ? ` (${t.legendActive})` : ""}
            </span>
          </span>
        ))}
      </div>
    </div>
  );
}

function RefinancingCard({
  ids,
  loan,
  extraRepaymentRaw,
  extraError,
  onChangeExtra,
}: {
  ids: string;
  loan: LoanRefinancingResult;
  extraRepaymentRaw: string;
  extraError: string | null;
  onChangeExtra: (v: string) => void;
}) {
  const t = useT(purchaseText);
  const f = useFormat();

  const deltaNegative = loan.monthly_delta.startsWith("-");

  return (
    <Card label={t.refiTitle(loan.property_label)} data-testid="purchase-refinancing-card">
      <div className="purchase-head">
        <CardHead suffix={`· ${loan.lender}`}>{t.refiTitle(loan.property_label)}</CardHead>
        <Chip tone={loan.months_until_fixed_end > 0 ? "accent" : "warn"} nb>
          {loan.fixed_until ? t.refiFixedUntil(formatFixedUntil(loan.fixed_until)) : t.refiNoFixedUntil}
        </Chip>
      </div>

      <div className="purchase-refi-grid">
        <div className="purchase-tile">
          <span className="purchase-tile-label">
            {t.refiScenarioTitle(f.percent(loan.market_rate), f.percent(loan.nominal_rate))}
          </span>
          <span
            className={`purchase-tile-value ${deltaNegative ? "is-positive" : "is-negative"}`}
            data-testid="refi-monthly-delta"
          >
            {formatSignedMoney(loan.monthly_delta, f.money)}
            {t.perMonthSuffix}
          </span>
          <span className="purchase-tile-sub">{t.refiNewPayment(f.money(loan.new_monthly_payment))}</span>
          <span className="purchase-tile-sub">
            {t.refiRemainingAtFixed(f.money(loan.remaining_at_fixed))}
          </span>
        </div>

        <div className="purchase-tile">
          <span className="purchase-tile-label">{t.refiSondertilgungTitle}</span>
          <PurchaseNumberField
            id={`${ids}-extra`}
            label={t.refiExtraLabel}
            value={extraRepaymentRaw}
            error={extraError}
            onChange={onChangeExtra}
          />
          <div className="purchase-refi-compare">
            <span>
              <strong>{t.refiInterestSaved}:</strong>{" "}
              <span data-testid="refi-interest-saved">{f.money(loan.interest_saved)}</span>{" "}
              <span className="muted">
                {loan.months_until_fixed_end > 0
                  ? t.refiMonthsLeft(loan.months_until_fixed_end)
                  : t.refiFixedEnded}
              </span>
            </span>
            {loan.depot_return_rate !== null &&
            loan.depot_return_rate !== undefined &&
            loan.depot_growth_comparison !== null &&
            loan.depot_growth_comparison !== undefined ? (
              <span>
                <strong>{t.refiDepotComparison(f.percent(loan.depot_return_rate))}:</strong>{" "}
                <span data-testid="refi-depot-comparison">
                  {f.money(loan.depot_growth_comparison)}
                </span>
              </span>
            ) : null}
          </div>
        </div>
      </div>
    </Card>
  );
}
