// Unit tests for exchange holdings pre-fill & proposal state (exchangeHoldings.ts):
// `npm run test:unit`.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  editableUnits,
  initialHoldingValues,
  isNegativeDecimal,
  isUneditedProposal,
  plainDecimal,
} from "./exchangeHoldings.ts";

test("plainDecimal expands exponent notation without float rounding", () => {
  assert.equal(plainDecimal("0E-10"), "0.0000000000");
  assert.equal(plainDecimal("1E+2"), "100");
  assert.equal(plainDecimal("3E-8"), "0.00000003");
  assert.equal(plainDecimal("1234.5600"), "1234.5600");
});

test("editableUnits uses the locale decimal mark and never adds thousands separators", () => {
  assert.equal(editableUnits("0.0000000300", "de"), "0,00000003");
  assert.equal(editableUnits("0.0000000300", "en"), "0.00000003");
  assert.equal(editableUnits("1234.5600000000", "de"), "1234,56");
  assert.equal(editableUnits("1234.5600000000", "en"), "1234.56");
  assert.equal(editableUnits("0.0000000000", "de"), "0");
  assert.equal(editableUnits("-0.0000000000", "en"), "0");
  assert.equal(editableUnits("0E-10", "de"), "0");
  assert.equal(editableUnits("1E+2", "en"), "100");
});

test("isNegativeDecimal distinguishes negative values from zero", () => {
  assert.equal(isNegativeDecimal("-0.0001"), true);
  assert.equal(isNegativeDecimal("-0.0000000000"), false);
  assert.equal(isNegativeDecimal("0"), false);
  assert.equal(isNegativeDecimal("0.00000003"), false);
});

test("initialHoldingValues prefers typed values, proposes non-negative held, and blanks negative held", () => {
  const balances = [
    { asset_id: "eur", held: "1234.5600000000", typed: null },
    { asset_id: "btc", held: "0.0000000300", typed: null },
    { asset_id: "eth", held: "-0.2500000000", typed: null },
    { asset_id: "sol", held: "1.0000000000", typed: "1.5000000000" },
    { asset_id: "doge", held: "-0.0000000000", typed: null },
  ];
  assert.deepEqual(initialHoldingValues(balances, "de"), {
    eur: "1234,56",
    btc: "0,00000003",
    eth: "",
    sol: "1,5",
    doge: "0",
  });
  assert.deepEqual(initialHoldingValues(balances, "en"), {
    eur: "1234.56",
    btc: "0.00000003",
    eth: "",
    sol: "1.5",
    doge: "0",
  });
});

test("isUneditedProposal flips off when edited, negative, empty, or not in imported status", () => {
  const balances = [
    { asset_id: "eur", held: "1234.5600000000", typed: null },
    { asset_id: "btc", held: "0.0000000300", typed: null },
  ];
  const deInitial = initialHoldingValues(balances, "de");
  const enInitial = initialHoldingValues(balances, "en");

  assert.equal(isUneditedProposal("imported", balances, deInitial, "de"), true);
  assert.equal(isUneditedProposal("imported", balances, enInitial, "en"), true);
  assert.equal(isUneditedProposal("imported", balances, { ...deInitial, btc: "0,00000004" }, "de"), false);
  assert.equal(isUneditedProposal("imported", balances, { ...enInitial, eur: "1234.57" }, "en"), false);
  assert.equal(isUneditedProposal("unreconciled", balances, deInitial, "de"), false);
  assert.equal(isUneditedProposal("reconciled", balances, enInitial, "en"), false);
  assert.equal(isUneditedProposal("imported", [], {}, "de"), false);

  const withNegative = [...balances, { asset_id: "eth", held: "-0.1", typed: null }];
  assert.equal(isUneditedProposal("imported", withNegative, initialHoldingValues(withNegative, "de"), "de"), false);
});
