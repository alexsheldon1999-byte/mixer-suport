import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BellRing, Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ackEngagementCheck, getEngagementCheck } from "@/lib/api";
import { useAuth } from "@/lib/auth";

/** Проверка вовлечённости: окно «не забудьте проверить открытые тикеты».
 *
 *  Момент выбирает сервер, здесь только опрос и кнопка. Окно намеренно нельзя
 *  закрыть мимо кнопки — иначе показатель мерил бы не внимание менеджера, а
 *  случайный клик по фону.
 *
 *  ponytail: опрос раз в 30 секунд. Проверка приходит раз в час-три, и живая
 *  подписка ради неё не окупается; в фоне вкладки опрос продолжается — иначе
 *  окно не появилось бы до возвращения на страницу. */
// Сколько окно «не принимает» нажатие после появления. Клик, начатый до его
// открытия, долетает до кнопки, оказавшейся под курсором, — и отметка ставится
// без участия человека. Воспроизводится стабильно, поэтому задержка не
// перестраховка: показатель обязан мерить внимание, а не совпадение координат.
const ARM_DELAY_MS = 700;

export function EngagementPrompt() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const [armed, setArmed] = useState(false);

  const { data } = useQuery({
    queryKey: ["engagement-pending"],
    queryFn: getEngagementCheck,
    enabled: user?.role === "cm",
    refetchInterval: 30_000,
    refetchIntervalInBackground: true,
  });

  const ack = useMutation({
    mutationFn: (id: number) => ackEngagementCheck(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["engagement-pending"] }),
  });

  const check = data?.check;

  useEffect(() => {
    if (!check) return;
    setArmed(false);
    const timer = window.setTimeout(() => setArmed(true), ARM_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [check?.id]);

  if (!check) return null;

  return (
    <Dialog open>
      <DialogContent
        className="sm:max-w-sm [&>button]:hidden"
        onEscapeKeyDown={(e) => e.preventDefault()}
        onPointerDownOutside={(e) => e.preventDefault()}
        onInteractOutside={(e) => e.preventDefault()}
        // Кнопку намеренно не фокусируем: сфокусированная, она срабатывала от
        // случайного Enter или клика, оставшегося от предыдущего экрана, и
        // показатель мерил бы не внимание менеджера, а инерцию интерфейса.
        onOpenAutoFocus={(e) => e.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <BellRing className="h-4 w-4 text-primary" />
            {data.prompt}
          </DialogTitle>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          Просмотрите очередь и обращения в работе — не осталось ли без ответа.
        </p>
        <DialogFooter>
          <Button
            // Только настоящее нажатие: программно вызванный click отметку не
            // ставит. Показатель обязан отражать человека, а не код.
            onClick={(e) => e.isTrusted && armed && ack.mutate(check.id)}
            disabled={!armed || ack.isPending}
            className="w-full"
          >
            {ack.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
            ОК
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
