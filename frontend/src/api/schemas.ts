// Named aliases for the API's schema types, so pages never spell out the generated nesting.
// Everything here comes from ./types, which `npm run gen:types` generates from openapi.json
// (the output of `hausbuch openapi`); nothing is typed by hand.
import type { components } from "./types";

type Schemas = components["schemas"];

// errors and auth
export type ErrorResponse = Schemas["ErrorResponse"];
export type ErrorKind = Schemas["ErrorKind"];
export type FieldError = Schemas["FieldError"];
export type Me = Schemas["Me"];
export type AppUser = Schemas["AppUser"];
export type Passkey = Schemas["Passkey"];
export type Invite = Schemas["Invite"];
export type Member = Schemas["Member"];
export type InviteCreate = Schemas["InviteCreate"];
export type WorkspaceSettings = Schemas["WorkspaceSettings"];
export type WorkspaceSettingsPatch = Schemas["WorkspaceSettingsPatch"];
export type InboxAddressRead = Schemas["InboxAddress"];
// provider keys typed in the app (phase 6 D260); a secret's value is never returned
export type AppSecretState = Schemas["AppSecretState"];
export type AppSecretGroup = Schemas["AppSecretGroup"];
export type AppSecretSource = Schemas["AppSecretSource"];

// owners and properties
export type Owner = Schemas["Owner"];
export type OwnerCreate = Schemas["OwnerCreate"];
export type OwnerPatch = Schemas["OwnerPatch"];
export type StateCode = Schemas["StateCode"];
export type Property = Schemas["Property"];
export type PropertyCreate = Schemas["PropertyCreate"];
export type PropertyPatch = Schemas["PropertyPatch"];
export type PropertyKind = Schemas["PropertyKind"];
export type Address = Schemas["Address"];
export type Fraction = Schemas["Fraction"];
export type OwnerShare = Schemas["OwnerShare"];
export type PropertyOwnership = Schemas["PropertyOwnership"];
export type PropertyCardFigures = Schemas["PropertyCardFigures"];
export type CardTenancyRent = Schemas["CardTenancyRent"];
export type CardLoan = Schemas["CardLoan"];
export type AcquisitionCost = Schemas["AcquisitionCost"];
export type AcquisitionCostCreate = Schemas["AcquisitionCostCreate"];
export type AcquisitionCostPatch = Schemas["AcquisitionCostPatch"];
export type AcquisitionCostKind = Schemas["AcquisitionCostKind"];
export type PriceSplit = Schemas["PriceSplit"];
export type PriceSplitCreate = Schemas["PriceSplitCreate"];
export type PriceSplitSource = Schemas["PriceSplitSource"];

// units, tenants, tenancies
export type Unit = Schemas["Unit"];
export type UnitCreate = Schemas["UnitCreate"];
export type UnitPatch = Schemas["UnitPatch"];
export type Tenant = Schemas["Tenant"];
export type TenantCreate = Schemas["TenantCreate"];
export type TenantPatch = Schemas["TenantPatch"];
export type Tenancy = Schemas["Tenancy"];
export type TenancyCreateRequest = Schemas["TenancyCreateRequest"];
export type TenancyParty = Schemas["TenancyParty"];
export type TenancyRole = Schemas["TenancyRole"];
export type RentModel = Schemas["RentModel"];
export type DepositForm = Schemas["DepositForm"];
export type InitialRent = Schemas["InitialRent"];
export type RentScheduleEntry = Schemas["RentScheduleEntry"];
export type RentScheduleCreate = Schemas["RentScheduleCreate"];
export type RentRowCorrection = Schemas["RentRowCorrection"];
export type RentChangeReason = Schemas["RentChangeReason"];
export type NoticeBody = Schemas["NoticeBody"];
export type TenancyPatch = Schemas["TenancyPatch"];
export type DepositReceipt = Schemas["DepositReceipt"];

// loans
export type Loan = Schemas["Loan"];
export type LoanCreateRequest = Schemas["LoanCreateRequest"];
export type LoanPatch = Schemas["LoanPatch"];
export type DisbursementCorrection = Schemas["DisbursementCorrection"];
export type LoanSchedule = Schemas["LoanSchedule"];
export type LoanSummary = Schemas["LoanSummary"];
export type ScheduleEntry = Schemas["ScheduleEntry"];
export type YearTotals = Schemas["YearTotals"];

// documents
export type Document = Schemas["Document"];
export type DocumentDetail = Schemas["DocumentDetail"];
export type DocumentExplanation = Schemas["DocumentExplanation"];
export type DocumentTyping = Schemas["DocumentTyping"];
export type DocumentType = Schemas["DocumentType"];
export type DocumentSubtype = Schemas["DocumentSubtype"];
export type DocumentLink = Schemas["DocumentLink"];
export type RelatedDocument = Schemas["RelatedDocument"];
export type LinkTargetRef = Schemas["LinkTargetRef"];
export type ManualDocumentFields = Schemas["ManualDocumentFields"];
export type HandFields = Schemas["HandFields"];
export type LinkTarget = Schemas["LinkTarget"];
export type RetentionResult = Schemas["RetentionResult"];
export type RetentionClass = Schemas["RetentionClass"];
export type RetentionHold = Schemas["RetentionHold"];
export type UploadBody = Schemas["Body_document_upload_api_documents_post"];
export type DocumentUploadResult = Schemas["DocumentUploadResult"];

// pre-fill proposals (phase-2.md §4.2, §6)
export type Proposal = Schemas["Proposal"];
export type ProposalRecord = Schemas["ProposalRecord"];
export type ProposalStatus = Schemas["ProposalStatus"];
export type ExtractionKind = Schemas["ExtractionKind"];
export type ExtractedValue = Schemas["ExtractedValue"];
// Two backend models are named SourceRef (schemas/ai.py, schemas/tax.py), so the OpenAPI
// document qualifies both by module; TaxSourceRef below is the other one.
export type SourceRef = Schemas["hausbuch__schemas__ai__SourceRef"];
export type FieldDecision = Schemas["FieldDecision"];
export type ProposalApplyBody = Schemas["ProposalApplyBody"];
export type ProposalApplyRecord = Schemas["ProposalApplyRecord"];
export type ProposalApplyResult = Schemas["ProposalApplyResult"];
export type AppliedEntity = Schemas["AppliedEntity"];

// document checklist (spec amendment 3)
export type DocumentChecklist = Schemas["DocumentChecklist"];
export type DocumentChecklistItem = Schemas["DocumentChecklistItem"];
export type ChecklistDocumentRef = Schemas["ChecklistDocumentRef"];
export type ChecklistBankLine = Schemas["ChecklistBankLine"];
export type ChecklistDepositCandidate = Schemas["ChecklistDepositCandidate"];
export type ChecklistDepositOffer = Schemas["ChecklistDepositOffer"];
export type ChecklistScope = Schemas["ChecklistScope"];
export type ChecklistScopeType = Schemas["ChecklistScopeType"];
export type ChecklistStatus = Schemas["ChecklistStatus"];
export type RequirementCode = Schemas["RequirementCode"];

// bank accounts and statement imports (phase 2 step 3)
export type Account = Schemas["Account"];
export type AccountCreate = Schemas["AccountCreate"];
export type AccountPatch = Schemas["AccountPatch"];
export type AccountSource = Schemas["AccountSource"];
// every account of the household, its kind, purpose and owner shares (phase 6 D156, D157)
export type AccountKind = Schemas["AccountKind"];
export type AccountPurpose = Schemas["AccountPurpose"];
// the Konten tabs, each with its total in the net worth (phase 10 §7.6 Konten (2))
export type AccountTab = Schemas["AccountTab"];
export type AccountParts = Schemas["AccountParts"]; // phase 10 §7.13 (a): a Konten row's parts
export type AccountOwnership = Schemas["AccountOwnership"];
export type OwnershipShare = Schemas["OwnershipShare"];
export type SetOwnershipBody = Schemas["SetOwnershipBody"];
// the credit card (phase 6 D176)
export type PaymentIbanProposal = Schemas["PaymentIbanProposal"];
export type ConfirmPaymentIbanBody = Schemas["ConfirmPaymentIbanBody"];
// an exchange account's exports, typed balances and answers (phase 6 step 5a, D166, D178)
export type MovementKind = Schemas["MovementKind"];
export type MovementStatus = Schemas["MovementStatus"];
export type MovementImport = Schemas["MovementImport"];
export type ExchangeImport = Schemas["ExchangeImport"];
export type ImportBalance = Schemas["ImportBalance"];
export type ExchangeUpload = Schemas["ExchangeUpload"];
export type ExchangeFileOffer = Schemas["ExchangeFileOffer"];
export type ExchangePosition = Schemas["ExchangePosition"];
export type ExchangeOverview = Schemas["ExchangeOverview"];
export type ExchangeMovementRow = Schemas["ExchangeMovementRow"];
export type DeclareHoldingsBody = Schemas["DeclareHoldingsBody"];
export type HoldingBalance = Schemas["HoldingBalance"];
export type AnswerMovementBody = Schemas["AnswerMovementBody"];
export type MovementAnswered = Schemas["MovementAnswered"];
export type WithdrawalsConfirmed = Schemas["WithdrawalsConfirmed"];
export type MovementImportBody = Schemas["Body_movement_import_create_api_accounts__account_id__movement_imports_post"];
// a wallet's addresses, read by public address only (phase 7 step 1, D179)
export type Chain = Schemas["Chain"];
export type AddressKind = Schemas["AddressKind"];
export type WalletPage = Schemas["WalletPage"];
export type WalletAddress = Schemas["WalletAddress"];
export type WalletAddressBody = Schemas["WalletAddressBody"];
export type WalletAddressPatch = Schemas["WalletAddressPatch"];
export type WalletAddressPlain = Schemas["WalletAddressPlain"];
// the wallet screens: state, cards and answers (phase 7 D183, D185, D186, D187)
export type WalletState = Schemas["WalletState"];
export type WalletAddressState = Schemas["WalletAddressState"];
export type WalletAddressStatus = Schemas["WalletAddressStatus"];
export type WalletHolding = Schemas["WalletHolding"];
export type WalletGroup = Schemas["WalletGroup"];
export type WalletLeg = Schemas["WalletLeg"];
export type WalletAnswer = Schemas["WalletAnswer"];
export type WalletAnsweredGroup = Schemas["WalletAnsweredGroup"];
export type WalletCardKind = Schemas["WalletCardKind"];
export type ChangeCard = Schemas["ChangeCard"];
export type HiddenToken = Schemas["HiddenToken"];
export type StatementImport = Schemas["StatementImport"];
export type StatementFormat = Schemas["StatementFormat"];
export type ImportStatus = Schemas["ImportStatus"];
export type BalanceSource = Schemas["BalanceSource"];
export type DeclareBalanceBody = Schemas["DeclareBalanceBody"];
export type Transaction = Schemas["Transaction"];
// a card or depot statement stored as a document, imported onto its account (phase 6 D176 (3))
export type ImportStoredStatementBody = Schemas["ImportStoredStatementBody"];
export type StatementFileImport = Schemas["StatementFileImport"];
export type StatementFileOffer = Schemas["StatementFileOffer"];
export type StatementFileCandidate = Schemas["StatementFileCandidate"];
// „Konto anlegen und einlesen“: a stored statement with no account creates it (13 Nov 2026)
export type StatementNewAccount = Schemas["StatementNewAccount"];
export type StatementAccountBody = Schemas["StatementAccountBody"];
export type StatementAccountCreated = Schemas["StatementAccountCreated"];
// a waiting file of the same account whose import refused (14 Nov 2026); it keeps its offer
export type StatementRefusal = Schemas["StatementRefusal"];

// the FinTS sync of an account (phase 5 step 1, §10)
export type BankConnection = Schemas["BankConnection"];
export type BankConnectionCreate = Schemas["BankConnectionCreate"];
export type BankConnectionPatch = Schemas["BankConnectionPatch"];
export type BankConnectionsOverview = Schemas["BankConnectionsOverview"];
export type BankOverviewAccount = Schemas["BankOverviewAccount"];
export type BankOverviewBank = Schemas["BankOverviewBank"];
export type BankSync = Schemas["BankSync"];
export type BankStatement = Schemas["BankStatement"];
export type StatementsRefusal = Schemas["StatementsRefusal"]; // 14 Nov 2026: 9370 on HKEKP
export type SyncStatus = Schemas["SyncStatus"];
export type SyncTrigger = Schemas["SyncTrigger"];
// a bank PIN typed into the app, stored encrypted (phase 6 D196); the PIN is never in a response
export type AppCredential = Schemas["AppCredential"];
export type CredentialSource = Schemas["CredentialSource"];
export type TransactionAllocationStatus = Schemas["TransactionAllocationStatus"];
export type PossibleDuplicate = Schemas["PossibleDuplicate"];
export type DuplicateStatus = Schemas["DuplicateStatus"];
export type DuplicateDecisionBody = Schemas["DuplicateDecisionBody"];
export type ImportBody = Schemas["Body_account_import_api_accounts__account_id__imports_post"];

// history and audit
export type TimelineEntry = Schemas["TimelineEntry"];
export type Event = Schemas["Event"];
export type EventType = Schemas["EventType"];
export type EntityType = Schemas["EntityType"];
export type JsonValue = Schemas["JsonValue"];

// the tax year (phase 3): the Anlage V draft
export type AnlageVDraft = Schemas["AnlageVDraft"];
export type DraftLine = Schemas["DraftLine"];
export type DraftWarning = Schemas["DraftWarning"];
export type WarningCode = Schemas["WarningCode"];
export type TaxSourceRef = Schemas["hausbuch__schemas__tax__SourceRef"];
export type TaxSourceKind = TaxSourceRef["kind"];
export type UnitRow = Schemas["UnitRow"];
export type TrackedAmount = Schemas["TrackedAmount"];
export type MovedPayment = Schemas["MovedPayment"];
export type LimitStatus = Schemas["LimitStatus"];
export type AfaLine = Schemas["AfaLine"];
export type PurchaseSummary = Schemas["PurchaseSummary"];
/** A payment of GET …/anlage-v/sources: the AllocationFact the draft reads, plus receipt_missing
 * (phase 10 §7.13 (c) 4) and what proves it: receipt (linked, missing, contract, bank), proof
 * (the kind of document) and the proof document by id, type and subtype (§7.13 follow-up);
 * the API serves no bare AllocationFact. */
export type SourcePayment = Schemas["SourcePayment"];
export type ReceiptState = Schemas["ReceiptState"];
export type ReceiptProof = Schemas["ReceiptProof"];
export type AllocationFact = SourcePayment;
export type TaxExport = Schemas["TaxExport"];
export type TaxExportKind = Schemas["TaxExportKind"];
export type TaxExportState = Schemas["TaxExportState"];

// household income and the tax effect (phase 4 step 1, phase-4.md §8)
export type IncomeInput = Schemas["IncomeInput"];
export type IncomeInputCreate = Schemas["IncomeInputCreate"];
export type IncomeInputKind = Schemas["IncomeInputKind"];
export type TaxRateResult = Schemas["TaxRateResult"];
export type TaxEffect = Schemas["TaxEffect"];
export type ZveEstimate = Schemas["ZveEstimate"];
export type OwnerZve = Schemas["OwnerZve"];

// performance: actuals, the projection to a sale and its scenarios (phase 4 step 2, §7, §8)
export type Actuals = Schemas["Actuals"];
export type Projection = Schemas["Projection"];
export type YearFigures = Schemas["YearFigures"];
export type YearKind = Schemas["YearKind"];
export type YearFlag = Schemas["YearFlag"];
export type SaleResult = Schemas["SaleResult"];
export type BridgeRow = Schemas["BridgeRow"];
export type Assumption = Schemas["Assumption"];
export type Levers = Schemas["Levers"];
export type Scenario = Schemas["Scenario"];
export type ScenarioCreate = Schemas["ScenarioCreate"];

// the Nebenkostenpauschale rise test (phase 4 step 2c, D155)
export type FlatRateCheck = Schemas["FlatRateCheck"];
export type TenancyFlatRate = Schemas["TenancyFlatRate"];
export type CostLevel = Schemas["CostLevel"];
export type CostRate = Schemas["CostRate"];
export type CategoryChange = Schemas["CategoryChange"];
export type SettlementHint = Schemas["SettlementHint"];
export type FlatRateVerdict = Schemas["FlatRateVerdict"];
export type RateBasis = Schemas["RateBasis"];
export type FlatRatePlan = Schemas["FlatRatePlan"];
export type FlatRateLetterFigures = Schemas["FlatRateLetterFigures"];
export type FlatRateLetterRequest = Schemas["FlatRateLetterRequest"];
export type LetterReason = Schemas["LetterReason"];

// assets and their daily prices (phase 6 step 5b, D167, D174, §13)
export type AssetsOverview = Schemas["AssetsOverview"];
export type OverviewAccount = Schemas["OverviewAccount"];
export type OverviewPosition = Schemas["OverviewPosition"];
export type PriceLabel = Schemas["PriceLabel"];
export type PriceSourceKind = Schemas["PriceSourceKind"];
export type AssetKind = Schemas["AssetKind"];
export type AssetRow = Schemas["AssetRow"];
// a wallet whose read movements wait for a person (16 Nov 2026)
export type WalletWaiting = Schemas["WalletWaiting"];
export type AssetPatch = Schemas["AssetPatch"];
export type AssetPriceRow = Schemas["AssetPriceRow"];
export type TypedPriceBody = Schemas["TypedPriceBody"];

// emergency folder (Notfallordner)
export type EmergencyFolderSummary = Schemas["EmergencyFolderSummary"];
export type EmergencyFolderNotesPatch = Schemas["EmergencyFolderNotesPatch"];

// Haushalt › Hauskauf (Build 2)
export type MortgageSeriesKey = Schemas["MortgageSeriesKey"];
export type BundeslandOption = Schemas["BundeslandOption"];
export type MortgageRatePoint = Schemas["MortgageRatePoint"];
export type MortgageRateSeriesView = Schemas["MortgageRateSeriesView"];
export type MortgageRatesBundle = Schemas["MortgageRatesBundle"];
export type PurchaseHouseholdBaseline = Schemas["PurchaseHouseholdBaseline"];
export type HomeAffordabilityResult = Schemas["HomeAffordabilityResult"];
export type RentalPropertyResult = Schemas["RentalPropertyResult"];
export type LoanRefinancingResult = Schemas["LoanRefinancingResult"];
export type HouseholdPurchaseView = Schemas["HouseholdPurchaseView"];
export type HouseholdPurchaseSimulateRequest = Schemas["HouseholdPurchaseSimulateRequest"];
export type HouseholdPurchaseSimulateResponse = Schemas["HouseholdPurchaseSimulateResponse"];

// Native Web Push (Einstellungen › Handy-Push)
export type PushCategory = Schemas["PushCategory"];
export type PushSubscriptionCreate = Schemas["PushSubscriptionCreate"];
export type PushSubscriptionView = Schemas["PushSubscriptionView"];
export type PushPreferencesView = Schemas["PushPreferencesView"];
export type PushPreferencesPatch = Schemas["PushPreferencesPatch"];
export type PushConfigResponse = Schemas["PushConfigResponse"];
export type PushTestResult = Schemas["PushTestResult"];
