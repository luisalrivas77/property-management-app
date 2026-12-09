"use client";

import { useRouter } from "next/navigation";
import { useEffect, useSyncExternalStore } from "react";

import {
  answerQueueState,
  countFlowNote,
  retryAnswers,
  setAnswerNavigator,
  subscribeAnswerQueue,
  type AnswerQueueState,
} from "@/api/answerQueue";
import { useT } from "@/i18n";
import { questionnaireText } from "@/i18n/questionnaire";

const SERVER_STATE: AnswerQueueState = { entries: [], failed: null, views: new Map(), flowNotes: 0 };

/** The yearly questions' save queue (phase 10 §7.39 third pass, D565), as React state. */
export function useAnswerQueue(): AnswerQueueState {
  return useSyncExternalStore(subscribeAnswerQueue, answerQueueState, () => SERVER_STATE);
}

/** One small line while an answer is being saved, or the failed one with „Erneut versuchen“.
 * `place="flow"` sits in the questions' flow; `place="page"` sits in the layout, shown only when
 * no flow shows its own (the flow was left while a save was still on its way), and gives the
 * queue the router for following a link once the answers are saved. */
export function AnswerSavingNote({ place }: { place: "flow" | "page" }) {
  const t = useT(questionnaireText);
  const router = useRouter();
  const queue = useAnswerQueue();
  useEffect(() => {
    if (place === "flow") return countFlowNote();
    setAnswerNavigator((href) => router.push(href));
    return () => setAnswerNavigator(null);
  }, [place, router]);
  if (place === "page" && queue.flowNotes > 0) return null;
  if (queue.failed !== null) {
    return (
      <p className="notice notice-error answer-saving" role="alert" data-testid="answer-save-failed">
        {t.saveFailed}{" "}
        <button type="button" className="link" onClick={retryAnswers}>
          {t.retrySave}
        </button>
      </p>
    );
  }
  if (!queue.entries.some((e) => e.storedId === undefined)) return null;
  return (
    <p className="muted answer-saving" role="status" data-testid="answer-saving">
      {t.saving}
    </p>
  );
}
