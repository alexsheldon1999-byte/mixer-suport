import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Eye } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, documentImageUrl, getApplicant } from "@/lib/api";

const IMAGE_LABEL: Record<string, string> = {
  IDENTITY: "Документ",
  SELFIE: "Селфи",
  PROOF_OF_RESIDENCE: "Адрес",
};

/** Паспортные данные заявки.
 *
 *  Общая для поиска по нику и для списка игроков: место, где показываются
 *  документы, должно быть ровно одно — иначе правило «каждый показ пишется в
 *  журнал» рано или поздно разъедется между экранами. */
export function KycIdentityCard({ applicantId }: { applicantId: string }) {
  const [shown, setShown] = useState<Set<string>>(new Set());
  const identity = useQuery({
    queryKey: ["kyc-applicant", applicantId],
    queryFn: () => getApplicant(applicantId),
    // Паспортные данные не кэшируем: каждый показ — отдельное обращение,
    // и оно должно попадать в журнал, а не браться из памяти вкладки.
    gcTime: 0,
    staleTime: 0,
  });

  if (identity.isPending) return <Skeleton className="h-40 w-full" />;
  if (identity.isError) {
    return <p className="text-sm text-destructive">{(identity.error as ApiError).message}</p>;
  }

  const data = identity.data;
  return (
    <div className="space-y-4">
      <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-muted-foreground">Фамилия и имя</dt>
          <dd className="font-medium">
            {[data.last_name, data.first_name].filter(Boolean).join(" ") || "—"}
          </dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Дата рождения</dt>
          <dd>{data.dob || "—"}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Гражданство</dt>
          <dd>{data.country || "—"}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Почта</dt>
          <dd className="break-all">{data.email || "—"}</dd>
        </div>
        {/* Кошелёк — не косметика: по нему уходят призовые, и сверять его
            приходится в том же разговоре, что и личность. */}
        <div>
          <dt className="text-muted-foreground">Кошелёк PayCash</dt>
          <dd className="break-all font-mono text-xs">{data.wallet || "—"}</dd>
        </div>
      </dl>

      {/* Снимок прежней платформы, а не живая проверка. Без этой пометки
          архивные данные легко принять за свежие. */}
      {data.archived && (
        <p className="rounded-md border border-sky-500/40 bg-sky-500/5 px-3 py-2 text-xs text-sky-700 dark:text-sky-400">
          Данные из выгрузки прежней платформы на дату переезда. Живой проверки
          в новой системе у этого человека пока нет.
        </p>
      )}

      {data.documents.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-muted-foreground">
              <tr>
                <th className="py-1 pr-4 font-normal">Документ</th>
                <th className="py-1 pr-4 font-normal">Номер</th>
                <th className="py-1 pr-4 font-normal">Страна</th>
                <th className="py-1 font-normal">Действителен до</th>
              </tr>
            </thead>
            <tbody>
              {data.documents.map((doc, index) => (
                <tr key={index} className="border-t">
                  <td className="py-1.5 pr-4">{doc.type || "—"}</td>
                  <td className="py-1.5 pr-4 font-mono text-xs">{doc.number || "—"}</td>
                  <td className="py-1.5 pr-4">{doc.country || "—"}</td>
                  <td className="py-1.5">{doc.valid_until || "бессрочно"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {data.images.length > 0 && (
        <div className="space-y-3">
          <p className="text-xs text-muted-foreground">
            На каждом скане отпечатано ваше имя и время просмотра. Открытие
            записывается в журнал обращений.
          </p>
          <div className="flex flex-wrap gap-3">
            {data.images.map((image) => (
              <div key={image.image_id}>
                {shown.has(image.image_id) ? (
                  <figure className="space-y-1">
                    <img
                      src={documentImageUrl(applicantId, image.image_id)}
                      alt={IMAGE_LABEL[image.kind] || image.kind}
                      className="max-h-80 rounded-md border"
                    />
                    <figcaption className="text-xs text-muted-foreground">
                      {IMAGE_LABEL[image.kind] || image.kind}
                    </figcaption>
                  </figure>
                ) : (
                  <Button
                    variant="outline"
                    size="sm"
                    className="gap-2"
                    onClick={() => setShown((prev) => new Set(prev).add(image.image_id))}
                  >
                    <Eye className="h-4 w-4" />
                    Показать: {IMAGE_LABEL[image.kind] || image.kind}
                  </Button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
