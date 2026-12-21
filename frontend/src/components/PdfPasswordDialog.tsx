// One-time password modal for encrypted PDF uploads. Reuses the native <dialog> + portal pattern
// from budgetCollision.tsx so it renders on the top layer even above other modal sheets.
// Passwords live only in ephemeral component state (never localStorage, sessionStorage, URL, or
// module-level variables) and batch reuse stays scoped to one upload call.
"use client";

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { ApiError } from "@/api/errors";
import { Button, Buttons } from "@/components/kit";
import { useT } from "@/i18n";
import { pdfPasswordText } from "@/i18n/pdfPassword";

import {
  createPdfPasswordBatch,
  pdfPasswordErrorKindOfCode,
  uploadWithPdfPassword as uploadWithPdfPasswordCore,
  type PdfPasswordAnswer,
  type PdfPasswordBatch,
  type PdfPasswordErrorKind,
  type PdfPasswordPrompter,
  type PdfPasswordRequest,
  type UploadAttemptResult,
} from "./pdfPasswordCore";
import "./pdfPasswordDialog.css";

export { isPdfFile } from "./pdfPasswordCore";
export type {
  PdfPasswordAnswer,
  PdfPasswordBatch,
  PdfPasswordErrorKind,
  PdfPasswordPrompter,
  PdfPasswordRequest,
  UploadAttemptResult,
};

/** Inspect an ApiError to check whether a PDF needs a password or the given one was wrong. */
export function pdfPasswordErrorKind(caught: unknown): PdfPasswordErrorKind | null {
  if (!(caught instanceof ApiError) || caught.body == null) return null;
  return pdfPasswordErrorKindOfCode(caught.body.code, caught.body.codes);
}

/** Shared retry helper wired to ApiError inspection. */
export function uploadWithPdfPassword<T>(options: {
  fileName: string;
  remainingCount?: number;
  initialPassword?: string;
  prompt: PdfPasswordPrompter;
  run: (password?: string) => Promise<T>;
  onRemember?: (password: string) => void;
}): Promise<UploadAttemptResult<T>> {
  return uploadWithPdfPasswordCore({
    ...options,
    errorKind: pdfPasswordErrorKind,
  });
}

interface PendingPrompt extends PdfPasswordRequest {
  id: number;
  resolve: (answer: PdfPasswordAnswer | null) => void;
}

/** Hook managing the one-time PDF password modal. Render `dialog` once inside the uploader. */
export function usePdfPasswordPrompt(): {
  prompt: PdfPasswordPrompter;
  createBatch: () => PdfPasswordBatch;
  dialog: ReactNode;
} {
  const [pending, setPending] = useState<PendingPrompt | null>(null);
  const pendingRef = useRef<PendingPrompt | null>(null);
  const mountedRef = useRef(false);
  const nextId = useRef(0);

  useEffect(() => {
    pendingRef.current = pending;
  }, [pending]);

  // Set true on setup for React StrictMode double-mount; on unmount resolve with null so no loop hangs.
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      pendingRef.current?.resolve(null);
      pendingRef.current = null;
    };
  }, []);

  const prompt = useCallback<PdfPasswordPrompter>((request) => {
    if (!mountedRef.current) return Promise.resolve(null);
    // Supersede any stale prompt cleanly before opening the next one.
    pendingRef.current?.resolve(null);
    return new Promise<PdfPasswordAnswer | null>((resolve) => {
      const next: PendingPrompt = { ...request, id: ++nextId.current, resolve };
      pendingRef.current = next;
      setPending(next);
    });
  }, []);

  const createBatch = useCallback(() => createPdfPasswordBatch(prompt, pdfPasswordErrorKind), [prompt]);

  const finish = useCallback((id: number, answer: PdfPasswordAnswer | null) => {
    const current = pendingRef.current;
    if (!current || current.id !== id) return;
    pendingRef.current = null;
    setPending(null);
    current.resolve(answer);
  }, []);

  const dialog = pending ? (
    <PasswordDialog
      key={pending.id}
      fileName={pending.fileName}
      wrong={pending.wrong}
      remainingCount={pending.remainingCount}
      onSubmit={(answer) => finish(pending.id, answer)}
      onCancel={() => finish(pending.id, null)}
    />
  ) : null;

  return { prompt, createBatch, dialog };
}

function PasswordDialog({
  fileName,
  wrong,
  remainingCount,
  onSubmit,
  onCancel,
}: {
  fileName: string;
  wrong: boolean;
  remainingCount: number;
  onSubmit: (answer: PdfPasswordAnswer) => void;
  onCancel: () => void;
}) {
  const t = useT(pdfPasswordText);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const titleId = useId();
  const inputId = useId();
  const reassuranceId = useId();
  const errorId = useId();
  const reuseId = useId();

  const [password, setPassword] = useState("");
  const [visible, setVisible] = useState(false);
  const [reuse, setReuse] = useState(remainingCount > 0);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open) dialog.showModal();
    inputRef.current?.focus();
    return () => {
      if (dialog?.open) dialog.close();
    };
  }, []);

  return createPortal(
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      className="dialog pdf-password-dialog"
      onCancel={(event) => {
        event.preventDefault();
        event.stopPropagation();
        onCancel();
      }}
      onClose={onCancel}
      onClick={(event) => {
        // React events bubble through portals: never let clicks hit an enclosing form/sheet.
        event.stopPropagation();
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape" || event.key === "Enter") event.stopPropagation();
      }}
    >
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          event.stopPropagation();
          if (password.length === 0) return;
          onSubmit({ password, reuse: remainingCount > 0 && reuse });
        }}
      >
        <h2 id={titleId}>{t.title}</h2>
        <p className="pdf-password-file">
          <strong>{fileName}</strong>
        </p>
        <p id={reassuranceId} className="muted">
          {t.reassurance}
        </p>
        {wrong ? (
          <p id={errorId} className="pdf-password-error" role="alert">
            {t.wrongPassword}
          </p>
        ) : null}
        <div className="pdf-password-field">
          <label htmlFor={inputId}>{t.passwordLabel}</label>
          <div className="pdf-password-input-row">
            <input
              ref={inputRef}
              id={inputId}
              type={visible ? "text" : "password"}
              value={password}
              maxLength={256}
              autoComplete="off"
              aria-invalid={wrong ? true : undefined}
              aria-describedby={wrong ? `${errorId} ${reassuranceId}` : reassuranceId}
              onChange={(event) => setPassword(event.target.value)}
            />
            <button
              type="button"
              className="k-btn k-sec pdf-password-toggle"
              aria-pressed={visible}
              onClick={() => setVisible((current) => !current)}
            >
              {visible ? t.hide : t.show}
            </button>
          </div>
        </div>
        {remainingCount > 0 ? (
          <label className="pdf-password-reuse" htmlFor={reuseId}>
            <input id={reuseId} type="checkbox" checked={reuse} onChange={(event) => setReuse(event.target.checked)} />
            <span>{t.reuse}</span>
          </label>
        ) : null}
        <Buttons>
          <Button type="submit" disabled={password.length === 0}>
            {t.submit}
          </Button>
          <Button secondary onClick={onCancel}>
            {remainingCount > 0 ? t.skip : t.cancel}
          </Button>
        </Buttons>
      </form>
    </dialog>,
    document.body,
  );
}
