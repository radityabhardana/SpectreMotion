import type { MotionThemeId, SpeakerLayout } from "./types";

export type ThemeArchetype =
  | "editorial_magazine"
  | "tech_hud"
  | "swiss_brutalist"
  | "saas_bento"
  | "cinema_luxury";

export interface SpringConfig {
  damping: number;
  stiffness: number;
  mass: number;
}

export interface MotionTheme {
  id: MotionThemeId;
  name: string;
  archetype: ThemeArchetype;
  cutawaySpeakerLayout: SpeakerLayout;
  badgeLabel: string;
  springConfig: SpringConfig;
  isDark: boolean;
  bg: string;
  bgSecondary: string;
  surface: string;
  surfaceElevated: string;
  border: string;
  borderStrong: string;
  text: string;
  textMuted: string;
  accent: string;
  accentSecondary: string;
  accentSoft: string;
  accentText: string;
  danger: string;
  dangerSoft: string;
  success: string;
  successSoft: string;
  highlightBrush: string;
  gridColor: string;
  glowColor: string;
  videoVignette: string;
  displayFont: string;
  serifFont: string;
  headlineFont: string;
  bodyFont: string;
  monoFont: string;
  cardRadius: number;
  brutalist?: boolean;
}

export const MOTION_THEMES: Record<MotionThemeId, MotionTheme> = {
  claude_editorial: {
    id: "claude_editorial",
    name: "Claude Editorial",
    archetype: "editorial_magazine",
    cutawaySpeakerLayout: "hidden",
    badgeLabel: "",
    springConfig: { damping: 28, stiffness: 120, mass: 1.0 },
    isDark: true,
    bg: "#09090B",
    bgSecondary: "#121216",
    surface: "rgba(18, 18, 22, 0.72)",
    surfaceElevated: "rgba(24, 24, 28, 0.86)",
    border: "rgba(255, 255, 255, 0.10)",
    borderStrong: "rgba(255, 255, 255, 0.22)",
    text: "#F5F5F4",
    textMuted: "rgba(245, 245, 244, 0.56)",
    accent: "#F0CF8E",
    accentSecondary: "#D4D4D8",
    accentSoft: "rgba(240, 207, 142, 0.14)",
    accentText: "#09090B",
    danger: "#DC3C2E",
    dangerSoft: "rgba(220, 60, 46, 0.13)",
    success: "#2A7A5B",
    successSoft: "rgba(42, 122, 91, 0.14)",
    highlightBrush: "rgba(240, 207, 142, 0.24)",
    gridColor: "rgba(255, 255, 255, 0.05)",
    glowColor: "rgba(240, 207, 142, 0.14)",
    videoVignette:
      "linear-gradient(180deg, rgba(6,6,8,0.12) 0%, rgba(6,6,8,0.0) 22%, rgba(6,6,8,0.0) 58%, rgba(6,6,8,0.48) 80%, rgba(6,6,8,0.82) 100%)",
    displayFont: '"Instrument Serif", Georgia, "Times New Roman", serif',
    serifFont: '"Instrument Serif", Georgia, "Times New Roman", serif',
    headlineFont: '"Inter", "Plus Jakarta Sans", system-ui, sans-serif',
    bodyFont: '"Inter", "Manrope", system-ui, sans-serif',
    monoFont: '"JetBrains Mono", ui-monospace, monospace',
    cardRadius: 16,
  },
  darkroom_tech: {
    id: "darkroom_tech",
    name: "Darkroom Tech",
    archetype: "tech_hud",
    cutawaySpeakerLayout: "pip_tr",
    badgeLabel: "SYS // LIVE",
    springConfig: { damping: 18, stiffness: 210, mass: 0.8 },
    isDark: true,
    bg: "#07080F",
    bgSecondary: "#0F1220",
    surface: "rgba(15, 19, 34, 0.88)",
    surfaceElevated: "rgba(22, 28, 48, 0.94)",
    border: "rgba(129, 140, 248, 0.24)",
    borderStrong: "rgba(56, 189, 248, 0.55)",
    text: "#F5F7FF",
    textMuted: "#94A3B8",
    accent: "#818CF8",
    accentSecondary: "#22D3EE",
    accentSoft: "rgba(56, 189, 248, 0.16)",
    accentText: "#07080F",
    danger: "#F43F5E",
    dangerSoft: "rgba(244, 63, 94, 0.18)",
    success: "#34D399",
    successSoft: "rgba(52, 211, 153, 0.16)",
    highlightBrush: "rgba(56, 189, 248, 0.34)",
    gridColor: "rgba(56, 189, 248, 0.16)",
    glowColor: "rgba(129, 140, 248, 0.32)",
    videoVignette:
      "linear-gradient(180deg, rgba(7,8,15,0.48) 0%, rgba(7,8,15,0.06) 36%, rgba(7,8,15,0.28) 64%, rgba(7,8,15,0.92) 100%)",
    displayFont: '"Plus Jakarta Sans", "Inter", system-ui, sans-serif',
    serifFont: 'Georgia, "Times New Roman", serif',
    headlineFont: '"Plus Jakarta Sans", "Inter", system-ui, sans-serif',
    bodyFont: '"Inter", system-ui, sans-serif',
    monoFont: '"JetBrains Mono", ui-monospace, monospace',
    cardRadius: 18,
  },
  paper_brutalist: {
    id: "paper_brutalist",
    name: "Paper Brutalist",
    archetype: "swiss_brutalist",
    cutawaySpeakerLayout: "medallion",
    badgeLabel: "ISSUE // 01",
    springConfig: { damping: 15, stiffness: 280, mass: 0.78 },
    isDark: false,
    bg: "#F2EDE0",
    bgSecondary: "#E6DFCE",
    surface: "#FFFFFF",
    surfaceElevated: "#FFFFFF",
    border: "#111111",
    borderStrong: "#111111",
    text: "#111111",
    textMuted: "#3E3B35",
    accent: "#E8421B",
    accentSecondary: "#FACC15",
    accentSoft: "rgba(250, 204, 21, 0.35)",
    accentText: "#FFFFFF",
    danger: "#D92D20",
    dangerSoft: "rgba(217, 45, 32, 0.14)",
    success: "#15803D",
    successSoft: "rgba(21, 128, 61, 0.14)",
    highlightBrush: "#FACC15",
    gridColor: "rgba(17, 17, 17, 0.10)",
    glowColor: "rgba(232, 66, 27, 0.14)",
    videoVignette:
      "linear-gradient(180deg, rgba(12,12,12,0.34) 0%, rgba(12,12,12,0.04) 36%, rgba(12,12,12,0.22) 64%, rgba(12,12,12,0.86) 100%)",
    displayFont: '"Anton", "Montserrat", sans-serif',
    serifFont: 'Georgia, "Times New Roman", serif',
    headlineFont: '"Montserrat", "Plus Jakarta Sans", system-ui, sans-serif',
    bodyFont: '"Inter", system-ui, sans-serif',
    monoFont: '"JetBrains Mono", ui-monospace, monospace',
    cardRadius: 4,
    brutalist: true,
  },
  clean_saas: {
    id: "clean_saas",
    name: "Clean SaaS",
    archetype: "saas_bento",
    cutawaySpeakerLayout: "pip_tr",
    badgeLabel: "FRAMEWORK",
    springConfig: { damping: 18, stiffness: 215, mass: 0.85 },
    isDark: false,
    bg: "#F8FAFC",
    bgSecondary: "#EEF2F7",
    surface: "#FFFFFF",
    surfaceElevated: "#FFFFFF",
    border: "rgba(15, 23, 42, 0.10)",
    borderStrong: "rgba(79, 70, 229, 0.28)",
    text: "#0F172A",
    textMuted: "#64748B",
    accent: "#4F46E5",
    accentSecondary: "#0EA5E9",
    accentSoft: "rgba(79, 70, 229, 0.12)",
    accentText: "#FFFFFF",
    danger: "#E11D48",
    dangerSoft: "rgba(225, 29, 72, 0.12)",
    success: "#059669",
    successSoft: "rgba(5, 150, 105, 0.13)",
    highlightBrush: "rgba(165, 180, 252, 0.45)",
    gridColor: "rgba(15, 23, 42, 0.05)",
    glowColor: "rgba(79, 70, 229, 0.18)",
    videoVignette:
      "linear-gradient(180deg, rgba(15,23,42,0.26) 0%, rgba(15,23,42,0.04) 38%, rgba(15,23,42,0.20) 66%, rgba(15,23,42,0.84) 100%)",
    displayFont: '"Poppins", "Plus Jakarta Sans", sans-serif',
    serifFont: 'Georgia, "Times New Roman", serif',
    headlineFont: '"Plus Jakarta Sans", "Inter", system-ui, sans-serif',
    bodyFont: '"Inter", "Manrope", system-ui, sans-serif',
    monoFont: '"JetBrains Mono", ui-monospace, monospace',
    cardRadius: 26,
  },
  midnight_gold: {
    id: "midnight_gold",
    name: "Midnight Gold",
    archetype: "cinema_luxury",
    cutawaySpeakerLayout: "hidden",
    badgeLabel: "CHAPTER I",
    springConfig: { damping: 26, stiffness: 115, mass: 1.05 },
    isDark: true,
    bg: "#07080B",
    bgSecondary: "#10131C",
    surface: "rgba(16, 19, 28, 0.88)",
    surfaceElevated: "rgba(23, 27, 39, 0.94)",
    border: "rgba(224, 177, 90, 0.22)",
    borderStrong: "rgba(224, 177, 90, 0.52)",
    text: "#F6F1E7",
    textMuted: "#B0A899",
    accent: "#E0B15A",
    accentSecondary: "#6EE7B7",
    accentSoft: "rgba(224, 177, 90, 0.16)",
    accentText: "#07080B",
    danger: "#EF4444",
    dangerSoft: "rgba(239, 68, 68, 0.18)",
    success: "#34D399",
    successSoft: "rgba(52, 211, 153, 0.16)",
    highlightBrush: "rgba(224, 177, 90, 0.34)",
    gridColor: "rgba(246, 241, 231, 0.055)",
    glowColor: "rgba(224, 177, 90, 0.24)",
    videoVignette:
      "linear-gradient(180deg, rgba(7,8,11,0.52) 0%, rgba(7,8,11,0.08) 34%, rgba(7,8,11,0.26) 64%, rgba(7,8,11,0.94) 100%)",
    displayFont: 'Georgia, "Times New Roman", serif',
    serifFont: 'Georgia, "Times New Roman", serif',
    headlineFont: '"Plus Jakarta Sans", "Inter", system-ui, sans-serif',
    bodyFont: '"Manrope", "Inter", system-ui, sans-serif',
    monoFont: '"JetBrains Mono", ui-monospace, monospace',
    cardRadius: 18,
  },
};

export function getTheme(id?: string): MotionTheme {
  if (id && id in MOTION_THEMES) {
    return MOTION_THEMES[id as MotionThemeId];
  }
  return MOTION_THEMES.claude_editorial;
}
