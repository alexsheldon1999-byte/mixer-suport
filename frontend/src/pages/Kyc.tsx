import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Database, Eye, Loader2, Search, ShieldAlert, ShieldCheck, ShieldQuestion,
} from "lucide-react";

import { KycIdentityCard } from "@/components/KycIdentityCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  ApiError, kycAudit, kycStatus, matchPlayer, myKycAudit, type KycMatch,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";

const ACTION_LABEL: Record<string, string> = {
  match: "поиск по нику",
  roster: "открытие списка",
  export: "выгрузка CSV",
  identity: "открытие карточки",
  document: "просмотр скана",
  selfie: "просмотр селфи (судья)",
};

const SOURCE_LABEL: Record<string, string> = {
  external_user_id: "идентификатор платформы",
  questionnaire: "Steam ID из анкеты",
  manual: "связано вручную",
};

function moment(iso: string) {
  return new Date(iso).toLocaleString("ru-RU", {
    day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

/** Итог проверки одним значком: пройдена, отклонена, ещё идёт. */
function VerdictBadge({ answer, status }: { answer: string | null; status: string | null }) {
  if (answer === "GREEN") {
    return (
      <Badge className="gap-1 bg-emerald-600 hover:bg-emerald-600">
        <ShieldCheck className="h-3.5 w-3.5" /> Верификация пройдена
      </Badge>
    );
  }
  if (answer === "RED") {
    return (
      <Badge variant="destructive" className="gap-1">
        <ShieldAlert className="h-3.5 w-3.5" /> Отклонена
      </Badge>
    );
  }
  return (
    <Badge variant="secondary" className="gap-1">
      <ShieldQuestion className="h-3.5 w-3.5" /> {status === "init" ? "Не завершена" : "В проверке"}
    </Badge>
  );
}

/** Состояние индекса связок.
 *
 *  Показывается всегда и не ради красоты: искать можно только по тем игрокам,
 *  чья заявка уже разобрана. Пустой индекс объясняет пустой результат сразу, а
 *  не после переписки с поддержкой. */
function IndexStatus() {
  const status = useQuery({ queryKey: ["kyc-status"], queryFn: kycStatus });
  if (status.isPending || status.isError) return null;
  const { configured, players, verified } = status.data;

  if (!configured) {
    return (
      <Card className="border-dashed">
        <CardContent className="pt-6 text-sm text-muted-foreground">
          Сверка не настроена: не заданы ключи Sumsub или игровой платформы.
          Раздел заработает, как только они появятся в конфигурации.
        </CardContent>
      </Card>
    );
  }

  if (players === 0) {
    return (
      <Card className="border-dashed">
        <CardContent className="space-y-1 pt-6 text-sm">
          <p className="font-medium">Индекс связок пуст — поиск ничего не найдёт.</p>
          <p className="text-muted-foreground">
            Связки берутся из анкеты, где игрок указывает Steam ID. Пока анкета
            не собрана ни по одному игроку, сопоставлять нечего. Наполняется
            разовой выгрузкой и уведомлениями Sumsub.
          </p>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="flex items-center gap-2 text-sm text-muted-foreground">
      <Database className="h-4 w-4" />
      <span>
        В индексе <b className="text-foreground">{players}</b>{" "}
        {players === 1 ? "игрок" : "игроков"}, из них проверено{" "}
        <b className="text-foreground">{verified}</b>
      </span>
    </div>
  );
}

function MatchSummary({ match }: { match: KycMatch }) {
  return (
    <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
      <div>
        <dt className="text-muted-foreground">Steam ID</dt>
        <dd className="font-mono text-xs">{match.steam_id64 || "—"}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground">Проверка</dt>
        <dd className="font-mono text-xs">{match.applicant_id || "—"}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground">Уровень проверки</dt>
        <dd>{match.level_name || "—"}</dd>
      </div>
      <div>
        {/* Основание видно всегда: связка по анкете слабее связки по
            идентификатору, и аналитик должен понимать, чему доверяет. */}
        <dt className="text-muted-foreground">Чем связано</dt>
        <dd>{(match.source && SOURCE_LABEL[match.source]) || match.source || "—"}</dd>
      </div>
      {match.other_attempts > 0 && (
        <div className="sm:col-span-2">
          <dt className="text-muted-foreground">Другие попытки</dt>
          <dd>ещё {match.other_attempts} — показана та, по которой есть результат</dd>
        </div>
      )}
    </dl>
  );
}

/** Свои последние поиски — чтобы вернуться к игроку, не набирая ник заново. */
function RecentLookups({ onPick }: { onPick: (nickname: string) => void }) {
  const audit = useQuery({ queryKey: ["kyc-my-audit"], queryFn: myKycAudit });
  if (audit.isPending || audit.isError) return null;

  // Один ник — одна кнопка: искали его пять раз подряд, а показать надо однажды.
  const seen = new Set<string>();
  const recent = audit.data.lookups
    .filter((row) => {
      if (row.action !== "match" || !row.nickname || seen.has(row.nickname)) return false;
      seen.add(row.nickname);
      return true;
    })
    .slice(0, 8);
  if (recent.length === 0) return null;

  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">Недавние поиски</p>
      <div className="flex flex-wrap gap-2">
        {recent.map((row) => (
          <Button
            key={row.id}
            variant="outline"
            size="sm"
            className="font-normal"
            onClick={() => onPick(row.nickname!)}
          >
            {row.nickname}
            {row.result !== "ok" && <span className="ml-1.5 text-muted-foreground">· не найден</span>}
          </Button>
        ))}
      </div>
    </div>
  );
}

function AuditLog() {
  const audit = useQuery({ queryKey: ["kyc-audit"], queryFn: () => kycAudit() });
  if (audit.isPending) return <Skeleton className="h-32 w-full" />;
  if (audit.isError) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Журнал обращений</CardTitle>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        {audit.data.lookups.length === 0 ? (
          <p className="text-sm text-muted-foreground">Обращений пока не было.</p>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-left text-muted-foreground">
              <tr>
                <th className="py-1 pr-4 font-normal">Когда</th>
                <th className="py-1 pr-4 font-normal">Кто</th>
                <th className="py-1 pr-4 font-normal">Действие</th>
                <th className="py-1 pr-4 font-normal">Кого</th>
                <th className="py-1 pr-4 font-normal">Подробности</th>
                <th className="py-1 font-normal">Итог</th>
              </tr>
            </thead>
            <tbody>
              {audit.data.lookups.map((row) => (
                <tr key={row.id} className="border-t">
                  <td className="whitespace-nowrap py-1.5 pr-4">{moment(row.at_utc)}</td>
                  <td className="py-1.5 pr-4">#{row.user_id}</td>
                  <td className="py-1.5 pr-4">{ACTION_LABEL[row.action] || row.action}</td>
                  <td className="py-1.5 pr-4 font-mono text-xs">
                    {row.nickname || row.applicant_id || "—"}
                  </td>
                  <td className="py-1.5 pr-4 text-xs text-muted-foreground">
                    {row.details || "—"}
                  </td>
                  <td className="py-1.5">{row.result}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </CardContent>
    </Card>
  );
}

export default function Kyc() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const [draft, setDraft] = useState("");
  const [nickname, setNickname] = useState("");
  const [openApplicant, setOpenApplicant] = useState<string | null>(null);

  const match = useQuery({
    queryKey: ["kyc-match", nickname],
    queryFn: () => matchPlayer(nickname),
    enabled: nickname.length > 0,
    gcTime: 0,
  });

  // Каждый поиск попадает в журнал — значит и список недавних устарел.
  useEffect(() => {
    if (match.dataUpdatedAt) qc.invalidateQueries({ queryKey: ["kyc-my-audit"] });
  }, [match.dataUpdatedAt, qc]);

  function search(value: string) {
    setDraft(value);
    setOpenApplicant(null);
    setNickname(value.trim());
  }

  const notConfigured = match.isError && (match.error as ApiError).status === 503;

  return (
    <div className="mx-auto w-full max-w-3xl space-y-6 p-4">
      <div className="space-y-3">
        <div>
          <h1 className="text-xl font-semibold">Сверка игрока</h1>
          <p className="text-sm text-muted-foreground">
            Ник в турнире — заявка на верификацию. Каждое обращение записывается.
          </p>
        </div>
        <IndexStatus />
      </div>

      <form
        className="flex gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          search(draft);
        }}
      >
        <Input
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder="Ник игрока в турнире"
          autoFocus
        />
        <Button type="submit" disabled={!draft.trim() || match.isFetching} className="gap-2">
          {match.isFetching ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <Search className="h-4 w-4" />
          )}
          Найти
        </Button>
      </form>

      {!nickname && <RecentLookups onPick={search} />}

      {match.isError && !notConfigured && (
        <p className="text-sm text-destructive">{(match.error as ApiError).message}</p>
      )}

      {match.data && (
        <Card>
          <CardHeader className="flex-row items-center justify-between gap-3 space-y-0">
            <CardTitle className="text-base">{match.data.nickname}</CardTitle>
            {match.data.found && (
              <VerdictBadge answer={match.data.review_answer} status={match.data.review_status} />
            )}
          </CardHeader>
          <CardContent className="space-y-4">
            {!match.data.found ? (
              <p className="text-sm text-muted-foreground">{match.data.explanation}</p>
            ) : (
              <>
                <MatchSummary match={match.data} />
                {openApplicant === match.data.applicant_id ? (
                  <KycIdentityCard applicantId={match.data.applicant_id!} />
                ) : (
                  // Отдельное действие намеренно: до этой кнопки на экране нет
                  // ни одного персонального поля, и открывает их человек сам.
                  <Button
                    variant="outline"
                    className="gap-2"
                    onClick={() => setOpenApplicant(match.data.applicant_id)}
                  >
                    <Eye className="h-4 w-4" />
                    Показать данные документа
                  </Button>
                )}
              </>
            )}
          </CardContent>
        </Card>
      )}

      {user?.role === "superuser" && <AuditLog />}
    </div>
  );
}
