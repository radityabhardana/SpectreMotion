import React from "react";
import { spring, useCurrentFrame, useVideoConfig } from "remotion";
import { AnimatedFlowConnector, AnimatedHighlighter } from "../components/SvgMotionPrimitives";
import type { MotionTheme } from "../themes";
import type { FlowNode, MotionScene, SpeakerLayout } from "../types";
import { getSceneSafeFrame } from "./sceneLayout";

interface Props {
  scene: MotionScene;
  theme: MotionTheme;
  durationFrames: number;
  speakerLayout?: SpeakerLayout;
}

const ROMAN = ["I", "II", "III"];

/**
 * 5 genuinely distinct SplitFlow step-architecture layouts:
 * 1) Editorial Magazine: horizontal 1px ink-ruled manifesto rows below split_top speaker
 * 2) Tech HUD: stacked dark-glass node cards linked by animated glowing cyan SVG connectors
 * 3) Swiss Brutalist: chunky 4px black offset poster blocks with oversized Anton index + yellow climax
 * 4) SaaS Bento: elevated Apple white bento cards with circular badges + indigo hero climax card
 * 5) Cinema Luxury: centered symmetrical Roman-numeral gold editorial plate over darkened speaker
 */
export const SplitFlowScene: React.FC<Props> = ({
  scene,
  theme,
  durationFrames,
  speakerLayout,
}) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const safe = getSceneSafeFrame(theme, speakerLayout, height);
  const { isCompact } = safe;

  const nodes: FlowNode[] = (
    scene.nodes && scene.nodes.length > 0
      ? scene.nodes
      : [
          { badge: "01", label: "Kenali pola lama" },
          { badge: "02", label: "Eksekusi langkah nyata" },
          { badge: "03", label: "Hasil terakumulasi", accent: true },
        ]
  ).slice(0, 3);

  const cadence = Math.max(7, Math.min(15, Math.floor((durationFrames * 0.46) / Math.max(1, nodes.length))));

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

  // 2. TECH HUD: Dark glass node stack with animated glowing SVG signal connectors
  if (theme.archetype === "tech_hud") {
    return (
      <div style={{ ...shellStyle, gap: isCompact ? 8 : 12 }}>
        {scene.title && (
          <div
            style={{
              fontFamily: theme.monoFont,
              fontSize: 20,
              fontWeight: 700,
              letterSpacing: "0.08em",
              color: theme.accentSecondary,
              marginBottom: isCompact ? 10 : 18,
            }}
          >
            // {scene.title.toUpperCase()}
          </div>
        )}
        {nodes.map((node, idx) => {
          const enterFrame = idx * cadence;
          const s = spring({ frame: Math.max(0, frame - enterFrame), fps, config: theme.springConfig });
          const isFinal = Boolean(node.accent) || idx === nodes.length - 1;

          return (
            <React.Fragment key={`${node.badge}-${idx}`}>
              <div
                style={{
                  opacity: s,
                  transform: `translateY(${(1 - s) * 22}px)`,
                  padding: isCompact ? "18px 22px" : "24px 28px",
                  borderRadius: 18,
                  backgroundColor: isFinal ? theme.surfaceElevated : theme.surface,
                  border: isFinal
                    ? `2px solid ${theme.accentSecondary}`
                    : `1.5px solid ${theme.border}`,
                  boxShadow: isFinal ? "0 0 30px rgba(34, 211, 238, 0.2)" : "none",
                  display: "flex",
                  alignItems: "center",
                  gap: 20,
                }}
              >
                <span
                  style={{
                    fontFamily: theme.monoFont,
                    fontSize: 20,
                    fontWeight: 800,
                    color: isFinal ? "#07080F" : theme.accentSecondary,
                    backgroundColor: isFinal ? theme.accentSecondary : "rgba(56, 189, 248, 0.14)",
                    padding: "6px 12px",
                    borderRadius: 8,
                    flexShrink: 0,
                  }}
                >
                  NODE_{node.badge || String(idx + 1).padStart(2, "0")}
                </span>
                <div
                  style={{
                    fontFamily: theme.headlineFont,
                    fontSize: isCompact ? 30 : 38,
                    fontWeight: 700,
                    lineHeight: 1.2,
                    color: theme.text,
                  }}
                >
                  {node.label}
                </div>
              </div>
              {idx < nodes.length - 1 && (
                <AnimatedFlowConnector
                  color={theme.accentSecondary}
                  trackColor="rgba(56, 189, 248, 0.2)"
                  startFrame={enterFrame + 4}
                  durationFrames={10}
                  height={isCompact ? 32 : 44}
                />
              )}
            </React.Fragment>
          );
        })}
      </div>
    );
  }

  // 3. SWISS BRUTALIST: 3 chunky 4px offset-shadow Anton poster blocks
  if (theme.archetype === "swiss_brutalist") {
    return (
      <div style={{ ...shellStyle, gap: isCompact ? 16 : 22 }}>
        {scene.title && (
          <div
            style={{
              display: "inline-block",
              alignSelf: "flex-start",
              padding: "6px 14px",
              backgroundColor: "#111111",
              color: theme.accentSecondary,
              fontFamily: theme.monoFont,
              fontSize: 20,
              fontWeight: 800,
              marginBottom: 4,
            }}
          >
            {scene.title.toUpperCase()}
          </div>
        )}
        {nodes.map((node, idx) => {
          const enterFrame = idx * cadence;
          const s = spring({ frame: Math.max(0, frame - enterFrame), fps, config: theme.springConfig });
          const isFinal = Boolean(node.accent) || idx === nodes.length - 1;

          return (
            <div
              key={`${node.badge}-${idx}`}
              style={{
                opacity: s,
                transform: `translateY(${(1 - s) * 28}px)`,
                display: "flex",
                alignItems: "stretch",
                backgroundColor: isFinal ? theme.accentSecondary : "#FFFFFF",
                border: "4.5px solid #111111",
                boxShadow: "10px 10px 0 #111111",
              }}
            >
              <div
                style={{
                  minWidth: isCompact ? 86 : 112,
                  borderRight: "4.5px solid #111111",
                  backgroundColor: isFinal ? theme.accent : "#111111",
                  color: "#FFFFFF",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontFamily: theme.displayFont,
                  fontSize: isCompact ? 50 : 66,
                  lineHeight: 1,
                }}
              >
                {node.badge || String(idx + 1).padStart(2, "0")}
              </div>
              <div
                style={{
                  padding: isCompact ? "18px 20px" : "24px 28px",
                  display: "flex",
                  alignItems: "center",
                  fontFamily: theme.headlineFont,
                  fontSize: isCompact ? 32 : 42,
                  fontWeight: 800,
                  lineHeight: 1.15,
                  color: "#111111",
                }}
              >
                {node.label.toUpperCase()}
              </div>
            </div>
          );
        })}
      </div>
    );
  }

  // 4. SAAS BENTO: 3 elevated Apple white bento cards with electric indigo gradient climax card
  if (theme.archetype === "saas_bento") {
    return (
      <div style={{ ...shellStyle, gap: isCompact ? 14 : 20 }}>
        {scene.title && (
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 6 }}>
            <span
              style={{
                padding: "5px 14px",
                borderRadius: 999,
                backgroundColor: theme.accentSoft,
                color: theme.accent,
                fontFamily: theme.monoFont,
                fontSize: 18,
                fontWeight: 700,
              }}
            >
              FRAMEWORK
            </span>
            <span
              style={{
                fontFamily: theme.displayFont,
                fontSize: isCompact ? 28 : 34,
                fontWeight: 700,
                color: theme.text,
              }}
            >
              {scene.title}
            </span>
          </div>
        )}
        {nodes.map((node, idx) => {
          const enterFrame = idx * cadence;
          const s = spring({ frame: Math.max(0, frame - enterFrame), fps, config: theme.springConfig });
          const isFinal = Boolean(node.accent) || idx === nodes.length - 1;

          return (
            <div
              key={`${node.badge}-${idx}`}
              style={{
                opacity: s,
                transform: `translateY(${(1 - s) * 24}px)`,
                padding: isCompact ? "20px 24px" : "26px 30px",
                borderRadius: 26,
                background: isFinal
                  ? `linear-gradient(135deg, ${theme.accent}, #3B82F6)`
                  : "rgba(255, 255, 255, 0.94)",
                border: isFinal ? "none" : "1px solid rgba(15, 23, 42, 0.08)",
                boxShadow: isFinal
                  ? "0 20px 44px rgba(79, 70, 229, 0.28)"
                  : "0 12px 30px rgba(15, 23, 42, 0.07)",
                display: "flex",
                alignItems: "center",
                gap: 20,
              }}
            >
              <span
                style={{
                  width: 48,
                  height: 48,
                  borderRadius: "50%",
                  backgroundColor: isFinal ? "rgba(255,255,255,0.22)" : theme.accentSoft,
                  color: isFinal ? "#FFFFFF" : theme.accent,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontFamily: theme.monoFont,
                  fontSize: 22,
                  fontWeight: 800,
                  flexShrink: 0,
                }}
              >
                {idx + 1}
              </span>
              <div
                style={{
                  fontFamily: theme.displayFont,
                  fontSize: isCompact ? 30 : 38,
                  fontWeight: 700,
                  lineHeight: 1.2,
                  color: isFinal ? "#FFFFFF" : theme.text,
                }}
              >
                {node.label}
              </div>
            </div>
          );
        })}
      </div>
    );
  }

  // 5. CINEMA LUXURY: Centered Roman-numeral luxury documentary plate
  if (theme.archetype === "cinema_luxury") {
    return (
      <div style={{ ...shellStyle, alignItems: "center", textAlign: "center" }}>
        <div
          style={{
            width: "100%",
            padding: isCompact ? "28px 26px" : "44px 40px",
            borderTop: "1.5px solid rgba(224, 177, 90, 0.48)",
            borderBottom: "1.5px solid rgba(224, 177, 90, 0.48)",
            backgroundColor: "rgba(8, 10, 16, 0.64)",
            display: "flex",
            flexDirection: "column",
            gap: isCompact ? 22 : 34,
          }}
        >
          {scene.title && (
            <div
              style={{
                fontFamily: theme.serifFont,
                fontSize: isCompact ? 28 : 34,
                letterSpacing: "0.06em",
                color: theme.textMuted,
              }}
            >
              {scene.title}
            </div>
          )}
          {nodes.map((node, idx) => {
            const enterFrame = idx * cadence;
            const s = spring({ frame: Math.max(0, frame - enterFrame), fps, config: theme.springConfig });
            const isFinal = Boolean(node.accent) || idx === nodes.length - 1;
            return (
              <div
                key={`${node.badge}-${idx}`}
                style={{
                  opacity: s,
                  transform: `translateY(${(1 - s) * 20}px)`,
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  gap: 8,
                }}
              >
                <span
                  style={{
                    fontFamily: theme.serifFont,
                    fontSize: 22,
                    fontWeight: 700,
                    letterSpacing: "0.2em",
                    color: theme.accent,
                  }}
                >
                  {ROMAN[idx] || String(idx + 1)}
                </span>
                <div
                  style={{
                    fontFamily: isFinal ? theme.serifFont : theme.headlineFont,
                    fontStyle: isFinal ? "italic" : "normal",
                    fontSize: isFinal ? (isCompact ? 42 : 52) : isCompact ? 34 : 42,
                    fontWeight: 700,
                    lineHeight: 1.2,
                    color: isFinal ? theme.accent : theme.text,
                    textShadow: isFinal ? "0 0 28px rgba(224, 177, 90, 0.45)" : "none",
                  }}
                >
                  {node.label}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  // 1. EDITORIAL MAGAZINE: clean centered documentary list on dark ambient veil
  return (
    <div style={{ ...shellStyle, alignItems: "center", justifyContent: "center" }}>
      <div style={{ width: "100%", maxWidth: 780 }}>
        {scene.title && (
          <div
            style={{
              fontFamily: theme.serifFont,
              fontStyle: "italic",
              fontSize: isCompact ? 30 : 38,
              fontWeight: 400,
              color: theme.textMuted,
              textAlign: "center",
              marginBottom: isCompact ? 20 : 32,
            }}
          >
            {scene.title}
          </div>
        )}
        <div style={{ display: "flex", flexDirection: "column" }}>
          {nodes.map((node, idx) => {
            const enterFrame = idx * cadence;
            const s = spring({ frame: Math.max(0, frame - enterFrame), fps, config: theme.springConfig });
            const isFinal = Boolean(node.accent) || idx === nodes.length - 1;

            return (
              <div
                key={`${node.badge}-${idx}`}
                style={{
                  opacity: s,
                  transform: `translateY(${(1 - s) * 18}px)`,
                  display: "flex",
                  alignItems: "baseline",
                  gap: 24,
                  padding: isCompact ? "18px 0" : "26px 0",
                  borderTop: idx === 0 ? `1px solid ${theme.border}` : "none",
                  borderBottom: `1px solid ${isFinal ? "rgba(232, 198, 136, 0.35)" : theme.border}`,
                }}
              >
                <span
                  style={{
                    minWidth: 44,
                    fontFamily: theme.monoFont,
                    fontSize: 20,
                    fontWeight: 600,
                    color: isFinal ? theme.accent : theme.textMuted,
                  }}
                >
                  {node.badge || String(idx + 1).padStart(2, "0")}
                </span>
                <span
                  style={{
                    fontFamily: isFinal ? theme.serifFont : theme.headlineFont,
                    fontStyle: isFinal ? "italic" : "normal",
                    fontSize: isCompact ? 34 : 44,
                    fontWeight: isFinal ? 400 : 700,
                    lineHeight: 1.2,
                    color: isFinal ? theme.accent : theme.text,
                    textShadow: "0 8px 28px rgba(0, 0, 0, 0.6)",
                  }}
                >
                  {node.label}
                </span>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
