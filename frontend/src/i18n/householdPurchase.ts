// Haushalt › Hauskauf (Build 2): property affordability, Bundesbank mortgage-rate tracker,
// and refinancing / Sondertilgung check. Pure facts and published bank reference bands only;
// never buy/wait verdicts.
import { defineMessages } from "./core";

const de = {
  cardTitle: "Hauskauf",
  modeLabel: "Nutzung",
  modeHome: "Eigenheim",
  modeRental: "Kapitalanlage",
  heroHome: "Machbarer Kaufpreis",
  heroRental: "Monatlicher Cashflow vor Steuer",
  simulating: "rechnet …",
  noIncomeBanner:
    "Noch keine Einkommens- und Reservebasis aus 3 abgeschlossenen Monaten. Du kannst Eigenkapital und Wunschrate trotzdem frei eingeben.",
  stateChip: (code: string, pct: string) => `${code} · ${pct} GrESt`,
  rateChip: (pct: string, fromBundesbank: boolean) =>
    fromBundesbank ? `${pct} Bundesbank` : `${pct} Zinssatz`,

  // 4-tile grid (Eigenheim)
  tileMonthlyPayment: "Monatliche Rate",
  tileMonthlyPaymentSub: (tilgung: string) => `bei ${tilgung} Tilgung`,
  tileEquity: "Eigenkapital",
  tileEquitySub: (reserve: string) => `über ${reserve} Reserve`,
  tileClosingCosts: "Kaufnebenkosten",
  tileClosingCostsSub: (pct: string) => `${pct} vom Kaufpreis`,
  tileLoanAmount: "Kreditsumme",
  tileLoanAmountSub: (ltv: string) => `Beleihung ${ltv}`,

  // 4-tile grid (Kapitalanlage)
  tileGrossYield: "Bruttomietrendite",
  tileGrossYieldSub: (rent: string) => `bei ${rent} Kaltmiete`,
  tileNonRecoverable: "Nicht umlagefähig",
  tileNonRecoverableSub: (pct: string) => `${pct} der Kaltmiete`,
  tileClosingBuffer: (covered: boolean): string => (covered ? "Eigenkapital-Puffer" : "Nebenkosten-Lücke"),

  // Bank reference strip (Eigenheim, pure facts)
  bankReferenceLabel: "Bank-Referenzwerte",
  bandIncomeShare: (pct: string, maxPct: string) => `Rate ${pct} vom Einkommen (Referenz ≤ ${maxPct})`,
  bandNoIncome: "Einkommensanteil nicht berechnet (kein Haushaltseinkommen)",
  bandClosingCovered: "Nebenkosten gedeckt",
  bandClosingUncovered: (shortfall: string) => `Nebenkosten nicht gedeckt (${shortfall})`,
  bandLtv: (pct: string, maxPct: string) => `Beleihung ${pct} (Referenz ≤ ${maxPct})`,

  // Controls
  stateLabel: "Bundesland",
  interestLabel: "Zinssatz (% p. a.)",
  repaymentLabel: "Anfängliche Tilgung",
  equityLabel: "Eigenkapital (€)",
  budgetOverrideLabel: "Monatsbudget (€)",
  budgetAutoPlaceholder: "Auto",
  purchasePriceLabel: "Kaufpreis (€)",
  coldRentLabel: "Kaltmiete (€ / Monat)",
  brokerToggle: (pct: string) => `Makler (${pct})`,
  currentRentToggle: (rent: string) => `Kaltmiete frei (+${rent})`,
  rateRangeError: "Zinssatz muss unter 100 % liegen.",
  maxMoneyError: "Höchstens 100.000.000,00 € möglich.",

  // Card 2: Bundesbank tracker
  ratesTitle: "Bauzinsen in Deutschland",
  ratesSubtitle: (asOf: string, fallback: boolean) =>
    `Deutsche Bundesbank · MFI-Zinsstatistik · Stand ${asOf}${fallback ? " (Referenzdaten)" : ""}`,
  refreshBtn: "Aktualisieren",
  refreshingBtn: "Lädt …",
  seriesLabel1_5: "1–5 Jahre",
  seriesLabel5_10: "5–10 Jahre",
  seriesLabelOver10: ">10 Jahre",
  seriesSelectAria: (name: string, rate: string) => `${name}: ${rate} übernehmen`,
  provisionalTag: "vorl.",
  deltaLabel: (pp: string) => `${pp} %-Pkt. zum Vormonat`,
  chartAria: "Verlauf der deutschen Bauzinsen der letzten 24 Monate",
  legendActive: "gewählt",

  // Card 3: Refinancing & Sondertilgung
  refiTitle: (propertyLabel: string) => `Anschlussfinanzierung · ${propertyLabel}`,
  refiFixedUntil: (monthYear: string) => `Zinsbindung bis ${monthYear}`,
  refiNoFixedUntil: "Ohne Zinsbindung",
  refiScenarioTitle: (marketPct: string, currentPct: string) =>
    `Bei heutigem Zins (${marketPct} statt ${currentPct})`,
  perMonthSuffix: " / Monat",
  refiNewPayment: (amount: string) => `Neue Rate: ${amount}`,
  refiRemainingAtFixed: (amount: string) => `Restschuld zum Ende: ${amount}`,
  refiSondertilgungTitle: "Sondertilgung prüfen",
  refiExtraLabel: "Sondertilgung (€)",
  refiInterestSaved: "Zinsen gespart",
  refiMonthsLeft: (months: number) => `bis Zinsbindungsende (${months} Monate)`,
  refiFixedEnded: "Zinsbindung beendet",
  refiDepotComparison: (ratePct: string) => `Depot-Vergleich (bei ${ratePct} p. a.)`,
};

type Messages = typeof de;

const en: Messages = {
  cardTitle: "Home purchase",
  modeLabel: "Use case",
  modeHome: "Own home",
  modeRental: "Rental property",
  heroHome: "Affordable purchase price",
  heroRental: "Monthly cashflow before tax",
  simulating: "calculating …",
  noIncomeBanner:
    "No 3-closed-month income and reserve baseline yet. You can still enter equity and monthly budget freely.",
  stateChip: (code, pct) => `${code} · ${pct} transfer tax`,
  rateChip: (pct, fromBundesbank) =>
    fromBundesbank ? `${pct} Bundesbank` : `${pct} interest rate`,

  tileMonthlyPayment: "Monthly payment",
  tileMonthlyPaymentSub: (tilgung) => `at ${tilgung} initial repayment`,
  tileEquity: "Equity",
  tileEquitySub: (reserve) => `above ${reserve} reserve`,
  tileClosingCosts: "Closing costs",
  tileClosingCostsSub: (pct) => `${pct} of purchase price`,
  tileLoanAmount: "Loan amount",
  tileLoanAmountSub: (ltv) => `LTV ${ltv}`,

  tileGrossYield: "Gross rental yield",
  tileGrossYieldSub: (rent) => `at ${rent} cold rent`,
  tileNonRecoverable: "Non-recoverable",
  tileNonRecoverableSub: (pct) => `${pct} of cold rent`,
  tileClosingBuffer: (covered) => (covered ? "Equity buffer" : "Closing cost gap"),

  bankReferenceLabel: "Bank reference bands",
  bandIncomeShare: (pct, maxPct) => `Payment ${pct} of income (reference ≤ ${maxPct})`,
  bandNoIncome: "Income share not computed (no household income)",
  bandClosingCovered: "Closing costs covered",
  bandClosingUncovered: (shortfall) => `Closing costs uncovered (${shortfall})`,
  bandLtv: (pct, maxPct) => `LTV ${pct} (reference ≤ ${maxPct})`,

  stateLabel: "State (Bundesland)",
  interestLabel: "Interest rate (% p.a.)",
  repaymentLabel: "Initial repayment",
  equityLabel: "Equity (€)",
  budgetOverrideLabel: "Monthly budget (€)",
  budgetAutoPlaceholder: "Auto",
  purchasePriceLabel: "Purchase price (€)",
  coldRentLabel: "Cold rent (€ / month)",
  brokerToggle: (pct) => `Broker (${pct})`,
  currentRentToggle: (rent) => `Freed rent (+${rent})`,
  rateRangeError: "Interest rate must be below 100%.",
  maxMoneyError: "At most €100,000,000.00.",

  ratesTitle: "Mortgage rates in Germany",
  ratesSubtitle: (asOf, fallback) =>
    `Deutsche Bundesbank · MFI interest statistics · as of ${asOf}${fallback ? " (reference data)" : ""}`,
  refreshBtn: "Refresh",
  refreshingBtn: "Loading …",
  seriesLabel1_5: "1–5 years",
  seriesLabel5_10: "5–10 years",
  seriesLabelOver10: ">10 years",
  seriesSelectAria: (name, rate) => `${name}: apply ${rate}`,
  provisionalTag: "prov.",
  deltaLabel: (pp) => `${pp} pp vs prior month`,
  chartAria: "24-month history of German mortgage interest rates",
  legendActive: "selected",

  refiTitle: (propertyLabel) => `Refinancing · ${propertyLabel}`,
  refiFixedUntil: (monthYear) => `Fixed until ${monthYear}`,
  refiNoFixedUntil: "No fixed period",
  refiScenarioTitle: (marketPct, currentPct) => `At current rate (${marketPct} vs ${currentPct})`,
  perMonthSuffix: " / month",
  refiNewPayment: (amount) => `New payment: ${amount}`,
  refiRemainingAtFixed: (amount) => `Remaining balance at end: ${amount}`,
  refiSondertilgungTitle: "Check extra repayment",
  refiExtraLabel: "Extra repayment (€)",
  refiInterestSaved: "Interest saved",
  refiMonthsLeft: (months) => `until fixed period ends (${months} months)`,
  refiFixedEnded: "Fixed period ended",
  refiDepotComparison: (ratePct) => `Depot comparison (at ${ratePct} p.a.)`,
};

export const purchaseText = defineMessages({ de, en });
