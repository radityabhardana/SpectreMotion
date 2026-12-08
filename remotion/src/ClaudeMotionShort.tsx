import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  Sequence,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { CameraStage } from "./components/CameraStage";
import { MotionBackdrop, ThemeChrome } from "./components/MotionBackdrop";
import { CurtainWipe } from "./components/SvgMotionPrimitives";
import { ensureFontsLoaded } from "./fonts";
import { ContrastStrikeScene } from "./scenes/ContrastStrikeScene";
import { CursorUiScene } from "./scenes/CursorUiScene";
import { DataOrbitScene } from "./scenes/DataOrbitScene";
import { KineticSlamScene } from "./scenes/KineticSlamScene";
import { SpeakerPunchScene } from "./scenes/SpeakerPunchScene";
import { SplitFlowScene } from "./scenes/SplitFlowScene";
import { getTheme } from "./themes";
import type { MotionBeat, MotionProps, MotionScene, SpeakerLayout } from "./types";

function beatsToFallbackScenes(
  props: MotionProps,
  durationS: number
): MotionScene[] {
  const mode = props.mode || "hybrid";
  const isFaceless = mode === "faceless";
  const hookWords = (props.hookText || props.topic || "Highlight Utama")
    .replace(/[*[\]]/g, "")
    .trim()
    .split(/\s+/)
    .filter(Boolean);

  const legacyBeats: MotionBeat[] = Array.isArray(props.beats) ? props.beats : [];
  const firstBeat = legacyBeats[0];

  const t1 = Math.max(1.2, Math.round(durationS * 0.34 * 100) / 100);
  const t2 = Math.max(t1 + 1.4, Math.round(durationS * 0.72 * 100) / 100);

  const scenes: MotionScene[] = [
    {
      id: "fallback-open",
      type: isFaceless ? "kinetic_slam" : "speaker_punch",
      start_s: 0,
      end_s: t1,
      speaker_layout: isFaceless ? "hidden" : "fullscreen_punch",
      transition: "morph",
      lines: [
        hookWords.slice(0, 3).join(" ") || "Mindset Baru",
        hookWords.slice(3, 6).join(" ") || "Mulai Hari Ini",
      ].filter(Boolean),
      highlight_word: hookWords[hookWords.length - 1] || "",
    },
  ];

  if (firstBeat && firstBeat.type === "stat") {
    scenes.push({
      id: firstBeat.id || "fallback-stat",
      type: "data_orbit",
      start_s: t1,
      end_s: t2,
      speaker_layout: "hidden",
      transition: "morph",
      title: firstBeat.title,
      metric_value: firstBeat.numeric_value,
      metric_prefix: firstBeat.value_prefix,
      metric_suffix: firstBeat.value_suffix,
      metric_display: firstBeat.value,
      subline: firstBeat.subtitle,
    });
  } else {
    scenes.push({
      id: firstBeat?.id || "fallback-cutaway",
      type: "kinetic_slam",
      start_s: t1,
      end_s: t2,
      speaker_layout: "hidden",
      transition: "morph",
      lines: firstBeat?.title
        ? [firstBeat.title]
        : [hookWords.slice(0, 4).join(" "), hookWords.slice(4, 8).join(" ")].filter(Boolean),
      highlight_word: hookWords[hookWords.length - 1] || "",
      subline: firstBeat?.subtitle,
    });
  }

  scenes.push({
    id: "fallback-close",
    type: isFaceless ? "kinetic_slam" : "speaker_punch",
    start_s: t2,
    end_s: durationS,
    speaker_layout: isFaceless ? "hidden" : "fullscreen_punch",
    transition: "morph",
    lines: hookWords.length ? [hookWords.join(" ")] : ["Fokus Utama"],
  });
  return scenes;
}

const SceneTransitionShell: React.FC<{
  transition?: MotionScene["transition"];
  accentColor: string;
  durationFrames: number;
  isFirst: boolean;
  isCleanDocumentary?: boolean;
  isSpeakerScene?: boolean;
  children: React.ReactNode;
}> = ({
  transition = "morph",
  accentColor,
  durationFrames,
  isFirst,
  isCleanDocumentary = false,
  isSpeakerScene = false,
  children,
}) => {
  const frame = useCurrentFrame();

  if (isCleanDocumentary && isSpeakerScene) {
    return <AbsoluteFill>{children}</AbsoluteFill>;
  }

  if (isCleanDocumentary) {
    const crossfade = isFirst
      ? 1
      : interpolate(frame, [0, 6], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
          easing: Easing.out(Easing.cubic),
        });
    return <AbsoluteFill style={{ opacity: crossfade }}>{children}</AbsoluteFill>;
  }

  const inFrames = Math.min(10, Math.max(4, Math.floor(durationFrames * 0.14)));

  const enterT = isFirst
    ? 1
    : interpolate(frame, [0, inFrames], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
        easing: Easing.out(Easing.cubic),
      });

  const translateX = transition === "push" ? (1 - enterT) * 44 : 0;
  const translateY = transition === "morph" ? (1 - enterT) * 14 : 0;

  return (
    <AbsoluteFill
      style={{
        opacity: isFirst ? 1 : enterT,
        transform: `translate3d(${translateX}px, ${translateY}px, 0)`,
      }}
    >
      {children}
      {!isFirst && transition === "wipe" && (
        <CurtainWipe color={accentColor} durationFrames={9} />
      )}
    </AbsoluteFill>
  );
};

export const ClaudeMotionShort: React.FC<MotionProps> = (props) => {
  ensureFontsLoaded();

  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const durationS = durationInFrames / fps;
  const timeS = frame / fps;
  const theme = getTheme(props.theme);
  const mode = props.mode || "hybrid";
  const mediaSrc = props.mediaFile ? staticFile(props.mediaFile) : null;
  const words = Array.isArray(props.words) ? props.words : [];

  const rawScenes =
    Array.isArray(props.scenes) && props.scenes.length > 0
      ? props.scenes
      : beatsToFallbackScenes(props, durationS);

  const scenes: MotionScene[] = rawScenes.map((s) => {
    if (mode === "faceless") {
      return {
        ...s,
        speaker_layout: "hidden",
        type: s.type === "speaker_punch" ? "kinetic_slam" : s.type,
      };
    }
    if (mode === "talking_overlay" && s.speaker_layout === "hidden") {
      return { ...s, speaker_layout: "pip_tr" };
    }
    // Hybrid mode: each theme imposes its signature camera framing during cutaway scenes
    if (s.type !== "speaker_punch" && s.speaker_layout === "hidden") {
      return { ...s, speaker_layout: theme.cutawaySpeakerLayout };
    }
    return s;
  });

  let activeIdx = scenes.findIndex((s) => timeS >= s.start_s && timeS < s.end_s);
  if (activeIdx < 0) {
    activeIdx = scenes.length > 0 ? scenes.length - 1 : 0;
  }
  const activeScene = scenes[activeIdx];
  const prevScene = activeIdx > 0 ? scenes[activeIdx - 1] : activeScene;
  const isCutaway = activeScene ? activeScene.type !== "speaker_punch" : false;
  const currentLayout: SpeakerLayout =
    mode === "faceless" || !mediaSrc ? "hidden" : activeScene?.speaker_layout || "hidden";
  const previousLayout: SpeakerLayout =
    mode === "faceless" || !mediaSrc ? "hidden" : prevScene?.speaker_layout || currentLayout;
  const activeStartFrame = activeScene ? Math.round(activeScene.start_s * fps) : 0;
  const framesInScene = Math.max(0, frame - activeStartFrame);

  const speakerCutIndex = scenes
    .slice(0, activeIdx)
    .filter((s) => s.type === "speaker_punch").length;
  const isCleanDocumentary = theme.archetype === "editorial_magazine";

  const isFullscreenSpeaker = currentLayout === "fullscreen_punch";
  const hasAmbientVideo =
    mode !== "faceless" &&
    Boolean(mediaSrc) &&
    isCutaway &&
    (isCleanDocumentary ||
      theme.archetype === "saas_bento" ||
      theme.archetype === "cinema_luxury");

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg }}>
      {/* Layer 1 (zIndex 5): Theme backdrop world */}
      <MotionBackdrop
        theme={theme}
        isCutaway={isCutaway}
        isFullscreenSpeaker={isFullscreenSpeaker}
        hasAmbientVideo={hasAmbientVideo}
      />

      {/* Faceless mode audio track */}
      {mode === "faceless" && mediaSrc && props.hasAudio !== false && (
        <Audio src={mediaSrc} />
      )}

      {/* Layer 2 (zIndex 6 / 10 / 35): Persistent single unmuted speaker camera */}
      {mode !== "faceless" && mediaSrc && (
        <CameraStage
          mediaSrc={mediaSrc}
          currentLayout={currentLayout}
          previousLayout={previousLayout}
          framesInScene={framesInScene}
          theme={theme}
          isCutaway={isCutaway}
          speakerCutIndex={speakerCutIndex}
          topic={props.topic}
        />
      )}

      {/* Layer 3 (zIndex 30): Theme-specific Scene Choreography & Speaker Captions */}
      <AbsoluteFill style={{ zIndex: 30, pointerEvents: "none" }}>
        {scenes.map((scene, idx) => {
          const fromFrame = Math.max(0, Math.round(scene.start_s * fps));
          const endFrame =
            idx === scenes.length - 1
              ? durationInFrames
              : Math.min(durationInFrames, Math.round(scene.end_s * fps));
          const sceneFrames = endFrame - fromFrame;
          if (sceneFrames <= 1) return null;

          return (
            <Sequence key={scene.id || `scene-${idx}`} from={fromFrame} durationInFrames={sceneFrames}>
              <SceneTransitionShell
                transition={scene.transition}
                accentColor={theme.accent}
                durationFrames={sceneFrames}
                isFirst={idx === 0}
                isCleanDocumentary={isCleanDocumentary}
                isSpeakerScene={scene.type === "speaker_punch"}
              >
                {scene.type === "kinetic_slam" && (
                  <KineticSlamScene
                    scene={scene}
                    theme={theme}
                    words={words}
                    durationFrames={sceneFrames}
                    speakerLayout={scene.speaker_layout}
                  />
                )}
                {scene.type === "split_flow" && (
                  <SplitFlowScene
                    scene={scene}
                    theme={theme}
                    durationFrames={sceneFrames}
                    speakerLayout={scene.speaker_layout}
                  />
                )}
                {scene.type === "cursor_ui" && (
                  <CursorUiScene
                    scene={scene}
                    theme={theme}
                    durationFrames={sceneFrames}
                    speakerLayout={scene.speaker_layout}
                  />
                )}
                {scene.type === "contrast_strike" && (
                  <ContrastStrikeScene
                    scene={scene}
                    theme={theme}
                    durationFrames={sceneFrames}
                    speakerLayout={scene.speaker_layout}
                  />
                )}
                {scene.type === "data_orbit" && (
                  <DataOrbitScene
                    scene={scene}
                    theme={theme}
                    durationFrames={sceneFrames}
                    speakerLayout={scene.speaker_layout}
                  />
                )}
                {scene.type === "speaker_punch" && (
                  <SpeakerPunchScene
                    scene={scene}
                    theme={theme}
                    words={words}
                    topic={props.topic}
                  />
                )}
              </SceneTransitionShell>
            </Sequence>
          );
        })}
      </AbsoluteFill>

      {/* Layer 4 (zIndex 45): Theme architectural chrome (folio / HUD / brutalist frame / letterbox) */}
      <ThemeChrome
        theme={theme}
        isCutaway={isCutaway}
        isFullscreenSpeaker={isFullscreenSpeaker}
        hasAmbientVideo={hasAmbientVideo}
      />

      {/* Optional corner brand watermark only when explicitly enabled */}
      {props.watermark?.enabled && props.watermark.text?.trim() && (
        <div
          style={{
            position: "absolute",
            zIndex: 85,
            ...(props.watermark.position === "tl"
              ? { top: 44, left: 48 }
              : props.watermark.position === "bl"
                ? { bottom: 32, left: 48 }
                : props.watermark.position === "br"
                  ? { bottom: 32, right: 48 }
                  : { top: 44, right: 48 }),
            fontFamily: theme.monoFont,
            fontSize: 22,
            fontWeight: 700,
            letterSpacing: "0.05em",
            color: currentLayout === "fullscreen_punch" ? "#FFFFFF" : theme.textMuted,
            opacity: Math.max(0.15, Math.min(1, props.watermark.opacity ?? 0.65)),
          }}
        >
          {props.watermark.text.trim()}
        </div>
      )}
    </AbsoluteFill>
  );
};
