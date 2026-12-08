import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { AnimatedHighlighter, HandDrawnUnderline } from "../components/SvgMotionPrimitives";
import type { MotionTheme } from "../themes";
import type { MotionScene, MotionWord, SpeakerLayout } from "../types";
import { getSceneSafeFrame } from "./sceneLayout";

interface Props {
  scene: MotionScene;
  theme: MotionTheme;
  words: MotionWord[];
  durationFrames: number;
  speakerLayout?: SpeakerLayout;
}

function cleanCompare(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]/g, "");
}

/**
 * 5 distinct KineticSlam architectures adhering to theme safe zones:
 * editorial manifesto, dark glass HUD quote block, Swiss brutalist poster stack,
 * white Apple bento card, or centered gold-framed cinema plate.
 */
export const KineticSlamScene: React.FC<Props> = ({ scene, theme, durationFrames, speakerLayout }) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const safe = getSceneSafeFrame(theme, speakerLayout, height);
  const { isCompact } = safe;

  const lines =
    scene.lines && scene.lines.length > 0
      ? scene.lines.slice(0, 3)
      : [(scene.title || "Fokus Utama").slice(0, 48)];

  const highlightTarget = cleanCompare(scene.highlight_word || "");
  const totalChars = lines.join(" ").length;
  const baseFontSize = isCompact ? 54 : totalChars > 44 ? 64 : lines.length >= 3 ? 74 : 84;
  const subFade = interpolate(frame, [12, 22], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const renderLines = (opts: {
    fontSize: number;
    fontFamily: string;
    baseColor: string;
    accentColor: string;
    italicHero?: boolean;
    uppercase?: boolean;
    underlineHero?: boolean;
    brutalistTagHero?: boolean;
    align?: "flex-start" | "center";
  }) => {
    let matchedHighlight = false;
    return (
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          alignItems: opts.align || "flex-start",
          gap: isCompact ? 8 : 12,
        }}
      >
        {lines.map((line, lineIdx) => {
          const textLine = opts.uppercase ? line.toUpperCase() : line;
          const wordsInLine = textLine.trim().split(/\s+/).filter(Boolean);
          const lineSpring = spring({
            frame: Math.max(0, frame - lineIdx * 5),
            fps,
            config: theme.springConfig,
          });

          return (
            <div
              key={`${line}-${lineIdx}`}
              style={{
                display: "flex",
                flexWrap: "wrap",
                justifyContent: opts.align === "center" ? "center" : "flex-start",
                alignItems: "baseline",
                gap: "8px 18px",
                lineHeight: 1.1,
                transform: `translateY(${(1 - lineSpring) * 38}px)`,
                opacity: lineSpring,
              }}
            >
              {wordsInLine.map((word, wIdx) => {
                const isTarget =
                  !matchedHighlight &&
                  ((highlightTarget && cleanCompare(word) === highlightTarget) ||
                    (!highlightTarget && lineIdx === lines.length - 1 && wIdx === wordsInLine.length - 1));
                if (isTarget) matchedHighlight = true;

                if (isTarget && opts.brutalistTagHero) {
                  return (
                    <span
                      key={`${word}-${wIdx}`}
                      style={{
                        display: "inline-block",
                        fontFamily: opts.fontFamily,
                        fontSize: opts.fontSize,
                        letterSpacing: "0.02em",
                        color: "#111111",
                        backgroundColor: theme.accentSecondary,
                        border: "4px solid #111111",
                        boxShadow: "7px 7px 0 #111111",
                        padding: "2px 16px",
                      }}
                    >
                      {word}
                    </span>
                  );
                }

                return (
                  <span
                    key={`${word}-${wIdx}`}
                    style={{
                      position: "relative",
                      isolation: "isolate",
                      display: "inline-block",
                      fontFamily: isTarget && opts.italicHero ? theme.serifFont : opts.fontFamily,
                      fontStyle: isTarget && opts.italicHero ? "italic" : "normal",
                      fontSize: opts.fontSize,
                      fontWeight: 800,
                      letterSpacing: opts.uppercase ? "0.02em" : isTarget ? "-0.015em" : "-0.03em",
                      color: isTarget ? opts.accentColor : opts.baseColor,
                    }}
                  >
                    {isTarget && opts.underlineHero && (
                      <>
                        <AnimatedHighlighter
                          color={theme.highlightBrush}
                          startFrame={8 + lineIdx * 5}
                          durationFrames={14}
                          heightRatio={0.34}
                          bottomOffset={4}
                        />
                        <HandDrawnUnderline
                          color={opts.accentColor}
                          startFrame={10 + lineIdx * 5}
                          durationFrames={14}
                          height={14}
                          strokeWidth={4.5}
                        />
                      </>
                    )}
                    {word}
                  </span>
                );
              })}
            </div>
          );
        })}
      </div>
    );
  };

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
            padding: isCompact ? "28px 28px" : "42px 42px",
            borderRadius: 22,
            backgroundColor: theme.surfaceElevated,
            border: `2px solid ${theme.borderStrong}`,
            boxShadow: "0 24px 60px rgba(0,0,0,0.6), 0 0 40px rgba(56,189,248,0.16)",
          }}
        >
          <div style={{ fontFamily: theme.monoFont, fontSize: 18, color: theme.accentSecondary, marginBottom: 18 }}>
            // KEY_TAKEAWAY
          </div>
          {renderLines({
            fontSize: Math.max(44, baseFontSize - 10),
            fontFamily: theme.headlineFont,
            baseColor: theme.text,
            accentColor: theme.accentSecondary,
            underlineHero: true,
          })}
          {scene.subline && (
            <div style={{ marginTop: 24, fontFamily: theme.bodyFont, fontSize: 26, color: theme.textMuted, opacity: subFade }}>
              {scene.subline}
            </div>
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
            padding: isCompact ? "30px 28px" : "44px 40px",
            backgroundColor: "#FFFFFF",
            border: "4.5px solid #111111",
            boxShadow: "12px 12px 0 #111111",
          }}
        >
          {renderLines({
            fontSize: isCompact ? 64 : 88,
            fontFamily: theme.displayFont,
            baseColor: "#111111",
            accentColor: theme.accent,
            uppercase: true,
            brutalistTagHero: true,
          })}
          {scene.subline && (
            <div
              style={{
                marginTop: 24,
                paddingTop: 18,
                borderTop: "3.5px solid #111111",
                fontFamily: theme.headlineFont,
                fontSize: 26,
                fontWeight: 800,
                color: "#111111",
                opacity: subFade,
              }}
            >
              {scene.subline}
            </div>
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
            padding: isCompact ? "30px 28px" : "44px 42px",
            borderRadius: 28,
            backgroundColor: "#FFFFFF",
            border: "1px solid rgba(15,23,42,0.08)",
            boxShadow: "0 24px 60px rgba(79,70,229,0.14)",
          }}
        >
          <span
            style={{
              display: "inline-block",
              padding: "5px 14px",
              borderRadius: 999,
              backgroundColor: theme.accentSoft,
              color: theme.accent,
              fontFamily: theme.monoFont,
              fontSize: 17,
              fontWeight: 700,
              marginBottom: 18,
            }}
          >
            CORE PRINCIPLE
          </span>
          {renderLines({
            fontSize: Math.max(46, baseFontSize - 8),
            fontFamily: theme.displayFont,
            baseColor: theme.text,
            accentColor: theme.accent,
          })}
          {scene.subline && (
            <div style={{ marginTop: 22, fontFamily: theme.bodyFont, fontSize: 26, color: theme.textMuted, opacity: subFade }}>
              {scene.subline}
            </div>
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
          {renderLines({
            fontSize: Math.max(50, baseFontSize - 4),
            fontFamily: theme.serifFont,
            baseColor: theme.text,
            accentColor: theme.accent,
            italicHero: true,
            align: "center",
          })}
          {scene.subline && (
            <div style={{ marginTop: 28, fontFamily: theme.bodyFont, fontSize: 28, color: theme.textMuted, opacity: subFade }}>
              {scene.subline}
            </div>
          )}
        </div>
      </div>
    );
  }

  // editorial_magazine: monumental stacked editorial typography over dimmed live speaker
  const cleanedLines = lines.map((l) => l.trim()).filter(Boolean);
  const allWords = cleanedLines.join(" ").split(/\s+/).filter(Boolean);
  let setupText = "";
  let heroText = "Fokus";
  if (cleanedLines.length >= 2) {
    setupText = cleanedLines.slice(0, -1).join(" ").trim();
    heroText = cleanedLines[cleanedLines.length - 1];
  } else if (allWords.length >= 2) {
    setupText = allWords.slice(0, -1).join(" ");
    heroText = allWords[allWords.length - 1];
  } else if (allWords.length === 1) {
    heroText = allWords[0];
  }

  const fadeOut =
    durationFrames > 14
      ? interpolate(frame, [durationFrames - 5, durationFrames], [1, 0], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        })
      : 1;
  const driftScale = interpolate(frame, [0, Math.max(1, durationFrames)], [0.985, 1.015], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const setupOpacity = interpolate(frame, [0, 8], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const setupRiseY = interpolate(frame, [0, 9], [14, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const setupTrackingEm = interpolate(frame, [0, 18], [0.22, 0.38], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  const heroOpacity = interpolate(frame, [2, 9], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const heroRiseY = interpolate(frame, [2, 12], [26, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.exp),
  });
  const heroBlurPx = interpolate(frame, [2, 10], [8, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const heroTrackingEm = interpolate(frame, [2, 16], [0.03, -0.025], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  const heroLen = heroText.replace(/[.,!?]/g, "").length;
  const heroSize = isCompact
    ? heroLen > 9
      ? 96
      : 124
    : heroLen > 9
      ? 132
      : heroLen > 7
        ? 168
        : 184;

  return (
    <div
      style={{
        position: "absolute",
        inset: 0,
        padding: isCompact ? "0 64px" : "0 88px",
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        textAlign: "center",
        pointerEvents: "none",
        opacity: fadeOut,
        transform: `scale(${driftScale})`,
      }}
    >
      {setupText && (
        <div
          style={{
            fontFamily: theme.headlineFont,
            fontWeight: 300,
            textTransform: "uppercase",
            fontSize: isCompact ? 26 : 36,
            lineHeight: 1.2,
            letterSpacing: `${setupTrackingEm}em`,
            color: "rgba(245, 245, 244, 0.72)",
            opacity: setupOpacity,
            transform: `translateY(${setupRiseY}px)`,
            marginBottom: isCompact ? 10 : 14,
            textShadow: "0 4px 20px rgba(0, 0, 0, 0.65)",
          }}
        >
          {setupText}
        </div>
      )}

      <div
        style={{
          fontFamily: theme.serifFont,
          fontStyle: "italic",
          fontWeight: 400,
          fontSize: heroSize,
          lineHeight: 0.90,
          letterSpacing: `${heroTrackingEm}em`,
          color: theme.accent,
          opacity: heroOpacity,
          transform: `translateY(${heroRiseY}px)`,
          filter: heroBlurPx > 0.05 ? `blur(${heroBlurPx}px)` : "none",
          padding: "12px 28px 18px 18px",
          margin: "-12px -28px -18px -18px",
          textShadow: "0 0 48px rgba(240, 207, 142, 0.26), 0 16px 44px rgba(0, 0, 0, 0.76)",
        }}
      >
        {heroText}
      </div>

      {scene.subline && (
        <div
          style={{
            marginTop: isCompact ? 20 : 28,
            fontFamily: theme.bodyFont,
            fontSize: isCompact ? 22 : 28,
            fontWeight: 400,
            color: theme.textMuted,
            opacity: setupOpacity,
          }}
        >
          {scene.subline}
        </div>
      )}
    </div>
  );
};
