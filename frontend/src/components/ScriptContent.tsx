import { toast } from "sonner";

import { FormattedText } from "@/components/FormattedText";
import type { Script } from "@/lib/api";

const IMG_MARKER = "￼"; // marks the image position inside the content
const mediaUrl = (id: string) => `/api/media/${id}`;

/** Renders a library item with its image shown inline at the marker position. */
export function ScriptContent({ script }: { script: Script }) {
  const parts = script.content.split(IMG_MARKER);
  const img = script.image_media_id ? (
    <img src={mediaUrl(script.image_media_id)} alt="" className="max-h-64 w-auto rounded-lg" />
  ) : null;
  return (
    <div className="space-y-2">
      {parts.map((part, i) => (
        <div key={i} className="space-y-2">
          {part.trim() && <FormattedText html={part} className="block" />}
          {i < parts.length - 1 && img}
        </div>
      ))}
      {parts.length === 1 && img /* image with no marker → after the text */}
    </div>
  );
}

/** Copies rich text, falling back to plain when the clipboard refuses HTML. */
export async function copyWithFormatting(content: string) {
  const html = content.replace(/\n/g, "<br>").split(IMG_MARKER).join("");
  const plain = content.replace(/<[^>]*>/g, "").split(IMG_MARKER).join("");
  try {
    await navigator.clipboard.write([
      new ClipboardItem({
        "text/html": new Blob([html], { type: "text/html" }),
        "text/plain": new Blob([plain], { type: "text/plain" }),
      }),
    ]);
  } catch {
    await navigator.clipboard.writeText(plain);
  }
  toast.success("Скопировано с форматированием");
}

/** Content without the image marker — used when inserting into the composer. */
export const contentWithoutImage = (content: string) => content.split(IMG_MARKER).join("");
