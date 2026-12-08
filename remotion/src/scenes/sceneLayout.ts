import type { MotionTheme } from "../themes";
import type { SpeakerLayout } from "../types";

export interface SceneSafeFrame {
  top: number;
  right: number;
  bottom: number;
  left: number;
  isCompact: boolean;
}

/**
 * Shared safe-zone coordinate resolver so cutaway scenes never collide with
 * top chrome, cinema letterboxes, or CameraStage (`split_top`, `pip_tr`, `medallion`).
 */
export function getSceneSafeFrame(
  theme: MotionTheme,
  speakerLayout: SpeakerLayout | undefined,
  height: number
): SceneSafeFrame {
  const isCompact = height < 1400;
  const layout = speakerLayout || "hidden";

  if (theme.archetype === "cinema_luxury") {
    return {
      top: isCompact ? 96 : 152,
      bottom: isCompact ? 96 : 152,
      left: isCompact ? 64 : 82,
      right: isCompact ? 64 : 82,
      isCompact,
    };
  }

  if (theme.archetype === "swiss_brutalist") {
    const hasCam = layout !== "hidden";
    const camBottom =
      layout === "split_top"
        ? isCompact
          ? 445
          : 730
        : hasCam
          ? isCompact
            ? 250
            : 378
          : isCompact
            ? 92
            : 132;
    return {
      top: camBottom,
      bottom: isCompact ? 52 : 76,
      left: isCompact ? 48 : 64,
      right: isCompact ? 48 : 64,
      isCompact,
    };
  }

  if (theme.archetype === "editorial_magazine") {
    const camBottom =
      layout === "split_top"
        ? isCompact
          ? 440
          : 736
        : layout === "pip_tr"
          ? isCompact
            ? 290
            : 486
          : layout === "medallion"
            ? isCompact
              ? 240
              : 350
            : isCompact
              ? 88
              : 130;
    return {
      top: camBottom,
      bottom: isCompact ? 64 : 92,
      left: isCompact ? 56 : 68,
      right: isCompact ? 56 : 68,
      isCompact,
    };
  }

  if (theme.archetype === "tech_hud") {
    const camBottom =
      layout === "split_top"
        ? isCompact
          ? 440
          : 736
        : layout === "pip_tr"
          ? isCompact
            ? 290
            : 492
          : layout === "medallion"
            ? isCompact
              ? 240
              : 360
            : isCompact
              ? 92
              : 136;
    return {
      top: camBottom,
      bottom: isCompact ? 64 : 96,
      left: isCompact ? 52 : 64,
      right: isCompact ? 52 : 64,
      isCompact,
    };
  }

  // saas_bento
  const camBottom =
    layout === "split_top"
      ? isCompact
        ? 440
        : 732
      : layout === "pip_tr"
        ? isCompact
          ? 280
          : 472
        : layout === "medallion"
          ? isCompact
            ? 230
            : 350
          : isCompact
            ? 84
            : 120;
  return {
    top: camBottom,
    bottom: isCompact ? 60 : 92,
    left: isCompact ? 52 : 64,
    right: isCompact ? 52 : 64,
    isCompact,
  };
}
