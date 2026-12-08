import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { AnimatedCheckmark } from "../components/SvgMotionPrimitives";
import type { MotionTheme } from "../themes";
import type { ChecklistItem, MotionScene, SpeakerLayout } from "../types";
import { getSceneSafeFrame } from "./sceneLayout";

interface Props {
  scene: MotionScene;
  theme: MotionTheme;
  durationFrames: number;
  speakerLayout?: SpeakerLayout;
}

/**
 * 5 theme-specific interactive checklist layouts adhering strictly to theme safe zones.
 */
export const CursorUiScene: React.FC<Props> = ({
  scene,
  theme,
  durationFrames,
  speakerLayout,
}) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const safe = getSceneSafeFrame(theme, speakerLayout, height);
  const { isCompact } = safe;

  const items: ChecklistItem[] = (
    scene.checklist && scene.checklist.length > 0
      ? scene.checklist
      : [
          { label: "Tetapkan satu komitmen kecil" },
          { label: "Eksekusi tanpa alasan" },
          { label: "Bangun bukti ke diri sendiri" },
        ]
  ).slice(0, 3);

  const tickFrames = [
    Math.round(durationFrames * 0.18),
    Math.round(durationFrames * 0.44),
    Math.round(durationFrames * 0.68),
  ];

  const shellStyle: React.CSSProperties = {
    position: "absolute",
    top: safe.top,
    right: safe.right,
    bottom: safe.bottom,
    left: safe.left,
    display: "flex",
    flexDirection: "column",
    justifyContent: "center",
    pointerEvents: "none",
  };

  const renderRows = (opts: { carded?: boolean; brutalist?: boolean; centered?: boolean }) =>
    items.map((item, idx) => {
      const checkAt = tickFrames[idx] ?? 10 + idx * 14;
      const isChecked = frame >= checkAt;
      const itemSpring = spring({
        frame: Math.max(0, frame - idx * 5),
        fps,
        config: theme.springConfig,
      });

      return (
        <div
          key={`${item.label}-${idx}`}
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: opts.centered ? "center" : "flex-start",
            gap: 20,
            padding: opts.carded ? (isCompact ? "18px 22px" : "24px 28px") : isCompact ? "16px 0" : "24px 0",
            borderRadius: opts.brutalist ? 0 : opts.carded ? 22 : 0,
            backgroundColor: opts.brutalist
              ? isChecked
                ? theme.accentSecondary
                : "#FFFFFF"
              : opts.carded
                ? theme.surfaceElevated
                : "transparent",
            border: opts.brutalist
              ? "4px solid #111111"
              : opts.carded
                ? `1.5px solid ${isChecked ? theme.borderStrong : theme.border}`
                : "none",
            borderBottom: !opts.carded && !opts.brutalist ? `1.5px solid ${theme.border}` : undefined,
            boxShadow: opts.brutalist
              ? "8px 8px 0 #111111"
              : opts.carded && !theme.isDark
                ? "0 12px 30px rgba(15,23,42,0.08)"
                : "none",
            opacity: itemSpring * (isChecked || opts.brutalist ? 1 : 0.78),
            transform: `translateY(${(1 - itemSpring) * 20}px)`,
          }}
        >
          <AnimatedCheckmark checkedAtFrame={checkAt} theme={theme} size={38} />
          <div
            style={{
              fontFamily: opts.brutalist ? theme.headlineFont : theme.headlineFont,
              fontSize: isCompact ? 30 : 38,
              fontWeight: opts.brutalist ? 800 : 700,
              lineHeight: 1.2,
              color: opts.brutalist ? "#111111" : isChecked ? theme.text : theme.textMuted,
            }}
          >
            {opts.brutalist ? item.label.toUpperCase() : item.label}
          </div>
        </div>
      );
    });

  const isCarded = theme.archetype === "tech_hud" || theme.archetype === "saas_bento";
  const isBrutalist = theme.archetype === "swiss_brutalist";
  const isLuxury = theme.archetype === "cinema_luxury";

  return (
    <div style={shellStyle}>
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          gap: isCompact ? 16 : 24,
          padding: isLuxury ? "38px 32px" : 0,
          borderTop: isLuxury ? "1.5px solid rgba(224,177,90,0.48)" : undefined,
          borderBottom: isLuxury ? "1.5px solid rgba(224,177,90,0.48)" : undefined,
          backgroundColor: isLuxury ? "rgba(8,10,16,0.64)" : undefined,
        }}
      >
        {scene.title && (
          <div
            style={{
              fontFamily: isLuxury ? theme.serifFont : isBrutalist ? theme.displayFont : theme.headlineFont,
              fontSize: isCompact ? 34 : 44,
              fontWeight: 700,
              color: theme.archetype === "tech_hud" ? theme.accentSecondary : theme.textMuted,
              textAlign: isLuxury ? "center" : "left",
            }}
          >
            {isBrutalist ? scene.title.toUpperCase() : scene.title}
          </div>
        )}
        <div style={{ display: "flex", flexDirection: "column", gap: isCompact ? 14 : 20 }}>
          {renderRows({ carded: isCarded, brutalist: isBrutalist, centered: isLuxury })}
        </div>
        {scene.subline && (
          <div
            style={{
              marginTop: 12,
              fontFamily: theme.serifFont,
              fontStyle: "italic",
              fontSize: 28,
              color: theme.accent,
              textAlign: isLuxury ? "center" : "left",
              opacity: interpolate(frame, [tickFrames[1], tickFrames[2] + 8], [0, 1], {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
              }),
            }}
          >
            {scene.subline}
          </div>
        )}
      </div>
    </div>
  );
};
