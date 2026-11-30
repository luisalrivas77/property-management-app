// Übersicht's cards „Jetzt dran“ and „Nächste Termine“ and their panels (phase 10 §7.14, mockup
// 33k frames 1, 9, 10, 11, 14). German first, English beside it (glossary.md). The to-dos' own
// titles, texts and buttons are i18n/todos.ts and the reminders' labels i18n/reminders.ts.
import { defineMessages } from "./core";

export const overviewNow = defineMessages({
  de: {
    now: "Jetzt dran",
    /** „Alle 5 ansehen“ */
    showAll: (n: number) => `Alle ${n} ansehen`,
    /** The all-to-dos panel's main figure: „5 offen“. */
    open: (n: number) => `${n} offen`,
    /** The eyebrow of one to-do's panel. */
    nowEyebrow: "Übersicht · Jetzt dran",
    stepAll: "1 · Jetzt dran",
    allNote: "Erledigtes verschwindet von selbst.",
    /** One to-do's panel: what it is about, then why it is due. */
    stepAbout: (n: number) => `${n} · Worum es geht`,
    stepWhy: (n: number) => `${n} · Warum es ansteht`,
    stepDo: (n: number) => `${n} · Was ihr tun könnt`,
    concerns: "Betrifft",
    oneNote: "Ist es erledigt, verschwindet der Punkt von selbst.",
    /** The dates panel's step (frame 11). */
    stepSoon: "1 · Die nächsten Monate",
    /** The row to the reminder emails' switch: „Erinnerungen per E-Mail · Mehr › Einstellungen · An“. */
    emails: "Erinnerungen per E-Mail",
    emailsPlace: "Mehr › Einstellungen",
    on: "An",
    off: "Aus",
  },
  en: {
    now: "Up next",
    showAll: (n: number) => `See all ${n}`,
    open: (n: number) => `${n} open`,
    nowEyebrow: "Overview · Up next",
    stepAll: "1 · Up next",
    allNote: "What is done disappears by itself.",
    stepAbout: (n: number) => `${n} · What it is about`,
    stepWhy: (n: number) => `${n} · Why it is due`,
    stepDo: (n: number) => `${n} · What you can do`,
    concerns: "Concerns",
    oneNote: "Once it is done, the point disappears by itself.",
    stepSoon: "1 · The coming months",
    emails: "Reminder emails",
    emailsPlace: "More › Settings",
    on: "On",
    off: "Off",
  },
});
