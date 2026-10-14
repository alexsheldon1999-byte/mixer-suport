import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Gavel, Loader2, RefreshCw } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiError, getJudgeSettings, getMockTelegram, retryJudgePublication, sendMockTelegramReply,
  updateJudgeSettings, type JudgeSettings, type JudgeSettingsPatch, type MockTelegramMessage,
} from "@/lib/api";
import { TOURNAMENTS } from "@/lib/tournaments";

const MODE_LABEL = {
  off: "выключена окружением — сообщения в Telegram не уходят",
  mock: "mock — сообщения пишутся только в память сервера",
  live: "live — настоящий бот турнира",
};

/** «Вопросы судьям» — раздел супервайзера. Токенов здесь нет и быть не может:
 *  они живут в окружении сервера. Режим транспорта тоже задаёт окружение. */
export function JudgeSettingsCard() {
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["judge", "settings"], queryFn: getJudgeSettings });
  const [chats, setChats] = useState<Record<string, { chat_id: string; thread_id: string }> | null>(null);
  const [allow, setAllow] = useState<string | null>(null);
  const [overdue, setOverdue] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: (patch: JudgeSettingsPatch) => updateJudgeSettings(patch),
    onSuccess: (data) => {
      qc.setQueryData(["judge", "settings"], data);
      setChats(null);
      setAllow(null);
      setOverdue(null);
      toast.success("Настройки вопросов судьям сохранены");
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось сохранить"),
  });
  const retry = useMutation({
    mutationFn: retryJudgePublication,
    onSuccess: () => {
      toast.success("Публикация поставлена в очередь");
      qc.invalidateQueries({ queryKey: ["judge", "settings"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось повторить"),
  });

  const data: JudgeSettings | undefined = settings.data;
  if (settings.isLoading) return <Skeleton className="h-40 w-full" />;
  if (settings.isError || !data) return <p className="text-sm text-destructive">Не удалось загрузить настройки судей.</p>;

  const chatDraft = chats ?? Object.fromEntries(Object.keys(TOURNAMENTS).map((t) => [t, {
    chat_id: data.chats[t]?.chat_id ?? "",
    thread_id: data.chats[t]?.thread_id ? String(data.chats[t].thread_id) : "",
  }]));
  const allowDraft = allow ?? data.remark_allowlist.join("\n");
  const overdueDraft = overdue ?? String(data.overdue_minutes);
  const [low, high] = data.overdue_limits;
  const overdueValid = Number.isInteger(Number(overdueDraft)) && Number(overdueDraft) >= low && Number(overdueDraft) <= high;
  const chatsValid = Object.values(chatDraft).every((c) =>
    (!c.chat_id || /^-?\d{3,20}$/.test(c.chat_id.trim())) && (!c.thread_id || /^\d+$/.test(c.thread_id.trim())));

  const submit = () => {
    const patch: JudgeSettingsPatch = {};
    if (chats) {
      patch.chats = Object.fromEntries(Object.entries(chats)
        .filter(([, c]) => c.chat_id.trim())
        .map(([t, c]) => [t, { chat_id: c.chat_id.trim(), thread_id: c.thread_id.trim() ? Number(c.thread_id) : null }]));
    }
    if (allow !== null) patch.remark_allowlist = allow.split(/[\s,]+/).filter(Boolean);
    if (overdue !== null) patch.overdue_minutes = Number(overdue);
    save.mutate(patch);
  };

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="flex items-center gap-2 text-base">
          <Gavel className="h-4 w-4" /> Вопросы судьям
        </CardTitle>
        <p className="text-sm text-muted-foreground">
          КМ задаёт вопрос из карточки тикета, судья отвечает в разделе «Вопросы от КМ». Время ожидания
          судьи фиксируется отдельно и в текущий KPI не входит.
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap">
          {([
            ["enabled", "Вопросы судьям включены"],
            ["telegram_enabled", "Журнал в Telegram-группе"],
            ["overdue_notify", "Напоминать о просроченных"],
          ] as const).map(([key, label]) => (
            <label key={key} className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-sm">
              <input
                type="checkbox"
                className="h-4 w-4 accent-primary"
                checked={data[key]}
                disabled={save.isPending}
                onChange={(e) => save.mutate({ [key]: e.target.checked })}
              />
              {label}
            </label>
          ))}
        </div>
        <p className="text-xs text-muted-foreground">
          Отправка в Telegram: <Badge variant={data.transport_mode === "live" ? "warning" : "secondary"}>{MODE_LABEL[data.transport_mode]}</Badge>
        </p>

        <div className="space-y-2">
          <Label>Служебные группы по турнирам</Label>
          {Object.entries(TOURNAMENTS).map(([t, label]) => (
            <div key={t} className="grid gap-2 sm:grid-cols-[160px,1fr,120px] sm:items-center">
              <span className="text-sm">{label}</span>
              <Input
                placeholder="chat_id, например -1001234567890"
                value={chatDraft[t]?.chat_id ?? ""}
                onChange={(e) => setChats({ ...chatDraft, [t]: { ...chatDraft[t], chat_id: e.target.value } })}
              />
              <Input
                placeholder="тема (необяз.)"
                inputMode="numeric"
                value={chatDraft[t]?.thread_id ?? ""}
                onChange={(e) => setChats({ ...chatDraft, [t]: { ...chatDraft[t], thread_id: e.target.value } })}
              />
            </div>
          ))}
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="judge-allow">Кто может оставлять замечания (Telegram ID)</Label>
            <Textarea id="judge-allow" rows={3} value={allowDraft} onChange={(e) => setAllow(e.target.value)}
              placeholder="Пусто — любой участник служебной группы" />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="judge-overdue">Вопрос просрочен через, мин</Label>
            <Input id="judge-overdue" type="number" min={low} max={high} className="w-28" value={overdueDraft}
              onChange={(e) => setOverdue(e.target.value)} aria-invalid={!overdueValid} />
            <span className="text-xs text-muted-foreground">от {low} до {high}</span>
          </div>
        </div>

        <div className="flex justify-end">
          <Button onClick={submit} disabled={(chats === null && allow === null && overdue === null)
            || !overdueValid || !chatsValid || save.isPending}>
            {save.isPending && <Loader2 className="animate-spin" />} Сохранить
          </Button>
        </div>

        {data.transport_mode === "mock" && <MockTelegramPanel />}

        {data.problems.length > 0 && (
          <div className="space-y-2 rounded-lg border border-warning/40 bg-warning/5 p-3">
            <p className="flex items-center gap-2 text-sm font-medium">
              <AlertTriangle className="h-4 w-4 text-warning" /> Проблемы публикации в Telegram
            </p>
            <ul className="space-y-1.5 text-sm">
              {data.problems.map((p) => (
                <li key={p.id} className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-xs">{p.ticket_code ?? "—"}</span>
                  <span className="text-xs text-muted-foreground">
                    {p.kind === "question" ? "вопрос" : "ответ"} ·{" "}
                    {p.state === "unknown" ? "исход неизвестен — вслепую не повторяем" : "не опубликовано"}
                    {p.last_error && ` · ${p.last_error}`}
                  </span>
                  {p.state === "failed" && (
                    <Button size="sm" variant="outline" className="h-7" disabled={retry.isPending}
                      onClick={() => retry.mutate(p.id)}>
                      <RefreshCw /> Повторить
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/** Локальный стенд: «служебная группа» в памяти сервера. Видно, что ушло, и
 *  можно ответить реплаем на ответ судьи — как участник настоящей группы. */
function MockTelegramPanel() {
  const qc = useQueryClient();
  const log = useQuery({ queryKey: ["judge", "mock-telegram"], queryFn: getMockTelegram, refetchInterval: 5_000 });
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const reply = useMutation({
    mutationFn: ({ target, text }: { target: MockTelegramMessage; text: string }) => sendMockTelegramReply(target, text),
    onSuccess: (_res, { target }) => {
      toast.success("Реплай отправлен в mock-группу");
      setDrafts((d) => ({ ...d, [target.chat_id + ":" + target.message_id]: "" }));
      qc.invalidateQueries({ queryKey: ["judge"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Не удалось отправить реплай"),
  });
  const sent = log.data?.sent ?? [];
  return (
    <div className="space-y-2 rounded-lg border border-dashed p-3">
      <p className="text-sm font-medium">Mock Telegram — служебная группа (только локально)</p>
      {!sent.length ? (
        <p className="text-xs text-muted-foreground">Пока ничего не опубликовано. Очередь обрабатывается раз в 10 секунд.</p>
      ) : (
        <ul className="space-y-2">
          {sent.map((m) => {
            const key = m.chat_id + ":" + m.message_id;
            const isAnswer = m.text.includes("Ответ судьи");
            return (
              <li key={key} className="rounded-md bg-muted/40 p-2 text-xs">
                <p className="text-muted-foreground">
                  #{m.message_id} · чат {m.chat_id}{m.reply_to ? ` · реплай на #${m.reply_to}` : ""}
                </p>
                {/* Текст бота — HTML Telegram; показываем как есть, без исполнения. */}
                <pre className="whitespace-pre-wrap break-words font-sans">{m.text}</pre>
                {isAnswer && (
                  <div className="mt-1 flex gap-2">
                    <Input
                      className="h-7 text-xs"
                      placeholder="Реплай на ответ судьи → замечание"
                      value={drafts[key] ?? ""}
                      onChange={(e) => setDrafts({ ...drafts, [key]: e.target.value })}
                    />
                    <Button size="sm" className="h-7" disabled={!(drafts[key] ?? "").trim() || reply.isPending}
                      onClick={() => reply.mutate({ target: m, text: (drafts[key] ?? "").trim() })}>
                      Реплай
                    </Button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
