import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { AnimatedFlowConnector, BrushStrike, HandDrawnUnderline } from "../components/SvgMotionPrimitives";
import type { MotionTheme } from "../themes";
import type { MotionScene, SpeakerLayout } from "../types";
import { getSceneSafeFrame } from "./sceneLayout";

interface Props {
  scene: MotionScene;
  theme: MotionTheme;
  durationFrames: number;
  speakerLayout?: SpeakerLayout;
}

function cleanCmp(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]/g, "");
}

function renderAccentWords(
  text: string,
  highlightWord: string | undefined,
  theme: MotionTheme,
  fontSize: number,
  fontFamily: string,
  baseColor: string,
  opts?: { italicHero?: boolean; uppercase?: boolean; underlineHero?: boolean; underlineStart?: number }
) {
  const display = opts?.uppercase ? text.toUpperCase() : text;
  const words = display.split(/\s+/).filter(Boolean);
  const target = cleanCmp(highlightWord || "");
  let matched = false;

  return words.map((word, idx) => {
    const isHero =
      !matched && ((target && cleanCmp(word) === target) || (!target && idx === words.length - 1));
    if (isHero) matched = true;

    return (
      <span
        key={`${word}-${idx}`}
        style={{
          position: "relative",
          display: "inline-block",
          fontFamily: isHero && opts?.italicHero ? theme.serifFont : fontFamily,
          fontStyle: isHero && opts?.italicHero ? "italic" : "normal",
          fontSize,
          fontWeight: 800,
          letterSpacing: opts?.uppercase ? "0.02em" : isHero ? "-0.015em" : "-0.03em",
          color: isHero ? theme.accent : baseColor,
        }}
      >
        {word}
        {isHero && opts?.underlineHero && (
          <HandDrawnUnderline
            color={theme.accent}
            startFrame={opts.underlineStart ?? 24}
            durationFrames={15}
            height={14}
            strokeWidth={4.5}
          />
        )}
      </span>
    );
  });
}

/**
 * 5 structurally distinct ContrastStrike visual systems honoring theme camera safe zones.
 */
export const ContrastStrikeScene: React.FC<Props> = ({
  scene,
  theme,
  durationFrames,
  speakerLayout,
}) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const safe = getSceneSafeFrame(theme, speakerLayout, height);
  const { isCompact } = safe;

  const strikeStart = Math.max(10, Math.round(durationFrames * 0.22));
  const strikeDur = Math.max(12, Math.round(durationFrames * 0.16));
  const revealStart = strikeStart + Math.round(strikeDur * 0.55);

  const oldEnter = spring({ frame, fps, config: theme.springConfig });
  const strikeFade = interpolate(frame, [strikeStart, strikeStart + strikeDur], [1, 0.42], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const newEnter = spring({
    frame: Math.max(0, frame - revealStart),
    fps,
    config: theme.springConfig,
  });

  const strikeText = (scene.strike_text || "Kebiasaan lama").trim();
  const revealText = (scene.reveal_text || "Pendekatan baru").trim();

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

  // 2. TECH HUD: Dark glass comparison modules + glowing cyan connector
  if (theme.archetype === "tech_hud") {
    return (
      <div style={{ ...shellStyle, gap: isCompact ? 18 : 26 }}>
        {/* Deprecated glass card */}
        <div
          style={{
            opacity: oldEnter * strikeFade,
            transform: `translateY(${(1 - oldEnter) * 20}px)`,
            padding: isCompact ? "22px 26px" : "28px 34px",
            borderRadius: 18,
            backgroundColor: theme.surface,
            border: "1.5px solid rgba(244, 63, 94, 0.35)",
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 10,
              fontFamily: theme.monoFont,
              fontSize: 18,
              fontWeight: 700,
              letterSpacing: "0.08em",
              color: theme.danger,
              marginBottom: 12,
            }}
          >
            <span style={{ width: 8, height: 8, borderRadius: "50%", backgroundColor: theme.danger }} />
            <span>DEPRECATED // MYTH</span>
          </div>
          <div
            style={{
              position: "relative",
              display: "inline-block",
              fontFamily: theme.headlineFont,
              fontSize: isCompact ? 34 : 44,
              fontWeight: 700,
              lineHeight: 1.2,
              color: theme.textMuted,
            }}
          >
            {strikeText}
            <BrushStrike color={theme.danger} startFrame={strikeStart} durationFrames={strikeDur} strokeWidth={7} />
          </div>
        </div>

        <AnimatedFlowConnector
          color={theme.accentSecondary}
          trackColor="rgba(56, 189, 248, 0.22)"
          startFrame={strikeStart + 2}
          durationFrames={12}
          height={isCompact ? 42 : 56}
        />

        {/* Active truth cyan-rimmed glass module */}
        <div
          style={{
            opacity: newEnter,
            transform: `translateY(${(1 - newEnter) * 30}px)`,
            padding: isCompact ? "26px 28px" : "34px 38px",
            borderRadius: 20,
            backgroundColor: theme.surfaceElevated,
            border: "2px solid rgba(34, 211, 238, 0.55)",
            boxShadow: "0 20px 55px rgba(0, 0, 0, 0.55), 0 0 36px rgba(34, 211, 238, 0.16)",
          }}
        >
          <div
            style={{
              fontFamily: theme.monoFont,
              fontSize: 18,
              fontWeight: 700,
              letterSpacing: "0.08em",
              color: theme.accentSecondary,
              marginBottom: 14,
            }}
          >
            ACTIVE // INSIGHT
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: "8px 16px", lineHeight: 1.14 }}>
            {renderAccentWords(
              revealText,
              scene.highlight_word,
              theme,
              isCompact ? 46 : 62,
              theme.headlineFont,
              theme.text,
              { underlineHero: true, underlineStart: revealStart + 8 }
            )}
          </div>
          {scene.subline && (
            <div style={{ marginTop: 18, fontFamily: theme.bodyFont, fontSize: 25, color: theme.textMuted }}>
              {scene.subline}
            </div>
          )}
        </div>
      </div>
    );
  }

  // 3. SWISS BRUTALIST: Slanted white offset card -> massive solid vermilion/yellow Anton poster card
  if (theme.archetype === "swiss_brutalist") {
    return (
      <div style={{ ...shellStyle, gap: isCompact ? 20 : 28 }}>
        <div
          style={{
            opacity: oldEnter,
            transform: `translateY(${(1 - oldEnter) * 20}px) rotate(-1.3deg)`,
            padding: isCompact ? "20px 24px" : "26px 32px",
            backgroundColor: "#FFFFFF",
            border: "4.5px solid #111111",
            boxShadow: "10px 10px 0 #111111",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                width: 42,
                height: 42,
                backgroundColor: theme.accent,
                color: "#FFFFFF",
                border: "3px solid #111111",
                fontFamily: theme.displayFont,
                fontSize: 28,
                flexShrink: 0,
              }}
            >
              ×
            </span>
            <div
              style={{
                position: "relative",
                display: "inline-block",
                fontFamily: theme.headlineFont,
                fontSize: isCompact ? 34 : 44,
                fontWeight: 800,
                color: "#3E3B35",
              }}
            >
              {strikeText.toUpperCase()}
              <BrushStrike color={theme.accent} startFrame={strikeStart} durationFrames={strikeDur} strokeWidth={9} />
            </div>
          </div>
        </div>

        {/* Bold brutalist arrow */}
        <div
          style={{
            display: "flex",
            justifyContent: "center",
            opacity: newEnter,
            fontFamily: theme.displayFont,
            fontSize: isCompact ? 40 : 52,
            color: "#111111",
            lineHeight: 0.85,
          }}
        >
          ↓
        </div>

        {/* Massive solid vermilion hero poster card */}
        <div
          style={{
            opacity: newEnter,
            transform: `translateY(${(1 - newEnter) * 32}px) rotate(0.7deg)`,
            padding: isCompact ? "26px 28px" : "36px 38px",
            backgroundColor: theme.accent,
            border: "4.5px solid #111111",
            boxShadow: "12px 12px 0 #111111",
          }}
        >
          <div
            style={{
              display: "inline-block",
              padding: "4px 12px",
              backgroundColor: theme.accentSecondary,
              border: "3px solid #111111",
              fontFamily: theme.monoFont,
              fontSize: 18,
              fontWeight: 800,
              color: "#111111",
              marginBottom: 14,
            }}
          >
            REALITA
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: "8px 18px", lineHeight: 1.04 }}>
            {revealText
              .toUpperCase()
              .split(/\s+/)
              .filter(Boolean)
              .map((w, idx, arr) => {
                const target = cleanCmp(scene.highlight_word || "");
                const isHero = (target && cleanCmp(w) === target) || (!target && idx === arr.length - 1);
                return (
                  <span
                    key={`${w}-${idx}`}
                    style={{
                      fontFamily: theme.displayFont,
                      fontSize: isCompact ? 62 : 84,
                      letterSpacing: "0.02em",
                      color: isHero ? "#111111" : "#FFFFFF",
                      backgroundColor: isHero ? theme.accentSecondary : "transparent",
                      padding: isHero ? "2px 14px" : 0,
                      border: isHero ? "3.5px solid #111111" : "none",
                      boxShadow: isHero ? "5px 5px 0 #111111" : "none",
                    }}
                  >
                    {w}
                  </span>
                );
              })}
          </div>
          {scene.subline && (
            <div style={{ marginTop: 18, fontFamily: theme.headlineFont, fontSize: 25, fontWeight: 700, color: "#FFFFFF" }}>
              {scene.subline}
            </div>
          )}
        </div>
      </div>
    );
  }

  // 4. SAAS BENTO: 2 elevated Apple white rounded cards over frosted ambient video
  if (theme.archetype === "saas_bento") {
    return (
      <div style={{ ...shellStyle, gap: isCompact ? 18 : 26 }}>
        <div
          style={{
            opacity: oldEnter * strikeFade,
            transform: `translateY(${(1 - oldEnter) * 18}px)`,
            padding: isCompact ? "22px 26px" : "28px 32px",
            borderRadius: 26,
            backgroundColor: "rgba(255, 255, 255, 0.88)",
            border: "1px solid rgba(15, 23, 42, 0.08)",
            boxShadow: "0 12px 32px rgba(15, 23, 42, 0.08)",
            display: "flex",
            alignItems: "center",
            gap: 18,
          }}
        >
          <span
            style={{
              width: 44,
              height: 44,
              borderRadius: "50%",
              backgroundColor: theme.dangerSoft,
              color: theme.danger,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: 24,
              fontWeight: 800,
              flexShrink: 0,
            }}
          >
            ✕
          </span>
          <div style={{ position: "relative", fontFamily: theme.headlineFont, fontSize: isCompact ? 34 : 42, fontWeight: 700, color: theme.textMuted }}>
            {strikeText}
            <BrushStrike color={theme.danger} startFrame={strikeStart} durationFrames={strikeDur} strokeWidth={7} />
          </div>
        </div>

        <div
          style={{
            opacity: newEnter,
            transform: `translateY(${(1 - newEnter) * 30}px)`,
            padding: isCompact ? "28px 30px" : "36px 38px",
            borderRadius: 28,
            backgroundColor: "#FFFFFF",
            border: `2px solid ${theme.borderStrong}`,
            boxShadow: "0 24px 60px rgba(79, 70, 229, 0.14)",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 16 }}>
            <span
              style={{
                width: 36,
                height: 36,
                borderRadius: "50%",
                backgroundColor: theme.accent,
                color: "#FFFFFF",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontSize: 20,
                fontWeight: 800,
              }}
            >
              ✓
            </span>
            <span
              style={{
                fontFamily: theme.monoFont,
                fontSize: 18,
                fontWeight: 700,
                color: theme.accent,
                letterSpacing: "0.04em",
              }}
            >
              REAL SHIFT
            </span>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: "8px 16px", lineHeight: 1.15 }}>
            {renderAccentWords(
              revealText,
              scene.highlight_word,
              theme,
              isCompact ? 46 : 60,
              theme.displayFont,
              theme.text
            )}
          </div>
          {scene.subline && (
            <div style={{ marginTop: 18, fontFamily: theme.bodyFont, fontSize: 25, color: theme.textMuted }}>
              {scene.subline}
            </div>
          )}
        </div>
      </div>
    );
  }

  // 5. CINEMA LUXURY: Centered luxury plate framed in burnished gold hairlines over darkened speaker
  if (theme.archetype === "cinema_luxury") {
    return (
      <div style={{ ...shellStyle, alignItems: "center", textAlign: "center" }}>
        <div
          style={{
            width: "100%",
            padding: isCompact ? "34px 28px" : "52px 44px",
            borderTop: "1.5px solid rgba(224, 177, 90, 0.48)",
            borderBottom: "1.5px solid rgba(224, 177, 90, 0.48)",
            backgroundColor: "rgba(10, 12, 18, 0.62)",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: isCompact ? 24 : 38,
          }}
        >
          <div style={{ opacity: oldEnter * strikeFade, transform: `translateY(${(1 - oldEnter) * 16}px)` }}>
            <div
              style={{
                position: "relative",
                display: "inline-block",
                fontFamily: theme.bodyFont,
                fontSize: isCompact ? 38 : 48,
                fontWeight: 600,
                color: theme.textMuted,
              }}
            >
              {strikeText}
              <BrushStrike color={theme.accent} startFrame={strikeStart} durationFrames={strikeDur} strokeWidth={6} />
            </div>
          </div>

          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 16,
              color: theme.accent,
              fontSize: 18,
              opacity: newEnter,
            }}
          >
            <span style={{ width: 64, height: 1, backgroundColor: "rgba(224,177,90,0.5)" }} />
            <span>◆</span>
            <span style={{ width: 64, height: 1, backgroundColor: "rgba(224,177,90,0.5)" }} />
          </div>

          <div
            style={{
              opacity: newEnter,
              transform: `translateY(${(1 - newEnter) * 28}px)`,
              display: "flex",
              flexWrap: "wrap",
              justifyContent: "center",
              alignItems: "baseline",
              gap: "8px 18px",
              lineHeight: 1.15,
            }}
          >
            {renderAccentWords(
              revealText,
              scene.highlight_word,
              theme,
              isCompact ? 54 : 76,
              theme.serifFont,
              theme.text,
              { italicHero: true }
            )}
          </div>

          {scene.subline && (
            <div style={{ fontFamily: theme.bodyFont, fontSize: 26, color: theme.textMuted, opacity: newEnter }}>
              {scene.subline}
            </div>
          )}
        </div>
      </div>
    );
  }

  // 1. EDITORIAL MAGAZINE: clean centered documentary contrast on dark ambient veil
  return (
    <div
      style={{
        ...shellStyle,
        alignItems: "center",
        textAlign: "center",
        justifyContent: "center",
        gap: isCompact ? 20 : 30,
        padding: isCompact ? "0 36px" : "0 48px",
      }}
    >
      <div
        style={{
          opacity: oldEnter * strikeFade,
          transform: `translateY(${(1 - oldEnter) * 16}px)`,
          fontFamily: theme.headlineFont,
          fontSize: isCompact ? 34 : 46,
          fontWeight: 500,
          lineHeight: 1.22,
          color: theme.textMuted,
          textDecoration: frame >= strikeStart ? "line-through" : "none",
          textDecorationThickness: "2.5px",
          textDecorationColor: "rgba(245, 245, 244, 0.45)",
        }}
      >
        {strikeText}
      </div>

      <div
        style={{
          opacity: newEnter,
          transform: `translateY(${(1 - newEnter) * 22}px)`,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
        }}
      >
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            justifyContent: "center",
            alignItems: "baseline",
            gap: "8px 18px",
            lineHeight: 1.12,
            textShadow: "0 10px 36px rgba(0, 0, 0, 0.62)",
          }}
        >
          {renderAccentWords(
            revealText,
            scene.highlight_word,
            theme,
            isCompact ? 54 : 74,
            theme.headlineFont,
            theme.text,
            { italicHero: true }
          )}
        </div>
        {scene.subline && (
          <div
            style={{
              marginTop: 22,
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
    </div>
  );
};
