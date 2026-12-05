// The December checklist on Übersicht's „Jetzt dran“ (docs/phases/phase-3.md D329): what only
// counts for the tax year if it happens by 31 December. German first, English beside it
// (glossary.md); tax words and the paragraphs stay German in both. The server sends facts only
// (GET /tax/year-end); every sentence is here. Information, never advice: each text states the
// fact and its effect, the household decides.
import { defineMessages } from "./core";

export const yearEndText = defineMessages({
  de: {
    billTitle: (amount: string) => `Rechnung über ${amount}: keine Zahlung gefunden`,
    billText: (who: string, issued: string, year: number) =>
      `${who ? `Zur Rechnung von ${who}` : "Zu dieser Rechnung"} vom ${issued} findet das Hausbuch keine Zahlung. Kosten der Vermietung zählen im Jahr, in dem die Bank sie bucht ` +
      `(§ 11 Abs. 2 EStG): bis 31.12.${year} gebucht, zählt sie für ${year}, später für ${year + 1}. ` +
      "Ist sie schon bezahlt, die Zahlung in Zu prüfen zuordnen. Bezahlt von einem Konto, das das Hausbuch nicht kennt: " +
      "auf der Rechnung im Vorschlag „Von einem anderen Konto bezahlt“ mit „Übernehmen“ speichern.",
    openBill: "Rechnung öffnen",
    openInbox: "Zu prüfen öffnen",
    lotTitle: (coin: string, free: string) => `${coin}: steuerfrei verkaufbar ab ${free}`,
    lotContext: (units: string, value: string | null) => (value ? `${units} · heute ${value}` : units),
    lotText: (units: string, bought: string, free: string) =>
      `${units}, gekauft am ${bought}, sind ab ${free} länger als ein Jahr gehalten. Ein Verkauf vorher zählt als privates ` +
      "Veräußerungsgeschäft (§ 23 Abs. 1 S. 1 Nr. 2 EStG) im Jahr des Verkaufs; ab diesem Tag ist er steuerfrei. " +
      "Das ist ein Hinweis, keine Empfehlung: ob und wann verkauft wird, entscheidet ihr.",
    openCrypto: "Krypto öffnen",
  },
  en: {
    billTitle: (amount: string) => `Invoice for ${amount}: no payment found`,
    billText: (who: string, issued: string, year: number) =>
      `Hausbuch finds no payment for ${who ? `the invoice from ${who}` : "this invoice"} of ${issued}. Rental costs count in the year the bank books them ` +
      `(§ 11 Abs. 2 EStG): booked by 31 Dec ${year}, it counts for ${year}, later for ${year + 1}. ` +
      "If it is already paid, match the payment in To review. Paid from an account Hausbuch does not know: " +
      "on the invoice, save “Paid from another account” („Von einem anderen Konto bezahlt“) in the proposal with “Apply” („Übernehmen“).",
    openBill: "Open invoice",
    openInbox: "Open To review",
    lotTitle: (coin: string, free: string) => `${coin}: tax-free to sell from ${free}`,
    lotContext: (units: string, value: string | null) => (value ? `${units} · today ${value}` : units),
    lotText: (units: string, bought: string, free: string) =>
      `${units}, bought on ${bought}, have been held for more than a year from ${free}. A sale before then counts as a private ` +
      "sale (privates Veräußerungsgeschäft, § 23 Abs. 1 S. 1 Nr. 2 EStG) in the year of the sale; from that day it is tax-free. " +
      "This is information, not a recommendation: whether and when to sell is your decision.",
    openCrypto: "Open Crypto",
  },
});
