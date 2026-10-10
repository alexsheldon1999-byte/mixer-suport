import { Bell, BellOff } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { NotifyPermission } from "@/lib/notify";

/** Один выключатель на все сигналы: звук и системные уведомления. Разделять их
 *  незачем — менеджер либо хочет знать о новых обращениях, либо нет. */
export function SoundToggle({
  enabled,
  onToggle,
  permission = "default",
}: {
  enabled: boolean;
  onToggle: () => void;
  permission?: NotifyPermission;
}) {
  const hint = !enabled
    ? "Уведомления выключены"
    : permission === "granted"
      ? "Звук и уведомления включены"
      : permission === "denied"
        ? "Звук включён. Системные уведомления запрещены в настройках браузера"
        : permission === "unsupported"
          ? "Звук включён. Системные уведомления недоступны в этом браузере"
          : "Звук включён. Нажмите ещё раз, чтобы разрешить уведомления";

  return (
    <Button
      variant="ghost"
      size="icon"
      onClick={onToggle}
      title={hint}
      aria-label={enabled ? "Выключить уведомления" : "Включить уведомления"}
      aria-pressed={enabled}
      className="relative"
    >
      {enabled ? <Bell /> : <BellOff className="opacity-50" />}
      {/* Точка предупреждает, что системные уведомления не придут. */}
      {enabled && permission !== "granted" && (
        <span className="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-warning" />
      )}
    </Button>
  );
}
