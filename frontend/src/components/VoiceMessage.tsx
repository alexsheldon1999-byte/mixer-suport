import { useRef, useState } from "react";
import { Pause, Play } from "lucide-react";

import { cn } from "@/lib/utils";

function fmt(sec: number) {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

// Static pseudo-waveform bars — decorative, like Telegram's voice bubble.
const BARS = [5, 9, 14, 8, 18, 22, 12, 7, 16, 24, 20, 10, 6, 13, 19, 15, 9, 21, 11, 7, 14, 8, 5, 12];

export function VoiceMessage({ src, outbound }: { src: string; outbound?: boolean }) {
  const audio = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [progress, setProgress] = useState(0); // 0..1
  const [duration, setDuration] = useState(0);
  const [current, setCurrent] = useState(0);

  const toggle = () => {
    const el = audio.current;
    if (!el) return;
    if (playing) el.pause();
    else el.play();
  };

  const played = Math.round(progress * BARS.length);

  return (
    <div
      className={cn(
        "flex w-64 max-w-full items-center gap-3 rounded-xl px-2 py-1.5",
        outbound ? "bg-primary-foreground/10" : "bg-background/50",
      )}
    >
      <button
        onClick={toggle}
        className={cn(
          "grid h-9 w-9 shrink-0 place-items-center rounded-full",
          outbound ? "bg-primary-foreground text-primary" : "bg-primary text-primary-foreground",
        )}
      >
        {playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4 translate-x-0.5" />}
      </button>

      <div className="min-w-0 flex-1">
        <div className="flex h-7 items-center gap-[2px]">
          {BARS.map((h, i) => (
            <span
              key={i}
              className={cn(
                "w-[3px] rounded-full transition-colors",
                i < played ? "bg-current opacity-90" : "bg-current opacity-30",
              )}
              style={{ height: `${h}px` }}
            />
          ))}
        </div>
        <div className="mt-0.5 text-[11px] tabular-nums opacity-70">
          {fmt(playing || current ? current : duration)}
        </div>
      </div>

      <audio
        ref={audio}
        src={src}
        preload="metadata"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => {
          setPlaying(false);
          setProgress(0);
          setCurrent(0);
        }}
        onLoadedMetadata={(e) => setDuration(e.currentTarget.duration || 0)}
        onTimeUpdate={(e) => {
          const el = e.currentTarget;
          setCurrent(el.currentTime);
          setProgress(el.duration ? el.currentTime / el.duration : 0);
        }}
        className="hidden"
      />
    </div>
  );
}
