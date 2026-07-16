import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { getTicketMessages, type Ticket, type TicketEvent } from "../lib/api";
import { fmtDate } from "../lib/format";
import { modalSpring } from "./motion";
import { SourceChip } from "./Badges";

function TgLink({ url, label }: { url: string; label: string }) {
  return (
    <a
      className="inline-flex items-center gap-2 rounded-lg border border-brand/25 bg-brand/[.06] px-3 py-1.5 text-[13px] leading-none text-brand transition-colors hover:bg-brand/12"
      href={url}
      target="_blank"
      rel="noreferrer"
    >
      {label}
    </a>
  );
}

function SystemMarker({ tone = "bg-muted" }: { tone?: string }) {
  return <span className={`h-1.5 w-1.5 rounded-full ${tone}`} />;
}

function SystemLine({ children, tone }: { children: React.ReactNode; tone?: string }) {
  return (
    <div className="mx-auto inline-flex items-center gap-2 rounded-full border border-line-soft bg-surface-2/60 px-3.5 py-1 text-center text-2xs text-muted">
      <SystemMarker tone={tone} />
      {children}
    </div>
  );
}

function Bubble({
  side,
  sender,
  time,
  children,
}: {
  side: "user" | "support";
  sender: string;
  time: string;
  children: React.ReactNode;
}) {
  const isUser = side === "user";
  return (
    <div className={`flex max-w-[88%] flex-col sm:max-w-[78%] ${isUser ? "items-start self-start" : "items-end self-end"}`}>
      <div className="px-1 pb-1 text-2xs font-semibold text-faint">{sender}</div>
      <div
        className={
          "px-3.5 py-2 text-sm leading-relaxed " +
          (isUser
            ? "rounded-[4px_14px_14px_14px] border border-line bg-surface-2"
            : "rounded-[14px_4px_14px_14px] border border-brand/25 bg-brand/[.08]")
        }
      >
        {children}
      </div>
      <div className="px-1 pt-1 text-2xs text-faint">{time}</div>
    </div>
  );
}

function EventBubble({ ev, userName }: { ev: TicketEvent; userName: string }) {
  const time = fmtDate(ev.time);
  switch (ev.type) {
    case "created":
      return (
        <Bubble side="user" sender={userName} time={time}>
          <span className="whitespace-pre-wrap break-words">{ev.text || ""}</span>
        </Bubble>
      );
    case "user_reply":
    case "continuation":
      return (
        <Bubble side="user" sender={userName} time={time}>
          {ev.text ? <span className="whitespace-pre-wrap break-words">{ev.text}</span> : ev.url ? <TgLink url={ev.url} label="Открыть сообщение в Telegram" /> : <span className="opacity-50">сообщение без текста</span>}
        </Bubble>
      );
    case "answer_delivered":
      return (
        <Bubble side="support" sender="Поддержка" time={time}>
          {ev.text ? <span className="whitespace-pre-wrap break-words">{ev.text}</span> : ev.url ? <TgLink url={ev.url} label="Открыть ответ в Telegram" /> : <span className="opacity-50">ответ без текста</span>}
        </Bubble>
      );
    case "support":
      return (
        <SystemLine>
          {ev.url ? (
            <a href={ev.url} target="_blank" rel="noreferrer" className="hover:text-ink">
              Тикет опубликован в Support Group
            </a>
          ) : (
            "Опубликован в Support Group"
          )}
        </SystemLine>
      );
    case "reacted":
      return <SystemLine tone="bg-azure">Взят в работу · {time}</SystemLine>;
    case "answered":
      return <SystemLine tone="bg-brand">Ответ отправлен · {time}</SystemLine>;
    case "closed":
      return <SystemLine tone="bg-faint">Тикет закрыт · {time}</SystemLine>;
    default:
      return <SystemLine>{ev.type} · {time}</SystemLine>;
  }
}

export default function TicketModal({ id, onClose }: { id: number; onClose: () => void }) {
  const [ticket, setTicket] = useState<Ticket | null>(null);
  const [events, setEvents] = useState<TicketEvent[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    getTicketMessages(id)
      .then((d) => {
        if (!alive) return;
        setTicket(d.ticket);
        setEvents(d.events);
      })
      .catch((e) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, [id]);

  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  return (
    <motion.div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/70 p-2 backdrop-blur-sm sm:items-center sm:p-4"
      onClick={(e) => e.target === e.currentTarget && onClose()}
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
    >
      <motion.div
        className="flex max-h-[94dvh] w-full max-w-[700px] flex-col overflow-hidden rounded-panel border border-line bg-surface shadow-pop sm:max-h-[86vh]"
        initial={{ opacity: 0, y: 16, scale: 0.97 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: 12, scale: 0.98 }}
        transition={modalSpring}
      >
        <div className="flex flex-shrink-0 items-center justify-between gap-3 border-b border-line-soft px-4 py-3 sm:px-5 sm:py-3.5">
          <h2 className="truncate font-mono text-[15px] font-semibold">
            {ticket ? ticket.ticket_code || `#${ticket.id}` : `История тикета #${id}`}
          </h2>
          <div className="flex flex-shrink-0 items-center gap-1.5">
            {ticket && <SourceChip source={ticket.source_type} />}
            <button
              className="grid h-8 w-8 place-items-center rounded-ctl border border-line-soft text-lg text-muted transition-colors hover:border-line hover:text-ink"
              onClick={onClose}
              aria-label="Закрыть"
            >
              ×
            </button>
          </div>
        </div>
        <div className="flex-1 overflow-y-auto px-4 py-4 sm:px-5 sm:py-5">
          {error ? (
            <div className="py-10 text-center text-coral">{error}</div>
          ) : !events ? (
            <div className="space-y-3">
              <div className="skel h-14 w-2/3" />
              <div className="skel ml-auto h-10 w-1/2" />
              <div className="skel h-12 w-3/5" />
            </div>
          ) : events.length === 0 ? (
            <div className="py-10 text-center text-muted">Нет данных</div>
          ) : (
            <div className="flex flex-col gap-2.5">
              {events.map((ev, i) => (
                <EventBubble key={i} ev={ev} userName={ticket?.display_name || ""} />
              ))}
            </div>
          )}
        </div>
      </motion.div>
    </motion.div>
  );
}
