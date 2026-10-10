import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, ChevronsUpDown, Loader2, Search } from "lucide-react";

import { KycIdentityCard } from "@/components/KycIdentityCard";
import { VerificationBadge } from "@/components/VerificationBadge";
import { KycExportButton } from "@/components/KycExportButton";
import { KycSearchOutside } from "@/components/KycSearchOutside";
import { OutsideTournaments } from "@/components/OutsideTournaments";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  ApiError, exportCsvUrl, exportOutsideCsvUrl, listPlayers, type KycPlayer,
} from "@/lib/api";
import { useTournament } from "@/lib/tournament";
import { cn } from "@/lib/utils";

type Filter = "all" | KycPlayer["status"];
type SortKey = "nickname" | "tournament_name" | "mmr" | "status";

// Верхний уровень — два деления, по которым и работают: сколько людей всего и
// у скольких есть верификация. Раньше здесь висели семь статусов вперемешку, и
// главный вопрос «сколько прошло KYC» приходилось складывать в уме из двух
// вкладок — «Проверен» и «Проверен ранее».
type Scope = "all" | "kyc";

const SCOPES: { key: Scope; label: string }[] = [
  { key: "all", label: "Всего игроков" },
  { key: "kyc", label: "Игроков в KYC" },
];

// Статусы верификации — вторым уровнем, отдельным выбором.
const FILTERS: { key: Filter; label: string }[] = [
  { key: "all", label: "Любой статус" },
  { key: "verified", label: "Проверен" },
  { key: "archive", label: "Проверен ранее" },
  { key: "pending", label: "В проверке" },
  { key: "rejected", label: "Отказ" },
  { key: "unlinked", label: "Нет связки" },
  { key: "invalid_steam", label: "Неверный Steam ID" },
];

// Что считается «в KYC»: проверка есть, пусть и архивная или незавершённая.
// Отказ сюда тоже входит — человек через проверку прошёл, решение отрицательное.
const KYC_STATUSES = ["verified", "archive", "pending", "rejected"];

// Порядок статусов при сортировке по колонке «Верификация» — тот же смысл, что
// и у порядка по умолчанию: проблемное раньше благополучного.
const STATUS_ORDER: Record<string, number> = {
  rejected: 0, invalid_steam: 1, pending: 2, unlinked: 3, archive: 4, verified: 5,
};

const TOURNAMENT_STATE: Record<string, string> = {
  ACTIVE: "Идёт",
  REDUCTION: "Редукцион",
  SEED: "Посев",
  PLANNED: "Запланирован",
};

function SortHeader({
  label, sortKey, active, dir, onSort, className,
}: {
  label: string;
  sortKey: SortKey;
  active: SortKey | null;
  dir: "asc" | "desc";
  onSort: (key: SortKey) => void;
  className?: string;
}) {
  const Icon = active !== sortKey ? ChevronsUpDown : dir === "asc" ? ArrowUp : ArrowDown;
  return (
    <th className={cn("px-3 py-2 font-normal", className)}>
      <button
        type="button"
        onClick={() => onSort(sortKey)}
        className={cn(
          "inline-flex items-center gap-1 transition-colors hover:text-foreground",
          active === sortKey && "text-foreground",
        )}
      >
        {label}
        <Icon className="h-3.5 w-3.5 opacity-60" />
      </button>
    </th>
  );
}

/** Карточка игрока: идентификаторы всегда, паспорт — если связка нашлась. */
function PlayerDialog({ player, onClose }: { player: KycPlayer | null; onClose: () => void }) {
  return (
    <Dialog open={player !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        {player && (
          <>
            <DialogHeader>
              <DialogTitle className="flex items-center gap-3">
                <span className="truncate">{player.nickname}</span>
                <VerificationBadge status={player.status} />
              </DialogTitle>
            </DialogHeader>

            <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-muted-foreground">Steam ID</dt>
                <dd className="font-mono text-xs">{player.steam_id64 || "—"}</dd>
              </div>
              <div>
                <dt className="text-muted-foreground">Турнир</dt>
                <dd>
                  {player.tournament_name || "—"}
                  {player.tournament_status && (
                    <span className="ml-1.5 text-xs text-muted-foreground">
                      {TOURNAMENT_STATE[player.tournament_status] || player.tournament_status}
                    </span>
                  )}
                </dd>
              </div>
              <div>
                <dt className="text-muted-foreground">MMR</dt>
                <dd className="tabular-nums">{player.mmr ?? "—"}</dd>
              </div>
              <div>
                <dt className="text-muted-foreground">Проверка</dt>
                <dd className="font-mono text-xs">{player.applicant_id || "—"}</dd>
              </div>
            </dl>

            {player.applicant_id ? (
              <div className="border-t pt-4">
                <KycIdentityCard applicantId={player.applicant_id} />
              </div>
            ) : (
              <p className="rounded-md border border-dashed px-3 py-4 text-sm text-muted-foreground">
                Заявку на верификацию сопоставить не удалось. Это не значит, что
                игрок её не проходил: связка строится по Steam ID из анкеты, и
                он мог быть указан неверно либо анкета не собиралась на его
                уровне проверки.
              </p>
            )}
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

export default function Players() {
  const [filter, setFilter] = useState<Filter>("all");
  const [tournament, setTournament] = useState<number | null>(null);
  const [state, setState] = useState<string | null>(null);
  const [scope, setScope] = useState<Scope>("all");
  const [query, setQuery] = useState("");
  const [mmrMin, setMmrMin] = useState("");
  const [mmrMax, setMmrMax] = useState("");
  const [sort, setSort] = useState<SortKey | null>(null);
  const [dir, setDir] = useState<"asc" | "desc">("asc");
  const [opened, setOpened] = useState<KycPlayer | null>(null);

  // Контур приезжает в запрос сам (общий параметр панели), но ключ запроса
  // обязан его учитывать — иначе переключение показывало бы прежний список.
  const { scope: contour } = useTournament();
  const players = useQuery({ queryKey: ["kyc-players", contour], queryFn: listPlayers });

  // Смена контура обнуляет выбранный турнир и этап: они принадлежали прежнему
  // контуру, и таблица иначе оказывалась пустой без всякого объяснения.
  useEffect(() => {
    setTournament(null);
    setState(null);
  }, [contour]);

  function toggleSort(key: SortKey) {
    if (sort === key) {
      // Третий клик снимает сортировку и возвращает порядок по умолчанию,
      // где проблемные строки сверху.
      if (dir === "desc") return setSort(null);
      return setDir("desc");
    }
    setSort(key);
    setDir("asc");
  }

  const rows = useMemo(() => {
    if (!players.data) return [];
    const needle = query.trim().toLowerCase();
    const min = mmrMin.trim() === "" ? null : Number(mmrMin);
    const max = mmrMax.trim() === "" ? null : Number(mmrMax);

    const kept = players.data.players.filter((player) => {
      if (tournament !== null && player.tournament_id !== tournament) return false;
      if (state !== null && player.tournament_status !== state) return false;
      if (scope === "kyc" && !KYC_STATUSES.includes(player.status)) return false;
      if (filter !== "all" && player.status !== filter) return false;
      // Игрок без рейтинга не проходит фильтр по MMR: считать его нулём значило
      // бы приписать рейтинг, которого нет.
      if ((min !== null || max !== null) && player.mmr === null) return false;
      if (min !== null && (player.mmr ?? 0) < min) return false;
      if (max !== null && (player.mmr ?? 0) > max) return false;
      if (!needle) return true;
      return (
        (player.nickname || "").toLowerCase().includes(needle) ||
        player.steam_id64.includes(needle) ||
        (player.wallet || "").toLowerCase().includes(needle)
      );
    });

    if (!sort) return kept;
    const sign = dir === "asc" ? 1 : -1;
    return [...kept].sort((a, b) => {
      if (sort === "mmr") return sign * ((a.mmr ?? -1) - (b.mmr ?? -1));
      if (sort === "status") return sign * (STATUS_ORDER[a.status] - STATUS_ORDER[b.status]);
      const left = (a[sort] || "").toString();
      const right = (b[sort] || "").toString();
      return sign * left.localeCompare(right, "ru");
    });
  }, [players.data, scope, filter, tournament, state, query, mmrMin, mmrMax, sort, dir]);

  if (players.isPending) {
    return (
      <div className="mx-auto w-full max-w-5xl space-y-4 p-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (players.isError) {
    return (
      <div className="mx-auto w-full max-w-5xl p-4">
        <Card className="border-dashed">
          <CardContent className="pt-6 text-sm text-muted-foreground">
            {(players.error as ApiError).message}
          </CardContent>
        </Card>
      </div>
    );
  }

  const { counts, total, tournaments } = players.data;
  const scoped = tournament === null
    ? players.data.players
    : players.data.players.filter((player) => player.tournament_id === tournament);
  // Счётчики статусов считаются по выбранному турниру: иначе «Отказ 1» рядом с
  // пустым турниром выглядит как ошибка.
  const scopedCounts: Record<string, number> = tournament === null
    ? counts
    : scoped.reduce((acc, player) => ({ ...acc, [player.status]: (acc[player.status] || 0) + 1 }),
                    {} as Record<string, number>);

  const inKyc = KYC_STATUSES.reduce((sum, key) => sum + (scopedCounts[key] ?? 0), 0);
  // Статусы считаются внутри выбранной области: в «Игроках в KYC» строка
  // «Нет связки» обнулится сама, и это честно — таких там и нет.
  const filterCounts: Record<string, number> = scope === "all"
    ? scopedCounts
    : Object.fromEntries(KYC_STATUSES.map((k) => [k, scopedCounts[k] ?? 0]));

  const states = [...new Set(tournaments.map((t) => t.status).filter(Boolean))] as string[];

  const csvParams = {
    tournament: contour,
    tournament_id: tournament,
    tournament_status: state,
    status: filter === "all" ? null : filter,
    mmr_min: mmrMin.trim() || null,
    mmr_max: mmrMax.trim() || null,
    q: query.trim() || null,
  };
  const csvHref = exportCsvUrl(csvParams);
  // У этой выгрузки свои параметры: состав турниров ей не фильтр, она как раз
  // про тех, кого в составе нет.
  const outsideCsvHref = exportOutsideCsvUrl({ tournament: contour });
  const csvFullHref = exportCsvUrl({ ...csvParams, full: "true" });
  // Число на кнопке обязано совпадать с содержимым файла, а файлы разные:
  // краткий — только проверенные, полный — все строки, что сейчас на экране.
  const withDocuments = scoped.filter(
    (player) => player.status === "verified" || player.status === "archive").length;
  const everyone = scoped.length;

  return (
    <div className="mx-auto w-full max-w-5xl space-y-5 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Игроки турниров</h1>
          <p className="text-sm text-muted-foreground">
            Участники выбранного контура и статус их верификации. Нажмите на
            строку, чтобы открыть карточку. Каждое открытие записывается.
          </p>
        </div>
        {/* Выгрузка забирается через fetch, а не ссылкой: файл готовится
            десятки секунд (каждая живая проверка читается с платформы), и без
            видимого хода дела кнопка выглядит мёртвой. */}
        <div className="flex flex-wrap gap-2">
          <KycExportButton
            href={csvHref}
            label="Документы"
            count={withDocuments}
            filename="documents.csv"
            title="ФИО, серия и номер, название документа. Прошедшие верификацию — и в новой системе, и по архиву прежней. Содержит персональные данные — скачивание записывается."
          />
          <KycExportButton
            href={csvFullHref}
            label="Вся информация"
            count={everyone}
            filename="players-full.csv"
            title="Всё, что известно о людях в таблице: ник, Steam ID, кошелёк, турниры, MMR, статус, паспортные данные и источник — живая проверка или архив. Скачивание записывается."
          />
          {/* Те же люди, но файлом с паспортными данными. Общая выгрузка их
              не содержит: она строится от состава турниров. */}
          <KycExportButton
            href={outsideCsvHref}
            label="Не в турнире"
            filename="didit-outside.csv"
            title="Прошли проверку в Didit, но в текущих составах их нет. ФИО, документ, Steam ID, кошелёк и причина. Содержит персональные данные — скачивание записывается."
          />
          {/* Кто прошёл проверку, но в составах не значится: завершённые
              турниры платформа не отдаёт, и такие люди иначе не видны нигде. */}
          <OutsideTournaments />
        </div>
      </div>

      {/* Пустой контур — обычное дело: турниры заводятся не в обоих сразу.
          Без объяснения это выглядит как сломанная страница, и именно так
          выглядело до появления этой подсказки. */}
      {tournaments.length === 0 && (
        <Card className="border-dashed">
          <CardContent className="space-y-1 pt-6 text-sm">
            <p className="font-medium">В этом контуре нет доступных турниров.</p>
            <p className="text-muted-foreground">
              Переключите контур в шапке — или выберите «Оба». Список турниров
              платформы не включает завершённые, поэтому пусто может быть и
              между турнирами.
            </p>
          </CardContent>
        </Card>
      )}

      {tournaments.length > 1 && (
        <div className="flex flex-wrap items-center gap-2 border-b pb-3">
          <Button
            variant={tournament === null ? "secondary" : "ghost"}
            size="sm"
            onClick={() => setTournament(null)}
            className="gap-1.5"
          >
            Все турниры
            <span className="tabular-nums text-muted-foreground">{total}</span>
          </Button>
          {tournaments.map((row) => (
            <Button
              key={row.id ?? row.name}
              variant={tournament === row.id ? "secondary" : "ghost"}
              size="sm"
              onClick={() => setTournament(row.id)}
              className="gap-1.5"
            >
              {row.name || `Турнир ${row.id}`}
              <span className="tabular-nums text-muted-foreground">{row.total}</span>
            </Button>
          ))}
        </div>
      )}

      {/* Первый уровень: сколько людей всего и у скольких есть верификация.
          Это два вопроса, которые задают чаще всего. */}
      <div className="flex flex-wrap items-center gap-2 border-b pb-3">
        {SCOPES.map(({ key, label }) => (
          <Button
            key={key}
            variant={scope === key ? "secondary" : "ghost"}
            size="sm"
            onClick={() => {
              setScope(key);
              // Статус из другой области собьёт с толку: в «KYC» нет «Нет связки».
              if (key === "kyc" && !KYC_STATUSES.includes(filter)) setFilter("all");
            }}
            className="gap-1.5"
          >
            {label}
            <span className="tabular-nums text-muted-foreground">
              {key === "all" ? scoped.length : inKyc}
            </span>
          </Button>
        ))}
      </div>

      {/* Второй уровень: статус проверки. Раньше он стоял наравне с областью,
          и главный вопрос «сколько прошло KYC» приходилось складывать в уме. */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="mr-1 text-xs text-muted-foreground">Статус проверки</span>
        {FILTERS.filter(({ key }) => scope === "all" || key === "all"
                                     || KYC_STATUSES.includes(key)).map(({ key, label }) => (
          <Button
            key={key}
            variant={filter === key ? "secondary" : "ghost"}
            size="sm"
            onClick={() => setFilter(key)}
            className="gap-1.5"
          >
            {label}
            <span className="tabular-nums text-muted-foreground">
              {key === "all"
                ? (scope === "kyc" ? inKyc : scoped.length)
                : filterCounts[key] ?? 0}
            </span>
          </Button>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[14rem] flex-1">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Ник, Steam ID или кошелёк PayCash"
            className="pl-9"
          />
        </div>
        <div className="flex items-center gap-1.5">
          <span className="text-sm text-muted-foreground">MMR</span>
          <Input
            value={mmrMin}
            onChange={(event) => setMmrMin(event.target.value)}
            inputMode="numeric"
            placeholder="от"
            className="w-20"
          />
          <Input
            value={mmrMax}
            onChange={(event) => setMmrMax(event.target.value)}
            inputMode="numeric"
            placeholder="до"
            className="w-20"
          />
        </div>
        {states.length > 1 && (
          <div className="flex items-center gap-1">
            <Button
              variant={state === null ? "secondary" : "ghost"}
              size="sm"
              onClick={() => setState(null)}
            >
              Любой этап
            </Button>
            {states.map((value) => (
              <Button
                key={value}
                variant={state === value ? "secondary" : "ghost"}
                size="sm"
                onClick={() => setState(value)}
              >
                {TOURNAMENT_STATE[value] || value}
              </Button>
            ))}
          </div>
        )}
      </div>

      {/* ponytail: рисуем все строки разом. Потолок — размер турнирной сетки,
          сейчас это сотни строк и браузер их не замечает. Пойдут тысячи —
          понадобится виртуализация списка или подгрузка страницами. */}
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-sm">
          <thead className="border-b bg-muted/40 text-left text-muted-foreground">
            <tr>
              <SortHeader label="Ник" sortKey="nickname" active={sort} dir={dir} onSort={toggleSort} />
              <th className="px-3 py-2 font-normal">Steam ID</th>
              <SortHeader
                label="Турнир" sortKey="tournament_name" active={sort} dir={dir}
                onSort={toggleSort} className="hidden sm:table-cell"
              />
              <SortHeader
                label="MMR" sortKey="mmr" active={sort} dir={dir}
                onSort={toggleSort} className="hidden sm:table-cell"
              />
              <SortHeader label="Верификация" sortKey="status" active={sort} dir={dir} onSort={toggleSort} />
            </tr>
          </thead>
          <tbody>
            {rows.map((player) => (
              <tr
                key={`${player.tournament_id}-${player.steam_id64 || player.nickname}`}
                onClick={() => setOpened(player)}
                className="cursor-pointer border-t transition-colors hover:bg-accent"
              >
                <td className="max-w-[16rem] truncate px-3 py-2 font-medium">{player.nickname}</td>
                <td className="px-3 py-2 font-mono text-xs text-muted-foreground">
                  {player.steam_id64}
                </td>
                <td className="hidden px-3 py-2 text-muted-foreground sm:table-cell">
                  {player.tournament_name}
                </td>
                <td className="hidden px-3 py-2 tabular-nums sm:table-cell">{player.mmr ?? "—"}</td>
                <td className="px-3 py-2">
                  <VerificationBadge status={player.status} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        {rows.length === 0 && (
          <p className="px-3 py-10 text-center text-sm text-muted-foreground">
            Под текущие фильтры никто не подошёл.
          </p>
        )}
      </div>

      {/* Тех, кого нет в идущих составах, таблица показать не может: список
          турниров платформы не включает завершённые. Их ищем на сервере. */}
      <KycSearchOutside query={query} />

      <p className="text-xs text-muted-foreground">
        Показано {rows.length} из {total}
        {players.isFetching && (
          <span className="ml-2 inline-flex items-center gap-1">
            <Loader2 className="h-3 w-3 animate-spin" /> обновляем
          </span>
        )}
      </p>

      <PlayerDialog player={opened} onClose={() => setOpened(null)} />
    </div>
  );
}
