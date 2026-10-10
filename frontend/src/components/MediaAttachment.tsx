import { useState } from "react";
import { FileText, Trash2 } from "lucide-react";

import { VideoNotePlayer } from "@/components/VideoNotePlayer";
import { VoiceMessage } from "@/components/VoiceMessage";
import type { Attachment } from "@/lib/api";

// Stickers come as .webp (static), .webm (video) or .tgs (animated). Try image,
// fall back to video, then to a placeholder — no need to know the format upfront.
function StickerMedia({ src }: { src: string }) {
  const [stage, setStage] = useState<"img" | "video" | "fail">("img");
  if (stage === "fail") {
    return <div className="rounded-md bg-background/40 px-2.5 py-1.5 text-xs italic text-muted-foreground">Стикер</div>;
  }
  if (stage === "video") {
    return (
      <video src={src} className="max-h-40 w-auto" autoPlay loop muted playsInline onError={() => setStage("fail")} />
    );
  }
  return <img src={src} alt="Стикер" className="max-h-40 w-auto" onError={() => setStage("video")} />;
}

const TYPE_LABEL: Record<string, string> = {
  photo: "Фото",
  video: "Видео",
  video_note: "Кружочек",
  voice: "Голосовое",
  audio: "Аудио",
  animation: "GIF",
  sticker: "Стикер",
  document: "Файл",
};

function fmtDuration(sec?: number): string {
  if (!sec) return "";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return ` · ${m}:${s.toString().padStart(2, "0")}`;
}

export function MediaAttachment({ att, outbound }: { att: Attachment; outbound?: boolean }) {
  const src = att.media_id ? `/api/media/${att.media_id}` : null;

  // Media file expired (retention) — the attachment is now a text placeholder.
  if (att.stripped) {
    return (
      <div className="inline-flex items-center gap-1.5 rounded-md bg-background/40 px-2.5 py-1.5 text-xs italic text-muted-foreground">
        <Trash2 className="h-3.5 w-3.5 shrink-0 opacity-60" />
        <span>
          {TYPE_LABEL[att.type] || "Вложение"}
          {fmtDuration(att.duration)}
          {att.file_name ? ` · ${att.file_name}` : ""} · медиа удалено
        </span>
      </div>
    );
  }

  if (!src) {
    return (
      <div className="rounded-md bg-background/40 px-2.5 py-1.5 text-xs italic text-muted-foreground">
        {TYPE_LABEL[att.type] || "Вложение"}
        {att.too_large ? " · файл слишком большой" : " · недоступно"}
      </div>
    );
  }

  switch (att.type) {
    case "sticker":
      return <StickerMedia src={src} />;
    case "photo":
      return <img src={src} alt={TYPE_LABEL[att.type]} className="max-h-64 w-auto rounded-lg" loading="lazy" />;
    case "animation":
      return (
        <video src={src} className="max-h-64 w-auto rounded-lg" autoPlay loop muted playsInline />
      );
    case "video":
      return <video src={src} className="max-h-64 w-auto rounded-lg" controls preload="metadata" />;
    case "video_note":
      return <VideoNotePlayer src={src} />;
    case "voice":
      return <VoiceMessage src={src} outbound={outbound} />;
    case "audio":
      return <audio src={src} controls className="w-full max-w-xs" preload="metadata" />;
    case "document":
    default:
      return (
        <a
          href={src}
          download={att.file_name || undefined}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-2 rounded-md border bg-background/40 px-3 py-2 text-sm hover:bg-accent"
        >
          <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
          <span className="truncate">{att.file_name || TYPE_LABEL[att.type] || "Файл"}</span>
        </a>
      );
  }
}
