"use client";

// Einstellungen › „Darstellung & Sprache“ (phase 10 D283, D284, §7.40 D562, mockup 35f frame 2):
// light or dark and the language as two cards, both stored on this device only (localStorage),
// so each phone or computer keeps its own. The page's palette and language change at once; the
// root layout's script applies them before the first paint on the next load.
import { PanelBody, PanelHead, SegSwitch } from "@/components/kit";
import { setLocale, useLocale, useT } from "@/i18n";
import { settings } from "@/i18n/settings";
import { settingsForms } from "@/i18n/settingsForms";
import { setTheme, useTheme, type Theme } from "@/lib/theme";

import { Panel } from "./parts";

export function AppearanceSettings() {
  const t = useT(settings);
  const forms = useT(settingsForms);
  const theme = useTheme();
  const locale = useLocale();

  return (
    <>
      <PanelHead eyebrow={forms.eyebrowSettings} />
      <PanelBody>
        <Panel tone="kf" letter="D" title={t.appearance} className="st-choice">
          <SegSwitch<Theme>
            label={t.appearance}
            value={theme}
            onChange={setTheme}
            tone="kf"
            options={[
              { value: "system", label: t.themeSystem },
              { value: "light", label: t.themeLight },
              { value: "dark", label: t.themeDark },
            ]}
          />
          <p className="st-text">{t.themeNote}</p>
        </Panel>
        <Panel tone="kf" letter="S" title={t.language} className="st-choice">
          <SegSwitch<"de" | "en">
            label={t.language}
            value={locale}
            onChange={setLocale}
            tone="kf"
            options={[
              { value: "de", label: <span lang="de">{t.languageGerman}</span> },
              { value: "en", label: <span lang="en">{t.languageEnglish}</span> },
            ]}
          />
          <p className="st-text">{t.languageNote}</p>
        </Panel>
      </PanelBody>
    </>
  );
}
