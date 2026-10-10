import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  CheckCircle2, Clock, Loader2, Search, ShieldQuestion, Users, XCircle,
} from "lucide-react";

import { JudgePlayerCard, type JudgeCardPlayer } from "@/components/JudgePlayerCard";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  checkVerification, getJudgeRoster,
  type RosterPlayer, type VerificationCheck,
} from "@/lib/api";
import { cn } from "@/lib/utils";

/** Единственная страница судьи: проверить своих — или посмотреть всех.
 *
 *  Две вкладки, потому что работа двойная. Перед матчем судья сверяет
 *  конкретный состав, который у него на руках, — это поиск. А по ходу турнира
 *  ему нужна общая картина: кто вообще прошёл проверку, — это список.
 *
 *  Из персональных данных — только селфи проверенного игрока, и только по
 *  кнопке в карточке (см. `JudgePlayerCard`): каждый просмотр пишется в журнал
 *  и метится именем судьи. ФИО и документов здесь нет: сервер их не отдаёт
 *  (`/api/kyc/check` и `/api/kyc/roster` собирают строки из идентификаторов).
 */
export default function Verify() {
  return (
    <div className="mx-auto w-full max-w-2xl space-y-4 px-4 py-6 sm:px-6">
      <Tabs defaultValue="check">
        <TabsList className="w-full">
          <TabsTrigger value="check" className="flex-1 gap-2">
            <Search className="h-4 w-4" />
            Проверка
          </TabsTrigger>
          <TabsTrigger value="roster" className="flex-1 gap-2">
            <Users className="h-4 w-4" />
            Игроки
          </TabsTrigger>
        </TabsList>

        <TabsContent value="check" className="mt-4">
          <CheckTab />
        </TabsContent>
        <TabsContent value="roster" className="mt-4">
          <RosterTab />
        </TabsContent>
      </Tabs>
    </div>
  );
}

/** Проверка своего списка.
 *
 *  Многострочное поле, а не одиночный input: состав вставляют столбцом из
 *  таблицы, и заставлять судью проверять двадцать человек по одному — значит
 *  обеспечить, что он проверит трёх.
 */
function CheckTab() {
  const [text, setText] = useState("");
  const [results, setResults] = useState<VerificationCheck[] | null>(null);
  const [selected, setSelected] = useState<JudgeCardPlayer | null>(null);

  const check = useMutation({
    mutationFn: () => checkVerification(text.split("\n")),
    onSuccess: (data) => setResults(data.results),
  });

  const entered = text.split("\n").filter((line) => line.trim()).length;
  const verified = results?.filter((row) => row.verified).length ?? 0;

  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <p className="text-sm text-muted-foreground">
          Ник, кошелёк PayCash или Steam ID — по одному на строку. Можно вставить
          сразу весь состав.
        </p>
      </div>

      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (entered) check.mutate();
        }}
        className="space-y-3"
      >
        <Textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder={"angel grove\nkappa1.pcash\n76561198364917154"}
          rows={6}
          autoFocus
          spellCheck={false}
          // Enter внутри списка — перенос строки, а не отправка: список
          // набирают в несколько строк. Отправка — Ctrl/⌘+Enter и кнопкой.
          onKeyDown={(event) => {
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
              event.preventDefault();
              if (entered) check.mutate();
            }
          }}
          className="min-h-32 font-mono text-sm"
        />
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={!entered || check.isPending} className="gap-2">
            {check.isPending ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Search className="h-4 w-4" />
            )}
            {check.isPending ? "Проверяем…" : "Проверить"}
          </Button>
          {entered > 0 && (
            <span className="text-sm text-muted-foreground">
              {entered === 1 ? "1 запись" : `${entered} записей`}
            </span>
          )}
        </div>
      </form>

      {check.isError && (
        <p className="text-sm text-destructive">
          {check.error instanceof Error ? check.error.message : "Проверка не удалась"}
        </p>
      )}

      {results && (
        <div className="space-y-3">
          <p className="text-sm text-muted-foreground">
            Верифицированы: {verified} из {results.length}
          </p>
          {results.map((row) =>
            // Карточка — только у найденных: открывать нечего, если человека нет.
            row.found && row.steam_id64 ? (
              <Openable key={row.query} onOpen={() => setSelected(cardOf(row))}>
                <ResultRow row={row} />
              </Openable>
            ) : (
              <ResultRow key={row.query} row={row} />
            ),
          )}
        </div>
      )}

      <JudgePlayerCard player={selected} onClose={() => setSelected(null)} />
    </div>
  );
}

/** Как назвать исход судье.
 *
 *  Проверок у нас шесть разновидностей, но судье важны четыре: остальное — наша
 *  внутренняя кухня. В частности, `archive` (проверен на прежней платформе,
 *  до переезда с Sumsub) для него неотличим от обычного «проверен»: человек
 *  верификацию прошёл, а на какой системе — вопрос не судейский.
 *
 *  «Не найден» стоит отдельно от «не верифицирован» намеренно: это не исход
 *  проверки, а её отсутствие. Чаще всего за ним опечатка в нике, и снимать
 *  игрока с матча на этом основании нельзя.
 */
const OUTCOME: Record<string, { label: string; tone: string; icon: typeof CheckCircle2 }> = {
  verified: {
    label: "Верифицирован",
    tone: "border-emerald-600/40 bg-emerald-50/60 dark:bg-emerald-950/20",
    icon: CheckCircle2,
  },
  pending: {
    label: "В проверке",
    tone: "border-amber-600/40 bg-amber-50/60 dark:bg-amber-950/20",
    icon: Clock,
  },
  rejected: {
    label: "Отказано в проверке",
    tone: "border-destructive/40 bg-destructive/5",
    icon: XCircle,
  },
  unverified: {
    label: "Не верифицирован",
    tone: "border-destructive/40 bg-destructive/5",
    icon: XCircle,
  },
  missing: {
    label: "Не найден",
    tone: "border-muted bg-muted/30",
    icon: ShieldQuestion,
  },
};

/** Один исход на обе вкладки: в списке и в поиске «проверен» обязан выглядеть
 *  одинаково, иначе судья решит, что это разные вещи. У строки списка нет
 *  `found` — человек в нём и так есть. */
function outcomeOf(row: { verified: boolean; status: string; found?: boolean }) {
  if (row.found === false) return OUTCOME.missing;
  // `archive` приходит сюда вместе с `verified`: сервер отличает их, судья — нет.
  if (row.verified) return OUTCOME.verified;
  if (row.status === "pending") return OUTCOME.pending;
  if (row.status === "rejected") return OUTCOME.rejected;
  // `unlinked` и `invalid_steam`: заявки нет или искать её нечем. Для судьи и
  // то и другое означает одно — проверку человек не проходил.
  return OUTCOME.unverified;
}

function ResultRow({ row }: { row: VerificationCheck }) {
  const { label, tone, icon: Icon } = outcomeOf(row);

  return (
    <Card className={tone}>
      <CardContent className="flex items-start gap-3 p-3 sm:p-4">
        <Icon
          className={cn(
            "mt-0.5 h-5 w-5 shrink-0",
            label === "Верифицирован" && "text-emerald-600",
            label === "В проверке" && "text-amber-600",
            (label === "Отказано в проверке" || label === "Не верифицирован")
              && "text-destructive",
            label === "Не найден" && "text-muted-foreground",
          )}
        />

        <div className="min-w-0 flex-1 space-y-1">
          <p className="font-medium leading-tight">{label}</p>

          {/* Запрос показываем всегда: судья сверяет свой список построчно и
              должен видеть, на что именно пришёл этот ответ. */}
          <p className="break-all font-mono text-xs text-muted-foreground">{row.query}</p>

          {/* Только те поля, что судье положены. Ник и кошелёк — не раскрытие:
              с ними он и пришёл, они нужны, чтобы убедиться в попадании. */}
          <dl className="space-y-0.5 text-xs text-muted-foreground">
            {row.nickname && row.nickname.toLowerCase() !== row.query.toLowerCase() && (
              <div className="flex gap-1.5">
                <dt className="shrink-0">Ник:</dt>
                <dd className="break-all text-foreground">{row.nickname}</dd>
              </div>
            )}
            {row.steam_id64 && row.steam_id64 !== row.query && (
              <div className="flex gap-1.5">
                <dt className="shrink-0">Steam ID:</dt>
                <dd className="break-all font-mono text-foreground">{row.steam_id64}</dd>
              </div>
            )}
            {row.wallet && row.wallet !== row.query && (
              <div className="flex gap-1.5">
                <dt className="shrink-0">PayCash:</dt>
                <dd className="break-all font-mono text-foreground">{row.wallet}</dd>
              </div>
            )}
          </dl>

          {!row.found && (
            <p className="text-xs text-muted-foreground">
              Ни в составах, ни среди проверок. Проверьте написание — или человек
              не проходил верификацию.
            </p>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

// Статусы, по которым судья режет список. Наши внутренние шесть сведены к
// четырём: `archive` неотличим от «проверен», а `unlinked` и `invalid_steam` —
// от «не проверен». Разница между ними — про то, что чинить нам, а не про то,
// пускать ли человека на матч.
const ROSTER_FILTERS: { key: string; label: string; match: (p: RosterPlayer) => boolean }[] = [
  { key: "all", label: "Все", match: () => true },
  { key: "verified", label: "Верифицированы", match: (p) => p.verified },
  { key: "pending", label: "В проверке", match: (p) => p.status === "pending" },
  { key: "rejected", label: "Отказано", match: (p) => p.status === "rejected" },
  {
    key: "unverified",
    label: "Не верифицированы",
    match: (p) => !p.verified && p.status !== "pending" && p.status !== "rejected",
  },
];

/** Все игроки со статусом проверки, с фильтрами по турниру и статусу.
 *
 *  Фильтры считаются на экране, а не запросом: список приезжает целиком (это
 *  сотни строк, не десятки тысяч), и переключение отзывается мгновенно. Обход
 *  составов на стороне платформы небыстрый, и гонять его на каждое нажатие
 *  кнопки было бы худшим из возможных решений.
 */
function RosterTab() {
  const [tournament, setTournament] = useState("all");
  const [filter, setFilter] = useState("all");
  const [selected, setSelected] = useState<JudgeCardPlayer | null>(null);

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["judge", "roster"],
    queryFn: getJudgeRoster,
    staleTime: 60_000,
  });

  const players = useMemo(() => data?.players ?? [], [data]);

  // Турниры берём из самих данных: список зависит от того, что сейчас идёт на
  // платформе, и держать его отдельным справочником значит однажды разойтись.
  const tournaments = useMemo(() => {
    const seen = new Map<string, string>();
    for (const player of players) {
      if (player.tournament_name) {
        seen.set(String(player.tournament_id ?? player.tournament_name),
                 player.tournament_name);
      }
    }
    return [...seen].sort((a, b) => a[1].localeCompare(b[1], "ru"));
  }, [players]);

  const byTournament = useMemo(
    () => (tournament === "all"
      ? players
      : players.filter((p) => String(p.tournament_id ?? p.tournament_name) === tournament)),
    [players, tournament],
  );

  // Счётчики считаем после фильтра по турниру, но до фильтра по статусу: судья
  // должен видеть, сколько людей за каждой кнопкой, ещё не нажав её.
  const counts = useMemo(
    () => Object.fromEntries(ROSTER_FILTERS.map(({ key, match }) =>
      [key, byTournament.filter(match).length])),
    [byTournament],
  );

  const rows = byTournament.filter(
    ROSTER_FILTERS.find((f) => f.key === filter)?.match ?? (() => true));

  if (isLoading) {
    return (
      <div className="space-y-2">
        {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-16 w-full" />)}
      </div>
    );
  }

  if (isError) {
    return (
      <p className="text-sm text-destructive">
        {error instanceof Error ? error.message : "Список не загрузился"}
      </p>
    );
  }

  return (
    <div className="space-y-4">
      {/* Показываем и при единственном турнире: платформа отдаёт только идущие,
          и сейчас их часто один. Спрятанный фильтр читался бы как «не сделали»,
          а так видно, что турнир выбран весь. */}
      {tournaments.length > 0 && (
        <label className="block space-y-1">
          <span className="text-xs font-medium text-muted-foreground">Турнир</span>
          {/* Родной select, а не выпадающий список на кнопках: турниров бывает
              под десяток, а на телефоне системный выбор удобнее любого своего. */}
          <select
            value={tournament}
            onChange={(event) => setTournament(event.target.value)}
            className="h-10 w-full rounded-md border bg-background px-3 text-sm"
          >
            <option value="all">Все турниры ({players.length})</option>
            {tournaments.map(([id, name]) => (
              <option key={id} value={id}>{name}</option>
            ))}
          </select>
        </label>
      )}

      <div className="flex flex-wrap gap-1.5">
        {ROSTER_FILTERS.map(({ key, label }) => (
          <Button
            key={key}
            variant={filter === key ? "secondary" : "ghost"}
            size="sm"
            onClick={() => setFilter(key)}
            className="gap-1.5"
          >
            {label}
            <span className="text-xs text-muted-foreground">{counts[key] ?? 0}</span>
          </Button>
        ))}
      </div>

      {rows.length === 0 ? (
        <p className="py-8 text-center text-sm text-muted-foreground">
          Никого не нашлось — попробуйте другой фильтр.
        </p>
      ) : (
        <div className="space-y-2">
          {rows.map((player) => (
            <Openable
              key={`${player.steam_id64}-${player.tournament_id}`}
              onOpen={() => setSelected(cardOf(player))}
            >
              <RosterRow player={player} />
            </Openable>
          ))}
        </div>
      )}

      <JudgePlayerCard player={selected} onClose={() => setSelected(null)} />
    </div>
  );
}

/** Строка, которая открывает карточку. Кнопка, а не div с обработчиком:
 *  иначе её не открыть с клавиатуры и не услышать в экранном чтеце. */
function Openable({ onOpen, children }: { onOpen: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onOpen}
      className="block w-full rounded-xl text-left transition-opacity hover:opacity-90
                 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      {children}
    </button>
  );
}

function cardOf(row: {
  nickname: string | null; steam_id64: string | null; wallet: string | null;
  verified: boolean; status: string; found?: boolean; tournament_name?: string | null;
}): JudgeCardPlayer {
  return {
    nickname: row.nickname,
    steam_id64: row.steam_id64,
    wallet: row.wallet,
    verified: row.verified,
    tournament_name: row.tournament_name,
    label: outcomeOf(row).label,
  };
}

function RosterRow({ player }: { player: RosterPlayer }) {
  const { label, tone, icon: Icon } = outcomeOf(player);

  return (
    <Card className={tone}>
      <CardContent className="flex items-start gap-3 p-3">
        <Icon
          className={cn(
            "mt-0.5 h-4 w-4 shrink-0",
            label === "Верифицирован" && "text-emerald-600",
            label === "В проверке" && "text-amber-600",
            (label === "Отказано в проверке" || label === "Не верифицирован")
              && "text-destructive",
          )}
        />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
            <span className="break-all font-medium">{player.nickname || "без ника"}</span>
            <span className="shrink-0 text-xs text-muted-foreground">{label}</span>
          </div>
          <p className="break-all font-mono text-xs text-muted-foreground">
            {player.steam_id64}
            {player.wallet && <> · {player.wallet}</>}
          </p>
          {player.tournament_name && (
            <p className="text-xs text-muted-foreground">{player.tournament_name}</p>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
