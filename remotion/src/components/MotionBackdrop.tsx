import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import type { MotionTheme } from "../themes";

interface Props {
  theme: MotionTheme;
  isCutaway: boolean;
  isFullscreenSpeaker: boolean;
  hasAmbientVideo?: boolean;
}

function formatTimecode(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

/**
 * Layer 1 (zIndex 5): Theme-distinct animated matte / grid / halftone / glow canvas.
 */
export const MotionBackdrop: React.FC<Props> = ({
  theme,
  hasAmbientVideo = false,
}) => {
  const frame = useCurrentFrame();
  const { durationInFrames, width, height } = useVideoConfig();

  const driftX = interpolate(frame, [0, Math.max(1, durationInFrames)], [-22, 22]);
  const driftY = interpolate(frame, [0, Math.max(1, durationInFrames)], [-16, 16]);
  const gridOffset = (frame * 0.45) % 42;

  if (theme.archetype === "editorial_magazine") {
    if (hasAmbientVideo) {
      return <AbsoluteFill style={{ backgroundColor: "transparent", zIndex: 5 }} />;
    }
    return (
      <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: "hidden", zIndex: 5 }}>
        {/* Subtle documentary matte film grain */}
        <svg
          width={width}
          height={height}
          style={{ position: "absolute", inset: 0, opacity: 0.03, pointerEvents: "none" }}
        >
          <filter id="ed-doc-backdrop-grain">
            <feTurbulence type="fractalNoise" baseFrequency="0.82" numOctaves="2" stitchTiles="stitch" />
          </filter>
          <rect width="100%" height="100%" filter="url(#ed-doc-backdrop-grain)" />
        </svg>
      </AbsoluteFill>
    );
  }

  if (theme.archetype === "tech_hud") {
    return (
      <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: "hidden", zIndex: 5 }}>
        {/* Drifting radial plasma glows (indigo + cyan) */}
        <div
          style={{
            position: "absolute",
            top: -height * 0.12 + driftY,
            left: -width * 0.18 + driftX,
            width: width * 0.9,
            height: width * 0.9,
            borderRadius: "50%",
            background: "radial-gradient(circle, rgba(129,140,248,0.22) 0%, rgba(0,0,0,0) 70%)",
          }}
        />
        <div
          style={{
            position: "absolute",
            bottom: -height * 0.1 - driftY,
            right: -width * 0.15 - driftX,
            width: width * 0.85,
            height: width * 0.85,
            borderRadius: "50%",
            background: "radial-gradient(circle, rgba(34,211,238,0.16) 0%, rgba(0,0,0,0) 70%)",
          }}
        />
        {/* Drifting blueprint telemetry dot matrix */}
        <div
          style={{
            position: "absolute",
            inset: -44,
            backgroundImage: "radial-gradient(circle, rgba(56, 189, 248, 0.24) 1.5px, transparent 1.5px)",
            backgroundSize: "42px 42px",
            transform: `translate3d(0, ${gridOffset}px, 0)`,
            opacity: 0.52,
          }}
        />
        {/* Subtle horizontal CRT scanlines */}
        <div
          style={{
            position: "absolute",
            inset: 0,
            backgroundImage:
              "repeating-linear-gradient(0deg, rgba(255,255,255,0.025) 0px, rgba(255,255,255,0.025) 1px, transparent 1px, transparent 5px)",
            opacity: 0.65,
          }}
        />
      </AbsoluteFill>
    );
  }

  if (theme.archetype === "swiss_brutalist") {
    return (
      <AbsoluteFill style={{ backgroundColor: theme.bg, overflow: "hidden", zIndex: 5 }}>
        {/* Raw tactile halftone dot print pattern */}
        <div
          style={{
            position: "absolute",
            inset: 0,
            backgroundImage: "radial-gradient(circle, rgba(17, 17, 17, 0.13) 1.6px, transparent 1.6px)",
            backgroundSize: "26px 26px",
            opacity: 0.6,
          }}
        />
        {/* Hard diagonal halftone accent wedge */}
        <div
          style={{
            position: "absolute",
            bottom: -180,
            right: -120,
            width: 560,
            height: 560,
            backgroundColor: theme.accentSecondary,
            border: "4px solid #111111",
            transform: `rotate(${-14 + driftX * 0.08}deg)`,
            opacity: 0.26,
          }}
        />
      </AbsoluteFill>
    );
  }

  if (theme.archetype === "saas_bento") {
    return (
      <AbsoluteFill
        style={{
          backgroundColor: hasAmbientVideo ? "transparent" : theme.bg,
          overflow: "hidden",
          zIndex: 5,
        }}
      >
        {/* Clean Apple studio mesh highlights (when faceless without ambient video) */}
        {!hasAmbientVideo && (
          <>
            <div
              style={{
                position: "absolute",
                top: -height * 0.14 + driftY,
                right: -width * 0.12 + driftX,
                width: width * 0.9,
                height: width * 0.9,
                borderRadius: "50%",
                background: "radial-gradient(circle, rgba(79,70,229,0.12) 0%, rgba(0,0,0,0) 70%)",
              }}
            />
            <div
              style={{
                position: "absolute",
                bottom: -height * 0.12 - driftY,
                left: -width * 0.16 - driftX,
                width: width * 0.85,
                height: width * 0.85,
                borderRadius: "50%",
                background: "radial-gradient(circle, rgba(14,165,233,0.12) 0%, rgba(0,0,0,0) 70%)",
              }}
            />
          </>
        )}
      </AbsoluteFill>
    );
  }

  // cinema_luxury
  return (
    <AbsoluteFill
      style={{
        backgroundColor: hasAmbientVideo ? "transparent" : theme.bg,
        overflow: "hidden",
        zIndex: 5,
      }}
    >
      {!hasAmbientVideo && (
        <div
          style={{
            position: "absolute",
            top: -height * 0.1 + driftY,
            right: -width * 0.12 + driftX,
            width: width * 0.9,
            height: width * 0.9,
            borderRadius: "50%",
            background: "radial-gradient(circle, rgba(224,177,90,0.18) 0%, rgba(0,0,0,0) 70%)",
          }}
        />
      )}
    </AbsoluteFill>
  );
};

/**
 * Layer 4 (zIndex 45): Theme-specific architectural frame, folio rules, HUD header,
 * Swiss brutalist outer border, SaaS pill progress, or cinema letterbox bars.
 */
export const ThemeChrome: React.FC<Props> = ({
  theme,
  isCutaway,
  isFullscreenSpeaker,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames, height } = useVideoConfig();
  const isCompact = height < 1400;
  const progress =
    durationInFrames > 1 ? Math.min(1, Math.max(0, frame / (durationInFrames - 1))) : 0;
  const elapsedS = frame / fps;

  if (theme.archetype === "editorial_magazine") {
    // Clean Podcast / Documentary flagship: zero top chrome, badges, or progress bars
    return null;
  }

  if (theme.archetype === "tech_hud") {
    const pulse = 0.55 + 0.45 * Math.sin((frame / fps) * Math.PI * 2.2);
    const padX = 56;
    return (
      <AbsoluteFill style={{ zIndex: 45, pointerEvents: "none" }}>
        {/* Glowing top cyan-indigo progress bar */}
        <div
          style={{
            position: "absolute",
            top: 0,
            left: 0,
            height: 4,
            width: `${progress * 100}%`,
            background: `linear-gradient(90deg, ${theme.accent}, ${theme.accentSecondary})`,
            boxShadow: `0 0 12px ${theme.accentSecondary}`,
          }}
        />
        {/* Live HUD Telemetry Top Bar */}
        <div
          style={{
            position: "absolute",
            top: isCompact ? 26 : 42,
            left: padX,
            right: padX,
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            fontFamily: theme.monoFont,
            fontSize: 19,
            fontWeight: 700,
            letterSpacing: "0.08em",
            color: isFullscreenSpeaker ? "rgba(245, 247, 255, 0.9)" : theme.accentSecondary,
          }}
        >
          <div
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 10,
              padding: "6px 14px",
              borderRadius: 999,
              backgroundColor: "rgba(9, 12, 24, 0.72)",
              border: "1px solid rgba(56, 189, 248, 0.32)",
            }}
          >
            <span
              style={{
                width: 9,
                height: 9,
                borderRadius: "50%",
                backgroundColor: "#34D399",
                opacity: pulse,
                boxShadow: "0 0 8px #34D399",
              }}
            />
            <span>{theme.badgeLabel}</span>
          </div>
          <div
            style={{
              padding: "6px 14px",
              borderRadius: 999,
              backgroundColor: "rgba(9, 12, 24, 0.72)",
              border: "1px solid rgba(129, 140, 248, 0.28)",
              color: "#E2E8F0",
            }}
          >
            {elapsedS.toFixed(1)}s // 9:16
          </div>
        </div>
      </AbsoluteFill>
    );
  }

  if (theme.archetype === "swiss_brutalist") {
    if (isFullscreenSpeaker && !isCutaway) {
      // Bold brutalist stamp + vermilion top stripe on fullscreen speaker
      return (
        <AbsoluteFill style={{ zIndex: 45, pointerEvents: "none" }}>
          <div
            style={{
              position: "absolute",
              top: 0,
              left: 0,
              height: 8,
              width: `${progress * 100}%`,
              backgroundColor: theme.accentSecondary,
              borderBottom: "3px solid #111111",
            }}
          />
          <div
            style={{
              position: "absolute",
              top: isCompact ? 28 : 48,
              left: 44,
              padding: "8px 16px",
              backgroundColor: theme.accentSecondary,
              color: "#111111",
              border: "3.5px solid #111111",
              boxShadow: "5px 5px 0 #111111",
              fontFamily: theme.displayFont,
              fontSize: 26,
              letterSpacing: "0.06em",
              lineHeight: 1,
            }}
          >
            {theme.badgeLabel}
          </div>
        </AbsoluteFill>
      );
    }

    const inset = isCompact ? 18 : 24;
    const barH = isCompact ? 54 : 68;
    return (
      <AbsoluteFill style={{ zIndex: 45, pointerEvents: "none" }}>
        {/* Chunky 4px outer poster frame */}
        <div
          style={{
            position: "absolute",
            inset,
            border: "4.5px solid #111111",
            boxSizing: "border-box",
          }}
        >
          {/* Poster header bar inside the thick border */}
          <div
            style={{
              height: barH,
              borderBottom: "4.5px solid #111111",
              backgroundColor: "#FFFFFF",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              padding: "0 20px",
              position: "relative",
              overflow: "hidden",
            }}
          >
            {/* Solid progress fill bar inside header */}
            <div
              style={{
                position: "absolute",
                inset: 0,
                width: `${progress * 100}%`,
                backgroundColor: theme.accent,
                opacity: 0.22,
              }}
            />
            <span
              style={{
                position: "relative",
                zIndex: 2,
                padding: "4px 12px",
                backgroundColor: theme.accentSecondary,
                border: "3px solid #111111",
                fontFamily: theme.monoFont,
                fontSize: 20,
                fontWeight: 800,
                color: "#111111",
              }}
            >
              {theme.badgeLabel}
            </span>
            <span
              style={{
                position: "relative",
                zIndex: 2,
                fontFamily: theme.displayFont,
                fontSize: 28,
                letterSpacing: "0.05em",
                color: "#111111",
              }}
            >
              NO EXCUSES · {formatTimecode(elapsedS)}
            </span>
          </div>
        </div>
      </AbsoluteFill>
    );
  }

  if (theme.archetype === "saas_bento") {
    return (
      <AbsoluteFill style={{ zIndex: 45, pointerEvents: "none" }}>
        {/* Sleek Apple rounded pill progress track */}
        <div
          style={{
            position: "absolute",
            top: isCompact ? 24 : 38,
            left: 64,
            right: isCutaway ? 380 : 64,
            height: 7,
            borderRadius: 999,
            backgroundColor: isFullscreenSpeaker
              ? "rgba(255, 255, 255, 0.26)"
              : "rgba(15, 23, 42, 0.12)",
            overflow: "hidden",
          }}
        >
          <div
            style={{
              height: "100%",
              width: `${progress * 100}%`,
              borderRadius: 999,
              background: `linear-gradient(90deg, ${theme.accent}, ${theme.accentSecondary})`,
            }}
          />
        </div>
      </AbsoluteFill>
    );
  }

  // cinema_luxury: 114px top & bottom letterbox bars + gold inner hairline
  const letterH = isCompact ? 74 : 114;
  return (
    <AbsoluteFill style={{ zIndex: 45, pointerEvents: "none" }}>
      {/* Top letterbox bar */}
      <div
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          right: 0,
          height: letterH,
          backgroundColor: "#040507",
          borderBottom: "1px solid rgba(224, 177, 90, 0.36)",
          display: "flex",
          alignItems: "flex-end",
          justifyContent: "center",
          paddingBottom: isCompact ? 16 : 24,
        }}
      >
        <span
          style={{
            fontFamily: theme.serifFont,
            fontSize: 20,
            letterSpacing: "0.26em",
            color: "rgba(224, 177, 90, 0.85)",
          }}
        >
          {theme.badgeLabel}
        </span>
      </div>

      {/* Bottom letterbox bar with delicate gold progress hairline */}
      <div
        style={{
          position: "absolute",
          bottom: 0,
          left: 0,
          right: 0,
          height: letterH,
          backgroundColor: "#040507",
          borderTop: "1px solid rgba(224, 177, 90, 0.36)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        <div
          style={{
            width: 320,
            height: 2,
            backgroundColor: "rgba(224, 177, 90, 0.18)",
            borderRadius: 99,
            overflow: "hidden",
          }}
        >
          <div
            style={{
              height: "100%",
              width: `${progress * 100}%`,
              backgroundColor: theme.accent,
            }}
          />
        </div>
      </div>
    </AbsoluteFill>
  );
};
