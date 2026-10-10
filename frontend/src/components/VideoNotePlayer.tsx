import { useRef, useState } from "react";
import { Play } from "lucide-react";

export function VideoNotePlayer({ src }: { src: string }) {
  const video = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);

  const toggle = () => {
    const el = video.current;
    if (!el) return;
    if (el.paused) {
      el.muted = false;
      el.play();
    } else {
      el.pause();
    }
  };

  return (
    <button onClick={toggle} className="group relative h-44 w-44 shrink-0 overflow-hidden rounded-full">
      <video
        ref={video}
        src={src}
        className="h-full w-full object-cover"
        playsInline
        loop
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
      />
      {!playing && (
        <span className="absolute inset-0 grid place-items-center bg-black/25 transition-colors group-hover:bg-black/35">
          <span className="grid h-12 w-12 place-items-center rounded-full bg-black/50 text-white backdrop-blur-sm">
            <Play className="h-6 w-6 translate-x-0.5" fill="currentColor" />
          </span>
        </span>
      )}
    </button>
  );
}
