// Einstellungen' panels (phase 10 step 4c, redesigned as mockup 35f, §7.40): the passkeys and
// members, the AI switches, the reminder email switch, the inbox address, the bank connections
// and the access keys. The rows and the cards of the first page are in settings.ts. „Hinweis-
// Modus“ is gone from the screen (D556).
import { defineMessages } from "./core";

export const settingsForms = defineMessages({
  de: {
    // shared by the panels
    on: "Eingeschaltet",
    off: "Ausgeschaltet",
    copied: "Kopiert.",
    saving: "Speichert …",
    eyebrowSignIn: "Einstellungen · Anmeldung",
    eyebrowMembers: "Einstellungen · Mitglieder",
    eyebrowAi: "Einstellungen · KI",
    eyebrowMail: "Einstellungen · E-Mail",
    eyebrowBanks: "Einstellungen · Bankverbindungen",
    eyebrowSecrets: "Einstellungen · Zugangsschlüssel",
    eyebrowKey: (group: string) => `Zugangsschlüssel · ${group}`,
    eyebrowSettings: "Einstellungen",

    // passkeys and members
    passkeys: "Passkeys",
    yourPasskeys: "Eure Passkeys",
    name: "Name",
    thisSession: "diese Sitzung",
    passkeyMeta: (created: string, synced: boolean, lastUsed: string) =>
      `Angelegt ${created} · ${synced ? "synchronisiert" : "nicht synchronisiert"} · zuletzt benutzt ${lastUsed}`,
    rename: "Umbenennen",
    removing: "Entfernt …",
    remove: "Entfernen",
    lastPasskey: "Der letzte Passkey kann nicht entfernt werden.",
    lastPasskeyHint:
      "Der letzte Passkey kann nicht entfernt werden. Am besten legt ihr einen zweiten auf einem anderen Gerät an.",
    removeCurrent: (label: string) => `Passkey „${label}“ entfernen? Damit endet auch diese Sitzung.`,
    removeOther: (label: string) => `Passkey „${label}“ entfernen? Sitzungen, die damit angemeldet wurden, enden.`,
    members: "Mitglieder",
    addPasskey: "Passkey hinzufügen",
    waitingForPasskey: "Warte auf Passkey …",
    newName: "Neuer Name",
    you: " (du)",
    memberLine: (email: string) => `${email} · Passkey eingerichtet`,
    openInvites: "Offene Einladungen",
    invitedLine: (invited: string, until: string) => `Eingeladen ${invited} · Link gültig bis ${until}`,
    revoke: "Zurückziehen",
    revokeQuestion: (name: string) => `Einladung für ${name} zurückziehen? Der Link funktioniert dann nicht mehr.`,
    inviteMember: "Mitglied einladen",
    emailLogin: "E-Mail (Anmeldename)",
    inviteHint: "Es wird keine E-Mail verschickt: der Einladungslink erscheint hier, einmalig, zum Weitergeben.",
    inviting: "Lädt ein …",
    invite: "Einladen",
    invitation: "Einladung",
    linkReady: "Link bereit",
    forPerson: (name: string) => `für ${name}`,
    validUntil: (date: string) => `gültig bis ${date}`,
    shownOnce: "Er wird nur jetzt angezeigt und funktioniert einmal.",
    inviteLinkTitle: "Einladungslink",
    inviteLinkHint: (name: string) =>
      `Gebt den Link weiter, zum Beispiel per Nachricht; mit ihm legt ${name} den ersten Passkey an.`,
    copyFailedTitle: "Falls das Kopieren nicht geht",
    copyLink: "Link kopieren",
    hide: "Ausblenden",
    copyLinkFailed: "Kopieren nicht möglich; bitte den Link markieren.",

    // the AI switches
    // Phase 10 §7.59 1 (D666): the one provider the workspace's AI calls go to.
    provider: "Anbieter",
    providerAnthropic: "Claude",
    providerGemini: "Gemini über Google Cloud",
    providerText: "Gemini wird in der EU verarbeitet und aus dem Google-Cloud-Guthaben bezahlt. Es gilt immer nur ein Anbieter.",
    tenantDocuments: "Mieterdokumente von der KI lesen lassen",
    // §7.59 (Luis, 13 Dec 2026): the consent stays when the provider changes; the text names the chosen one.
    tenantDocumentsText: (gemini: boolean) =>
      "Mietverträge, Übergabeprotokolle, Kautionsnachweise und Briefe von Mietern enthalten personenbezogene Daten. " +
      (gemini
        ? "Eingeschaltet, werden sie zum Auslesen an Google (Gemini über Google Cloud, Vertex AI) gesendet und in der EU verarbeitet " +
          "(Google-Cloud-Bedingungen zur Datenverarbeitung; kein Training). " +
          "Nur einschalten, wenn eure Datenschutzhinweise an die Mieter Google nennen. "
        : "Eingeschaltet, werden sie zum Auslesen an Anthropic (Claude API) gesendet und in den USA verarbeitet " +
          "(Auftragsverarbeitungsvertrag mit EU-Standardvertragsklauseln; kein Training, Löschung binnen 30 Tagen). " +
          "Nur einschalten, wenn eure Datenschutzhinweise an die Mieter Anthropic nennen. ") +
      "Jederzeit wieder ausschaltbar; gelesene Dokumente bleiben gelesen.",
    autoAccept: "KI-Zuordnungen automatisch bestätigen",
    autoAcceptText:
      "Ist die KI sich sicher, wird ein Umsatz ohne Rückfrage gebucht. Miete, Nebenkosten-Vorauszahlung, Darlehensraten, " +
      "Hausgeld, Überweisungen zwischen eigenen Konten und aufgeteilte Beträge legt sie trotzdem immer zur Prüfung vor. " +
      "Empfohlen erst ab dem zweiten importierten Monat.",
    privateAccounts: "Private Konten mit KI zuordnen",
    privateAccountsText: (gemini: boolean) =>
      "Die KI schlägt für Umsätze privater Konten eine Haushaltskategorie vor, wenn keine Regel sie erklärt. " +
      "Gesendet werden nur Name der Gegenseite, Verwendungszweck, Betrag, Datum, die letzten vier Stellen der IBAN und die " +
      (gemini ? "Kontoart; verarbeitet bei Google in der EU." : "Kontoart; verarbeitet bei Anthropic in den USA.") +
      " Wer es einschaltet, stimmt für den Haushalt zu; ein anderes Mitglied " +
      "kann seine Zustimmung dazusetzen. Ausgeschaltet kommen solche Umsätze mit allen Haushaltskategorien zur Auswahl " +
      "unter „Zu prüfen“.",
    privateActive: "Eingeschaltet: die KI ordnet private Umsätze zu.",
    privateNoConsent: "Eingeschaltet, aber noch ohne Zustimmung. Bitte einmal aus- und wieder einschalten.",
    youFormal: " (du)",
    consented: "hat zugestimmt",
    consentMissing: "Zustimmung fehlt",
    iConsent: "Ich stimme zu",

    // reminders
    reminders: "Erinnerungen per E-Mail",
    remindersText:
      "Steht ein Termin an, zum Beispiel eine Grundsteuer-Rate, eine fehlende Miete oder die Abgabe der Steuererklärung, " +
      "bekommt jedes Mitglied morgens eine E-Mail mit allen fälligen Terminen, höchstens eine am Tag.",
    remindersContentTitle: "Was in der E-Mail steht",
    remindersContentText:
      "Nur die Art des Termins, das Datum und die Bezeichnung der Wohnung oder Einheit, nie ein Betrag oder der Name eines " +
      "Mieters. Die Einzelheiten stehen auf der Übersicht.",
    remindersLine: "Fristen als tägliche E-Mail, morgens.",
    sendingMissing: "E-Mail-Versand fehlt",
    sendingNotSetUp: "Versand nicht eingerichtet",
    remindersUnavailable:
      "Der E-Mail-Versand ist noch nicht eingerichtet: dafür unter „Zugangsschlüssel“, Bereich E-Mail, den Schlüssel, das " +
      "Projekt und die Absenderadresse von Scaleway Transactional Email eintragen. Bis dahin wird keine E-Mail verschickt; " +
      "die Erinnerungen stehen weiter auf der Übersicht und unter „Zu prüfen“.",
    openSecrets: "Zugangsschlüssel öffnen",
    stateAnShort: "An",
    stateAusShort: "Aus",

    // the inbox
    inboxSetUp: "Eingerichtet",
    inboxOpen: "Offen",
    inboxLabelChip: (label: string) => `Label ${label}`,
    inboxForward: "Weiterleiten genügt.",
    inboxNotSetState: "nicht eingerichtet",
    inboxNotSetLine: "Belege per E-Mail weiterleiten.",
    inboxAddressTitle: "Adresse",
    inboxWhat: "Was passiert",
    inboxNotSetTitle: "Noch nicht eingerichtet",
    inboxNotSet:
      "Der Posteingang per Mail ist noch nicht eingerichtet. Dafür unter „Zugangsschlüssel“, Bereich E-Mail, das " +
      "Gmail-Konto, sein App-Passwort, die Weiterleitungsadresse und das Label eintragen. Danach steht hier die Adresse, " +
      "an die ihr Rechnungen und Kontoauszüge weiterleitet.",
    copyAddress: "Adresse kopieren",
    copyAddressFailed: "Kopieren nicht möglich; bitte die Adresse markieren.",
    inboxNote: (label: string) =>
      `Nur Anhänge werden übernommen; der Text der Mail wird nicht gespeichert. Die App liest nur das Label ${label} und ` +
      "verändert nichts im Postfach. Mieterunterlagen besser direkt hochladen, nicht weiterleiten.",

    // the bank connections
    banksNote: "Der Bankabruf holt täglich am Morgen die neuen Umsätze.",
    banksCount: (n: number) => (n === 1 ? "1 Bank" : `${n} Banken`),
    chipOk: "in Ordnung",
    chipRefused: "abgelehnt",
    chipFailed: "fehlgeschlagen",
    chipRunning: "läuft",
    chipWaiting: "wartet auf Freigabe",
    chipNever: "noch nicht abgerufen",
    accountLabel: (n: number): string => (n === 1 ? "Konto" : "Konten"),
    lastFetch: "Zuletzt abgerufen",
    refusedOn: "Abgelehnt am",
    stateLabel: "Zustand",
    refusedWith: (state: string, reason: string) => `${state} · ${reason}`,
    reasonWord: (reason: string): string =>
      (({
      product_not_registered: "Produkt nicht registriert",
      pin_rejected: "PIN abgelehnt",
      access_locked: "Zugang gesperrt",
      product_missing: "Produkt-ID fehlt",
      pin_missing: "PIN neu eingeben",
      unreachable: "Bank nicht erreichbar",
      approval_missing: "Freigabe fehlt",
      }) as Record<string, string>)[reason] ?? "",
    reasonText: (reason: string): string =>
      (({
      product_not_registered:
        "Die Bank hat den Abruf abgelehnt, weil die FinTS-Produkt-ID bei ihr nicht eingetragen ist. Die Produkt-ID steht unter Zugangsschlüssel.",
      pin_rejected:
        "Die Bank hat die PIN abgelehnt. Nicht einfach erneut abrufen: nach drei falschen PINs sperrt die Bank den Zugang. Die PIN steht beim Konto im Bankabruf.",
      access_locked:
        "Die Bank hat den Zugang gesperrt, meist nach falschen PINs. Einmal selbst im Online-Banking anmelden und die Sperre dort aufheben; erst danach beim Konto erneut abrufen.",
      }) as Record<string, string>)[reason] ?? "",
    toAccountNamed: (name: string) => `Zum Konto ${name}`,

    // the access keys
    groupAi: "KI",
    groupChains: "Blockchains & Kurse",
    groupBank: "Bank",
    groupMail: "E-Mail",
    groupElster: "ELSTER",
    sourceApp: "In der App gespeichert",
    sourceContainer: "Aus der Server-Konfiguration",
    sourceNone: "Nicht gesetzt",
    sourceUnreadable: "Kann nicht gelesen werden",
    notReadable: "Nicht lesbar",
    secretsHowTitle: "So werden Schlüssel gespeichert",
    secretsIntro:
      "Schlüssel und Zugangsdaten für die Dienste, die Hausbuch nutzt. Ein hier eingetragener Wert gilt vor dem Wert aus der " +
      "Server-Konfiguration und wird verschlüsselt gespeichert. Ein Schlüssel wird nach dem Speichern nie wieder angezeigt; " +
      "„Löschen“ nimmt wieder den Wert aus der Server-Konfiguration, falls dort einer steht.",
    unreadableTitle: (n: number) => (n === 1 ? "1 Schlüssel nicht lesbar" : `${n} Schlüssel nicht lesbar`),
    unreadableText: (names: string) => `Der Schlüssel des Servers wurde gewechselt. ${names} neu eintragen.`,
    allKeys: (n: number) => `Alle ${n} Schlüssel`,
    fewerKeys: "Weniger anzeigen",
    deleteSecret: (label: string) =>
      `„${label}“ aus der App löschen? Danach gilt der Wert aus der Server-Konfiguration, falls dort einer steht.`,
    unreadable: "Schlüssel kann nicht gelesen werden, bitte neu eintragen.",
    unreadableShort: "Schlüssel kann nicht gelesen werden",
    change: "Ändern",
    enter: "Eintragen",
    delete: "Löschen",
    enterAgain: "Neu eintragen",
    newValue: "Neuer Wert",
    enterValue: "Wert eintragen",
    sentOnce: "Der Wert geht einmal an den Server, wird verschlüsselt gespeichert und nie wieder angezeigt.",
    orVariable: (variable: string) => `Alternativ als Variable ${variable} in der Server-Konfiguration.`,
  },
  en: {
    on: "On",
    off: "Off",
    copied: "Copied.",
    saving: "Saving …",
    eyebrowSignIn: "Settings · Sign-in",
    eyebrowMembers: "Settings · Members",
    eyebrowAi: "Settings · AI",
    eyebrowMail: "Settings · Email",
    eyebrowBanks: "Settings · Bank connections",
    eyebrowSecrets: "Settings · Access keys",
    eyebrowKey: (group) => `Access keys · ${group}`,
    eyebrowSettings: "Settings",

    passkeys: "Passkeys",
    yourPasskeys: "Your passkeys",
    name: "Name",
    thisSession: "this session",
    passkeyMeta: (created, synced, lastUsed) =>
      `Created ${created} · ${synced ? "synced" : "not synced"} · last used ${lastUsed}`,
    rename: "Rename",
    removing: "Removing …",
    remove: "Remove",
    lastPasskey: "The last passkey cannot be removed.",
    lastPasskeyHint: "The last passkey cannot be removed. Best add a second one on another device.",
    removeCurrent: (label) => `Remove passkey “${label}”? This also ends this session.`,
    removeOther: (label) => `Remove passkey “${label}”? Sessions signed in with it end.`,
    members: "Members",
    addPasskey: "Add a passkey",
    waitingForPasskey: "Waiting for the passkey …",
    newName: "New name",
    you: " (you)",
    memberLine: (email) => `${email} · passkey set up`,
    openInvites: "Open invitations",
    invitedLine: (invited, until) => `Invited ${invited} · link valid until ${until}`,
    revoke: "Withdraw",
    revokeQuestion: (name) => `Withdraw the invitation for ${name}? The link then stops working.`,
    inviteMember: "Invite a member",
    emailLogin: "Email (sign-in name)",
    inviteHint: "No email is sent: the invitation link appears here, once, for you to pass on.",
    inviting: "Inviting …",
    invite: "Invite",
    invitation: "Invitation",
    linkReady: "Link ready",
    forPerson: (name) => `for ${name}`,
    validUntil: (date) => `valid until ${date}`,
    shownOnce: "It is shown only now and works once.",
    inviteLinkTitle: "Invitation link",
    inviteLinkHint: (name) => `Pass the link on, for example in a message; ${name} creates their first passkey with it.`,
    copyFailedTitle: "If copying does not work",
    copyLink: "Copy link",
    hide: "Hide",
    copyLinkFailed: "Copying is not possible; please select the link.",

    provider: "Provider",
    providerAnthropic: "Claude",
    providerGemini: "Gemini via Google Cloud",
    providerText: "Gemini is processed in the EU and paid from the Google Cloud credits. Only one provider is used at a time.",
    tenantDocuments: "Let the AI read tenant documents",
    tenantDocumentsText: (gemini: boolean) =>
      "Leases, handover reports, Kaution (rent deposit) proofs and letters from tenants hold personal data. " +
      (gemini
        ? "Switched on, they are sent to Google (Gemini via Google Cloud, Vertex AI) to be read and processed in the EU " +
          "(Google Cloud data processing terms; no training). " +
          "Only switch it on if your privacy notice to the tenants names Google. "
        : "Switched on, they are sent to Anthropic (Claude API) to be read and processed in the USA " +
          "(data processing agreement with the EU standard contractual clauses; no training, deleted within 30 days). " +
          "Only switch it on if your privacy notice to the tenants names Anthropic. ") +
      "You can switch it off again at any time; documents already read stay read.",
    autoAccept: "Confirm AI categorisations automatically",
    autoAcceptText:
      "When the AI is sure, a transaction is booked without asking. Rent, service charge prepayments, loan payments, Hausgeld " +
      "(monthly payment to the owners' association), transfers between your own accounts and split amounts are still always " +
      "put to you for review. Recommended only from the second imported month.",
    privateAccounts: "Categorise private accounts with AI",
    privateAccountsText: (gemini: boolean) =>
      "The AI suggests a household category for transactions on private accounts when no rule explains them. Only the " +
      "counterparty's name, the payment reference, the amount, the date, the last four digits of the IBAN and the kind of " +
      (gemini ? "account are sent; processed at Google in the EU." : "account are sent; processed at Anthropic in the USA.") +
      " Whoever switches it on consents for the household; another " +
      "member can add their consent. While it is off, such transactions come up under “To review” with every household " +
      "category to choose from.",
    privateActive: "On: the AI categorises private transactions.",
    privateNoConsent: "On, but without consent yet. Please switch it off and on again once.",
    youFormal: " (you)",
    consented: "has consented",
    consentMissing: "consent missing",
    iConsent: "I consent",

    reminders: "Reminders by email",
    remindersText:
      "When a date is coming up, for example a Grundsteuer (property tax) instalment, a missing rent or filing the tax return, " +
      "each member gets one email in the morning with every date due, at most one a day.",
    remindersContentTitle: "What the email says",
    remindersContentText:
      "Only the kind of date, the date and the name of the flat or unit, never an amount or a tenant's name. The details are " +
      "on the Overview.",
    remindersLine: "Deadlines as a daily email, in the morning.",
    sendingMissing: "Email sending missing",
    sendingNotSetUp: "Sending not set up",
    remindersUnavailable:
      "Sending email is not set up yet: for that, enter the key, the project and the sender address of Scaleway " +
      "Transactional Email under “Access keys”, Email section. Until then no email is sent; the reminders stay " +
      "on the Overview and under “To review”.",
    openSecrets: "Open access keys",
    stateAnShort: "On",
    stateAusShort: "Off",

    inboxSetUp: "Set up",
    inboxOpen: "Open",
    inboxLabelChip: (label) => `Label ${label}`,
    inboxForward: "Forwarding is enough.",
    inboxNotSetState: "not set up",
    inboxNotSetLine: "Forward receipts by email.",
    inboxAddressTitle: "Address",
    inboxWhat: "What happens",
    inboxNotSetTitle: "Not set up yet",
    inboxNotSet:
      "The inbox by email is not set up yet. For that, enter the Gmail account, its app password, the forwarding address and " +
      "the label under “Access keys”, Email section. The address you forward invoices and statements to then appears here.",
    copyAddress: "Copy address",
    copyAddressFailed: "Copying is not possible; please select the address.",
    inboxNote: (label) =>
      `Only attachments are taken; the text of the mail is not stored. The app reads only the label ${label} and changes ` +
      "nothing in the mailbox. Tenant papers are better uploaded directly than forwarded.",

    banksNote: "The bank fetch brings the new transactions every morning.",
    banksCount: (n) => (n === 1 ? "1 bank" : `${n} banks`),
    chipOk: "all good",
    chipRefused: "refused",
    chipFailed: "failed",
    chipRunning: "running",
    chipWaiting: "waiting for approval",
    chipNever: "not fetched yet",
    accountLabel: (n) => (n === 1 ? "Account" : "Accounts"),
    lastFetch: "Last fetched",
    refusedOn: "Refused on",
    stateLabel: "State",
    refusedWith: (state, reason) => `${state} · ${reason}`,
    reasonWord: (reason: string): string =>
      (({
      product_not_registered: "Product not registered",
      pin_rejected: "PIN refused",
      access_locked: "Access locked",
      product_missing: "Product ID missing",
      pin_missing: "Enter the PIN again",
      unreachable: "Bank not reachable",
      approval_missing: "Approval missing",
      }) as Record<string, string>)[reason] ?? "",
    reasonText: (reason: string): string =>
      (({
      product_not_registered:
        "The bank refused the fetch because the FinTS product ID is not registered with it. The product ID is under Access keys.",
      pin_rejected:
        "The bank refused the PIN. Do not simply fetch again: after three wrong PINs the bank locks the access. The PIN is at the account, in its bank fetch.",
      access_locked:
        "The bank has locked the access, mostly after wrong PINs. Sign in to online banking yourself once and lift the lock there; only then fetch again at the account.",
      product_missing:
        "The bank fetch is not set up: the FinTS product ID is missing, or the one stored in the app can no longer be read. Enter it under Access keys, then fetch again.",
      pin_missing:
        "The PIN (or the login name) has to be entered again: none is stored, or the stored one can no longer be read. Enter it at the account, in its bank fetch, then fetch again.",
      unreachable: "The bank could not be reached. Fetch again later; if it persists, check the FinTS address.",
      approval_missing:
        "The approval in the bank's app did not come within five minutes. Fetch again and approve the request in the app.",
      }) as Record<string, string>)[reason] ?? "",
    toAccountNamed: (name) => `To the account ${name}`,

    groupAi: "AI",
    groupChains: "Blockchains & prices",
    groupBank: "Bank",
    groupMail: "Email",
    groupElster: "ELSTER",
    sourceApp: "Stored in the app",
    sourceContainer: "From the server configuration",
    sourceNone: "Not set",
    sourceUnreadable: "Cannot be read",
    notReadable: "Not readable",
    secretsHowTitle: "How keys are stored",
    secretsIntro:
      "Keys and credentials for the services Hausbuch uses. A value entered here takes precedence over the value from the " +
      "server configuration and is stored encrypted. A key is never shown again after it is saved; " +
      "“Delete” goes back to the value from the server configuration, if there is one.",
    unreadableTitle: (n) => (n === 1 ? "1 key not readable" : `${n} keys not readable`),
    unreadableText: (names) => `The server's key was changed. Enter ${names} again.`,
    allKeys: (n) => `All ${n} keys`,
    fewerKeys: "Show fewer",
    deleteSecret: (label) => `Delete “${label}” from the app? The value from the server configuration then applies, if there is one.`,
    unreadable: "The key cannot be read, please enter it again.",
    unreadableShort: "The key cannot be read",
    change: "Change",
    enter: "Enter",
    delete: "Delete",
    enterAgain: "Enter again",
    newValue: "New value",
    enterValue: "Enter a value",
    sentOnce: "The value goes to the server once, is stored encrypted and is never shown again.",
    orVariable: (variable) => `Alternatively as the variable ${variable} in the server configuration.`,
  },
});
