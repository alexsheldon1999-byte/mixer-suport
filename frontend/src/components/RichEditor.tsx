import { useEffect, useRef } from "react";
import { Bold, ImagePlus, Italic, Link2, Quote, Strikethrough, Underline } from "lucide-react";

import { cn } from "@/lib/utils";

// Telegram-HTML stores line breaks as "\n"; contenteditable needs <br> to show them.
const toEditable = (html: string) => html.replace(/\n/g, "<br>");

type EditorApi = {
  exec: (command: string, value?: string) => void;
  toggleQuote: () => void;
};
type Cmd = { icon: typeof Bold; title: string; run: (api: EditorApi) => void };

const COMMANDS: Cmd[] = [
  { icon: Bold, title: "Жирный", run: ({ exec }) => exec("bold") },
  { icon: Italic, title: "Курсив", run: ({ exec }) => exec("italic") },
  { icon: Underline, title: "Подчёркнутый", run: ({ exec }) => exec("underline") },
  { icon: Strikethrough, title: "Зачёркнутый", run: ({ exec }) => exec("strikeThrough") },
  {
    icon: Link2,
    title: "Ссылка",
    run: ({ exec }) => {
      const url = window.prompt("Ссылка (URL):", "https://");
      if (url) exec("createLink", url);
    },
  },
  { icon: Quote, title: "Цитата", run: ({ toggleQuote }) => toggleQuote() },
];

/** Nearest <blockquote> between `node` and the editor root, if any. */
function enclosingQuote(node: Node | null, root: HTMLElement): HTMLElement | null {
  for (let n: Node | null = node; n && n !== root; n = n.parentNode) {
    if ((n as HTMLElement).tagName === "BLOCKQUOTE") return n as HTMLElement;
  }
  return null;
}

export function RichEditor({
  html,
  onChange,
  placeholder,
  onSubmit,
  onImageUpload,
  rows = 2,
}: {
  html?: string; // initial editor HTML, loaded once on mount
  onChange: (html: string) => void;
  placeholder?: string;
  onSubmit?: () => void; // Ctrl/⌘+Enter
  onImageUpload?: () => Promise<string | null>; // returns an image URL to insert
  rows?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const savedRange = useRef<Range | null>(null);

  useEffect(() => {
    if (ref.current && html) ref.current.innerHTML = toEditable(html);
    // load once; live edits are owned by the DOM to keep the caret stable
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const emit = () => onChange(ref.current?.innerHTML ?? "");

  const exec = (command: string, value?: string) => {
    ref.current?.focus();
    // styleWithCSS=false makes execCommand emit tags (<b>,<i>) not styled spans,
    // which the server sanitizer maps to Telegram-HTML.
    document.execCommand("styleWithCSS", false, "false");
    document.execCommand(command, false, value);
    emit();
  };

  // A quote is a block element, so execCommand("formatBlock") turns the *whole*
  // message into one — the editor's text is usually a single block. Wrapping the
  // selection by hand keeps the quote to exactly what the user picked.
  const toggleQuote = () => {
    const editor = ref.current;
    const sel = window.getSelection();
    if (!editor || !sel?.rangeCount) return;
    const range = sel.getRangeAt(0);
    if (!editor.contains(range.commonAncestorContainer)) return;

    const open = enclosingQuote(range.commonAncestorContainer, editor);
    if (open?.parentNode) {
      const parent = open.parentNode; // second click on a quote → unwrap it
      while (open.firstChild) parent.insertBefore(open.firstChild, open);
      parent.removeChild(open);
    } else {
      const quote = document.createElement("blockquote");
      // extractContents handles a selection spanning several nodes, which
      // Range.surroundContents refuses to do.
      quote.appendChild(range.extractContents());
      if (!quote.firstChild) quote.appendChild(document.createElement("br")); // empty: keep it clickable
      range.insertNode(quote);
      const inside = document.createRange();
      inside.selectNodeContents(quote);
      sel.removeAllRanges();
      sel.addRange(inside);
    }
    editor.focus();
    emit();
  };

  const saveSelection = () => {
    const sel = window.getSelection();
    if (sel && sel.rangeCount && ref.current?.contains(sel.anchorNode)) {
      savedRange.current = sel.getRangeAt(0).cloneRange();
    }
  };

  const insertImage = async () => {
    const url = await onImageUpload?.();
    if (!url || !ref.current) return;
    ref.current.focus();
    const sel = window.getSelection();
    if (savedRange.current && sel) {
      sel.removeAllRanges();
      sel.addRange(savedRange.current);
    }
    document.execCommand("insertImage", false, url);
    emit();
  };

  return (
    <div className="rounded-md border border-input bg-background focus-within:ring-2 focus-within:ring-ring">
      <div className="flex gap-0.5 border-b px-1.5 py-1">
        {COMMANDS.map(({ icon: Icon, title, run }) => (
          <button
            key={title}
            type="button"
            title={title}
            onMouseDown={(e) => e.preventDefault()} // keep the editor selection
            onClick={() => run({ exec, toggleQuote })}
            className="grid h-7 w-7 place-items-center rounded text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <Icon className="h-4 w-4" />
          </button>
        ))}
        {onImageUpload && (
          <button
            type="button"
            title="Вставить картинку"
            onMouseDown={saveSelection}
            onClick={insertImage}
            className="grid h-7 w-7 place-items-center rounded text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <ImagePlus className="h-4 w-4" />
          </button>
        )}
      </div>
      <div
        ref={ref}
        contentEditable
        suppressContentEditableWarning
        role="textbox"
        aria-multiline="true"
        data-placeholder={placeholder}
        onInput={emit}
        onKeyDown={(e) => {
          if (onSubmit && (e.metaKey || e.ctrlKey) && e.key === "Enter") {
            e.preventDefault();
            onSubmit();
          }
        }}
        className={cn(
          "rich-editor max-h-60 overflow-y-auto px-3 py-2 text-sm outline-none",
          "[&_a]:text-primary [&_a]:underline [&_blockquote]:border-l-2 [&_blockquote]:border-border [&_blockquote]:pl-2 [&_blockquote]:text-muted-foreground",
          "[&_img]:my-1 [&_img]:max-h-40 [&_img]:rounded-md",
        )}
        style={{ minHeight: `${rows * 1.5 + 0.5}rem` }}
      />
    </div>
  );
}
