import { useEffect, useState } from "react";
import { Camera, Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { getSelfie } from "@/lib/api";

/** Что карточке нужно знать об игроке. Те же поля, что судья и так видит в
 *  строке: карточка не добавляет данных, кроме фото по кнопке. */
export interface JudgeCardPlayer {
  nickname: string | null;
  steam_id64: string | null;
  wallet: string | null;
  verified: boolean;
  tournament_name?: string | null;
  /** Подпись исхода — та же, что в строке, чтобы не разойтись в словах. */
  label: string;
}

/** Карточка игрока для судьи: идентификаторы и селфи по кнопке.
 *
 *  Фото не грузится само. Каждый просмотр пишется в журнал и метится именем
 *  смотрящего, и открывать лицо человека «заодно», пролистывая список, не
 *  должно быть возможно — только осознанным нажатием.
 */
export function JudgePlayerCard({
  player,
  onClose,
}: {
  player: JudgeCardPlayer | null;
  onClose: () => void;
}) {
  const [photo, setPhoto] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Новый игрок — чистая карточка; закрыли — освобождаем память под снимок.
  useEffect(() => {
    setPhoto(null);
    setError(null);
    setLoading(false);
  }, [player?.steam_id64]);
  useEffect(() => () => { if (photo) URL.revokeObjectURL(photo); }, [photo]);

  async function load() {
    if (!player?.steam_id64) return;
    setLoading(true);
    setError(null);
    try {
      setPhoto(URL.createObjectURL(await getSelfie(player.steam_id64)));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "Фото не загрузилось");
    } finally {
      setLoading(false);
    }
  }

  return (
    <Dialog open={player !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="break-all pr-6">
            {player?.nickname || "без ника"}
          </DialogTitle>
        </DialogHeader>

        {player && (
          <div className="space-y-4">
            <dl className="space-y-1.5 text-sm">
              <Row label="Статус" value={player.label} />
              <Row label="Steam ID" value={player.steam_id64} mono />
              <Row label="PayCash" value={player.wallet} mono />
              {player.tournament_name && <Row label="Турнир" value={player.tournament_name} />}
            </dl>

            {player.verified ? (
              photo ? (
                <img
                  src={photo}
                  alt={`Фото игрока ${player.nickname ?? ""}`}
                  className="w-full rounded-md border"
                />
              ) : (
                <div className="space-y-2">
                  <Button onClick={load} disabled={loading} className="w-full gap-2">
                    {loading
                      ? <Loader2 className="h-4 w-4 animate-spin" />
                      : <Camera className="h-4 w-4" />}
                    {loading ? "Загружаем…" : "Загрузить фото"}
                  </Button>
                  <p className="text-xs text-muted-foreground">
                    Селфи с проверки. Просмотр записывается в журнал, на фото
                    будет отметка с вашим именем.
                  </p>
                </div>
              )
            ) : (
              <p className="text-sm text-muted-foreground">
                Фото есть только у верифицированных игроков.
              </p>
            )}

            {error && <p className="text-sm text-destructive">{error}</p>}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function Row({ label, value, mono }: { label: string; value: string | null; mono?: boolean }) {
  return (
    <div className="flex gap-2">
      <dt className="w-20 shrink-0 text-muted-foreground">{label}</dt>
      <dd className={mono ? "break-all font-mono" : "break-words"}>{value || "—"}</dd>
    </div>
  );
}
