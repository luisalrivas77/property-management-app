// The yearly questions' save queue (phase 10 §7.39 third pass, D565), wired to the app's client.
// The queue itself, and why it works as it does, is answerQueueCore.ts.
import { getLocale } from "@/i18n/locale";

import { setAnswerTransport } from "./answerQueueCore";
import { api, ok } from "./client";

setAnswerTransport({
  async post(body) {
    return ok(api.POST("/api/tax/questionnaire/answers", { body, keepalive: true }));
  },
  async read(year) {
    return ok(api.GET("/api/tax/questionnaire", { params: { query: { tax_year: year } } }));
  },
  beacon(body) {
    void fetch("/api/tax/questionnaire/answers", {
      method: "POST",
      keepalive: true,
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Request-Id": crypto.randomUUID(), "Accept-Language": getLocale() },
      body: JSON.stringify(body),
    }).catch(() => undefined);
  },
});

export * from "./answerQueueCore";
