import { useMemo } from "react";
import { AbsoluteFill, useCurrentFrame, useVideoConfig } from "remotion";
import { activeWordIndex, buildCaptionPages, captionPageAt, type CaptionWord } from "./captionTiming";
import { ACCENT_YELLOW, BG_DEEP, easedProgress, FONT_DISPLAY, TEXT_PRIMARY } from "./theme";

export type CaptionOverlayProps = {
  words: CaptionWord[];
  durationSec: number;
  fps: number;
  width?: number;
  height?: number;
  wordsPerPage: number;
  activeColor: string;
  primaryColor: string;
  fontSize: number;
  bottomPercent: number;
  topPercent?: number;
  stylePreset?: string;
};

export const defaultCaptionProps: CaptionOverlayProps = {
  words: [],
  durationSec: 1,
  fps: 30,
  wordsPerPage: 2,
  activeColor: ACCENT_YELLOW,
  primaryColor: TEXT_PRIMARY,
  fontSize: 60,
  bottomPercent: 38,
};

const BOX_PRESETS = new Set(["rapid", "kurz", "pill", "active_box"]);

export const CaptionOverlay: React.FC<CaptionOverlayProps> = ({
  words,
  wordsPerPage,
  activeColor,
  primaryColor,
  fontSize,
  bottomPercent,
  topPercent,
  stylePreset = "rapid",
}) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const t = frame / fps;
  const pages = useMemo(() => buildCaptionPages(words, wordsPerPage), [words, wordsPerPage]);
  const page = captionPageAt(pages, t);

  // Transparent background: the overlay is composited onto the finished Short by FFmpeg.
  if (!page) {
    return <AbsoluteFill style={{ backgroundColor: "transparent" }} />;
  }

  const activeIndex = activeWordIndex(page.words, t);
  const wordStart = page.words[activeIndex].start;
  const boxed = BOX_PRESETS.has(stylePreset);
  const minimal = stylePreset === "minimal";
  const cinematic = stylePreset === "cinematic";
  const settle = 1 - easedProgress(t, wordStart, cinematic ? 0.2 : 0.17);
  const scale = 1 + (minimal ? 0 : cinematic ? 0.025 : 0.09) * settle;
  const lift = minimal ? 0 : (cinematic ? 2 : 4) * settle;

  return (
    <AbsoluteFill style={{ backgroundColor: "transparent" }}>
      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          top: `${topPercent ?? bottomPercent}%`,
          display: "flex",
          justifyContent: "center",
          alignItems: "baseline",
          flexWrap: "wrap",
          columnGap: "0.28em",
          rowGap: "0.12em",
          textAlign: "center",
          fontFamily: cinematic ? "Georgia, serif" : FONT_DISPLAY,
          fontWeight: cinematic || minimal ? 600 : 800,
          fontSize: fontSize * Math.min(width, height) / 1080,
          lineHeight: 1.15,
          padding: `0 ${Math.round(width * 0.085)}px`,
          boxSizing: "border-box",
        }}
      >
        {page.words.map((w, i) => {
          const isActive = i === activeIndex;
          const highlightedBox = boxed && isActive;
          return (
            <span
              key={`${w.start}-${i}`}
              style={{
                color: isActive ? highlightedBox ? BG_DEEP : activeColor : primaryColor,
                maxWidth: "100%",
                overflowWrap: "anywhere",
                transform: isActive ? `translateY(${lift}px) scale(${scale})` : "none",
                backgroundColor: highlightedBox ? activeColor : "transparent",
                borderRadius: boxed ? "0.26em" : undefined,
                padding: boxed ? "0.07em 0.22em" : undefined,
                WebkitTextStroke: highlightedBox ? undefined : `${minimal ? "0.035em" : "0.055em"} #101321`,
                paintOrder: "stroke fill",
                textShadow: highlightedBox ? undefined : "0 0.06em 0.12em #000C",
              }}
            >
              {w.text}
            </span>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};
