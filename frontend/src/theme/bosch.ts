/**
 * Bosch look for the console.
 *
 * The screens are built from Cloudscape components. This file re-themes those
 * components to the Bosch web application language: white canvas, square
 * corners, one interaction blue, signal colours for status only, Bosch Sans
 * with Arial as the fallback. Layout chrome (stripe, header, navigation) is in
 * BoschHeader.tsx and bosch.css.
 */
import { applyMode, Mode } from "@cloudscape-design/global-styles";
import { applyTheme } from "@cloudscape-design/components/theming";

const pair = (light: string, dark: string) => ({ light, dark });

const ACCENT = pair("#007bc0", "#56b0ff");
const ACCENT_HOVER = pair("#00629a", "#7ebdff");
const ACCENT_PRESS = pair("#004975", "#a4d0ff");
const ACCENT_WASH = pair("#e8f1ff", "#0e2a45");
const LAYOUT = pair("#e7edf4", "#0b0e12");
const CANVAS = pair("#ffffff", "#161b22");
const INK = pair("#101418", "#f2f5f8");
const INK_2 = pair("#4a5560", "#b7c0c9");
const RULE = pair("#d5dee8", "#2c3540");
const FIELD = pair("#f4f7fb", "#10151b");
const RADIUS = "14px";
const PILL = "999px";

export function applyBoschTheme(): void {
  applyTheme({
    theme: {
      tokens: {
        fontFamilyBase: '"Bosch Sans", Arial, Helvetica, sans-serif',
        fontFamilyMonospace: '"Bosch Sans Mono", "SF Mono", Consolas, monospace',

        colorBackgroundLayoutMain: LAYOUT,
        colorBackgroundContainerContent: CANVAS,
        colorBackgroundContainerHeader: CANVAS,
        colorBackgroundInputDefault: FIELD,
        colorTextBodyDefault: INK,
        colorTextHeadingDefault: INK,
        colorTextBodySecondary: INK_2,
        colorBorderDividerDefault: RULE,
        colorBorderDividerSecondary: RULE,
        colorBorderContainerTop: RULE,
        colorBorderInputDefault: pair("#71777c", "#8a9299"),
        colorBorderControlDefault: pair("#71777c", "#8a9299"),

        colorTextAccent: ACCENT,
        colorTextLinkDefault: ACCENT,
        colorTextLinkHover: ACCENT_HOVER,
        colorTextInteractiveActive: ACCENT,
        colorBackgroundButtonPrimaryDefault: ACCENT,
        colorBackgroundButtonPrimaryHover: ACCENT_HOVER,
        colorBackgroundButtonPrimaryActive: ACCENT_PRESS,
        colorBorderButtonNormalDefault: ACCENT,
        colorBorderButtonNormalHover: ACCENT_HOVER,
        colorTextButtonNormalDefault: ACCENT,
        colorTextButtonNormalHover: ACCENT_HOVER,
        colorBackgroundControlChecked: ACCENT,
        colorBackgroundSegmentActive: ACCENT,
        colorBorderSegmentActive: ACCENT,
        colorBorderInputFocused: ACCENT,
        colorBorderItemFocused: ACCENT,
        colorBorderItemSelected: ACCENT,
        colorBackgroundItemSelected: ACCENT_WASH,
        colorBackgroundProgressBarValueDefault: ACCENT,
        colorBackgroundNotificationBlue: ACCENT,

        colorTextStatusInfo: ACCENT,
        colorTextStatusSuccess: pair("#00884a", "#37c97f"),
        colorTextStatusWarning: pair("#7a5a00", "#ffcf00"),
        colorTextStatusError: pair("#c7000a", "#ff7a7f"),

        borderRadiusAlert: RADIUS,
        borderRadiusBadge: PILL,
        borderRadiusButton: RADIUS,
        borderRadiusContainer: RADIUS,
        borderRadiusControlDefaultFocusRing: RADIUS,
        borderRadiusDropdown: RADIUS,
        borderRadiusFlashbar: RADIUS,
        borderRadiusInput: RADIUS,
        borderRadiusItem: RADIUS,
        borderRadiusPopover: RADIUS,
        borderRadiusTabsFocusRing: RADIUS,
        borderRadiusTiles: RADIUS,
        borderRadiusToken: PILL,
        borderRadiusTutorialPanelItem: RADIUS,
      },
    },
  });
}

export type ThemeMode = "light" | "dark";
const KEY = "codekb-theme";

function stored(): ThemeMode | null {
  try {
    const value = window.localStorage.getItem(KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch {
    return null;
  }
}

/** The saved choice, else whatever the operating system prefers. */
export function currentMode(): ThemeMode {
  const saved = stored();
  if (saved) return saved;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function setMode(mode: ThemeMode, remember = true): void {
  applyMode(mode === "dark" ? Mode.Dark : Mode.Light);
  document.documentElement.dataset.theme = mode;
  if (remember) {
    try {
      window.localStorage.setItem(KEY, mode);
    } catch {
      /* storage unavailable: the choice lasts for this visit only */
    }
  }
}

export function initBoschTheme(): void {
  applyBoschTheme();
  setMode(currentMode(), false);
}
