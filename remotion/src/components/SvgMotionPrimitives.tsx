import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import type { MotionTheme } from "../themes";

/** Marker highlighter stroke that sweeps smoothly from left to right behind text. */
export const AnimatedHighlighter: React.FC<{
  color: string;
  startFrame?: number;
  durationFrames?: number;
  heightRatio?: number;
  bottomOffset?: number;
  tiltDeg?: number;
}> = ({
  color,
  startFrame = 8,
  durationFrames = 14,
  heightRatio = 0.44,
  bottomOffset = 4,
  tiltDeg = -1.4,
}) => {
  const frame = useCurrentFrame();
  const progress = interpolate(frame, [startFrame, startFrame + durationFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  return (
    <span
      style={{
        position: "absolute",
        left: -10,
        right: -10,
        bottom: bottomOffset,
        height: `${Math.round(heightRatio * 100)}%`,
        backgroundColor: color,
        borderRadius: 10,
        transformOrigin: "left center",
        transform: `rotate(${tiltDeg}deg) scaleX(${progress})`,
        zIndex: -1,
        pointerEvents: "none",
      }}
    />
  );
};

/** Single crisp hand-drawn editorial underline rendered live via SVG strokeDashoffset. */
export const HandDrawnUnderline: React.FC<{
  color: string;
  startFrame?: number;
  durationFrames?: number;
  height?: number;
  strokeWidth?: number;
}> = ({
  color,
  startFrame = 8,
  durationFrames = 16,
  height = 14,
  strokeWidth = 4.5,
}) => {
  const frame = useCurrentFrame();
  const progress = interpolate(frame, [startFrame, startFrame + durationFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  return (
    <svg
      viewBox="0 0 320 18"
      preserveAspectRatio="none"
      style={{
        position: "absolute",
        left: -2,
        right: -2,
        bottom: -height + 3,
        width: "calc(100% + 4px)",
        height,
        overflow: "visible",
        pointerEvents: "none",
      }}
    >
      <path
        d="M 4 12 Q 108 5, 196 10 T 316 8"
        fill="none"
        stroke={color}
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        pathLength={1}
        strokeDasharray={1}
        strokeDashoffset={1 - progress}
      />
    </svg>
  );
};

/** Organic hand-drawn SVG oval circle sweeping around key emphasis words. */
export const HandDrawnCircle: React.FC<{
  color: string;
  startFrame?: number;
  durationFrames?: number;
  strokeWidth?: number;
}> = ({ color, startFrame = 12, durationFrames = 18, strokeWidth = 5 }) => {
  const frame = useCurrentFrame();
  const progress = interpolate(frame, [startFrame, startFrame + durationFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  return (
    <svg
      viewBox="0 0 300 120"
      preserveAspectRatio="none"
      style={{
        position: "absolute",
        inset: "-14px -22px -12px -22px",
        width: "calc(100% + 44px)",
        height: "calc(100% + 26px)",
        overflow: "visible",
        pointerEvents: "none",
      }}
    >
      <path
        d="M 28 24 C 95 4, 240 6, 282 44 C 310 74, 260 112, 152 110 C 48 108, 6 82, 16 48 C 24 22, 82 14, 146 14"
        fill="none"
        stroke={color}
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        pathLength={1}
        strokeDasharray={1}
        strokeDashoffset={1 - progress}
      />
    </svg>
  );
};

/** Single graceful editorial ink strike-through across an outdated statement. */
export const BrushStrike: React.FC<{
  color: string;
  startFrame?: number;
  durationFrames?: number;
  strokeWidth?: number;
}> = ({ color, startFrame = 14, durationFrames = 16, strokeWidth = 8 }) => {
  const frame = useCurrentFrame();
  const p = interpolate(frame, [startFrame, startFrame + durationFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  return (
    <svg
      viewBox="0 0 800 80"
      preserveAspectRatio="none"
      style={{
        position: "absolute",
        left: -14,
        right: -14,
        top: "50%",
        transform: "translateY(-50%)",
        width: "calc(100% + 28px)",
        height: 44,
        overflow: "visible",
        pointerEvents: "none",
        zIndex: 4,
      }}
    >
      <path
        d="M 8 52 Q 390 36, 792 26"
        fill="none"
        stroke={color}
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        pathLength={1}
        strokeDasharray={1}
        strokeDashoffset={1 - p}
      />
    </svg>
  );
};

/** Vertical SVG flow connector with animated drawn shaft, arrowhead, and signal dot. */
export const AnimatedFlowConnector: React.FC<{
  color: string;
  trackColor: string;
  startFrame: number;
  durationFrames?: number;
  height?: number;
}> = ({ color, trackColor, startFrame, durationFrames = 12, height = 54 }) => {
  const frame = useCurrentFrame();
  const progress = interpolate(frame, [startFrame, startFrame + durationFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const headScale = interpolate(progress, [0.7, 1], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const dotY = 6 + progress * (height - 16);

  return (
    <div style={{ display: "flex", justifyContent: "center", height, width: "100%" }}>
      <svg width={44} height={height} viewBox={`0 0 44 ${height}`} style={{ overflow: "visible" }}>
        <line
          x1={22}
          y1={4}
          x2={22}
          y2={height - 10}
          stroke={trackColor}
          strokeWidth={3}
          strokeLinecap="round"
          strokeDasharray="5 6"
        />
        <line
          x1={22}
          y1={4}
          x2={22}
          y2={height - 10}
          stroke={color}
          strokeWidth={4}
          strokeLinecap="round"
          pathLength={1}
          strokeDasharray={1}
          strokeDashoffset={1 - progress}
        />
        {progress > 0.05 && progress < 0.98 && (
          <circle cx={22} cy={dotY} r={5.5} fill={color} />
        )}
        <path
          d={`M 12 ${height - 17} L 22 ${height - 5} L 32 ${height - 17}`}
          fill="none"
          stroke={color}
          strokeWidth={4}
          strokeLinecap="round"
          strokeLinejoin="round"
          style={{
            opacity: headScale,
            transformOrigin: `22px ${height - 10}px`,
            transform: `scale(${0.6 + headScale * 0.4})`,
          }}
        />
      </svg>
    </div>
  );
};

export interface CursorWaypoint {
  frame: number;
  x: number;
  y: number;
  click?: boolean;
}

/** Interactive UI pointer cursor gliding smoothly across waypoints with click ripples. */
export const AnimatedCursor: React.FC<{
  waypoints: CursorWaypoint[];
  accentColor: string;
}> = ({ waypoints, accentColor }) => {
  const frame = useCurrentFrame();
  if (!waypoints.length) return null;

  let x = waypoints[0].x;
  let y = waypoints[0].y;

  for (let i = 0; i < waypoints.length - 1; i++) {
    const a = waypoints[i];
    const b = waypoints[i + 1];
    if (frame >= a.frame && frame <= b.frame) {
      const t = interpolate(frame, [a.frame, b.frame], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
        easing: Easing.inOut(Easing.cubic),
      });
      x = a.x + (b.x - a.x) * t;
      y = a.y + (b.y - a.y) * t;
      break;
    }
    if (frame > b.frame) {
      x = b.x;
      y = b.y;
    }
  }

  let activePress = 0;
  let activeRipple = -1;
  for (const wp of waypoints) {
    if (!wp.click) continue;
    const dt = frame - wp.frame;
    if (dt >= -2 && dt <= 6) {
      activePress = Math.max(
        activePress,
        interpolate(dt, [-2, 1, 6], [0, 1, 0], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        })
      );
    }
    if (dt >= 0 && dt <= 14) {
      activeRipple = Math.max(activeRipple, dt / 14);
    }
  }

  const cursorScale = 1 - activePress * 0.18;
  const entryOpacity = interpolate(frame, [0, 5], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <div
      style={{
        position: "absolute",
        left: x,
        top: y,
        opacity: entryOpacity,
        pointerEvents: "none",
        zIndex: 25,
      }}
    >
      {activeRipple >= 0 && (
        <div
          style={{
            position: "absolute",
            left: -24,
            top: -24,
            width: 48,
            height: 48,
            borderRadius: "50%",
            border: `3.5px solid ${accentColor}`,
            transform: `scale(${0.4 + activeRipple * 1.45})`,
            opacity: 1 - activeRipple,
          }}
        />
      )}
      <svg
        width={52}
        height={56}
        viewBox="0 0 32 36"
        style={{
          transformOrigin: "2px 2px",
          transform: `scale(${cursorScale}) rotate(-6deg)`,
          filter: "drop-shadow(0 8px 14px rgba(0,0,0,0.28))",
        }}
      >
        <path
          d="M 4 3 L 26 17 L 16 19.5 L 22 30.5 L 17.5 32.8 L 11.5 21.5 L 4 27.5 Z"
          fill="#FFFFFF"
          stroke="#111111"
          strokeWidth={2.3}
          strokeLinejoin="round"
        />
      </svg>
    </div>
  );
};

/** Rounded checkbox with animated SVG checkmark draw on click frame. */
export const AnimatedCheckmark: React.FC<{
  checkedAtFrame: number;
  theme: MotionTheme;
  size?: number;
}> = ({ checkedAtFrame, theme, size = 44 }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const isChecked = frame >= checkedAtFrame;
  const tickProgress = isChecked
    ? spring({
        frame: frame - checkedAtFrame,
        fps,
        config: { damping: 14, stiffness: 240, mass: 0.7 },
      })
    : 0;

  return (
    <div
      style={{
        width: size,
        height: size,
        minWidth: size,
        borderRadius: 13,
        backgroundColor: isChecked ? theme.success : theme.surface,
        border: `2.5px solid ${isChecked ? theme.success : theme.borderStrong}`,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        transform: `scale(${1 + tickProgress * 0.08 - (1 - tickProgress) * 0.04})`,
      }}
    >
      <svg width={size * 0.56} height={size * 0.56} viewBox="0 0 24 24">
        <path
          d="M 4.5 12.5 L 9.8 17.5 L 19.5 6.8"
          fill="none"
          stroke="#FFFFFF"
          strokeWidth={3.2}
          strokeLinecap="round"
          strokeLinejoin="round"
          pathLength={1}
          strokeDasharray={1}
          strokeDashoffset={1 - Math.min(1, tickProgress)}
        />
      </svg>
    </div>
  );
};

/** Animated 7-bar audio waveform visualizing active speech cadence. */
export const LiveVoiceWaveform: React.FC<{
  color: string;
  bars?: number;
  height?: number;
}> = ({ color, bars = 7, height = 22 }) => {
  const frame = useCurrentFrame();
  return (
    <div
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 3.5,
        height,
      }}
    >
      {Array.from({ length: bars }).map((_, i) => {
        const wave =
          0.32 +
          0.68 *
            Math.abs(
              Math.sin(frame * 0.36 + i * 0.95) * Math.cos(frame * 0.19 - i * 0.45)
            );
        const barH = Math.max(4, Math.round(height * wave));
        return (
          <span
            key={i}
            style={{
              width: 3.5,
              height: barH,
              borderRadius: 99,
              backgroundColor: color,
              display: "inline-block",
            }}
          />
        );
      })}
    </div>
  );
};

/** Diagonal/vertical accent bar wipe sweeping smoothly on transition === "wipe". */
export const CurtainWipe: React.FC<{
  color: string;
  durationFrames?: number;
}> = ({ color, durationFrames = 10 }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  if (frame < 0 || frame > durationFrames) return null;

  const p = interpolate(frame, [0, durationFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.inOut(Easing.cubic),
  });
  const barW = width * 0.42;
  const x = interpolate(p, [0, 1], [-barW - 140, width + 140]);
  const opacity = p < 0.8 ? 0.92 : interpolate(p, [0.8, 1], [0.92, 0]);

  return (
    <div
      style={{
        position: "absolute",
        left: x,
        top: -height * 0.1,
        width: barW,
        height: height * 1.2,
        backgroundColor: color,
        transform: "skewX(-12deg)",
        opacity,
        pointerEvents: "none",
        zIndex: 80,
      }}
    />
  );
};
