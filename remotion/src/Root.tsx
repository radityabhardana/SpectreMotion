import React from "react";
import { Composition } from "remotion";
import { ClaudeMotionShort } from "./ClaudeMotionShort";
import type { MotionProps } from "./types";

const DEFAULT_PROPS: MotionProps = {
  width: 1080,
  height: 1920,
  fps: 30,
  durationInFrames: 255,
  mode: "hybrid",
  theme: "claude_editorial",
  hookText: "Percaya diri muncul saat kamu menepati janji ke diri sendiri",
  hookDurationS: 2.8,
  showHook: true,
  showCaptions: true,
  topic: "Percaya Diri & Janji Diri",
  words: [
    { text: "Dan", start: 0.1, end: 0.3 },
    { text: "ketika", start: 0.3, end: 0.6 },
    { text: "lu", start: 0.6, end: 0.8 },
    { text: "udah", start: 0.8, end: 1.0 },
    { text: "bisa", start: 1.0, end: 1.3 },
    { text: "capai", start: 1.3, end: 1.6 },
    { text: "itu,", start: 1.6, end: 1.9 },
    { text: "rasa", start: 2.0, end: 2.3 },
    { text: "percaya", start: 2.3, end: 2.7, highlight: true },
    { text: "diri", start: 2.7, end: 3.1, highlight: true },
    { text: "lu", start: 3.1, end: 3.4 },
    { text: "akan", start: 3.4, end: 3.7 },
    { text: "muncul.", start: 3.7, end: 4.2 },
    { text: "Karena", start: 4.5, end: 4.9 },
    { text: "lu", start: 4.9, end: 5.1 },
    { text: "akhirnya", start: 5.1, end: 5.6 },
    { text: "menepati", start: 5.6, end: 6.1, highlight: true },
    { text: "janji", start: 6.1, end: 6.5, highlight: true },
    { text: "ke", start: 6.5, end: 6.7 },
    { text: "diri", start: 6.7, end: 7.0 },
    { text: "sendiri.", start: 7.0, end: 7.6 },
  ],
  scenes: [
    {
      id: "editorial-1",
      type: "speaker_punch",
      start_s: 0.0,
      end_s: 2.8,
      speaker_layout: "fullscreen_punch",
      transition: "morph",
    },
    {
      id: "editorial-2",
      type: "contrast_strike",
      start_s: 2.8,
      end_s: 6.2,
      speaker_layout: "hidden",
      transition: "morph",
      strike_text: "bohongin diri lu sendiri",
      reveal_text: "menepati janji ke diri sendiri",
      highlight_word: "janji",
      subline: "Kepercayaan diri tumbuh dari bukti nyata.",
    },
    {
      id: "editorial-3",
      type: "speaker_punch",
      start_s: 6.2,
      end_s: 8.5,
      speaker_layout: "fullscreen_punch",
      transition: "morph",
    },
  ],
};

export const RemotionRoot: React.FC = () => {
  return (
    <Composition
      id="ClaudeMotionShort"
      component={ClaudeMotionShort}
      durationInFrames={DEFAULT_PROPS.durationInFrames}
      fps={DEFAULT_PROPS.fps}
      width={DEFAULT_PROPS.width}
      height={DEFAULT_PROPS.height}
      defaultProps={DEFAULT_PROPS}
      calculateMetadata={({ props }) => {
        const w = Number(props.width) || 1080;
        const h = Number(props.height) || 1920;
        const fps = Number(props.fps) || 30;
        const dur = Math.max(15, Number(props.durationInFrames) || 255);
        return {
          width: w - (w % 2),
          height: h - (h % 2),
          fps,
          durationInFrames: dur,
        };
      }}
    />
  );
};
