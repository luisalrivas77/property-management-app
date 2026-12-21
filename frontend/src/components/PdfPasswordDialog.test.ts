// Unit tests for password-protected PDF prompt retry and batch reuse logic (`npm run test:unit`).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  createPdfPasswordBatch,
  isPdfFile,
  PDF_PASSWORD_REQUIRED,
  PDF_PASSWORD_WRONG,
  pdfPasswordErrorKindOfCode,
  uploadWithPdfPassword,
  type PdfPasswordRequest,
} from "./pdfPasswordCore.ts";

class FakeApiError extends Error {
  readonly body: { code?: string; codes?: string[] } | null;
  constructor(code: string | null, codes?: string[]) {
    super(code ?? "error");
    this.name = "ApiError";
    this.body = code !== null || codes ? { ...(code !== null ? { code } : {}), ...(codes ? { codes } : {}) } : null;
  }
}

const errorKind = (caught: unknown) =>
  caught instanceof FakeApiError ? pdfPasswordErrorKindOfCode(caught.body?.code, caught.body?.codes) : null;

test("pdfPasswordErrorKindOfCode maps required, wrong, and unrelated codes", () => {
  assert.equal(pdfPasswordErrorKindOfCode(PDF_PASSWORD_REQUIRED), "required");
  assert.equal(pdfPasswordErrorKindOfCode(PDF_PASSWORD_WRONG), "wrong");
  assert.equal(pdfPasswordErrorKindOfCode(null, [PDF_PASSWORD_REQUIRED]), "required");
  assert.equal(pdfPasswordErrorKindOfCode(null, [PDF_PASSWORD_WRONG]), "wrong");
  assert.equal(pdfPasswordErrorKindOfCode("statement.unknown_format"), null);
  assert.equal(pdfPasswordErrorKindOfCode(undefined, undefined), null);
});

test("isPdfFile checks media type and extension", () => {
  assert.equal(isPdfFile({ name: "lohn.pdf", type: "" }), true);
  assert.equal(isPdfFile({ name: "LOHN.PDF", type: "application/octet-stream" }), true);
  assert.equal(isPdfFile({ name: "document", type: "application/pdf; charset=binary" }), true);
  assert.equal(isPdfFile({ name: "scan.png", type: "image/png" }), false);
  assert.equal(isPdfFile({ name: "umsaetze.csv", type: "text/csv" }), false);
});

test("unencrypted upload succeeds without prompting", async () => {
  let prompted = 0;
  const result = await uploadWithPdfPassword({
    fileName: "open.pdf",
    prompt: async () => {
      prompted += 1;
      return null;
    },
    run: async (password) => ({ ok: true, password }),
    errorKind,
  });
  assert.deepEqual(result, { skipped: false, value: { ok: true, password: undefined }, passwordUsed: undefined });
  assert.equal(prompted, 0);
});

test("required -> prompt -> wrong -> re-prompt -> success", async () => {
  const seenPrompts: PdfPasswordRequest[] = [];
  const seenPasswords: (string | undefined)[] = [];
  const answers = [
    { password: "wrong-pw", reuse: false },
    { password: "right-pw", reuse: false },
  ];

  const result = await uploadWithPdfPassword({
    fileName: "jan.pdf",
    remainingCount: 2,
    prompt: async (request) => {
      seenPrompts.push(request);
      return answers.shift() ?? null;
    },
    run: async (password) => {
      seenPasswords.push(password);
      if (!password) throw new FakeApiError(PDF_PASSWORD_REQUIRED);
      if (password !== "right-pw") throw new FakeApiError(PDF_PASSWORD_WRONG);
      return "doc-1";
    },
    errorKind,
  });

  assert.deepEqual(result, { skipped: false, value: "doc-1", passwordUsed: "right-pw" });
  assert.deepEqual(seenPasswords, [undefined, "wrong-pw", "right-pw"]);
  assert.deepEqual(seenPrompts, [
    { fileName: "jan.pdf", wrong: false, remainingCount: 2 },
    { fileName: "jan.pdf", wrong: true, remainingCount: 2 },
  ]);
});

test("cancel skips cleanly without throwing", async () => {
  const result = await uploadWithPdfPassword({
    fileName: "jan.pdf",
    prompt: async () => null,
    run: async () => {
      throw new FakeApiError(PDF_PASSWORD_REQUIRED);
    },
    errorKind,
  });
  assert.deepEqual(result, { skipped: true });
});

test("non-password errors are rethrown immediately", async () => {
  await assert.rejects(
    () =>
      uploadWithPdfPassword({
        fileName: "jan.pdf",
        prompt: async () => ({ password: "pw", reuse: false }),
        run: async () => {
          throw new FakeApiError("statement.unparsable");
        },
        errorKind,
      }),
    /statement\.unparsable/,
  );
});

test("batch reuse shares password across PDFs, skips non-PDFs, re-prompts on mismatch, and clears", async () => {
  const prompts: PdfPasswordRequest[] = [];
  const attempts: { file: string; password: string | undefined }[] = [];
  const answers = [
    { password: "batch-pw", reuse: true },
    { password: "other-pw", reuse: true },
    { password: "after-clear-pw", reuse: false },
  ];
  const batch = createPdfPasswordBatch(async (request) => {
    prompts.push(request);
    return answers.shift() ?? null;
  }, errorKind);

  const r1 = await batch.upload({
    fileName: "jan.pdf",
    remainingCount: 2,
    isPdf: true,
    run: async (password) => {
      attempts.push({ file: "jan.pdf", password });
      if (password !== "batch-pw") throw new FakeApiError(password ? PDF_PASSWORD_WRONG : PDF_PASSWORD_REQUIRED);
      return "d1";
    },
  });
  const r2 = await batch.upload({
    fileName: "feb.pdf",
    remainingCount: 1,
    isPdf: true,
    run: async (password) => {
      attempts.push({ file: "feb.pdf", password });
      if (password !== "batch-pw") throw new FakeApiError(password ? PDF_PASSWORD_WRONG : PDF_PASSWORD_REQUIRED);
      return "d2";
    },
  });
  const rImg = await batch.upload({
    fileName: "receipt.png",
    remainingCount: 1,
    isPdf: false,
    run: async (password) => {
      attempts.push({ file: "receipt.png", password });
      return "img";
    },
  });
  const r3 = await batch.upload({
    fileName: "mar.pdf",
    remainingCount: 0,
    isPdf: true,
    run: async (password) => {
      attempts.push({ file: "mar.pdf", password });
      if (password !== "other-pw") throw new FakeApiError(password ? PDF_PASSWORD_WRONG : PDF_PASSWORD_REQUIRED);
      return "d3";
    },
  });
  batch.clear();
  const r4 = await batch.upload({
    fileName: "apr.pdf",
    remainingCount: 0,
    isPdf: true,
    run: async (password) => {
      attempts.push({ file: "apr.pdf", password });
      if (!password) throw new FakeApiError(PDF_PASSWORD_REQUIRED);
      return "d4";
    },
  });

  assert.deepEqual(r1, { skipped: false, value: "d1", passwordUsed: "batch-pw" });
  assert.deepEqual(r2, { skipped: false, value: "d2", passwordUsed: "batch-pw" });
  assert.deepEqual(rImg, { skipped: false, value: "img", passwordUsed: undefined });
  assert.deepEqual(r3, { skipped: false, value: "d3", passwordUsed: "other-pw" });
  assert.deepEqual(r4, { skipped: false, value: "d4", passwordUsed: "after-clear-pw" });
  assert.deepEqual(prompts, [
    { fileName: "jan.pdf", wrong: false, remainingCount: 2 },
    { fileName: "mar.pdf", wrong: true, remainingCount: 0 },
    { fileName: "apr.pdf", wrong: false, remainingCount: 0 },
  ]);
  assert.deepEqual(attempts, [
    { file: "jan.pdf", password: undefined },
    { file: "jan.pdf", password: "batch-pw" },
    { file: "feb.pdf", password: "batch-pw" },
    { file: "receipt.png", password: undefined },
    { file: "mar.pdf", password: "batch-pw" },
    { file: "mar.pdf", password: "other-pw" },
    { file: "apr.pdf", password: undefined },
    { file: "apr.pdf", password: "after-clear-pw" },
  ]);
});
