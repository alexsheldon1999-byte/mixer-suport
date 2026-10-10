import type { LucideIcon } from "lucide-react";

import { AnimatedNumber } from "@/components/AnimatedNumber";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

export function StatCard({
  icon: Icon,
  label,
  value,
  loading,
  accent,
}: {
  icon: LucideIcon;
  label: string;
  value: string | number | null | undefined;
  loading?: boolean;
  accent?: boolean;
}) {
  return (
    <Card className="min-w-0">
      <CardContent className="flex min-w-0 items-center gap-3 p-4 sm:gap-4 sm:p-5">
        <span
          className={cn(
            "grid h-11 w-11 shrink-0 place-items-center rounded-xl",
            accent ? "bg-primary text-primary-foreground" : "bg-accent text-accent-foreground",
          )}
        >
          <Icon className="h-5 w-5" />
        </span>
        <div className="min-w-0">
          {loading ? (
            <Skeleton className="h-8 w-14" />
          ) : (
            <div className="text-2xl font-semibold tabular-nums">
              {typeof value === "number" ? <AnimatedNumber value={value} /> : (value ?? "—")}
            </div>
          )}
          <div className="truncate text-sm text-muted-foreground">{label}</div>
        </div>
      </CardContent>
    </Card>
  );
}
