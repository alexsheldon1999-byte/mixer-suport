import { cn } from "@/lib/utils";

// Renders Telegram-safe HTML (already sanitized server-side to a strict tag
// allowlist, so dangerouslySetInnerHTML is XSS-safe here). whitespace-pre-wrap
// turns the stored "\n" line breaks into visible lines.
export function FormattedText({ html, className }: { html: string; className?: string }) {
  return (
    <span
      className={cn(
        "whitespace-pre-wrap break-words [&_a]:underline [&_blockquote]:border-l-2 [&_blockquote]:border-current/30 [&_blockquote]:pl-2 [&_blockquote]:opacity-90",
        className,
      )}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
