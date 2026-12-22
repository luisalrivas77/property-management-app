import assert from "node:assert/strict";
import { test } from "node:test";

import {
  buildFlatRateEmailDraft,
  formatGermanDate,
  formatGermanMoney,
  safeMailtoRecipients,
  selectShareableFiles,
} from "./flatRateEmail.ts";

test("safeMailtoRecipients trims, filters unsafe/invalid values, and deduplicates case-insensitively", () => {
  const got = safeMailtoRecipients([
    "  Max@Example.com ",
    "max@example.com",
    "",
    "   ",
    "bad\r\ncc=evil@example.com",
    "bad\n@example.com",
    "has space@example.com",
    "missingdomain",
    "nodot@localhost",
    "comma,test@example.com",
    "semi;test@example.com",
    "angle<test>@example.com",
    "quote\"test@example.com",
    "query?test@example.com",
    "slash/test@example.com",
    "back\\test@example.com",
    "erika.muster@example.org",
  ]);
  assert.deepEqual(got, ["Max@Example.com", "erika.muster@example.org"]);
});

test("formatGermanDate formats ISO dates and preserves non-ISO input", () => {
  assert.equal(formatGermanDate("2030-03-01"), "01.03.2030");
  assert.equal(formatGermanDate(" 2026-12-31 "), "31.12.2026");
  assert.equal(formatGermanDate("01.03.2030"), "01.03.2030");
});

test("formatGermanMoney formats cents, thousands separators, and negative signs", () => {
  assert.equal(formatGermanMoney("122.00"), "122,00 €");
  assert.equal(formatGermanMoney("1234.50"), "1.234,50 €");
  assert.equal(formatGermanMoney("1234567.8"), "1.234.567,80 €");
  assert.equal(formatGermanMoney("-45.5"), "-45,50 €");
  assert.equal(formatGermanMoney("0"), "0,00 €");
});

test("buildFlatRateEmailDraft builds raise draft with 1, 2, 3, and 0 tenants", () => {
  const base = {
    kind: "raise" as const,
    unitLabel: "Zimmer 1",
    pauschale: "100.00",
    newPauschale: "122.00",
    newTotal: "522.00",
    startsOn: "2030-03-01",
    tenantEmails: ["anna@example.com"],
    senderName: "Eigentümer A",
  };

  const one = buildFlatRateEmailDraft({ ...base, tenantNames: ["Anna Beispiel"] });
  assert.equal(one.subject, "Erhöhung der Nebenkostenpauschale – Zimmer 1");
  assert.match(one.body, /^Hallo Anna Beispiel,/);
  assert.match(one.body, /Schreiben zur Erhöhung der Nebenkostenpauschale für Zimmer 1\./);
  assert.match(one.body, /Ab dem 01\.03\.2030 beträgt die monatliche Nebenkostenpauschale 122,00 € \(bisher 100,00 €\)\. Die neue monatliche Gesamtmiete beträgt damit 522,00 €\./);
  assert.match(one.body, /Viele Grüße\nEigentümer A\n\n---/);
  assert.match(one.body, /English summary \(for information\):/);
  assert.match(one.body, /increase of the flat-rate service charge \(Nebenkostenpauschale\) for Zimmer 1\. From 01\.03\.2030, the monthly flat rate will be 122,00 € \(previously 100,00 €\), bringing the total monthly rent to 522,00 €\./);
  assert.ok(one.mailtoHref.startsWith("mailto:anna@example.com?subject="));
  assert.ok(one.mailtoHref.includes("%0D%0A"));
  const [mailtoHead = ""] = one.mailtoHref.split("?");
  assert.ok(!mailtoHead.includes("%40"));
  assert.ok(one.mailtoHref.length < 2000);

  const two = buildFlatRateEmailDraft({ ...base, tenantNames: ["Anna", "Bob"] });
  assert.match(two.body, /^Hallo Anna und Bob,/);

  const three = buildFlatRateEmailDraft({ ...base, tenantNames: ["Anna", "Bob", "Carla"] });
  assert.match(three.body, /^Hallo Anna, Bob und Carla,/);

  const none = buildFlatRateEmailDraft({ ...base, tenantNames: [] });
  assert.match(none.body, /^Guten Tag,/);
});

test("buildFlatRateEmailDraft handles lower, missing email, and blank senderName", () => {
  const draft = buildFlatRateEmailDraft({
    kind: "lower",
    unitLabel: "WE 2",
    pauschale: "150.00",
    newPauschale: "130.00",
    newTotal: "1130.00",
    startsOn: "2029-11-01",
    tenantNames: ["Max Muster", "Erika Beispiel"],
    tenantEmails: ["  ", "invalid\r\n@x.de"],
    senderName: "   ",
  });

  assert.equal(draft.subject, "Herabsetzung der Nebenkostenpauschale – WE 2");
  assert.deepEqual(draft.recipients, []);
  assert.ok(draft.mailtoHref.startsWith("mailto:?subject="));
  assert.match(draft.body, /Schreiben zur Herabsetzung der Nebenkostenpauschale für WE 2\./);
  assert.match(draft.body, /130,00 € \(bisher 150,00 €\).*1\.130,00 €\./);
  assert.match(draft.body, /reduction of the flat-rate service charge \(Nebenkostenpauschale\) for WE 2\./);
  assert.match(draft.body, /Viele Grüße\n\n---/);
  assert.ok(draft.mailtoHref.length < 2000);
});

test("buildFlatRateEmailDraft handles enclosures for separate files, combined PDF, empty list, and long list", () => {
  const base = {
    kind: "raise" as const,
    unitLabel: "Zimmer 1",
    pauschale: "100.00",
    newPauschale: "122.00",
    newTotal: "522.00",
    startsOn: "2030-03-01",
    tenantNames: ["Anna Beispiel"],
    tenantEmails: ["anna@example.com"],
    senderName: "Eigentümer A",
  };

  const empty = buildFlatRateEmailDraft({ ...base, enclosureLabels: ["", "   "] });
  assert.match(empty.body, /Alle Einzelheiten und Belege finden Sie im angehängten PDF-Schreiben\./);
  assert.match(empty.body, /Please see the attached PDF for details\./);

  const singleSeparate = buildFlatRateEmailDraft({
    ...base,
    enclosureLabels: [" Wirtschaftsplan 2026 vom 12.11.2025 "],
    combinedPdf: false,
  });
  assert.match(
    singleSeparate.body,
    /Alle Einzelheiten finden Sie im angehängten PDF-Schreiben sowie im beigefügten Nachweis \(Wirtschaftsplan 2026 vom 12\.11\.2025\)\./,
  );
  assert.match(
    singleSeparate.body,
    /Please see the attached PDF letter and supporting document \(Wirtschaftsplan 2026 vom 12\.11\.2025\) for details\./,
  );
  assert.ok(singleSeparate.mailtoHref.length < 2000);

  const multiSeparate = buildFlatRateEmailDraft({
    ...base,
    enclosureLabels: ["Wirtschaftsplan 2026 vom 12.11.2025", "Grundsteuerbescheid 2026"],
    combinedPdf: false,
  });
  assert.match(
    multiSeparate.body,
    /Alle Einzelheiten finden Sie im angehängten PDF-Schreiben sowie in den beigefügten Nachweisen \(Wirtschaftsplan 2026 vom 12\.11\.2025, Grundsteuerbescheid 2026\)\./,
  );

  const singleCombined = buildFlatRateEmailDraft({
    ...base,
    enclosureLabels: ["Wirtschaftsplan 2026 vom 12.11.2025"],
    combinedPdf: true,
  });
  assert.match(
    singleCombined.body,
    /Alle Einzelheiten sowie den Nachweis \(Wirtschaftsplan 2026 vom 12\.11\.2025\) finden Sie im angehängten PDF\./,
  );
  assert.match(
    singleCombined.body,
    /Please see the attached PDF for details and supporting document \(Wirtschaftsplan 2026 vom 12\.11\.2025\)\./,
  );

  const multiCombined = buildFlatRateEmailDraft({
    ...base,
    enclosureLabels: ["Wirtschaftsplan 2026 vom 12.11.2025", "Grundsteuerbescheid 2026"],
    combinedPdf: true,
  });
  assert.match(
    multiCombined.body,
    /Alle Einzelheiten sowie die Nachweise \(Wirtschaftsplan 2026 vom 12\.11\.2025, Grundsteuerbescheid 2026\) finden Sie im angehängten PDF\./,
  );
  assert.match(
    multiCombined.body,
    /Please see the attached PDF for details and supporting documents \(Wirtschaftsplan 2026 vom 12\.11\.2025, Grundsteuerbescheid 2026\)\./,
  );
  assert.ok(multiCombined.mailtoHref.length < 2000);

  const mixed = buildFlatRateEmailDraft({
    ...base,
    enclosureLabels: ["Wirtschaftsplan 2026 vom 12.11.2025"],
    separateEnclosureLabels: ["Grundsteuerbescheid Foto"],
    combinedPdf: true,
  });
  assert.match(
    mixed.body,
    /Alle Einzelheiten sowie den Nachweis \(Wirtschaftsplan 2026 vom 12\.11\.2025\) finden Sie im angehängten PDF; der weitere Nachweis \(Grundsteuerbescheid Foto\) liegt separat bei\./,
  );
  assert.match(
    mixed.body,
    /Please see the attached PDF for details and supporting document \(Wirtschaftsplan 2026 vom 12\.11\.2025\); the additional supporting document is attached separately \(Grundsteuerbescheid Foto\)\./,
  );
  assert.ok(mixed.mailtoHref.length < 2000);

  const many = Array.from({ length: 20 }, (_, i) => `Wirtschaftsplan ${2020 + i} für Wohnung ${i + 1} vom 12.11.${2019 + i}`);
  const longDraft = buildFlatRateEmailDraft({ ...base, enclosureLabels: many, combinedPdf: false });
  assert.ok(longDraft.mailtoHref.length < 2000, `expected < 2000, got ${longDraft.mailtoHref.length}`);
  assert.match(longDraft.body, /weitere|Nachweise/);
  assert.match(longDraft.body, /more|documents/);
});

test("selectShareableFiles picks full set, then PDFs only, then letter only, else empty", () => {
  const letter = new File(["L"], "letter.pdf", { type: "application/pdf" });
  const pdf = new File(["P"], "plan.pdf", { type: "application/pdf" });
  const jpg = new File(["J"], "photo.jpg", { type: "image/jpeg" });

  assert.deepEqual(selectShareableFiles([], () => true), []);
  assert.deepEqual(selectShareableFiles([letter, pdf, jpg], () => true), [letter, pdf, jpg]);
  assert.deepEqual(
    selectShareableFiles([letter, pdf, jpg], (files) => files.every((file) => file.type === "application/pdf")),
    [letter, pdf],
  );
  assert.deepEqual(
    selectShareableFiles([letter, pdf, jpg], (files) => files.length === 1),
    [letter],
  );
  assert.deepEqual(selectShareableFiles([letter, jpg], () => false), []);
});
