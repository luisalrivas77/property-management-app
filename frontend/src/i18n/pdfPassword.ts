// One-time prompt for password-protected PDFs uploaded through Dokumente, Konten, or Belege.
// German first, English beside it (glossary.md).
import { defineMessages, type Translation } from "./core";

const de = {
  title: "Passwortgeschütztes PDF",
  reassurance: "Das Passwort wird nur einmalig zum Entsperren verwendet und nicht gespeichert.",
  wrongPassword: "Das Passwort hat nicht gestimmt. Bitte erneut versuchen.",
  passwordLabel: "Passwort",
  show: "Anzeigen",
  hide: "Verbergen",
  reuse: "Dasselbe Passwort für weitere geschützte Dateien dieser Auswahl nutzen",
  submit: "Entsperren & hochladen",
  skip: "Überspringen",
  cancel: "Abbrechen",
};

const en: Translation<typeof de> = {
  title: "Password-protected PDF",
  reassurance: "The password is only used once to unlock this PDF and is never saved.",
  wrongPassword: "That password did not unlock the PDF. Please try again.",
  passwordLabel: "Password",
  show: "Show",
  hide: "Hide",
  reuse: "Reuse this password for other protected files in this batch",
  submit: "Unlock & upload",
  skip: "Skip",
  cancel: "Cancel",
};

export const pdfPasswordText = defineMessages({ de, en });
