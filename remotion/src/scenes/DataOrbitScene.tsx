import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import type { MotionTheme } from "../themes";
import type { MotionScene, SpeakerLayout } from "../types";
import { getSceneSafeFrame } from "./sceneLayout";

interface Props {
  scene: MotionScene;
  theme: MotionTheme;
  durationFrames: number;
  speakerLayout?: SpeakerLayout;
}

/**
 * 5 theme-native DataOrbit numeral & metric visual presentations.
 */
export const DataOrbitScene: React.FC<Props> = ({
  scene,
  theme,
  durationFrames,
  speakerLayout,
}) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const safe = getSceneSafeFrame(theme, speakerLayout, height);
  const { isCompact } = safe;

  const enter = spring({ frame, fps, config: theme.springConfig });
  const countT = interpolate(frame, [2, Math.max(18, Math.round(durationFrames * 0.48))], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  const numericTarget = typeof scene.metric_value === "number" ? scene.metric_value : 90;
  const animatedVal = numericTarget * countT;
  const isInt = Math.abs(numericTarget - Math.round(numericTarget)) < 1e-6;
  const formattedVal = isInt ? Math.round(animatedVal).toLocaleString("en-US") : animatedVal.toFixed(1);
  const displayStr =
    scene.metric_value !== undefined
      ? `${scene.metric_prefix || ""}${formattedVal}${scene.metric_suffix || ""}`
      : scene.metric_display || "90%";

  const numFontSize = isCompact ? 104 : displayStr.length > 6 ? 116 : 148;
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

  if (theme.archetype === "tech_hud") {
    return (
      <div style={shellStyle}>
        <div
          style={{
            padding: isCompact ? "28px" : "44px 40px",
            borderRadius: 22,
            backgroundColor: theme.surfaceElevated,
            border: `2px solid ${theme.borderStrong}`,
            boxShadow: "0 24px 60px rgba(0,0,0,0.6), 0 0 38px rgba(34,211,238,0.18)",
          }}
        >
          <div style={{ fontFamily: theme.monoFont, fontSize: 18, color: theme.accentSecondary, marginBottom: 12 }}>
            // TELEMETRY_METRIC
          </div>
          <div
            style={{
              fontFamily: theme.monoFont,
              fontSize: numFontSize,
              fontWeight: 800,
              lineHeight: 0.98,
              color: theme.accentSecondary,
              textShadow: "0 0 28px rgba(34,211,238,0.35)",
              opacity: enter,
            }}
          >
            {displayStr}
          </div>
          <div style={{ marginTop: 22, fontFamily: theme.headlineFont, fontSize: isCompact ? 36 : 46, fontWeight: 700, color: theme.text }}>
            {scene.title || "Angka utama di balik cerita."}
          </div>
          {scene.subline && (
            <div style={{ marginTop: 14, fontFamily: theme.bodyFont, fontSize: 26, color: theme.textMuted }}>{scene.subline}</div>
          )}
        </div>
      </div>
    );
  }

  if (theme.archetype === "swiss_brutalist") {
    return (
      <div style={shellStyle}>
        <div
          style={{
            padding: isCompact ? "28px" : "42px 38px",
            backgroundColor: theme.accentSecondary,
            border: "4.5px solid #111111",
            boxShadow: "12px 12px 0 #111111",
          }}
        >
          <div
            style={{
              fontFamily: theme.displayFont,
              fontSize: isCompact ? 116 : 156,
              lineHeight: 0.95,
              color: "#111111",
              opacity: enter,
            }}
          >
            {displayStr}
          </div>
          <div
            style={{
              marginTop: 20,
              paddingTop: 18,
              borderTop: "4px solid #111111",
              fontFamily: theme.headlineFont,
              fontSize: isCompact ? 34 : 44,
              fontWeight: 800,
              color: "#111111",
            }}
          >
            {(scene.title || "Angka utama di balik cerita.").toUpperCase()}
          </div>
          {scene.subline && (
            <div style={{ marginTop: 12, fontFamily: theme.bodyFont, fontSize: 25, fontWeight: 600, color: "#111111" }}>{scene.subline}</div>
          )}
        </div>
      </div>
    );
  }

  if (theme.archetype === "saas_bento") {
    return (
      <div style={shellStyle}>
        <div
          style={{
            padding: isCompact ? "30px" : "44px 40px",
            borderRadius: 28,
            backgroundColor: "#FFFFFF",
            border: "1px solid rgba(15,23,42,0.08)",
            boxShadow: "0 24px 60px rgba(79,70,229,0.14)",
          }}
        >
          <div
            style={{
              fontFamily: theme.displayFont,
              fontSize: numFontSize,
              fontWeight: 800,
              lineHeight: 1.0,
              letterSpacing: "-0.04em",
              color: theme.accent,
              opacity: enter,
            }}
          >
            {displayStr}
          </div>
          <div style={{ marginTop: 22, fontFamily: theme.displayFont, fontSize: isCompact ? 36 : 46, fontWeight: 700, color: theme.text }}>
            {scene.title || "Angka utama di balik cerita."}
          </div>
          {scene.subline && (
            <div style={{ marginTop: 14, fontFamily: theme.bodyFont, fontSize: 26, color: theme.textMuted }}>{scene.subline}</div>
          )}
        </div>
      </div>
    );
  }

  if (theme.archetype === "cinema_luxury") {
    return (
      <div style={{ ...shellStyle, alignItems: "center", textAlign: "center" }}>
        <div
          style={{
            width: "100%",
            padding: isCompact ? "34px 28px" : "52px 44px",
            borderTop: "1.5px solid rgba(224,177,90,0.48)",
            borderBottom: "1.5px solid rgba(224,177,90,0.48)",
            backgroundColor: "rgba(8,10,16,0.64)",
          }}
        >
          <div
            style={{
              fontFamily: theme.serifFont,
              fontStyle: "italic",
              fontSize: isCompact ? 116 : 158,
              fontWeight: 700,
              lineHeight: 0.98,
              color: theme.accent,
              textShadow: "0 0 36px rgba(224,177,90,0.4)",
              opacity: enter,
            }}
          >
            {displayStr}
          </div>
          <div style={{ marginTop: 24, fontFamily: theme.headlineFont, fontSize: isCompact ? 38 : 48, fontWeight: 700, color: theme.text }}>
            {scene.title || "Angka utama di balik cerita."}
          </div>
          {scene.subline && (
            <div style={{ marginTop: 16, fontFamily: theme.bodyFont, fontSize: 26, color: theme.textMuted }}>{scene.subline}</div>
          )}
        </div>
      </div>
    );
  }

  // editorial_magazine: centered serif numeral + clean headline on dark documentary veil
  return (
    <div style={{ ...shellStyle, alignItems: "center", textAlign: "center", justifyContent: "center" }}>
      <div
        style={{
          fontFamily: theme.serifFont,
          fontStyle: "italic",
          fontSize: numFontSize,
          fontWeight: 400,
          lineHeight: 0.98,
          letterSpacing: "-0.02em",
          color: theme.accent,
          textShadow: "0 10px 36px rgba(0, 0, 0, 0.65)",
          opacity: enter,
          transform: `translateY(${(1 - enter) * 20}px)`,
        }}
      >
        {displayStr}
      </div>
      <div
        style={{
          marginTop: 26,
          fontFamily: theme.headlineFont,
          fontSize: isCompact ? 38 : 50,
          fontWeight: 700,
          lineHeight: 1.16,
          color: theme.text,
          textShadow: "0 8px 28px rgba(0, 0, 0, 0.6)",
        }}
      >
        {scene.title || "Angka utama di balik cerita."}
      </div>
      {scene.subline && (
        <div
          style={{
            marginTop: 18,
            fontFamily: theme.bodyFont,
            fontSize: isCompact ? 22 : 28,
            fontWeight: 500,
            color: theme.textMuted,
          }}
        >
          {scene.subline}
        </div>
      )}
    </div>
  );
};
