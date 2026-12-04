"use client";

// The box to type a price (phase 10 §7.14, mockup 33g frames 8c, 8d, 14b: a fund without a
// daily price; 33i frame 10 uses the same box for a coin). „Kurs selbst eintragen“, a label with
// the day, the field with a grey example and the € sign inside, a line under it naming the units
// the price applies to, and „Kurs speichern“, grey until a price is typed. It posts to the same
// endpoint as Overview's `PriceForms` (POST /assets/{id}/prices, a price typed by a person, D167
// amended 13 Nov 2026), on the server's day, so the asset counts at that price from that day.
//
// The line under the field shows the typed price, never units × price: that product is a euro
// figure, and every euro figure is the server's (principle 1). Once saved, the panel's own
// calculation shows the value the server computed with it.
//
// `usePriceBox` hands back the field and the button apart, so a panel can put the field inside
// its „So behebt ihr es“ step and the button under the step, as the mockup draws it; `PriceBox`
// draws both together.
import { type FormEvent, type ReactNode, useId, useState } from "react";

import { api, ok } from "@/api/client";
import { decimalInput, toDecimalString } from "@/components/input";
import { Button } from "@/components/kit";
import { Notice } from "@/components/ui";
import { useFormat, useT } from "@/i18n";
import { priceBoxText } from "@/i18n/etfTab";
import { ErrorNotice } from "@/lib/ErrorNotice";

import "./priceBox.css";

export type PriceBoxProps = {
  assetId: string;
  /** The day the price is for (ISO), the server's today. */
  day: string;
  /** The day as the label shows it („29. Nov.“). */
  dayLabel: string;
  /** What the price multiplies, already formatted („42 Anteile“, „0,5 BTC“). */
  unitsText: string;
  /** The field's grey example as a decimal string („44.80“); none: no example. */
  example?: string | null;
  /** The label over the field; by default „Kurs je Anteil am <day>“. */
  label?: string;
  onSaved: () => void;
};

/** The field and the button, apart (see the file header). */
export function usePriceBox({ assetId, day, dayLabel, unitsText, example, label, onSaved }: PriceBoxProps): {
  field: ReactNode;
  button: ReactNode;
} {
  const w = useT(priceBoxText);
  const f = useFormat();
  const id = useId();
  const formId = `${id}-form`;
  const [price, setPrice] = useState(decimalInput(null));
  const [invalid, setInvalid] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const parsed = price.trim() ? toDecimalString(price, 8) : null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (parsed == null) return;
    if (!parsed.ok) {
      setInvalid(parsed.message);
      return;
    }
    setInvalid(null);
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await ok(api.POST("/api/assets/{asset_id}/prices", { params: { path: { asset_id: assetId } }, body: { on: day, price_eur: parsed.value } }));
      setSaved(true);
      setPrice("");
      onSaved();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const typed = parsed?.ok ? parsed.value : null;
  const field = (
    <form id={formId} className="pb-box" onSubmit={(event) => void submit(event)} noValidate>
      <p className="pb-title">{w.title}</p>
      <label className="pb-label" htmlFor={`${id}-price`}>
        {label ?? w.perUnitOn(dayLabel)}
      </label>
      <div className="pb-field" data-invalid={invalid ? "true" : undefined}>
        <input
          id={`${id}-price`}
          inputMode="decimal"
          autoComplete="off"
          value={price}
          placeholder={example ? w.example(f.decimal(example.replace(/(\.\d\d\d*?)0+$/, "$1"), 2)) : undefined}
          onChange={(event) => {
            setPrice(event.target.value);
            setInvalid(null);
            setSaved(false);
          }}
          aria-invalid={invalid ? true : undefined}
          aria-describedby={invalid ? `${id}-error` : undefined}
        />
        <span className="pb-eur" aria-hidden="true">
          €
        </span>
      </div>
      {invalid ? (
        <p id={`${id}-error`} className="pb-error">
          {invalid}
        </p>
      ) : null}
      <span className="pb-line">
        <span>{typed ? w.timesPrice(unitsText, f.money(typed)) : w.times(unitsText)}</span>
        <b>{w.valueToday}</b>
      </span>
      {saved ? <Notice>{w.saved}</Notice> : null}
      <ErrorNotice error={error} />
    </form>
  );
  const button = (
    <div className="pb-save">
      <Button type="submit" form={formId} disabled={busy || parsed == null}>
        {busy ? w.saving : w.save}
      </Button>
    </div>
  );
  return { field, button };
}

/** „oder“ between two rules: between „Kursquelle wählen“ and the box. */
export function PriceBoxOr() {
  const w = useT(priceBoxText);
  return (
    <p className="pb-or">
      {w.or}
    </p>
  );
}

/** The box with its button under it. */
export function PriceBox(props: PriceBoxProps) {
  const { field, button } = usePriceBox(props);
  return (
    <>
      {field}
      {button}
    </>
  );
}
