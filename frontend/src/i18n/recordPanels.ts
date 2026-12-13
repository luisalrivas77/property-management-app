// A payment or a document opened on top from anywhere, and the in-place uploads (phase 10 §7.58,
// components/RecordPanels.tsx, components/inPlaceUpload.tsx).
import { defineMessages } from "./core";

export const recordPanels = defineMessages({
  de: {
    payment: "Zahlung",
    document: "Dokument",
    uploaded: (name: string) => `${name} hochgeladen.`,
    existed: (name: string) => `${name} war schon da.`,
    reading: "Die KI liest es; der Vorschlag wartet in Zu prüfen.",
    aiOff: "Die KI ist aus: bitte von Hand typisieren.",
    open: "Ansehen ›",
  },
  en: {
    payment: "Payment",
    document: "Document",
    uploaded: (name: string) => `${name} uploaded.`,
    existed: (name: string) => `${name} was already there.`,
    reading: "The AI is reading it; the suggestion waits in To review.",
    aiOff: "The AI is off: please type it by hand.",
    open: "View ›",
  },
});
