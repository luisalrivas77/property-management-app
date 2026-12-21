// Pure retry and batch-reuse logic for password-protected PDF uploads (no JSX, no @/ aliases,
// so `npm run test:unit` runs it directly with Node strip-types).

export const PDF_PASSWORD_REQUIRED = "document.password_required";
export const PDF_PASSWORD_WRONG = "document.password_wrong";

export type PdfPasswordErrorKind = "required" | "wrong";

export interface PdfPasswordAnswer {
  password: string;
  reuse: boolean;
}

export interface PdfPasswordRequest {
  fileName: string;
  wrong: boolean;
  remainingCount: number;
}

export type PdfPasswordPrompter = (request: PdfPasswordRequest) => Promise<PdfPasswordAnswer | null>;

export type UploadAttemptResult<T> = { skipped: true } | { skipped: false; value: T; passwordUsed?: string };

export interface PdfPasswordBatch {
  upload<T>(options: {
    fileName: string;
    remainingCount: number;
    isPdf?: boolean;
    initialPassword?: string;
    run: (password?: string) => Promise<T>;
  }): Promise<UploadAttemptResult<T>>;
  clear(): void;
}

/** Map API rule codes to whether a PDF password is missing or did not unlock the file. */
export function pdfPasswordErrorKindOfCode(
  code: string | null | undefined,
  codes?: readonly string[] | null,
): PdfPasswordErrorKind | null {
  if (code === PDF_PASSWORD_WRONG || codes?.includes(PDF_PASSWORD_WRONG)) return "wrong";
  if (code === PDF_PASSWORD_REQUIRED || codes?.includes(PDF_PASSWORD_REQUIRED)) return "required";
  return null;
}

export function isPdfFile(file: { name: string; type?: string }): boolean {
  return file.type?.toLowerCase().split(";", 1)[0]?.trim() === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
}

/** Run one upload, prompting and retrying on document.password_required / document.password_wrong.
 * Returning null from `prompt` skips the file cleanly without throwing. */
export async function uploadWithPdfPassword<T>(options: {
  fileName: string;
  remainingCount?: number;
  initialPassword?: string;
  prompt: PdfPasswordPrompter;
  run: (password?: string) => Promise<T>;
  errorKind: (caught: unknown) => PdfPasswordErrorKind | null;
  onRemember?: (password: string) => void;
}): Promise<UploadAttemptResult<T>> {
  const remainingCount = options.remainingCount ?? 0;
  let password = options.initialPassword;
  let rememberIfAccepted = false;

  for (;;) {
    try {
      const value = await options.run(password);
      if (rememberIfAccepted && password !== undefined) options.onRemember?.(password);
      return { skipped: false, value, passwordUsed: password };
    } catch (caught) {
      const kind = options.errorKind(caught);
      if (kind === null) throw caught;
      const answer = await options.prompt({
        fileName: options.fileName,
        wrong: kind === "wrong",
        remainingCount,
      });
      if (answer === null) return { skipped: true };
      password = answer.password;
      rememberIfAccepted = answer.reuse;
    }
  }
}

/** Batch-scoped password memory: lives only in a local variable for one upload call and is
 * wiped by `clear()` in `finally`. */
export function createPdfPasswordBatch(
  prompt: PdfPasswordPrompter,
  errorKind: (caught: unknown) => PdfPasswordErrorKind | null,
): PdfPasswordBatch {
  let remembered: string | undefined;
  return {
    upload({ fileName, remainingCount, isPdf = true, initialPassword, run }) {
      const firstPassword = initialPassword ?? (isPdf ? remembered : undefined);
      return uploadWithPdfPassword({
        fileName,
        remainingCount,
        initialPassword: firstPassword,
        prompt,
        run,
        errorKind,
        onRemember: (password) => {
          remembered = password;
        },
      });
    },
    clear() {
      remembered = undefined;
    },
  };
}
