import React from "react";
import { Composition } from "remotion";
import { VideoTest } from "./VideoTest";

export const Root: React.FC = () => {
  return (
    <Composition
      id="VideoTest"
      component={VideoTest}
      durationInFrames={300}  // 10 seconds at 30fps
      fps={30}
      width={1080}
      height={1920}
    />
  );
};
