export type MotionThemeId =
  | "claude_editorial"
  | "darkroom_tech"
  | "paper_brutalist"
  | "clean_saas"
  | "midnight_gold";

export type MotionMode = "hybrid" | "talking_overlay" | "faceless";

export type SpeakerLayout =
  | "hidden"
  | "medallion"
  | "split_top"
  | "pip_tr"
  | "fullscreen_punch";

export type MotionSceneType =
  | "kinetic_slam"
  | "split_flow"
  | "cursor_ui"
  | "contrast_strike"
  | "data_orbit"
  | "speaker_punch";

export type SceneTransitionType = "morph" | "wipe" | "push";

export interface MotionWord {
  text: string;
  start: number;
  end: number;
  highlight?: boolean;
  color?: string;
}

export interface FlowNode {
  badge: string;
  label: string;
  detail?: string;
  accent?: boolean;
}

export interface ChecklistItem {
  label: string;
  sublabel?: string;
  checked?: boolean;
}

export interface MotionChartBar {
  label: string;
  value: number;
  unit?: string;
  accent?: boolean;
}

export interface MotionScene {
  id: string;
  type: MotionSceneType;
  start_s: number;
  end_s: number;
  speaker_layout: SpeakerLayout;
  transition?: SceneTransitionType;
  eyebrow?: string;
  // kinetic_slam & general typography
  lines?: string[];
  highlight_word?: string;
  subline?: string;
  // split_flow (cause -> effect / steps SVG diagram)
  title?: string;
  nodes?: FlowNode[];
  // cursor_ui (interactive UI card + animated clicking cursor + progress)
  window_title?: string;
  checklist?: ChecklistItem[];
  meter_label?: string;
  meter_from?: number;
  meter_to?: number;
  // contrast_strike (strikethrough old belief -> reveal new truth)
  strike_label?: string;
  strike_text?: string;
  reveal_label?: string;
  reveal_text?: string;
  // data_orbit (radial gauge / metric / bars)
  metric_value?: number;
  metric_prefix?: string;
  metric_suffix?: string;
  metric_display?: string;
  bars?: MotionChartBar[];
  // speaker_punch (emphasis word for boxless kinetic lower-third)
  punch_word?: string;
}

/** Legacy v1 beat interface retained for backwards compatibility with older payloads. */
export type MotionBeatType =
  | "stat"
  | "chart"
  | "callout"
  | "list"
  | "kinetic_quote";

export type MotionBeatLayout = "cutaway" | "overlay";

export interface MotionBeat {
  id: string;
  type: MotionBeatType;
  layout: MotionBeatLayout;
  start_s: number;
  end_s: number;
  eyebrow?: string;
  title: string;
  subtitle?: string;
  value?: string;
  numeric_value?: number;
  value_prefix?: string;
  value_suffix?: string;
  items?: string[];
  bars?: MotionChartBar[];
}

export interface MotionWatermark {
  enabled: boolean;
  text?: string;
  position?: "tl" | "tr" | "bl" | "br";
  opacity?: number;
}

export interface MotionProps extends Record<string, unknown> {
  width: number;
  height: number;
  fps: number;
  durationInFrames: number;
  mode: MotionMode;
  theme: MotionThemeId;
  hookText: string;
  hookDurationS: number;
  showHook: boolean;
  showCaptions: boolean;
  topic?: string;
  mediaFile?: string;
  hasAudio?: boolean;
  words: MotionWord[];
  scenes?: MotionScene[];
  beats?: MotionBeat[];
  watermark?: MotionWatermark;
}
