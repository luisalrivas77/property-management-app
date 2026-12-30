// Anlagen › Krypto in the redesign (phase 10 §7.14, mockup 33i version 17): its cards and side
// panels. German first, English beside it (glossary.md). Every figure is the server's; these are
// the words around it. Words the screen had before the redesign stay in assets.ts.
import { defineMessages } from "./core";

const de = {
  eyebrow: "Anlagen · Krypto",
  back: "Krypto",
  title: "Krypto",
  perfTitle: "Wertentwicklung · Krypto",
  perfPanelTitle: "Wertentwicklung",
  perfNote:
    "Jede Einzahlung zählt ab ihrem Tag. Was zwischen Börse und Wallet wandert, ist keine Einzahlung.",
  noCoinsTitle: "Noch keine Coins",
  noCoinsLine:
    "Fügt eine Wallet mit ihrer Adresse hinzu oder ladet den Export eurer Börse hoch.",
  addWallet: "Wallet hinzufügen",
  uploadExport: "Börsen-Export hochladen",
  uploadExportLine: "die Börse wird daraus angelegt",

  // the account cards
  coinsCount: (n: number) => (n === 1 ? "1 Coin" : `${n} Coins`),
  coinPriceMissing: (n: number) =>
    n === 1 ? "1 Coin: Kurs fehlt" : `${n} Coins: Kurs fehlt`,
  waitingCount: (n: number) =>
    n === 1 ? "1 Eingang wartet" : `${n} Eingänge warten`,
  allCoinsTitle: "Alle Coins",
  allCoinsLine: (n: number) =>
    n === 1 ? "1 Coin in allen Konten" : `${n} Coins in allen Konten`,
  gainOpenChip: "Gewinn offen",
  gainChip: (amount: string) => `${amount} seit Start`,
  ratioChip: (rate: string) => `${rate} im Jahr`,

  // the sell cards (today's „Heute steuerfrei verkaufbar“ and „Nächste steuerfrei“)
  taxFreeCardLine: "steuerfrei verkaufbar",
  taxFreeCardExcluded: (n: number) =>
    n === 1 ? "ohne 1 Kauf ohne Kurs" : `ohne ${n} Käufe ohne Kurs`,
  nextCardNone: "alles steuerfrei",
  unrealisedLine: "Wert minus Einstand",

  // panels
  mainStep1: "Was im Krypto liegt",
  mainStep2: "Woher die Kurse kommen",
  priceMorning: "Jeden Morgen",
  priceMorningLine: "Schlusskurs des Vortags",
  priceNow: "Jetzt aktualisieren",
  priceNowLine: "Kurs von jetzt, nur für heute",
  mainNote: "Steuer und Monatsabschluss rechnen immer mit dem Kurs vom Morgen.",
  accountStep1: (exchange: boolean): string =>
    exchange ? "Was auf der Börse liegt" : "Was in der Wallet liegt",
  waitingStep: "Warten auf euch",
  checkStep: "Abgleich mit der Blockchain",
  checkAgrees: "stimmt",
  checkDiffers: "weicht ab",
  checkNote:
    "Die App kennt nur die öffentlichen Adressen; sie kann nichts verschicken.",
  ownersStep: "Eigentümer",
  allMovements: (label: string) => `Alle Transaktionen von ${label}`,
  allMovementsWhere: (label: string) => `Konten › ${label}`,
  allCoinsStep: "Alle Coins",
  allCoinsNote: "Jeder Coin öffnet sein Panel, wie aus der Wallet.",
  coinStep1: "Was er wert ist",
  coinStep2: "Gewinn seit Kauf",
  coinStep3: "Was noch gehalten wird",
  coinAmount: "Menge",
  coinPriceAt: (when: string) => `Kurs ${when}`,
  coinBoughtFor: "Gekauft für",
  coinGain: "Gewinn",
  coinValueToday: "Wert heute",
  coinWhyNoPrice: "Warum der Kurs fehlt",
  coinNoSource: "Keine Kursquelle kennt diesen Coin.",
  coinTypePrice: "Kurs selbst eintragen",
  coinTypePriceWhere: "Anlagen › Übersicht",
  coinWarning:
    "Fremde schicken oft wertlose Token an Wallets, damit man ihre Seite öffnet. Öffnet keine Links, die der Token nennt.",
  taxFreeStep1: "Heute steuerfrei",
  taxFreeStep2: "Als Nächstes steuerfrei",
  taxFreeNote:
    "Ein Verkauf ist steuerfrei, wenn der Kauf mehr als ein Jahr her ist. Verkauft ihr, zählt der älteste Kauf zuerst.",
  nextOn: (day: string) => `am ${day}`,
  nextStep: "Der nächste Schritt",
  allLots: (n: number) => `Alle ${n} Käufe ▾`,
  allCoinsMore: (n: number) => `Alle ${n} Coins ▾`,
  less: "Weniger ▴",

  // the main card and its panel
  refreshing: "Wird gelesen",
  paidTitle: "Eingezahlt",
  cashNote: (amount: string) => `Die Börse zählt ihre Euro mit: ${amount}.`,
  statementStep: "Bestandsnachweis",
  statementRow: "Bestandsnachweis 31.12.",
  statementRowLine: "PDF und CSV je Konto, für die Steuer",

  // the account cards
  noCostTitle: (n: number) =>
    n === 1 ? "Eingang ohne Kaufpreis" : `${n} Eingänge ohne Kaufpreis`,
  noCostLine: (units: string, day: string) => `${units} am ${day}`,
  enterCost: "Eintragen",
  gainWaitingShort: "Gewinn wartet auf Prüfung",

  // „Alle Coins“
  allCoinsWhere:
    "Liegt ein Coin in Wallet und Börse, steht er hier einmal mit beiden Mengen zusammen; sein Panel zeigt beide.",
  restStep: "Und der Rest",
  cashRow: "Euro auf der Börse",
  whereStep: "Wo er liegt",

  // the coin's panel
  coinStep3Ratio: "Gewinn in Prozent",
  coinSinceBought: "Seit Kauf",
  ratioSinceBought: (rate: string) => `${rate} seit Kauf`,
  coinStepWhen: "Wann steuerfrei",
  taxFreeExample: (bought: string, free: string) =>
    `Ein Verkauf ist steuerfrei, wenn der Kauf mehr als ein Jahr her ist: gekauft am ${bought}, steuerfrei ab ${free}.`,
  oldestFirst: (account: string) =>
    `Verkauft ihr, zählt in ${account} der älteste Kauf zuerst.`,
  movementsOf: (coin: string) => `Alle Bewegungen von ${coin}`,
  freeFromShort: (day: string) => `ab ${day}`,

  // a coin without a price (frame 10)
  noPriceTitle: (coin: string) => `${coin} · Kurs fehlt`,
  noPriceRow: "Keine Kursquelle kennt diesen Token",
  noPriceWhere: (chain: string | null, since: string | null, account: string) =>
    [
      chain ? `auf ${chain}` : null,
      since ? `seit ${since} in ${account}` : `in ${account}`,
    ]
      .filter(Boolean)
      .join(" · "),
  boughtStep: "Habt ihr ihn gekauft?",
  priceLabel: (day: string) => `Kurs je Token am ${day}`,
  priceSource: "Kursquelle wählen",
  hideTitle: "Nie gekauft, ausblenden",
  hideLine: "ein Werbe-Token, zählt nicht",
  hiding: "Wird ausgeblendet …",
  heldStep: "Was gehalten wird",

  // the account's panel
  waitingOn: (n: number, coin: string) =>
    n === 1 ? `1 Eingang auf ${coin}` : `${n} Eingänge auf ${coin}`,
  waitingCheck: "prüfen",
  addressRow: (chain: string) => `${chain}-Adresse`,
  readAt: (when: string) => `gelesen ${when}`,
  // §7.26 (c) (Q-O226): the days receipts have waited; the difference per address (frame 7b)
  waitingDays: (days: string[]) =>
    days.length >= 3 ? `seit ${days[0]}` : days.join(" und "),
  waitingSameMonth: (day: string, last: string) => `${day}. und ${last}`,
  notReadYet: "noch nicht gelesen",
  coinsRow: "Coins",
  checkExchange: "Abgleich mit dem Kontostand",

  // the sell plan without a goal price (mockup „Verkaufsplan“; the tax-free part, §7.26 (a) 1)
  sellTitle: "Verkaufsplan",
  sellLine: "heute steuerfrei verkaufbar",
  sellNone: "Noch nichts steuerfrei",
  sellRowSub: (units: string, n: number) =>
    `${units} · ${n === 1 ? "1 Kauf" : `${n} Käufe`}`,
  sellBlockFree: (units: string) => `${units} steuerfrei`,
  sellBlockNone: "nichts steuerfrei",
  sellNotYet: "noch nicht steuerfrei",
  sellPriceNow: (price: string) => `jetzt ${price}`,
  sellNextStep: "Als Nächstes steuerfrei",
  sellGainStep: "Noch nicht realisierter Gewinn",
  sellNote:
    "Ein Kauf zählt hier, sobald er mehr als ein Jahr gehalten ist. Verkauft ihr, zählt je Konto der älteste Kauf zuerst.",
  sellViewLabel: "Ansicht",
  sellByDay: "Nach Tag",
  sellByCoin: "Nach Coin",
  sellDayTaxFreeToday: "Heute steuerfrei",
  sellDayUnknownOrigin: "Herkunft offen",
  sellDayCoins: (n: number) => (n === 1 ? "1 Coin" : `${n} Coins`),
  sellDayReady: (amount: string) => `${amount} bereit`,
  sellMergedLots: (n: number) => (n === 1 ? "1 Kauf" : `${n} Käufe`),

  // the goal price per purchase (phase 10 §7.26 (a), mockup 33i frames 9, 9b, 9c)
  sellReadyLine: "bereit zum Verkauf",
  sellReadyNone: "Noch nichts bereit",
  sellBlockReady: (units: string) => `${units} bereit`,
  sellBlockNothing: "nichts bereit",
  sellRate: (rate: string) => `bei ${rate} im Jahr`,
  stateReady: "bereit",
  statePriceLow: "Kurs zu tief",
  stateNotTaxFree: "noch nicht steuerfrei",
  stateNoCost: "Kaufpreis fehlt",
  stateNoPrice: "Kurs fehlt",
  sellFrom: (goal: string, now: string) => `ab ${goal} · jetzt ${now}`,
  sellHow: "So rechnen wir",
  sellHowStep1: "Was euer Ziel von Krypto braucht",
  sellAllCoins: "Alle Coins",
  sellUncounted: "Käufe ohne Kaufpreis",
  sellToday: "Krypto heute",
  sellLead: "Vorsprung eures Ziels, auf heute gerechnet",
  sellNeed: "Ziel braucht heute",
  sellLeadNote: (lead: string, month: string, rate: string) =>
    `Euer Plan liegt im ${month} um ${lead} über dem Ziel; mit ${rate} im Jahr auf heute zurückgerechnet. Um so viel darf Krypto heute kleiner sein.`,
  sellHowStep2: "Je Coin, nach dem eingezahlten Geld",
  sellPaidIn: (eur: string) => `${eur} eingezahlt`,
  sellHowStep3: (coin: string, day: string) =>
    `Ab Kurs je Kauf, am Beispiel ${coin}, Kauf vom ${day}`,
  sellNeedOf: (coin: string) => `Ziel braucht von ${coin}`,
  sellShare: "Anteil dieses Kaufs",
  sellShareOf: (part: string, whole: string) => `${part} von ${whole}`,
  sellNeedLot: "Ziel braucht von diesem Kauf",
  sellNeedShort: "Ziel braucht",
  sellUnits: "Menge",
  sellFromPrice: "Ab Kurs",
  sellReadyRule: "Bereit: steuerfrei und der Kurs mindestens beim „ab“.",
  sellTaxFreeRule: "Steuerfrei: ein Jahr nach dem Kauf, auf den Tag.",
  sellPlain:
    "Eine Rechnung aus eurem eigenen Ziel, keine Empfehlung: Was das Ziel heute noch von Krypto braucht, teilen wir nach dem eingezahlten Geld auf die Coins und je Coin auf seine Käufe auf; „ab“ ist dieser Teil ÷ die Menge des Kaufs.",
  sellNoGoal:
    "Ohne Ziel gibt es keinen Ab-Kurs. Ein Ziel legt ihr unter Haushalt › Ziel fest.",
  sellNotTracked:
    "Den Ab-Kurs rechnen wir aus dem Plan, dem ihr folgt. Übernehmt unter Haushalt › Ziel einen Plan, dann steht er hier.",
  sellPlanCheck:
    "Euer Plan hat sich bewegt. Unter Haushalt › Ziel „Plan prüfen“, dann steht hier wieder der Ab-Kurs.",
  sellReserveGoal:
    "Euer Ziel zählt die Rücklage, nicht Krypto: darum kein Ab-Kurs.",
  sellNoWalk: "Euer Plan reicht nicht bis zum Zielmonat: darum kein Ab-Kurs.",
  // §7.29 (a), D390: the plan has no lead at the goal's month
  sellNoLead:
    "Kein Vorsprung: euer Plan braucht alles, Krypto eingeschlossen, um das Ziel zu erreichen. Darum ist nichts bereit zum Verkauf, bis der Plan wieder über dem Ziel liegt.",
  sellNoLeadLine: "Kein Vorsprung: euer Plan braucht alles",
  sellToGoal: "Zum Ziel",
  // §7.29 (e), D394: a wallet's „Gewinn seit Kauf“ (frames 7, 7b)
  accountGainNote:
    "Coins, die von der Börse kamen, zählen mit dem Preis, den ihr dort bezahlt habt.",
  accountGainExcluded: (n: number) =>
    n === 1
      ? "Ohne 1 Coin ohne Kurs oder Kaufpreis."
      : `Ohne ${n} Coins ohne Kurs oder Kaufpreis.`,
  // §7.33 (D420–D427, mockup 33i v19 frames 14–20): the average purchase price, its chip and
  // „Nachkaufen senkt den Schnitt“
  avgChip: (percent: string) => `${percent} unter eurem Schnitt`,
  avgChipShort: (coin: string, percent: string) => `${coin} · ${percent} unter Schnitt`,
  avgShort: (average: string) => `Ø ${average}`,
  avgStep: "Ø Kaufpreis",
  avgUnits: "Menge, die ihr noch haltet",
  avgBelow: (price: string, percent: string) =>
    `Der Kurs heute, ${price}, liegt ${percent} unter diesem Schnitt.`,
  avgAbove: (price: string, percent: string) =>
    `Der Kurs heute, ${price}, liegt ${percent} über diesem Schnitt.`,
  avgAt: (price: string) => `Der Kurs heute, ${price}, liegt auf diesem Schnitt.`,
  avgHeld:
    "Es zählen nur Coins, die ihr noch haltet; was verkauft ist, ist nicht mehr dabei.",
  avgAllCoins:
    "Ø ist der Schnitt, den ihr je Coin bezahlt habt, für die Coins, die ihr noch haltet.",
  avgChipRule: "Der Chip erscheint, sobald der Kurs mehr als 10 % darunter liegt.",
  rebuyTitle: "Nachkaufen senkt den Schnitt",
  // §7.47 4 (D637): the sell plan's read failed
  sellUnavailable: "Verkaufsplan gerade nicht verfügbar",
  sellReload: "Erneut laden",
  rebuyCardRows: "1 bis 6 Monate Krypto-Sparen",
  rebuyCardNone: "Was ein Kauf am Schnitt ändert",
  rebuyEyebrow: (coin: string) => `Anlagen · ${coin}`,
  rebuyPriceToday: (price: string) => `Kurs heute ${price}`,
  rebuyStep1: "Was ein Kauf am Schnitt ändert",
  rebuyRow: (months: number, amount: string) =>
    months === 1
      ? `1 Monat Krypto-Sparen (${amount})`
      : `${months} Monate Krypto-Sparen (${amount})`,
  rebuyRowSub: (bought: string, price: string) => `+${bought} zum Kurs von ${price}`,
  rebuyPlanMoney: (monthly: string, coin: string) =>
    `Das ist das Geld, das euer Plan jeden Monat für Krypto vorsieht (${monthly}). Kauft ihr ${coin} damit, verschiebt sich euer Ziel nicht.`,
  rebuyNoPlan: "Ihr habt noch keinen Plan übernommen.",
  rebuyReserveFirst: "Euer Plan füllt zuerst die Reserve; Krypto-Sparen kommt danach.",
  rebuyNoCrypto: "Euer Plan sieht kein Krypto-Sparen vor.",
  rebuyThumb: (held: string, price: string, amount: string) =>
    `Faustregel: Um die halbe Lücke zwischen eurem Schnitt und dem Kurs zu schließen, kauft ihr so viele Coins, wie ihr schon habt. Das sind ${held}, zum Kurs von ${price} also ${amount}.`,
  rebuyNever: "Ganz schließt sich die Lücke nie; der Schnitt nähert sich dem Kurs nur an.",
  rebuyNoAdvice: "Nur gerechnet, kein Rat zu kaufen.",
  rebuyHowRow: (months: number, amount: string) =>
    months === 1
      ? `So rechnen wir, am Beispiel 1 Monat (${amount})`
      : `So rechnen wir, am Beispiel ${months} Monate (${amount})`,
  rebuyHowThumb: (amount: string) => `So rechnen wir, am Beispiel der Faustregel (${amount})`,
  rebuySoFar: "Bisher gekauft für",
  rebuyNew: "Neuer Kauf",
  rebuyPaid: "Zusammen bezahlt",
  rebuyAfter: (held: string, bought: string) => `Menge danach (${held} + ${bought})`,
  rebuyNewAverage: "Neuer Ø Kaufpreis",
  rebuyGood: (n: number) => `Gut zu wissen · ${n} Hinweise`,
  rebuyHintTitle: "Ein Hinweis, keine Empfehlung",
  rebuyHint:
    "Ein niedrigerer Schnitt heißt nicht, dass sich der Coin erholt. Fällt der Kurs weiter, steckt mehr von eurem Geld in einem Coin, der verliert.",
  rebuyTaxTitle: "Steuer",
  rebuyTax:
    "Was ihr jetzt kauft, startet seine eigene Einjahresfrist. Beim Verkauf zählt der älteste Kauf zuerst; ein niedrigerer Schnitt senkt den steuerpflichtigen Gewinn also nicht.",
  rebuyOnlyTitle: "Nur bei Krypto",
  rebuyOnly:
    "ETFs in verwalteten Portfolios kauft ihr nicht von Hand; dort gibt es diese Tabelle nicht.",
};

type Messages = typeof de;

const en: Messages = {
  eyebrow: "Investments · Crypto",
  back: "Crypto",
  title: "Crypto",
  perfTitle: "Performance · Crypto",
  perfPanelTitle: "Performance",
  perfNote:
    "Every payment counts from its day. Moving coins between exchange and wallet is not a payment in.",
  noCoinsTitle: "No coins yet",
  noCoinsLine: "Add a wallet by its address or upload your exchange's export.",
  addWallet: "Add wallet",
  uploadExport: "Upload exchange export",
  uploadExportLine: "the exchange is created from it",

  coinsCount: (n) => (n === 1 ? "1 coin" : `${n} coins`),
  coinPriceMissing: (n) =>
    n === 1 ? "1 coin: price missing" : `${n} coins: price missing`,
  waitingCount: (n) =>
    n === 1 ? "1 receipt waiting" : `${n} receipts waiting`,
  allCoinsTitle: "All coins",
  allCoinsLine: (n) =>
    n === 1 ? "1 coin across all accounts" : `${n} coins across all accounts`,
  gainOpenChip: "Gain open",
  gainChip: (amount) => `${amount} since start`,
  ratioChip: (rate) => `${rate} a year`,

  taxFreeCardLine: "tax-free to sell",
  taxFreeCardExcluded: (n) =>
    n === 1
      ? "without 1 purchase with no price"
      : `without ${n} purchases with no price`,
  nextCardNone: "everything tax-free",
  unrealisedLine: "value minus cost",

  mainStep1: "What is in the crypto",
  mainStep2: "Where the prices come from",
  priceMorning: "Every morning",
  priceMorningLine: "the previous day's close",
  priceNow: "Update now",
  priceNowLine: "the price of right now, for today only",
  mainNote: "Tax and the month-end always use the morning's price.",
  accountStep1: (exchange) =>
    exchange ? "What is on the exchange" : "What is in the wallet",
  waitingStep: "Waiting for you",
  checkStep: "Check against the blockchain",
  checkAgrees: "agrees",
  checkDiffers: "differs",
  checkNote:
    "The app only knows the public addresses; it cannot send anything.",
  ownersStep: "Owners",
  allMovements: (label) => `All transactions of ${label}`,
  allMovementsWhere: (label) => `Accounts › ${label}`,
  allCoinsStep: "All coins",
  allCoinsNote: "Each coin opens its panel, as from the wallet.",
  coinStep1: "What it is worth",
  coinStep2: "Gain since purchase",
  coinStep3: "What is still held",
  coinAmount: "Amount",
  coinPriceAt: (when) => `Price ${when}`,
  coinBoughtFor: "Bought for",
  coinGain: "Gain",
  coinValueToday: "Value today",
  coinWhyNoPrice: "Why the price is missing",
  coinNoSource: "No price source knows this coin.",
  coinTypePrice: "Type a price yourself",
  coinTypePriceWhere: "Investments › Overview",
  coinWarning:
    "Strangers often send worthless tokens to wallets so you open their page. Do not open links a token names.",
  taxFreeStep1: "Tax-free today",
  taxFreeStep2: "Tax-free next",
  taxFreeNote:
    "A sale is tax-free when the purchase is more than a year old. If you sell, the oldest purchase counts first.",
  nextOn: (day) => `on ${day}`,
  nextStep: "The next step",
  allLots: (n) => `All ${n} purchases ▾`,
  allCoinsMore: (n) => `All ${n} coins ▾`,
  less: "Less ▴",

  refreshing: "Reading",
  paidTitle: "Paid in",
  cashNote: (amount) => `The exchange counts its euros too: ${amount}.`,
  statementStep: "Holdings statement",
  statementRow: "Holdings statement 31 Dec",
  statementRowLine: "PDF and CSV per account, for tax",

  noCostTitle: (n) =>
    n === 1
      ? "Receipt without a purchase price"
      : `${n} receipts without a purchase price`,
  noCostLine: (units, day) => `${units} on ${day}`,
  enterCost: "Enter",
  gainWaitingShort: "Gain waits for review",

  allCoinsWhere:
    "A coin held on the wallet and the exchange is listed once with both amounts together; its panel shows both.",
  restStep: "And the rest",
  cashRow: "Euros on the exchange",
  whereStep: "Where it is held",

  coinStep3Ratio: "Gain in percent",
  coinSinceBought: "Since purchase",
  ratioSinceBought: (rate) => `${rate} since purchase`,
  coinStepWhen: "When tax-free",
  taxFreeExample: (bought, free) =>
    `A sale is tax-free when the purchase is more than a year old: bought on ${bought}, tax-free from ${free}.`,
  oldestFirst: (account) =>
    `If you sell, the oldest purchase in ${account} counts first.`,
  movementsOf: (coin) => `All movements of ${coin}`,
  freeFromShort: (day) => `from ${day}`,

  noPriceTitle: (coin) => `${coin} · price missing`,
  noPriceRow: "No price source knows this token",
  noPriceWhere: (chain, since, account) =>
    [
      chain ? `on ${chain}` : null,
      since ? `in ${account} since ${since}` : `in ${account}`,
    ]
      .filter(Boolean)
      .join(" · "),
  boughtStep: "Did you buy it?",
  priceLabel: (day) => `Price per token on ${day}`,
  priceSource: "Choose a price source",
  hideTitle: "Never bought, hide it",
  hideLine: "an advertising token, does not count",
  hiding: "Hiding …",
  heldStep: "What is held",

  waitingOn: (n, coin) =>
    n === 1 ? `1 receipt on ${coin}` : `${n} receipts on ${coin}`,
  waitingCheck: "review",
  addressRow: (chain) => `${chain} address`,
  readAt: (when) => `read ${when}`,
  waitingDays: (days) =>
    days.length >= 3 ? `since ${days[0]}` : days.join(" and "),
  waitingSameMonth: (day, last) => `${day} and ${last}`,
  notReadYet: "not read yet",
  coinsRow: "Coins",
  checkExchange: "Check against the balance",

  sellTitle: "Selling plan",
  sellLine: "sellable tax-free today",
  sellNone: "Nothing tax-free yet",
  sellRowSub: (units, n) =>
    `${units} · ${n === 1 ? "1 purchase" : `${n} purchases`}`,
  sellBlockFree: (units) => `${units} tax-free`,
  sellBlockNone: "nothing tax-free",
  sellNotYet: "not tax-free yet",
  sellPriceNow: (price) => `now ${price}`,
  sellNextStep: "Tax-free next",
  sellGainStep: "Gain not yet realised",
  sellNote:
    "A purchase counts here once it has been held for more than a year. If you sell, the oldest purchase on each account counts first.",
  sellViewLabel: "View",
  sellByDay: "By date",
  sellByCoin: "By coin",
  sellDayTaxFreeToday: "Tax-free today",
  sellDayUnknownOrigin: "Origin unknown",
  sellDayCoins: (n) => (n === 1 ? "1 coin" : `${n} coins`),
  sellDayReady: (amount) => `${amount} ready`,
  sellMergedLots: (n) => (n === 1 ? "1 purchase" : `${n} purchases`),

  sellReadyLine: "ready to sell",
  sellReadyNone: "Nothing ready yet",
  sellBlockReady: (units) => `${units} ready`,
  sellBlockNothing: "nothing ready",
  sellRate: (rate) => `at ${rate} a year`,
  stateReady: "ready",
  statePriceLow: "price too low",
  stateNotTaxFree: "not tax-free yet",
  stateNoCost: "purchase price missing",
  stateNoPrice: "price missing",
  sellFrom: (goal, now) => `from ${goal} · now ${now}`,
  sellHow: "How we calculate",
  sellHowStep1: "What your goal needs from crypto",
  sellAllCoins: "All coins",
  sellUncounted: "Purchases without a purchase price",
  sellToday: "Crypto today",
  sellLead: "Your goal's lead, counted back to today",
  sellNeed: "The goal needs today",
  sellLeadNote: (lead, month, rate) =>
    `Your plan is ${lead} above the goal in ${month}; counted back to today at ${rate} a year. Crypto may be smaller today by that much.`,
  sellHowStep2: "Per coin, by the money paid in",
  sellPaidIn: (eur) => `${eur} paid in`,
  sellHowStep3: (coin, day) =>
    `Price per purchase, for example ${coin}, bought on ${day}`,
  sellNeedOf: (coin) => `The goal needs from ${coin}`,
  sellShare: "This purchase's share",
  sellShareOf: (part, whole) => `${part} of ${whole}`,
  sellNeedLot: "The goal needs from this purchase",
  sellNeedShort: "The goal needs",
  sellUnits: "Amount",
  sellFromPrice: "From price",
  sellReadyRule:
    "Ready: tax-free and the price at least the “from” price.",
  sellTaxFreeRule: "Tax-free: one year after the purchase, to the day.",
  sellPlain:
    "A calculation from your own goal, not advice: what the goal still needs from crypto today is shared between the coins by the money paid in, and per coin between its purchases; “from” is that share ÷ the purchase's amount.",
  sellNoGoal:
    "Without a goal there is no “from” price. You set a goal under Household › Goal.",
  sellNotTracked:
    "We calculate the “from” price from the plan you follow. Adopt a plan under Household › Goal and it shows here.",
  sellPlanCheck:
    "Your plan has moved. Under Household › Goal, “Check plan”; then the “from” price shows here again.",
  sellReserveGoal:
    "Your goal counts the reserve, not crypto: so no “from” price.",
  sellNoWalk:
    "Your plan does not reach the goal's month: so no “from” price.",
  sellNoLead:
    "No lead: your plan needs everything, crypto included, to reach the goal. So nothing is ready to sell until the plan is above the goal again.",
  sellNoLeadLine: "No lead: your plan needs everything",
  sellToGoal: "To the goal",
  accountGainNote:
    "Coins that came from the exchange count at the price you paid there.",
  accountGainExcluded: (n: number) =>
    n === 1
      ? "Without 1 coin lacking a price or a purchase price."
      : `Without ${n} coins lacking a price or a purchase price.`,
  // §7.33 (D420–D427, mockup 33i v19 frames 14–20)
  avgChip: (percent) => `${percent} below your average`,
  avgChipShort: (coin, percent) => `${coin} · ${percent} below average`,
  avgShort: (average) => `avg ${average}`,
  avgStep: "Average purchase price",
  avgUnits: "Amount you still hold",
  avgBelow: (price, percent) => `Today's price, ${price}, is ${percent} below this average.`,
  avgAbove: (price, percent) => `Today's price, ${price}, is ${percent} above this average.`,
  avgAt: (price) => `Today's price, ${price}, is at this average.`,
  avgHeld: "Only coins you still hold count; what was sold is no longer in it.",
  avgAllCoins: "avg is the average you paid per coin, for the coins you still hold.",
  avgChipRule: "The chip appears once the price is more than 10% below it.",
  rebuyTitle: "Buying more lowers the average",
  sellUnavailable: "Sell plan not available right now",
  sellReload: "Reload",
  rebuyCardRows: "1 to 6 months of crypto saving",
  rebuyCardNone: "What a purchase does to the average",
  rebuyEyebrow: (coin) => `Investments · ${coin}`,
  rebuyPriceToday: (price) => `Price today ${price}`,
  rebuyStep1: "What a purchase does to the average",
  rebuyRow: (months, amount) =>
    months === 1
      ? `1 month of crypto saving (${amount})`
      : `${months} months of crypto saving (${amount})`,
  rebuyRowSub: (bought, price) => `+${bought} at a price of ${price}`,
  rebuyPlanMoney: (monthly, coin) =>
    `This is the money your plan puts into crypto each month (${monthly}). Buying ${coin} with it does not move your goal.`,
  rebuyNoPlan: "You have not adopted a plan yet.",
  rebuyReserveFirst: "Your plan fills the reserve first; crypto saving comes after.",
  rebuyNoCrypto: "Your plan includes no crypto saving.",
  rebuyThumb: (held, price, amount) =>
    `Rule of thumb: to close half the gap between your average and the price, buy as many coins as you already hold. That is ${held}, at a price of ${price} so ${amount}.`,
  rebuyNever: "The gap never closes fully; the average only approaches the price.",
  rebuyNoAdvice: "Just arithmetic, no advice to buy.",
  rebuyHowRow: (months, amount) =>
    months === 1
      ? `How we calculate, for 1 month (${amount})`
      : `How we calculate, for ${months} months (${amount})`,
  rebuyHowThumb: (amount) => `How we calculate, for the rule of thumb (${amount})`,
  rebuySoFar: "Bought so far for",
  rebuyNew: "New purchase",
  rebuyPaid: "Paid in total",
  rebuyAfter: (held, bought) => `Amount after (${held} + ${bought})`,
  rebuyNewAverage: "New average purchase price",
  rebuyGood: (n) => `Good to know · ${n} notes`,
  rebuyHintTitle: "A hint, not a recommendation",
  rebuyHint:
    "A lower average does not mean the coin will recover. If the price keeps falling, more of your money sits in a coin that loses.",
  rebuyTaxTitle: "Tax",
  rebuyTax:
    "What you buy now starts its own one-year period. When you sell, the oldest purchase counts first, so a lower average does not lower the taxable gain.",
  rebuyOnlyTitle: "Crypto only",
  rebuyOnly:
    "ETFs in managed portfolios are not bought by hand; there is no such table there.",
};

export const cryptoText = defineMessages({ de, en });
