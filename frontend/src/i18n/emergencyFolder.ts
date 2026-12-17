// Einstellungen › Notfallordner: German is the source and default; English alongside it.
import { defineMessages } from "./core";

export const emergencyFolder = defineMessages({
  de: {
    group: "Vorsorge",
    title: "Notfallordner",
    rowHint: "Konten, Wallets, Immobilien & Kontakte als PDF",
    ready: "Bereit",
    rowState: (accounts: number, properties: number): string => {
      const parts: string[] = [];
      if (accounts > 0) parts.push(accounts === 1 ? "1 Konto" : `${accounts} Konten`);
      if (properties > 0) parts.push(properties === 1 ? "1 Immobilie" : `${properties} Immobilien`);
      return parts.length > 0 ? parts.join(" · ") : "Bereit";
    },
    eyebrow: "Einstellungen · Vorsorge",
    subtitle: "Aktuelle Übersicht als PDF für den Notfall",
    noSecretsChip: "Ohne PINs & Seeds",
    bankAccountsChip: (n: number) => (n === 1 ? "1 Bankkonto" : `${n} Bankkonten`),
    depotsChip: (n: number) => (n === 1 ? "1 Depot" : `${n} Depots`),
    cryptoAccountsChip: (n: number) => (n === 1 ? "1 Krypto-Konto" : `${n} Krypto-Konten`),
    propertiesChip: (n: number) => (n === 1 ? "1 Immobilie" : `${n} Immobilien`),
    loansChip: (n: number) => (n === 1 ? "1 Darlehen" : `${n} Darlehen`),
    contractsChip: (n: number) => (n === 1 ? "1 Vertrag" : `${n} Verträge`),
    emptyNote: "Noch keine Konten, Immobilien oder Verträge erfasst. Notizen werden trotzdem ins PDF übernommen.",
    contactsLabel: "Notfallkontakte (optional)",
    contactsPlaceholder: "z. B. Steuerberater, Hausverwaltung, Bankansprechpartner, Vertrauensperson …",
    notesLabel: "Ablageorte & Hinweise (keine Passwörter, PINs oder Seeds)",
    notesPlaceholder: "z. B. Wo Verträge abgeheftet sind, wo der Tresorschlüssel liegt oder wo Seed-Backups verwahrt werden …",
    downloadPdf: "PDF herunterladen",
    downloading: "PDF wird erstellt …",
    save: "Speichern",
    saving: "Wird gespeichert …",
    saved: "Gespeichert",
    maxCharsError: (max: number) => `Maximal ${max} Zeichen.`,
    footerNote: (date: string) => `Gekürzte IBANs & Wallet-Adressen · Stand: ${date}`,
  },
  en: {
    group: "Preparedness",
    title: "Emergency folder",
    rowHint: "Accounts, wallets, properties & contacts as PDF",
    ready: "Ready",
    rowState: (accounts, properties) => {
      const parts: string[] = [];
      if (accounts > 0) parts.push(accounts === 1 ? "1 account" : `${accounts} accounts`);
      if (properties > 0) parts.push(properties === 1 ? "1 property" : `${properties} properties`);
      return parts.length > 0 ? parts.join(" · ") : "Ready";
    },
    eyebrow: "Settings · Preparedness",
    subtitle: "Current overview as a PDF for emergencies",
    noSecretsChip: "No PINs or seeds",
    bankAccountsChip: (n) => (n === 1 ? "1 bank account" : `${n} bank accounts`),
    depotsChip: (n) => (n === 1 ? "1 depot" : `${n} depots`),
    cryptoAccountsChip: (n) => (n === 1 ? "1 crypto account" : `${n} crypto accounts`),
    propertiesChip: (n) => (n === 1 ? "1 property" : `${n} properties`),
    loansChip: (n) => (n === 1 ? "1 loan" : `${n} loans`),
    contractsChip: (n) => (n === 1 ? "1 contract" : `${n} contracts`),
    emptyNote: "No accounts, properties or contracts recorded yet. Notes are still included in the PDF.",
    contactsLabel: "Emergency contacts (optional)",
    contactsPlaceholder: "e.g. tax advisor, property manager, bank contact, trusted person …",
    notesLabel: "Storage locations & notes (no passwords, PINs or seeds)",
    notesPlaceholder: "e.g. where contracts are filed, where the safe key is kept or where seed backups are stored …",
    downloadPdf: "Download PDF",
    downloading: "Preparing PDF …",
    save: "Save",
    saving: "Saving …",
    saved: "Saved",
    maxCharsError: (max) => `At most ${max} characters.`,
    footerNote: (date) => `Masked IBANs & wallet addresses · As of: ${date}`,
  },
});
