import { useState } from "react";
import { Download, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";

/** Кнопка выгрузки с видимым ходом дела.
 *
 *  Раньше это была ссылка `<a download>`: браузер молча уходил за файлом и
 *  ничего не показывал. Пока выгрузка шла три секунды, это было незаметно;
 *  после переезда на Didit она стала читать каждую живую проверку с платформы
 *  и растянулась на десятки секунд — кнопка выглядела мёртвой, и именно так
 *  её и описали: «вообще перестала нажиматься».
 *
 *  Теперь файл забираем сами: видно вращающийся значок, кнопка заблокирована
 *  на время работы, а отказ приходит текстом, а не тишиной.
 */
export function KycExportButton({
  href,
  label,
  count,
  title,
  filename,
}: {
  href: string;
  label: string;
  /** Необязателен: у некоторых выгрузок число известно только после запроса,
   *  и показывать вместо него ноль хуже, чем не показывать ничего. */
  count?: number;
  title: string;
  filename: string;
}) {
  const [busy, setBusy] = useState(false);

  async function download() {
    setBusy(true);
    // Файл может готовиться долго: каждая живая проверка читается с платформы.
    const started = Date.now();
    try {
      const res = await fetch(href, { credentials: "include" });
      if (!res.ok) {
        const detail = await res.json().catch(() => null);
        throw new Error(detail?.detail || `Ошибка ${res.status}`);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      link.click();
      URL.revokeObjectURL(url);

      const seconds = Math.round((Date.now() - started) / 1000);
      // Часть проверок на платформе не отдаёт решения вовсе, и такие люди в
      // файл не попадают. Молчать об этом нельзя: файл открывают как список
      // подтверждённых, и недостача в нём должна быть названа вслух.
      const rows = res.headers.get("X-Export-Rows");
      const failed = Number(res.headers.get("X-Export-Failed") || 0);
      const summary = [rows && `строк ${rows}`, seconds > 5 && `${seconds} с`]
        .filter(Boolean).join(", ");
      if (failed > 0) {
        toast.warning(`Файл готов${summary ? ` — ${summary}` : ""}`, {
          description: `Не удалось прочитать ${failed} — платформа не отдала `
            + "решение по этим проверкам. В файл они не попали.",
        });
      } else {
        toast.success(`Файл готов${summary ? ` — ${summary}` : ""}`);
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Выгрузка не удалась");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Button
      variant="outline"
      size="sm"
      onClick={download}
      disabled={busy}
      title={title}
      className="gap-2 border-amber-600/40 text-amber-700 hover:bg-amber-50 dark:text-amber-500 dark:hover:bg-amber-950/30"
    >
      {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
      {busy ? "Готовим файл…" : count === undefined ? label : `${label} (${count})`}
    </Button>
  );
}
