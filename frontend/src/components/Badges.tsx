import { statusLabels, sourceLabels } from "../lib/format";

const statusTone: Record<string, string> = {
  new: "border-amber/30 bg-amber/10 text-amber",
  reacted: "border-azure/30 bg-azure/10 text-azure",
  answered: "border-brand/30 bg-brand/10 text-brand",
};

const statusDot: Record<string, string> = {
  new: "bg-amber",
  reacted: "bg-azure",
  answered: "bg-brand",
};

export function StatusChip({ status }: { status: string }) {
  return (
    <span className={`chip ${statusTone[status] || "border-line text-muted"}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${statusDot[status] || "bg-muted"}`} />
      {statusLabels[status] || status}
    </span>
  );
}

export function SourceChip({ source }: { source: string }) {
  return <span className="chip border-line-soft bg-surface-2/60 text-muted">{sourceLabels[source] || source}</span>;
}
