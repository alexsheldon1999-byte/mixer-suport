import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { useTicketCounters } from "@/lib/counters";
import {
  notifyPermission,
  requestNotifyPermission,
  showSystemNotification,
  subscribeToPush,
  type NotifyPermission,
} from "@/lib/notify";
import { TOURNAMENTS, type TournamentId } from "@/lib/tournaments";

const STORAGE_KEY = "ticket-sound";

/** One chime per contour, so a CM knows which tournament fired without looking.
 *  Synthesised with Web Audio — no audio files to ship, host or cache. */
const CHIMES: Record<TournamentId, { notes: number[]; type: OscillatorType }> = {
  // Bright rising two-note ping.
  super_mixer: { notes: [880, 1318.5], type: "sine" },
  // Lower, softer, falling — clearly a different event by ear.
  mixer_cup: { notes: [587.33, 440], type: "triangle" },
  // Три ноты вместо двух: у PARI два турнира, и по одному лишь регистру их
  // путали бы на слух. Рисунок «вверх-вниз-вверх» слышен как другое событие.
  pari_super_mixer: { notes: [659.25, 523.25, 880], type: "sine" },
};

let audio: AudioContext | null = null;

function context(): AudioContext | null {
  const Ctor = window.AudioContext ?? (window as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctor) return null;
  audio ??= new Ctor();
  // Browsers start the context suspended until a user gesture; the sound toggle
  // is that gesture, and resuming is a no-op once it is running.
  if (audio.state === "suspended") void audio.resume();
  return audio;
}

export function playChime(tournament: string): void {
  const chime = CHIMES[tournament as TournamentId] ?? CHIMES.super_mixer;
  const ac = context();
  if (!ac) return;
  chime.notes.forEach((frequency, index) => {
    const osc = ac.createOscillator();
    const gain = ac.createGain();
    osc.type = chime.type;
    osc.frequency.value = frequency;
    const start = ac.currentTime + index * 0.15;
    // Fast attack, exponential decay — a "ping" rather than a flat beep.
    gain.gain.setValueAtTime(0.0001, start);
    gain.gain.exponentialRampToValueAtTime(0.2, start + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.4);
    osc.connect(gain).connect(ac.destination);
    osc.start(start);
    osc.stop(start + 0.42);
  });
}

/** Сигналы о работе: новые тикеты и новые сообщения в тех, что уже в работе.
 *
 *  Один опрос счётчиков питает и значки, и звук, и системные уведомления —
 *  отдельных запросов не появляется. Каждое событие даёт звук своего контура,
 *  подсказку в панели и системное уведомление, если вкладка не на виду. */
export function useNewTicketAlert() {
  const [enabled, setEnabled] = useState(
    () => typeof localStorage !== "undefined" && localStorage.getItem(STORAGE_KEY) !== "off",
  );
  const [permission, setPermission] = useState<NotifyPermission>(() => notifyPermission());

  // null до первого ответа: то, что уже лежало в очереди, звенеть не должно.
  const seenTickets = useRef<Record<string, number> | null>(null);
  const seenUnread = useRef<Record<string, number> | null>(null);

  const { data } = useTicketCounters(); // общий опрос со значками

  useEffect(() => {
    if (!data) return;

    // --- новые тикеты -------------------------------------------------------
    const latest = data.latest;
    const previousTickets = seenTickets.current;
    seenTickets.current = latest;
    if (previousTickets !== null) {
      for (const [tournament, id] of Object.entries(latest)) {
        if (id > (previousTickets[tournament] ?? 0)) {
          const name = TOURNAMENTS[tournament as TournamentId] ?? tournament;
          toast.info(`Новый тикет · ${name}`);
          showSystemNotification("Новый тикет", name, `new-ticket-${tournament}`);
          if (enabled) playChime(tournament);
        }
      }
    }

    // --- новые сообщения в тикетах, которые уже в работе ---------------------
    const unread = Object.fromEntries(
      Object.entries(data.unread_by_ticket).map(([id, row]) => [id, row.unread]),
    );
    const previousUnread = seenUnread.current;
    seenUnread.current = unread;
    if (previousUnread !== null) {
      for (const [ticketId, count] of Object.entries(unread)) {
        if (count > (previousUnread[ticketId] ?? 0)) {
          const row = data.unread_by_ticket[ticketId];
          const label = row.ticket_code || `#${ticketId}`;
          const name = TOURNAMENTS[row.tournament as TournamentId] ?? row.tournament;
          // Тикет без владельца, вернувшийся при пересдаче смены, — общая
          // забота, и менеджер должен понимать это до того, как откроет его.
          const title = row.carried_over ? "Сообщение в тикете с прошлой смены" : "Новое сообщение";
          toast.info(`${title} · ${label}`);
          showSystemNotification(title, `${label} · ${name}`, `unread-${ticketId}`);
          if (enabled) playChime(row.tournament);
        }
      }
    }
  }, [data, enabled]);

  const toggle = () => {
    setEnabled((on) => {
      const next = !on;
      localStorage.setItem(STORAGE_KEY, next ? "on" : "off");
      if (next) {
        playChime("super_mixer"); // и предпрослушка, и разблокировка звука этим кликом
        // Разрешение спрашиваем только здесь: браузер принимает запрос
        // исключительно в ответ на действие пользователя.
        void requestNotifyPermission().then((result) => {
          setPermission(result);
          // Подписка на push — то, что доставляет уведомление на заблокированный
          // экран. Без разрешения она невозможна, поэтому идёт следом за ним.
          if (result === "granted") void subscribeToPush();
        });
      }
      return next;
    });
  };

  return { enabled, toggle, permission };
}
