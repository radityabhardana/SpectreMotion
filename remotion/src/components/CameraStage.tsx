import React from "react";
import { AbsoluteFill, Easing, OffthreadVideo, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import type { MotionTheme } from "../themes";
import type { SpeakerLayout } from "../types";

interface CameraRect {
  left: number;
  top: number;
  width: number;
  height: number;
  radius: number;
  opacity: number;
  scale: number;
}

function getLayoutRect(
  layout: SpeakerLayout,
  theme: MotionTheme,
  w: number,
  h: number
): CameraRect {
  const sx = w / 1080;
  const sy = h / 1920;

  switch (layout) {
    case "medallion":
      return {
        left: Math.round((theme.archetype === "swiss_brutalist" ? 794 : 832) * sx),
        top: Math.round((theme.archetype === "swiss_brutalist" ? 116 : 92) * sy),
        width: Math.round((theme.archetype === "swiss_brutalist" ? 216 : 186) * sx),
        height: Math.round((theme.archetype === "swiss_brutalist" ? 216 : 186) * sx),
        radius: 999,
        opacity: 1,
        scale: 1.04,
      };
    case "split_top":
      return {
        left: Math.round(64 * sx),
        top: Math.round(112 * sy),
        width: Math.round(952 * sx),
        height: Math.round(588 * sy),
        radius: theme.archetype === "editorial_magazine" ? 22 : 28,
        opacity: 1,
        scale: 1.02,
      };
    case "pip_tr":
      return {
        left: Math.round((theme.archetype === "tech_hud" ? 738 : 742) * sx),
        top: Math.round((theme.archetype === "tech_hud" ? 112 : 100) * sy),
        width: Math.round((theme.archetype === "tech_hud" ? 278 : 276) * sx),
        height: Math.round((theme.archetype === "tech_hud" ? 342 : 332) * sy),
        radius: theme.archetype === "saas_bento" ? 26 : 18,
        opacity: 1,
        scale: 1.03,
      };
    case "fullscreen_punch":
      return {
        left: 0,
        top: 0,
        width: w,
        height: h,
        radius: 0,
        opacity: 1,
        scale: 1.0,
      };
    case "hidden":
    default:
      return {
        left: 0,
        top: 0,
        width: w,
        height: h,
        radius: 0,
        opacity: 0,
        scale: 1.0,
      };
  }
}

interface Props {
  mediaSrc: string;
  currentLayout: SpeakerLayout;
  previousLayout: SpeakerLayout;
  framesInScene: number;
  theme: MotionTheme;
  isCutaway: boolean;
  speakerCutIndex?: number;
  topic?: string;
}

/**
 * Persistent unmuted `<OffthreadVideo>` stage styled distinctively per theme archetype,
 * plus an ambient blurred muted backdrop video for documentary, `saas_bento` & `cinema_luxury` cutaways.
 */
export const CameraStage: React.FC<Props> = ({
  mediaSrc,
  currentLayout,
  previousLayout,
  framesInScene,
  theme,
  isCutaway,
  speakerCutIndex = 0,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();

  const morphT = interpolate(framesInScene, [0, 12], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  const targetRect = getLayoutRect(currentLayout, theme, width, height);
  const fromLayout: SpeakerLayout =
    previousLayout === "hidden" && currentLayout !== "hidden"
      ? currentLayout
      : previousLayout;
  const fromRect = getLayoutRect(fromLayout, theme, width, height);
  if (previousLayout === "hidden") {
    fromRect.opacity = 0;
  }

  const mix = (a: number, b: number) => a + (b - a) * morphT;
  const left = mix(fromRect.left, targetRect.left);
  const top = mix(fromRect.top, targetRect.top);
  const boxW = mix(fromRect.width, targetRect.width);
  const boxH = mix(fromRect.height, targetRect.height);
  const radius = mix(fromRect.radius, targetRect.radius);
  const isCleanDoc = theme.archetype === "editorial_magazine";

  let opacity = mix(fromRect.opacity, targetRect.opacity);
  if (isCleanDoc) {
    if (previousLayout === "fullscreen_punch" && currentLayout === "fullscreen_punch") {
      opacity = 1;
    } else if (previousLayout === "hidden" && currentLayout === "fullscreen_punch") {
      opacity = interpolate(framesInScene, [0, 4], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      });
    } else if (previousLayout === "fullscreen_punch" && currentLayout === "hidden") {
      opacity = interpolate(framesInScene, [0, 6], [1, 0], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      });
    }
  }

  const baseScale = mix(fromRect.scale, targetRect.scale);

  // Alternating wide/tight jump-cut pacing for clean documentary; Swiss brutalist uses punchier dynamic push-in
  const isTightCut = speakerCutIndex % 2 === 1;
  const pushMax = theme.archetype === "swiss_brutalist" ? 0.075 : 0.045;
  const liveZoom =
    currentLayout === "fullscreen_punch"
      ? isCleanDoc
        ? (isTightCut ? 1.09 : 1.0) +
          interpolate(framesInScene, [0, 120], [0, 0.032], { extrapolateRight: "clamp" })
        : baseScale + interpolate(framesInScene, [0, 90], [0, pushMax], { extrapolateRight: "clamp" })
      : baseScale;

  const zIndex = currentLayout === "fullscreen_punch" || currentLayout === "hidden" ? 10 : 35;
  const isFullscreen = currentLayout === "fullscreen_punch" || currentLayout === "hidden";

  const hasAmbientLayer =
    isCleanDoc || theme.archetype === "saas_bento" || theme.archetype === "cinema_luxury";
  const showAmbient = hasAmbientLayer && isCutaway;
  const ambientOpacity = !showAmbient
    ? 0
    : isCleanDoc
      ? interpolate(framesInScene, [0, 6], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        })
      : 1;

  // Container border & elevation per archetype when speaker is PiP/Split/Medallion
  let containerBorder = "none";
  let containerShadow = "none";
  if (!isFullscreen) {
    if (theme.archetype === "swiss_brutalist") {
      containerBorder = "5px solid #111111";
      containerShadow = "9px 9px 0 #111111";
    } else if (theme.archetype === "tech_hud") {
      containerBorder = "2px solid rgba(56, 189, 248, 0.52)";
      containerShadow = "0 18px 44px rgba(2, 6, 23, 0.72), 0 0 26px rgba(56, 189, 248, 0.2)";
    } else if (theme.archetype === "saas_bento") {
      containerBorder = "3px solid #FFFFFF";
      containerShadow = "0 22px 52px rgba(15, 23, 42, 0.22)";
    } else if (theme.archetype === "editorial_magazine") {
      containerBorder = "1.5px solid rgba(24, 22, 19, 0.18)";
      containerShadow = "0 16px 40px rgba(24, 22, 19, 0.16)";
    } else {
      containerBorder = "2px solid rgba(224, 177, 90, 0.45)";
      containerShadow = "0 20px 50px rgba(0, 0, 0, 0.65)";
    }
  }

  const videoFilter =
    isCleanDoc
      ? "contrast(1.05) saturate(0.92) brightness(0.98)"
      : theme.archetype === "cinema_luxury"
        ? "contrast(1.06) saturate(0.88)"
        : theme.archetype === "tech_hud"
          ? "contrast(1.04) saturate(0.95)"
          : "none";

  return (
    <>
      {/* Persistent muted ambient blurred backdrop for Documentary, Apple Bento & Cinema Luxury cutaways */}
      {hasAmbientLayer && (
        <AbsoluteFill
          style={{
            zIndex: 6,
            opacity: ambientOpacity,
            pointerEvents: "none",
            overflow: "hidden",
          }}
        >
          <OffthreadVideo
            src={mediaSrc}
            muted
            style={{
              width: "100%",
              height: "100%",
              objectFit: "cover",
              objectPosition: "center 24%",
              transform: isCleanDoc ? "scale(1.08)" : "scale(1.14)",
              filter: isCleanDoc
                ? "blur(14px) saturate(0.45) brightness(0.42) contrast(1.08)"
                : theme.archetype === "saas_bento"
                  ? "blur(24px) saturate(0.85) brightness(1.08)"
                  : "blur(12px) saturate(0.45) contrast(1.08)",
            }}
          />
          <AbsoluteFill
            style={{
              background: isCleanDoc
                ? "radial-gradient(circle at 50% 46%, rgba(9,9,11,0.52) 0%, rgba(5,5,7,0.84) 100%)"
                : theme.archetype === "saas_bento"
                  ? "rgba(248, 250, 252, 0.80)"
                  : "radial-gradient(circle at 50% 42%, rgba(8,10,14,0.68) 0%, rgba(5,6,9,0.88) 100%)",
            }}
          />
          {isCleanDoc && (
            <svg
              width={width}
              height={height}
              style={{ position: "absolute", inset: 0, opacity: 0.03, pointerEvents: "none" }}
            >
              <filter id="ed-doc-ambient-grain">
                <feTurbulence type="fractalNoise" baseFrequency="0.82" numOctaves="2" stitchTiles="stitch" />
              </filter>
              <rect width="100%" height="100%" filter="url(#ed-doc-ambient-grain)" />
            </svg>
          )}
        </AbsoluteFill>
      )}

      {/* Primary persistent unmuted speaker stage */}
      <div
        style={{
          position: "absolute",
          left,
          top,
          width: boxW,
          height: boxH,
          borderRadius: radius,
          opacity,
          overflow: "hidden",
          zIndex,
          pointerEvents: "none",
          boxShadow: containerShadow,
          border: containerBorder,
          backgroundColor: "#0B0C10",
        }}
      >
        <AbsoluteFill
          style={{
            transform: `scale(${liveZoom})`,
            transformOrigin: "center 32%",
          }}
        >
          <OffthreadVideo
            src={mediaSrc}
            style={{
              width: "100%",
              height: "100%",
              objectFit: "cover",
              objectPosition: "center 24%",
              filter: videoFilter,
            }}
          />
        </AbsoluteFill>

        {currentLayout === "fullscreen_punch" && (
          <AbsoluteFill
            style={{
              background: theme.videoVignette,
              pointerEvents: "none",
            }}
          />
        )}

        {/* Tech HUD PiP decorative cyan corner reticles & live mini-equalizer */}
        {!isFullscreen && theme.archetype === "tech_hud" && (
          <>
            <svg
              width={boxW}
              height={boxH}
              viewBox={`0 0 ${Math.max(1, boxW)} ${Math.max(1, boxH)}`}
              style={{ position: "absolute", inset: 0, pointerEvents: "none" }}
            >
              <path d="M 10 28 L 10 10 L 28 10" fill="none" stroke="#22D3EE" strokeWidth={3} />
              <path
                d={`M ${boxW - 28} 10 L ${boxW - 10} 10 L ${boxW - 10} 28`}
                fill="none"
                stroke="#22D3EE"
                strokeWidth={3}
              />
              <path
                d={`M 10 ${boxH - 28} L 10 ${boxH - 10} L 28 ${boxH - 10}`}
                fill="none"
                stroke="#22D3EE"
                strokeWidth={3}
              />
              <path
                d={`M ${boxW - 28} ${boxH - 10} L ${boxW - 10} ${boxH - 10} L ${boxW - 10} ${boxH - 28}`}
                fill="none"
                stroke="#22D3EE"
                strokeWidth={3}
              />
            </svg>
            <div
              style={{
                position: "absolute",
                left: 14,
                bottom: 12,
                display: "flex",
                alignItems: "flex-end",
                gap: 4,
                height: 18,
              }}
            >
              {[0.6, 1.0, 0.75, 0.9, 0.5].map((amp, i) => {
                const barH = 5 + Math.abs(Math.sin(frame * 0.25 + i * 1.1)) * 12 * amp;
                return (
                  <span
                    key={i}
                    style={{
                      width: 4,
                      height: barH,
                      borderRadius: 2,
                      backgroundColor: "#22D3EE",
                    }}
                  />
                );
              })}
            </div>
          </>
        )}
      </div>
    </>
  );
};
