import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { AnimatedHighlighter } from "../components/SvgMotionPrimitives";
import type { MotionTheme } from "../themes";
import type { MotionScene, MotionWord } from "../types";

interface Props {
  scene: MotionScene;
  theme: MotionTheme;
  words: MotionWord[];
  topic?: string;
}

interface CaptionToken {
  text: string;
  isActive: boolean;
  highlight?: boolean;
}

interface EditorialToken {
  displayText: string;
  startS: number;
  endS: number;
  state: "upcoming" | "spoken" | "active";
  isAccentHero: boolean;
}

interface EditorialPhrase {
  tokens: EditorialToken[];
  chunkStartS: number;
  chunkIndex: number;
  heroIdx: number;
}

const EDITORIAL_STOPWORDS = new Set([
  "di", "ke", "dari", "yang", "dan", "ini", "itu", "gue", "lu", "ada",
  "jadi", "tapi", "nih", "tuh", "gitu", "oh", "karena", "sama", "juga",
  "nya", "bukan", "satu", "the", "a", "an", "to", "in", "is", "of",
  "and", "that", "for", "on", "with", "it",
]);

function cleanCmpWord(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]/g, "");
}

function stripTrailingClausePunctuation(text: string): string {
  const cleaned = text.replace(/[.,]+$/, "");
  return cleaned || text;
}

function resolveHeroTokenIndex(tokens: EditorialToken[]): number {
  const accentIdx = tokens.findIndex((t) => t.isAccentHero);
  if (accentIdx >= 0) return accentIdx;

  let bestIdx = -1;
  let bestLen = -1;
  tokens.forEach((t, i) => {
    const clean = cleanCmpWord(t.displayText);
    if (clean.length >= 3 && !EDITORIAL_STOPWORDS.has(clean) && clean.length > bestLen) {
      bestLen = clean.length;
      bestIdx = i;
    }
  });
  return bestIdx >= 0 ? bestIdx : Math.max(0, tokens.length - 1);
}

function resolveEditorialPhrase(
  scene: MotionScene,
  words: MotionWord[],
  absTimeS: number
): EditorialPhrase | null {
  const windowWords = words.filter(
    (w) => w.end >= scene.start_s - 0.08 && w.start <= scene.end_s + 0.08
  );
  const punchNorm = cleanCmpWord(scene.punch_word || "");

  if (windowWords.length > 0) {
    if (absTimeS < windowWords[0].start - 0.12) {
      return null;
    }

    // Group into natural 2-3 word chunks bounded by length, punctuation, and pauses
    const rawChunks: Array<{ words: MotionWord[]; pauseBefore: boolean; punctBreakBefore: boolean }> = [];
    let current: MotionWord[] = [];
    let currentChars = 0;
    let pauseBefore = true;
    let punctBreakBefore = false;

    for (let i = 0; i < windowWords.length; i++) {
      const w = windowWords[i];
      const prev = i > 0 ? windowWords[i - 1] : null;
      const gapPause = prev ? w.start - prev.end > 0.30 : true;
      const prevPunct = prev ? /[.!?,;:]$/.test(prev.text.trim()) : false;
      const len = w.text.trim().length;

      const mustFlush =
        current.length > 0 &&
        (current.length >= 3 ||
          (current.length >= 2 && currentChars + 1 + len > 20) ||
          prevPunct ||
          gapPause);

      if (mustFlush) {
        rawChunks.push({ words: current, pauseBefore, punctBreakBefore });
        current = [w];
        currentChars = len;
        pauseBefore = gapPause;
        punctBreakBefore = prevPunct;
      } else {
        current.push(w);
        currentChars += (current.length > 1 ? 1 : 0) + len;
      }
    }
    if (current.length > 0) {
      rawChunks.push({ words: current, pauseBefore, punctBreakBefore });
    }

    // Rebalance [3 words, 1 word] contiguous runs when combined length <= 26 chars
    for (let i = 0; i < rawChunks.length - 1; i++) {
      const left = rawChunks[i];
      const right = rawChunks[i + 1];
      if (
        left.words.length === 3 &&
        right.words.length === 1 &&
        !right.pauseBefore &&
        !right.punctBreakBefore
      ) {
        const combinedLen =
          left.words.concat(right.words).map((w) => w.text.trim()).join(" ").length;
        if (combinedLen <= 26) {
          const moved = left.words.pop()!;
          right.words.unshift(moved);
        }
      }
    }

    const chunks = rawChunks.map((c) => c.words);

    let chosenIdx = chunks.findIndex((chunk, i) => {
      const nextStart = i + 1 < chunks.length ? chunks[i + 1][0].start : Infinity;
      const chunkEnd = Math.min(chunk[chunk.length - 1].end + 0.35, nextStart - 0.03);
      return absTimeS >= chunk[0].start - 0.04 && absTimeS <= chunkEnd;
    });
    if (chosenIdx < 0) {
      for (let i = chunks.length - 1; i >= 0; i--) {
        const end = chunks[i][chunks[i].length - 1].end;
        const nextStart = i + 1 < chunks.length ? chunks[i + 1][0].start : Infinity;
        if (absTimeS >= end && absTimeS <= Math.min(end + 0.45, nextStart - 0.03)) {
          chosenIdx = i;
          break;
        }
      }
    }
    if (chosenIdx < 0) {
      chosenIdx = chunks.findIndex(
        (chunk) => absTimeS < chunk[0].start && chunk[0].start - absTimeS <= 0.12
      );
    }
    if (chosenIdx < 0) {
      return null;
    }

    const chosen = chunks[chosenIdx];
    const tokens: EditorialToken[] = chosen.map((w) => {
      let state: EditorialToken["state"] = "upcoming";
      if (absTimeS >= w.start - 0.03 && absTimeS <= w.end + 0.08) {
        state = "active";
      } else if (absTimeS > w.end + 0.08) {
        state = "spoken";
      }
      const isAccentHero =
        Boolean(w.highlight) ||
        (punchNorm !== "" && cleanCmpWord(w.text) === punchNorm);
      return {
        displayText: stripTrailingClausePunctuation(w.text.trim()),
        startS: w.start,
        endS: w.end,
        state,
        isAccentHero,
      };
    });

    return {
      tokens,
      chunkStartS: chosen[0].start,
      chunkIndex: chosenIdx,
      heroIdx: resolveHeroTokenIndex(tokens),
    };
  }

  const fallbackWords: string[] =
    scene.lines && scene.lines.length > 0
      ? scene.lines.join(" ").split(/\s+/).filter(Boolean).slice(-3)
      : [];
  if (!fallbackWords.length) return null;

  const fallbackTokens: EditorialToken[] = fallbackWords.map((word, i) => ({
    displayText: stripTrailingClausePunctuation(word),
    startS: scene.start_s + i * 0.15,
    endS: scene.end_s,
    state: i === fallbackWords.length - 1 ? "active" : "spoken",
    isAccentHero: punchNorm !== "" && cleanCmpWord(word) === punchNorm,
  }));

  return {
    tokens: fallbackTokens,
    chunkStartS: scene.start_s,
    chunkIndex: 0,
    heroIdx: resolveHeroTokenIndex(fallbackTokens),
  };
}

/**
 * Resolve the current 4-word phrase and highlight index once so legacy non-documentary
 * archetypes consume uniform word state.
 */
function resolveCaptionTokens(
  scene: MotionScene,
  words: MotionWord[],
  absTimeS: number
): CaptionToken[] {
  const windowWords = words.filter(
    (w) => w.end >= scene.start_s - 0.1 && w.start <= scene.end_s + 0.1
  );

  if (windowWords.length > 0) {
    let idx = windowWords.findIndex(
      (w) => absTimeS >= w.start - 0.04 && absTimeS <= w.end + 0.14
    );
    if (idx < 0) {
      idx = absTimeS < windowWords[0].start ? 0 : windowWords.length - 1;
    }
    const chunkIdx = Math.floor(idx / 4);
    const activeChunk = windowWords.slice(chunkIdx * 4, chunkIdx * 4 + 4);

    let activeIdx = -1;
    for (let i = 0; i < activeChunk.length; i++) {
      const w = activeChunk[i];
      if (absTimeS >= w.start - 0.02 && absTimeS <= w.end + 0.06) {
        activeIdx = i;
      }
    }
    if (activeIdx < 0) {
      activeIdx = activeChunk.findIndex((w) => absTimeS < w.start);
      if (activeIdx < 0) activeIdx = activeChunk.length - 1;
    }

    return activeChunk.map((w, i) => ({
      text: w.text,
      isActive: i === activeIdx,
      highlight: w.highlight,
    }));
  }

  const fallbackWords: string[] =
    scene.lines && scene.lines.length > 0
      ? scene.lines.join(" ").split(/\s+/).filter(Boolean).slice(-4)
      : [];
  return fallbackWords.map((word, i) => ({
    text: word,
    isActive: i === fallbackWords.length - 1,
  }));
}

/**
 * 5 genuinely distinct speaker-mode visual languages:
 * 1) Editorial Magazine: serene serif keyword enlargement + terracotta highlighter brush
 * 2) Tech HUD: corner viewfinder reticles + frosted glass caption bar + equalizer
 * 3) Swiss Brutalist: ALL-CAPS Anton bold outline + tilted yellow/vermilion sticker pop
 * 4) SaaS Bento: bright white frosted Apple pill capsule + electric-indigo active pill
 * 5) Cinema Luxury: documentary centered gold ornament + glowing champagne-gold serif
 */
export const SpeakerPunchScene: React.FC<Props> = ({ scene, theme, words }) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const absTimeS = scene.start_s + frame / fps;
  const isCompact = height < 1400;

  if (theme.archetype === "editorial_magazine") {
    const phrase = resolveEditorialPhrase(scene, words, absTimeS);
    if (!phrase || !phrase.tokens.length) return null;

    const { tokens, chunkIndex, heroIdx } = phrase;
    const phaseOffset = Math.floor(Math.max(0, scene.start_s) / 5);
    const rot = chunkIndex + phaseOffset;
    const scale = isCompact ? 0.74 : 1;

    const heroToken = tokens[heroIdx] || tokens[tokens.length - 1];
    const beforeTokens = tokens.slice(0, heroIdx);
    const afterTokens = tokens.slice(heroIdx + 1);
    const heroLen = heroToken.displayText.replace(/[^a-zA-Z0-9]/g, "").length;
    const heroColor = heroToken.isAccentHero ? theme.accent : "#FFFFFF";
    const heroGlow = heroToken.isAccentHero
      ? "0 0 34px rgba(240, 207, 142, 0.28), 0 8px 28px rgba(0, 0, 0, 0.88)"
      : "0 8px 28px rgba(0, 0, 0, 0.88)";

    const renderKineticToken = (
      tok: EditorialToken,
      key: string,
      opts: {
        fontFamily: string;
        fontStyle?: "normal" | "italic";
        fontWeight: number;
        fontSize: number;
        lineHeight: number;
        letterSpacing: string;
        textTransform?: "uppercase" | "none";
        color: string;
        textShadow: string;
        bleedItalic?: boolean;
      }
    ) => {
      const wordAgeFrames = (absTimeS - tok.startS) * fps;
      const wordOpacity = interpolate(wordAgeFrames, [-2, 4], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      });
      const wordRiseY = interpolate(wordAgeFrames, [-1, 6], [28, 0], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
        easing: Easing.out(Easing.exp),
      });
      const wordBlurPx = interpolate(wordAgeFrames, [-1, 5], [4, 0], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      });

      return (
        <span
          key={key}
          style={{
            display: "inline-block",
            fontFamily: opts.fontFamily,
            fontStyle: opts.fontStyle || "normal",
            fontWeight: opts.fontWeight,
            fontSize: opts.fontSize,
            lineHeight: opts.lineHeight,
            letterSpacing: opts.letterSpacing,
            textTransform: opts.textTransform || "none",
            color: opts.color,
            textShadow: opts.textShadow,
            opacity: wordOpacity,
            transform: `translateY(${wordRiseY}px)`,
            filter: wordBlurPx > 0.05 ? `blur(${wordBlurPx}px)` : "none",
            padding: opts.bleedItalic ? "12px 26px 18px 14px" : "2px 4px",
            margin: opts.bleedItalic ? "-12px -26px -18px -14px" : "-2px -4px",
          }}
        >
          {tok.displayText}
        </span>
      );
    };

    let composition: React.ReactNode = null;

    if (tokens.length === 1) {
      const useSerifSolo = rot % 2 === 0;
      composition = useSerifSolo
        ? renderKineticToken(heroToken, `solo-${heroToken.displayText}`, {
            fontFamily: theme.serifFont,
            fontStyle: "italic",
            fontWeight: 400,
            fontSize: Math.round((heroLen > 9 ? 94 : 112) * scale),
            lineHeight: 0.92,
            letterSpacing: "-0.02em",
            color: heroColor,
            textShadow: heroGlow,
            bleedItalic: true,
          })
        : renderKineticToken(heroToken, `solo-${heroToken.displayText}`, {
            fontFamily: '"Anton", sans-serif',
            fontWeight: 400,
            fontSize: Math.round((heroLen > 9 ? 80 : 98) * scale),
            lineHeight: 0.92,
            letterSpacing: "0.02em",
            textTransform: "uppercase",
            color: heroColor,
            textShadow: "0 8px 28px rgba(0, 0, 0, 0.90)",
          });
    } else if (rot % 3 === 0) {
      // Composition A ("serif_stack"): wide-tracked Light Inter 300 Tier 1 + sweeping Instrument Serif Italic Tier 2
      const serifSize = Math.round((heroLen > 9 ? 92 : heroLen > 7 ? 108 : 118) * scale);
      composition = (
        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 6 }}>
          {beforeTokens.length > 0 && (
            <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "center", gap: "4px 18px" }}>
              {beforeTokens.map((t, i) =>
                renderKineticToken(t, `s1-pre-${t.displayText}-${i}`, {
                  fontFamily: theme.headlineFont,
                  fontWeight: 300,
                  fontSize: isCompact ? 24 : 32,
                  lineHeight: 1.15,
                  letterSpacing: "0.26em",
                  textTransform: "uppercase",
                  color: "rgba(255, 255, 255, 0.78)",
                  textShadow: "0 4px 18px rgba(0, 0, 0, 0.88)",
                })
              )}
            </div>
          )}
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              justifyContent: "center",
              alignItems: "baseline",
              gap: "8px 18px",
            }}
          >
            {renderKineticToken(heroToken, `s1-hero-${heroToken.displayText}`, {
              fontFamily: theme.serifFont,
              fontStyle: "italic",
              fontWeight: 400,
              fontSize: serifSize,
              lineHeight: 0.90,
              letterSpacing: "-0.02em",
              color: heroColor,
              textShadow: heroGlow,
              bleedItalic: true,
            })}
            {afterTokens.map((t, i) =>
              renderKineticToken(t, `s1-post-${t.displayText}-${i}`, {
                fontFamily: theme.headlineFont,
                fontWeight: 300,
                fontSize: isCompact ? 32 : 44,
                lineHeight: 1.08,
                letterSpacing: "-0.015em",
                color: "rgba(255, 255, 255, 0.78)",
                textShadow: "0 4px 18px rgba(0, 0, 0, 0.88)",
              })
            )}
          </div>
        </div>
      );
    } else if (rot % 3 === 1) {
      // Composition B ("condensed_stack"): delicate Instrument Serif Italic Tier 1 + tall condensed Anton uppercase Tier 2
      const antonSize = Math.round((heroLen > 9 ? 82 : 102) * scale);
      composition = (
        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 4 }}>
          {beforeTokens.length > 0 && (
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                justifyContent: "center",
                gap: "4px 14px",
                marginBottom: -4,
              }}
            >
              {beforeTokens.map((t, i) =>
                renderKineticToken(t, `s2-pre-${t.displayText}-${i}`, {
                  fontFamily: theme.serifFont,
                  fontStyle: "italic",
                  fontWeight: 400,
                  fontSize: isCompact ? 38 : 52,
                  lineHeight: 1.0,
                  letterSpacing: "-0.01em",
                  color: "rgba(255, 255, 255, 0.82)",
                  textShadow: "0 4px 20px rgba(0, 0, 0, 0.88)",
                  bleedItalic: true,
                })
              )}
            </div>
          )}
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              justifyContent: "center",
              alignItems: "baseline",
              gap: "8px 16px",
            }}
          >
            {renderKineticToken(heroToken, `s2-hero-${heroToken.displayText}`, {
              fontFamily: '"Anton", sans-serif',
              fontWeight: 400,
              fontSize: antonSize,
              lineHeight: 0.92,
              letterSpacing: "0.02em",
              textTransform: "uppercase",
              color: heroColor,
              textShadow: "0 8px 28px rgba(0, 0, 0, 0.90)",
            })}
            {afterTokens.map((t, i) =>
              renderKineticToken(t, `s2-post-${t.displayText}-${i}`, {
                fontFamily: theme.serifFont,
                fontStyle: "italic",
                fontWeight: 400,
                fontSize: isCompact ? 38 : 50,
                lineHeight: 1.0,
                letterSpacing: "-0.01em",
                color: "rgba(255, 255, 255, 0.82)",
                textShadow: "0 4px 20px rgba(0, 0, 0, 0.88)",
                bleedItalic: true,
              })
            )}
          </div>
        </div>
      );
    } else {
      // Composition C ("inline_editorial"): expressive single mixed-baseline row (Inter 300 + Instrument Serif Italic)
      composition = (
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            justifyContent: "center",
            alignItems: "baseline",
            gap: "8px 18px",
          }}
        >
          {tokens.map((t, i) =>
            i === heroIdx
              ? renderKineticToken(t, `s3-hero-${t.displayText}-${i}`, {
                  fontFamily: theme.serifFont,
                  fontStyle: "italic",
                  fontWeight: 400,
                  fontSize: isCompact ? 68 : 94,
                  lineHeight: 0.95,
                  letterSpacing: "-0.02em",
                  color: heroColor,
                  textShadow: heroGlow,
                  bleedItalic: true,
                })
              : renderKineticToken(t, `s3-sup-${t.displayText}-${i}`, {
                  fontFamily: theme.headlineFont,
                  fontWeight: 300,
                  fontSize: isCompact ? 36 : 48,
                  lineHeight: 1.1,
                  letterSpacing: "-0.015em",
                  color: "rgba(255, 255, 255, 0.78)",
                  textShadow: "0 4px 20px rgba(0, 0, 0, 0.88)",
                })
          )}
        </div>
      );
    }

    return (
      <div style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
        <div
          style={{
            position: "absolute",
            left: 64,
            right: 64,
            bottom: isCompact ? 84 : 230,
            display: "flex",
            justifyContent: "center",
            textAlign: "center",
          }}
        >
          {composition}
        </div>
      </div>
    );
  }

  const enterOpacity = interpolate(frame, [0, 8], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const enterY = spring({
    frame,
    fps,
    config: theme.springConfig,
  });

  const tokens = resolveCaptionTokens(scene, words, absTimeS);
  if (!tokens.length) return null;

  // 2. TECH HUD: frosted dark terminal caption dock + corner reticle brackets
  if (theme.archetype === "tech_hud") {
    return (
      <div style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
        {/* Corner HUD lens reticles */}
        <svg
          width="100%"
          height="100%"
          viewBox="0 0 1080 1920"
          preserveAspectRatio="none"
          style={{ position: "absolute", inset: 0, opacity: 0.48 }}
        >
          <path d="M 48 190 L 48 140 L 98 140" fill="none" stroke="#22D3EE" strokeWidth={3} />
          <path d="M 982 140 L 1032 140 L 1032 190" fill="none" stroke="#22D3EE" strokeWidth={3} />
          <path d="M 48 1680 L 48 1730 L 98 1730" fill="none" stroke="#22D3EE" strokeWidth={3} />
          <path d="M 982 1730 L 1032 1730 L 1032 1680" fill="none" stroke="#22D3EE" strokeWidth={3} />
        </svg>

        <div
          style={{
            position: "absolute",
            left: 56,
            right: 56,
            bottom: isCompact ? 64 : 168,
            display: "flex",
            justifyContent: "center",
            opacity: enterOpacity,
            transform: `translateY(${(1 - enterY) * 18}px)`,
          }}
        >
          <div
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 18,
              padding: isCompact ? "14px 22px" : "18px 28px",
              borderRadius: 22,
              backgroundColor: "rgba(9, 12, 24, 0.84)",
              border: "1.5px solid rgba(56, 189, 248, 0.42)",
              boxShadow: "0 20px 50px rgba(0, 0, 0, 0.55), 0 0 24px rgba(56, 189, 248, 0.16)",
              maxWidth: "100%",
            }}
          >
            {/* Animated cyan 6-bar waveform */}
            <div style={{ display: "flex", alignItems: "center", gap: 4, height: 32, flexShrink: 0 }}>
              {[0.55, 0.95, 0.7, 1.0, 0.6, 0.85].map((amp, i) => {
                const bh = 8 + Math.abs(Math.sin(frame * 0.28 + i * 1.1)) * 22 * amp;
                return (
                  <span
                    key={i}
                    style={{
                      width: 4,
                      height: bh,
                      borderRadius: 3,
                      background: `linear-gradient(180deg, ${theme.accentSecondary}, ${theme.accent})`,
                    }}
                  />
                );
              })}
            </div>

            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                alignItems: "center",
                gap: "8px 12px",
              }}
            >
              {tokens.map((tok, i) => (
                <span
                  key={`${tok.text}-${i}`}
                  style={{
                    fontFamily: theme.headlineFont,
                    fontSize: isCompact ? 42 : 52,
                    fontWeight: 700,
                    lineHeight: 1.15,
                    letterSpacing: "-0.02em",
                    padding: tok.isActive ? "4px 14px" : "4px 2px",
                    borderRadius: 12,
                    background: tok.isActive
                      ? `linear-gradient(135deg, ${theme.accentSecondary}, ${theme.accent})`
                      : "transparent",
                    color: tok.isActive ? "#07080F" : "#E2E8F0",
                  }}
                >
                  {tok.text}
                </span>
              ))}
            </div>
          </div>
        </div>
      </div>
    );
  }

  // 3. SWISS BRUTALIST: ALL-CAPS Anton 80px bold outline + tilted yellow brutalist sticker
  if (theme.archetype === "swiss_brutalist") {
    return (
      <div style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
        <div
          style={{
            position: "absolute",
            left: 52,
            right: 52,
            bottom: isCompact ? 76 : 196,
            display: "flex",
            flexWrap: "wrap",
            justifyContent: "center",
            alignItems: "center",
            gap: "12px 18px",
            opacity: enterOpacity,
            transform: `translateY(${(1 - enterY) * 18}px)`,
          }}
        >
          {tokens.map((tok, i) => {
            const label = tok.text.toUpperCase();
            if (tok.isActive) {
              return (
                <span
                  key={`${tok.text}-${i}`}
                  style={{
                    display: "inline-block",
                    fontFamily: theme.displayFont,
                    fontSize: isCompact ? 62 : 82,
                    lineHeight: 1.0,
                    letterSpacing: "0.02em",
                    color: "#111111",
                    backgroundColor: theme.accentSecondary,
                    border: "4px solid #111111",
                    boxShadow: "7px 7px 0 #111111",
                    padding: isCompact ? "6px 16px" : "8px 22px",
                    transform: "rotate(-2deg) scale(1.08)",
                  }}
                >
                  {label}
                </span>
              );
            }
            return (
              <span
                key={`${tok.text}-${i}`}
                style={{
                  display: "inline-block",
                  fontFamily: theme.displayFont,
                  fontSize: isCompact ? 58 : 76,
                  lineHeight: 1.0,
                  letterSpacing: "0.02em",
                  color: "#FFFFFF",
                  WebkitTextStroke: "3px #111111",
                  textShadow:
                    "4px 4px 0 #111111, -2px -2px 0 #111111, 2px -2px 0 #111111, -2px 2px 0 #111111",
                }}
              >
                {label}
              </span>
            );
          })}
        </div>
      </div>
    );
  }

  // 4. SAAS BENTO: Bright frosted white floating capsule + electric-indigo active pill
  if (theme.archetype === "saas_bento") {
    return (
      <div style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
        <div
          style={{
            position: "absolute",
            left: 56,
            right: 56,
            bottom: isCompact ? 68 : 172,
            display: "flex",
            justifyContent: "center",
            opacity: enterOpacity,
            transform: `translateY(${(1 - enterY) * 16}px)`,
          }}
        >
          <div
            style={{
              display: "inline-flex",
              flexWrap: "wrap",
              justifyContent: "center",
              alignItems: "center",
              gap: "8px 12px",
              padding: isCompact ? "14px 22px" : "18px 28px",
              borderRadius: 28,
              backgroundColor: "rgba(255, 255, 255, 0.95)",
              border: "1px solid rgba(15, 23, 42, 0.08)",
              boxShadow: "0 20px 50px rgba(15, 23, 42, 0.25)",
              maxWidth: "100%",
            }}
          >
            {tokens.map((tok, i) => (
              <span
                key={`${tok.text}-${i}`}
                style={{
                  fontFamily: theme.displayFont,
                  fontSize: isCompact ? 40 : 48,
                  fontWeight: 800,
                  lineHeight: 1.15,
                  letterSpacing: "-0.02em",
                  padding: tok.isActive ? "4px 16px" : "4px 4px",
                  borderRadius: 16,
                  backgroundColor: tok.isActive ? theme.accent : "transparent",
                  color: tok.isActive ? "#FFFFFF" : theme.text,
                  boxShadow: tok.isActive ? "0 8px 18px rgba(79, 70, 229, 0.32)" : "none",
                }}
              >
                {tok.text}
              </span>
            ))}
          </div>
        </div>
      </div>
    );
  }

  // 5. CINEMA LUXURY: Documentary ivory + burnished champagne gold glow above bottom letterbox
  if (theme.archetype === "cinema_luxury") {
    return (
      <div style={{ position: "absolute", inset: 0, pointerEvents: "none" }}>
        <div
          style={{
            position: "absolute",
            left: 68,
            right: 68,
            bottom: isCompact ? 104 : 185,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            textAlign: "center",
            gap: 14,
            opacity: enterOpacity,
            transform: `translateY(${(1 - enterY) * 14}px)`,
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 14,
              color: "rgba(224, 177, 90, 0.72)",
              fontSize: 16,
              letterSpacing: "0.25em",
            }}
          >
            <span style={{ width: 42, height: 1, backgroundColor: "rgba(224,177,90,0.45)" }} />
            <span>◆</span>
            <span style={{ width: 42, height: 1, backgroundColor: "rgba(224,177,90,0.45)" }} />
          </div>

          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              justifyContent: "center",
              alignItems: "baseline",
              gap: "8px 18px",
              lineHeight: 1.2,
            }}
          >
            {tokens.map((tok, i) => (
              <span
                key={`${tok.text}-${i}`}
                style={{
                  display: "inline-block",
                  fontFamily: tok.isActive ? theme.serifFont : theme.bodyFont,
                  fontStyle: tok.isActive ? "italic" : "normal",
                  fontSize: tok.isActive ? (isCompact ? 54 : 66) : isCompact ? 46 : 56,
                  fontWeight: tok.isActive ? 700 : 600,
                  letterSpacing: tok.isActive ? "-0.01em" : "-0.02em",
                  color: tok.isActive ? theme.accent : "rgba(246, 241, 231, 0.9)",
                  textShadow: tok.isActive
                    ? "0 0 28px rgba(224, 177, 90, 0.58), 0 4px 16px rgba(0,0,0,0.85)"
                    : "0 4px 18px rgba(0, 0, 0, 0.8)",
                }}
              >
                {tok.text}
              </span>
            ))}
          </div>
        </div>
      </div>
    );
  }

  // All archetypes (including editorial_magazine above) handled cleanly
  return null;
};
