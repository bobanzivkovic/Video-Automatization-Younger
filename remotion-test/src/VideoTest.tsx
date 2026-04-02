import React from "react";
import {
  AbsoluteFill,
  Audio,
  Img,
  Sequence,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { loadFont } from "@remotion/google-fonts/Montserrat";

// Load Montserrat Bold (closest free alternative to Neue Montreal Bold)
const { fontFamily } = loadFont("normal", { weights: ["700", "800"] });

// ── Config ─────────────────────────────────────────────────────────────────

const SCENE_FRAMES = 150; // 5 seconds per scene at 30fps
const FADE_FRAMES = 18;   // 0.6s crossfade between scenes

const SCENES = [
  {
    image: "scene_01.jpg",
    caption:
      "Your bones are losing density right now — and most women don't even know it.",
  },
  {
    image: "scene_02.jpg",
    caption:
      "Once you understand what estrogen does to your skeleton, everything changes.",
  },
];

// Ken Burns: each scene gets slow zoom + drift
const KEN_BURNS = [
  { startScale: 1.0, endScale: 1.12, startX: 0, endX: -2.5, startY: 0, endY: -1.5 },
  { startScale: 1.1, endScale: 1.0,  startX: 2,  endX: 0,    startY: -1, endY: 0 },
];

// ── Word-by-word caption ────────────────────────────────────────────────────

function WordCaption({ caption }: { caption: string }) {
  const frame = useCurrentFrame();
  const words = caption.split(" ");
  // Space words evenly across 80% of scene duration, starting at frame 10
  const startFrame = 10;
  const totalAvailable = SCENE_FRAMES * 0.8 - startFrame;
  const interval = words.length > 1 ? totalAvailable / (words.length - 1) : 0;

  return (
    <div
      style={{
        position: "absolute",
        bottom: 160,
        left: 64,
        right: 64,
        textAlign: "center",
        fontFamily,
        fontWeight: 800,
        fontSize: 54,
        lineHeight: 1.4,
        display: "flex",
        flexWrap: "wrap",
        justifyContent: "center",
        alignItems: "flex-end",
        gap: "0 12px",
        rowGap: 8,
      }}
    >
      {words.map((word, i) => {
        const wordStart = startFrame + i * interval;
        // Each word fades in over 5 frames
        const opacity = interpolate(frame - wordStart, [0, 5], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });
        const translateY = interpolate(frame - wordStart, [0, 8], [6, 0], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });
        return (
          <span
            key={i}
            style={{
              color: "white",
              opacity,
              transform: `translateY(${translateY}px)`,
              display: "inline-block",
              // Gaussian blur shadow: layered drop-shadows = soft glow effect
              filter:
                "drop-shadow(0px 0px 6px rgba(0,0,0,1)) " +
                "drop-shadow(0px 2px 8px rgba(0,0,0,0.95)) " +
                "drop-shadow(0px 0px 20px rgba(0,0,0,0.85))",
            }}
          >
            {word}
          </span>
        );
      })}
    </div>
  );
}

// ── Single scene ────────────────────────────────────────────────────────────

function Scene({ sceneIndex }: { sceneIndex: number }) {
  const frame = useCurrentFrame();
  const scene = SCENES[sceneIndex];
  const kb = KEN_BURNS[sceneIndex];

  // Ken Burns: smooth interpolation across scene duration
  const progress = frame / SCENE_FRAMES;
  const scale = interpolate(progress, [0, 1], [kb.startScale, kb.endScale]);
  const tx = interpolate(progress, [0, 1], [kb.startX, kb.endX]);
  const ty = interpolate(progress, [0, 1], [kb.startY, kb.endY]);

  // Fade in at scene start, fade out at scene end
  const opacity = interpolate(
    frame,
    [0, FADE_FRAMES, SCENE_FRAMES - FADE_FRAMES, SCENE_FRAMES],
    [0, 1, 1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

  return (
    <AbsoluteFill style={{ opacity }}>
      {/* Image with Ken Burns */}
      <div style={{ width: "100%", height: "100%", overflow: "hidden" }}>
        <Img
          src={staticFile(scene.image)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            transform: `scale(${scale}) translate(${tx}%, ${ty}%)`,
            transformOrigin: "center center",
          }}
        />
      </div>

      {/* Subtle gradient vignette at bottom for caption readability */}
      <div
        style={{
          position: "absolute",
          bottom: 0,
          left: 0,
          right: 0,
          height: 500,
          background:
            "linear-gradient(to top, rgba(0,0,0,0.75) 0%, rgba(0,0,0,0.3) 50%, transparent 100%)",
        }}
      />

      {/* Word-by-word captions */}
      <WordCaption caption={scene.caption} />
    </AbsoluteFill>
  );
}

// ── Main composition ────────────────────────────────────────────────────────

export const VideoTest: React.FC = () => {
  return (
    <AbsoluteFill style={{ backgroundColor: "black" }}>
      {/* Background music — snowfall at 15% volume */}
      <Audio src={staticFile("snowfall.mp3")} volume={0.15} />

      {/* Scene 1: frames 0–149 */}
      <Sequence from={0} durationInFrames={SCENE_FRAMES + FADE_FRAMES}>
        <Scene sceneIndex={0} />
      </Sequence>

      {/* Scene 2: starts at frame 132 (overlaps by FADE_FRAMES for crossfade) */}
      <Sequence from={SCENE_FRAMES - FADE_FRAMES} durationInFrames={SCENE_FRAMES + FADE_FRAMES}>
        <Scene sceneIndex={1} />
      </Sequence>
    </AbsoluteFill>
  );
};
