import { useEffect, useMemo, useRef, useState, type PointerEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookText, Copy, Database, FileText, Loader2, LocateFixed, Network, Pencil, Plus,
  RefreshCw, Search, Trash2, ZoomIn, ZoomOut,
} from "lucide-react";
import { toast } from "sonner";

import { ScriptContent, copyWithFormatting } from "@/components/ScriptContent";
import { RichEditor } from "@/components/RichEditor";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  createScript,
  deleteScript,
  getKnowledgeGraph,
  getKnowledgeOverview,
  getRagEval,
  embedKnowledge,
  rebuildKnowledge,
  listScripts,
  runRagEval,
  searchKnowledge,
  updateScript,
  uploadScriptImage,
  type KnowledgeGraph,
  type KnowledgeGraphNode,
  type KnowledgeSearchResult,
  type Script,
  type ScriptKind,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { timeAgo } from "@/lib/format";
import { SOURCE_LABELS } from "@/lib/sources";
import { TOPICS, topicLabel } from "@/lib/topics";
import { ALL_TOURNAMENTS, TOURNAMENTS, tournamentLabel, type TournamentScope } from "@/lib/tournaments";

const IMG_MARKER = "￼"; // marks the image position in the content
const mediaUrl = (id: string) => `/api/media/${id}`;

const SAFETY_LABELS = {
  auto: "Автоответ разрешён",
  draft: "Только черновик",
  human_only: "Только человек",
} as const;

const SOURCE_OPTIONS = { any: "Любой источник", ...SOURCE_LABELS } as const;
const TOPIC_OPTIONS = { unknown: "Любая тема", ...TOPICS } as const;
const TOURNAMENT_OPTIONS = { [ALL_TOURNAMENTS]: "Все турниры", ...TOURNAMENTS } as const;

function scoreLabel(value: number | undefined): string {
  if (!value) return "0.00";
  return value.toFixed(2);
}

const SAFETY_COLORS: Record<Script["safety"], string> = {
  auto: "#2563eb",
  draft: "#b7791f",
  human_only: "#dc2626",
};

function shortTitle(value: string): string {
  return value.length > 28 ? `${value.slice(0, 27)}…` : value;
}

function KnowledgeGraphView({ graph }: { graph: KnowledgeGraph | undefined }) {
  const [scale, setScale] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const drag = useRef<{ x: number; y: number; offsetX: number; offsetY: number } | null>(null);
  const byId = useMemo(() => new Map((graph?.nodes ?? []).map((node) => [node.chunk_id, node])), [graph]);
  const connected = useMemo(() => {
    const map = new Map<string, Set<string>>();
    for (const node of graph?.nodes ?? []) map.set(node.chunk_id, new Set());
    for (const edge of graph?.edges ?? []) {
      map.get(edge.from)?.add(edge.to);
      map.get(edge.to)?.add(edge.from);
    }
    return map;
  }, [graph]);

  useEffect(() => {
    const element = viewportRef.current;
    if (!element) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      setScale((current) => Math.min(3.2, Math.max(0.55, current * (event.deltaY > 0 ? 0.9 : 1.1))));
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, []);

  if (!graph) return <Skeleton className="h-[420px] rounded-lg" />;
  if (graph.nodes.length === 0) {
    return <p className="rounded-md border border-dashed py-12 text-center text-sm text-muted-foreground">Нет чанков для графа</p>;
  }
  const point = (node: KnowledgeGraphNode) => ({ x: 70 + node.x * 860, y: 45 + node.y * 330 });
  const activeId = hoveredId || selectedId;
  const activeNode = activeId ? byId.get(activeId) : null;
  const activeConnections = activeId ? connected.get(activeId) ?? new Set<string>() : new Set<string>();
  const zoom = (next: number) => setScale(Math.min(3.2, Math.max(0.55, next)));
  const resetView = () => {
    setScale(1);
    setOffset({ x: 0, y: 0 });
  };
  const isFocused = (id: string) => !activeId || id === activeId || activeConnections.has(id);
  const onPointerDown = (event: PointerEvent<SVGSVGElement>) => {
    if (event.button !== 0) return;
    drag.current = { x: event.clientX, y: event.clientY, offsetX: offset.x, offsetY: offset.y };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const onPointerMove = (event: PointerEvent<SVGSVGElement>) => {
    if (!drag.current) return;
    setOffset({
      x: drag.current.offsetX + event.clientX - drag.current.x,
      y: drag.current.offsetY + event.clientY - drag.current.y,
    });
  };
  const onPointerUp = (event: PointerEvent<SVGSVGElement>) => {
    drag.current = null;
    event.currentTarget.releasePointerCapture(event.pointerId);
  };

  return (
    <div className="rounded-lg border bg-background">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2">
        <div className="flex items-center gap-2">
          <Network className="h-4 w-4 text-muted-foreground" />
          <span className="text-sm font-medium">Векторный граф чанков</span>
          <Badge variant={graph.mode === "vector" ? "default" : "secondary"}>
            {graph.mode === "vector" ? "vector" : "metadata"}
          </Badge>
        </div>
        <div className="flex items-center gap-2">
          <p className="text-xs text-muted-foreground">{graph.nodes.length} узлов · {graph.edges.length} связей</p>
          <div className="flex rounded-md border bg-background">
            <Button size="icon" variant="ghost" title="Уменьшить" onClick={() => zoom(scale * 0.85)}>
              <ZoomOut />
            </Button>
            <Button size="icon" variant="ghost" title="Сбросить вид" onClick={resetView}>
              <LocateFixed />
            </Button>
            <Button size="icon" variant="ghost" title="Увеличить" onClick={() => zoom(scale * 1.18)}>
              <ZoomIn />
            </Button>
          </div>
        </div>
      </div>
      <div className="grid lg:grid-cols-[1fr_260px]">
        <div ref={viewportRef} className="relative overflow-hidden bg-slate-950">
        <svg
          className="block h-[420px] w-full cursor-grab touch-none select-none active:cursor-grabbing"
          viewBox="0 0 1000 420"
          role="img"
          aria-label="RAG graph"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          onMouseLeave={() => {
            setHoveredId(null);
            drag.current = null;
          }}
        >
          <rect width="1000" height="420" fill="#020617" />
          <defs>
            <pattern id="rag-grid" width="48" height="48" patternUnits="userSpaceOnUse">
              <path d="M 48 0 L 0 0 0 48" fill="none" stroke="#1e293b" strokeWidth="1" opacity="0.45" />
            </pattern>
          </defs>
          <rect width="1000" height="420" fill="url(#rag-grid)" opacity="0.55" />
          <g transform={`translate(${offset.x} ${offset.y}) scale(${scale})`}>
            {graph.edges.map((edge) => {
              const from = byId.get(edge.from);
              const to = byId.get(edge.to);
              if (!from || !to) return null;
              const a = point(from);
              const b = point(to);
              const active = activeId === edge.from || activeId === edge.to;
              const dimmed = activeId !== null && !active;
              return (
                <line
                  key={`${edge.from}-${edge.to}`}
                  x1={a.x}
                  y1={a.y}
                  x2={b.x}
                  y2={b.y}
                  stroke={active ? "#f8fafc" : edge.kind === "vector" ? "#64748b" : "#475569"}
                  strokeOpacity={dimmed ? 0.08 : active ? 0.9 : 0.28 + Math.min(0.42, edge.weight * 0.42)}
                  strokeWidth={active ? 3 : edge.kind === "vector" ? 1.8 : 1.1}
                />
              );
            })}
            {graph.nodes.map((node) => {
              const p = point(node);
              const active = isFocused(node.chunk_id);
              const selected = activeId === node.chunk_id;
              return (
                <g
                  key={node.chunk_id}
                  className="cursor-pointer"
                  onMouseEnter={() => setHoveredId(node.chunk_id)}
                  onMouseLeave={() => setHoveredId(null)}
                  onClick={(event) => {
                    event.stopPropagation();
                    setSelectedId((current) => current === node.chunk_id ? null : node.chunk_id);
                  }}
                >
                  {selected && (
                    <circle cx={p.x} cy={p.y} r={26} fill={SAFETY_COLORS[node.safety]} opacity="0.18" />
                  )}
                  <circle
                    cx={p.x}
                    cy={p.y}
                    r={selected ? 9 : node.has_embedding ? 6.5 : 5.5}
                    fill={SAFETY_COLORS[node.safety]}
                    opacity={active ? node.has_embedding ? 0.98 : 0.82 : 0.22}
                    stroke={selected ? "#f8fafc" : "#0f172a"}
                    strokeWidth={selected ? 2.4 : 1.6}
                  >
                    <title>{`${node.title} · ${node.topic} · ${node.safety} · ${node.chunk_id}`}</title>
                  </circle>
                  {selected && (
                    <g className="pointer-events-none">
                      <rect x={p.x + 12} y={p.y - 12} width={Math.min(230, node.title.length * 6 + 18)} height="24" rx="4" fill="#020617" opacity="0.86" />
                      <text x={p.x + 20} y={p.y + 4} fill="#e2e8f0" fontSize="11" fontFamily="Inter, sans-serif">
                        {shortTitle(node.title)}
                      </text>
                    </g>
                  )}
                </g>
              );
            })}
          </g>
        </svg>
        </div>
        <div className="border-t p-3 lg:border-l lg:border-t-0">
          {activeNode ? (
            <div className="space-y-3">
              <div>
                <p className="text-sm font-medium">{activeNode.title}</p>
                <p className="mt-1 text-xs text-muted-foreground">{activeNode.chunk_id}</p>
              </div>
              <div className="flex flex-wrap gap-1">
                <Badge>{SAFETY_LABELS[activeNode.safety]}</Badge>
                <Badge variant="secondary">{topicLabel(activeNode.topic) || activeNode.topic}</Badge>
                <Badge variant="outline">{activeNode.has_embedding ? "vector" : "metadata"}</Badge>
              </div>
              <div>
                <p className="text-xs font-medium text-muted-foreground">Связи</p>
                <div className="mt-2 space-y-1">
                  {[...activeConnections].slice(0, 8).map((id) => (
                    <p key={id} className="truncate text-xs">{byId.get(id)?.title ?? id}</p>
                  ))}
                  {activeConnections.size === 0 && <p className="text-xs text-muted-foreground">Нет связей</p>}
                </div>
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <p className="text-sm font-medium">Карта знаний</p>
              <div className="flex flex-wrap gap-1">
                <Badge>auto</Badge>
                <Badge variant="secondary">draft</Badge>
                <Badge variant="destructive">human_only</Badge>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function KnowledgeControl() {
  const qc = useQueryClient();
  const [query, setQuery] = useState("опоздал на матч какие санкции");
  const [tournament, setTournament] = useState<Script["tournament"]>("super_mixer");
  const [source, setSource] = useState<Script["source"]>("any");
  const [topic, setTopic] = useState<Script["topic"]>("unknown");
  const [submitted, setSubmitted] = useState(query);

  const overview = useQuery({
    queryKey: ["knowledge-overview", tournament],
    queryFn: () => getKnowledgeOverview(tournament),
  });
  const graph = useQuery({
    queryKey: ["knowledge-graph", tournament, source, topic],
    queryFn: () => getKnowledgeGraph({ tournament, source, topic }),
  });
  const evalState = useQuery({
    queryKey: ["rag-eval"],
    queryFn: getRagEval,
  });
  const results = useQuery({
    queryKey: ["knowledge-search", submitted, tournament, source, topic],
    queryFn: () => searchKnowledge({ q: submitted, tournament, source, topic }),
    enabled: submitted.trim().length >= 2,
  });
  const rebuild = useMutation({
    mutationFn: rebuildKnowledge,
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ["knowledge-overview"] });
      qc.invalidateQueries({ queryKey: ["knowledge-graph"] });
      qc.invalidateQueries({ queryKey: ["knowledge-search"] });
      toast.success(`Индекс пересобран: ${data.chunks} чанков`);
    },
    onError: () => toast.error("Не удалось пересобрать RAG-индекс"),
  });
  const embed = useMutation({
    mutationFn: embedKnowledge,
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ["knowledge-overview"] });
      qc.invalidateQueries({ queryKey: ["knowledge-graph"] });
      qc.invalidateQueries({ queryKey: ["knowledge-search"] });
      qc.invalidateQueries({ queryKey: ["rag-eval"] });
      toast.success(data.embedded ? `Векторы добавлены: ${data.embedded}` : "Все векторы уже актуальны");
    },
    onError: (error) => toast.error(error instanceof Error ? error.message : "Не удалось построить векторы"),
  });
  const evalRun = useMutation({
    mutationFn: runRagEval,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["rag-eval"] });
      toast.success("RAG eval завершён");
    },
    onError: () => toast.error("Не удалось запустить RAG eval"),
  });

  const stats = overview.data;
  const coverage = stats ? Math.round(stats.coverage * 100) : 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <Database className="h-4 w-4 text-muted-foreground" />
            <h2 className="text-sm font-semibold">Векторная RAG-система</h2>
            {stats && <Badge variant={stats.provider_ready ? "default" : "secondary"}>{stats.mode === "hybrid" ? "Hybrid" : "FTS"}</Badge>}
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            {stats?.provider_ready
              ? `${stats.embedding_provider} · ${stats.embedding_model}`
              : "Эмбеддинги не подключены, поиск работает через FTS."}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" onClick={() => embed.mutate()} disabled={embed.isPending || !stats?.provider_ready}>
            {embed.isPending ? <Loader2 className="animate-spin" /> : <Database />} Индексировать векторы
          </Button>
          <Button size="sm" variant="outline" onClick={() => rebuild.mutate()} disabled={rebuild.isPending}>
            {rebuild.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Пересобрать
          </Button>
        </div>
      </div>

      {overview.isLoading ? (
        <div className="mt-4 grid gap-2 sm:grid-cols-4">
          {Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-16 rounded-lg" />)}
        </div>
      ) : stats ? (
        <div className="mt-4 grid gap-2 sm:grid-cols-4">
          <div className="rounded-md border bg-background p-3">
            <p className="text-xs text-muted-foreground">Чанки</p>
            <p className="text-lg font-semibold">{stats.chunks_total}</p>
          </div>
          <div className="rounded-md border bg-background p-3">
            <p className="text-xs text-muted-foreground">Векторы</p>
            <p className="text-lg font-semibold">{stats.chunks_embedded} / {stats.chunks_total}</p>
            <p className="text-xs text-muted-foreground">{coverage}% покрытия · осталось {stats.chunks_missing_embeddings}</p>
          </div>
          <div className="rounded-md border bg-background p-3">
            <p className="text-xs text-muted-foreground">Safety</p>
            <p className="text-sm">auto {stats.by_safety.auto ?? 0} · draft {stats.by_safety.draft ?? 0} · human {stats.by_safety.human_only ?? 0}</p>
          </div>
          <div className="rounded-md border bg-background p-3">
            <p className="text-xs text-muted-foreground">Обновлено</p>
            <p className="text-sm">{timeAgo(stats.latest_updated_at_utc)}</p>
          </div>
        </div>
      ) : null}

      <KnowledgeGraphView graph={graph.data} />

      <div className="rounded-lg border bg-background p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <p className="text-sm font-medium">RAG eval</p>
            <p className="text-xs text-muted-foreground">
              {evalState.data?.cases.length ?? 0} кейсов
              {evalState.data?.latest_run
                ? ` · ${evalState.data.latest_run.passed}/${evalState.data.latest_run.total} passed · ${timeAgo(evalState.data.latest_run.at_utc)}`
                : ""}
            </p>
          </div>
          <Button size="sm" variant="outline" onClick={() => evalRun.mutate()} disabled={evalRun.isPending}>
            {evalRun.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Проверить
          </Button>
        </div>
        {evalState.data?.latest_run && (
          // Доля passed прячет главное: модель читает выдачу сверху, и документ
          // на пятой позиции она, скорее всего, не использует.
          <div className="mt-2 flex flex-wrap gap-3 text-xs text-muted-foreground">
            <span>первым: <b className="text-foreground">{evalState.data.latest_run.top1}</b></span>
            <span>MRR: <b className="text-foreground">{evalState.data.latest_run.mrr.toFixed(3)}</b></span>
            <Badge variant={evalState.data.latest_run.mode === "hybrid" ? "default" : "secondary"}>
              {evalState.data.latest_run.mode}
            </Badge>
          </div>
        )}
        {(evalState.data?.latest_run?.results ?? []).filter((row) => !row.passed).slice(0, 4).map((row) => (
          <div key={row.id} className="mt-2 rounded-md border border-destructive/20 bg-destructive/5 p-2">
            <p className="text-sm font-medium">{row.question}</p>
            <p className="mt-1 text-xs text-muted-foreground">
              {row.expected_title
                ? <>ожидали: {row.expected_title} · получили: {row.top_title || "ничего"}
                    {row.rank ? ` (позиция ${row.rank})` : ""}</>
                : <>вопрос не по теме — выдача должна быть пустой, а нашлось: {row.top_title}</>}
              {" · "}{row.reason}
            </p>
          </div>
        ))}
      </div>

      <div className="grid gap-2 lg:grid-cols-[1fr_160px_180px_160px_auto]">
        <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Проверочный вопрос игрока" />
        <select className="h-9 rounded-md border bg-background px-3 text-sm" value={tournament} onChange={(e) => setTournament(e.target.value as Script["tournament"])}>
          {Object.entries(TOURNAMENT_OPTIONS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <select className="h-9 rounded-md border bg-background px-3 text-sm" value={source} onChange={(e) => setSource(e.target.value as Script["source"])}>
          {Object.entries(SOURCE_OPTIONS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <select className="h-9 rounded-md border bg-background px-3 text-sm" value={topic} onChange={(e) => setTopic(e.target.value as Script["topic"])}>
          {Object.entries(TOPIC_OPTIONS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <Button size="sm" onClick={() => setSubmitted(query.trim())} disabled={query.trim().length < 2 || results.isFetching}>
          {results.isFetching ? <Loader2 className="animate-spin" /> : <Search />} Найти
        </Button>
      </div>

      <div className="space-y-2">
        {(results.data?.results ?? []).map((row: KnowledgeSearchResult) => (
          <div key={row.chunk_id} className="rounded-md border bg-background p-3">
            <div className="flex flex-wrap items-center gap-2">
              <p className="font-medium">{row.title}</p>
              <Badge variant={row.safety === "auto" ? "default" : row.safety === "draft" ? "secondary" : "destructive"}>
                {SAFETY_LABELS[row.safety]}
              </Badge>
              <span className="text-xs text-muted-foreground">
                {row.chunk_id} · score {scoreLabel(row.score)} · fts {scoreLabel(row.fts_score)} · vector {scoreLabel(row.vector_score)}
              </span>
            </div>
            <p className="mt-1 line-clamp-3 text-sm text-muted-foreground">{row.content}</p>
          </div>
        ))}
        {!results.isFetching && results.data && results.data.results.length === 0 && (
          <p className="rounded-md border border-dashed py-6 text-center text-sm text-muted-foreground">Ничего не найдено</p>
        )}
      </div>
    </div>
  );
}

function RagDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-6xl">
        <DialogHeader>
          <DialogTitle>RAG-система</DialogTitle>
        </DialogHeader>
        <KnowledgeControl />
      </DialogContent>
    </Dialog>
  );
}

const SECTIONS: { kind: ScriptKind; label: string; hint: string; empty: string; add: string }[] = [
  {
    kind: "regulation",
    label: "Регламент",
    hint: "Библиотека инструкций для команды поддержки.",
    empty: "Инструкций пока нет",
    add: "Новая инструкция",
  },
  {
    kind: "script",
    label: "Скрипты",
    hint: "Заготовленные ответы — менеджер отправляет их из окна переписки.",
    empty: "Скриптов пока нет",
    add: "Новый скрипт",
  },
  {
    kind: "policy",
    label: "Инструкции ИИ",
    hint: "Правила поведения бота: что отвечать самому, чего не касаться, куда направлять. "
      + "В поиск не попадают — уходят в каждый запрос к модели целиком.",
    empty: "Инструкций для ИИ пока нет",
    add: "Новая инструкция ИИ",
  },
];

// Superuser create/edit dialog.
function ScriptEditor({ item, kind, onClose }: { item: Script | "new"; kind: ScriptKind; onClose: () => void }) {
  const qc = useQueryClient();
  const isNew = item === "new";
  const [title, setTitle] = useState(isNew ? "" : item.title);
  const [html, setHtml] = useState(isNew ? "" : item.content); // raw editor HTML
  const [imageMediaId, setImageMediaId] = useState<string | null>(isNew ? null : item.image_media_id);
  const [tournament, setTournament] = useState<Script["tournament"]>(isNew ? "all" : item.tournament);
  const [source, setSource] = useState<Script["source"]>(isNew ? "any" : item.source);
  const [topic, setTopic] = useState<Script["topic"]>(isNew ? "unknown" : item.topic);
  const [safety, setSafety] = useState<Script["safety"]>(isNew ? "auto" : item.safety);
  const isRegulation = kind === "regulation";

  // Load existing content into the editor with the marker replaced by an <img>.
  const initialHtml = isNew
    ? undefined
    : item.content.split(IMG_MARKER).join(item.image_media_id ? `<img src="${mediaUrl(item.image_media_id)}">` : "");

  const onImageUpload = () =>
    new Promise<string | null>((resolve) => {
      const input = document.createElement("input");
      input.type = "file";
      input.accept = "image/*";
      input.onchange = async () => {
        const file = input.files?.[0];
        if (!file) return resolve(null);
        try {
          const id = await uploadScriptImage(file);
          setImageMediaId(id);
          resolve(mediaUrl(id));
        } catch {
          toast.error("Не удалось загрузить картинку");
          resolve(null);
        }
      };
      input.click();
    });

  const save = useMutation({
    mutationFn: () => {
      const hasImg = /<img/i.test(html);
      const content = html.replace(/<img[^>]*>/gi, IMG_MARKER);
      const body = {
        title: title.trim(), content, image_media_id: hasImg ? imageMediaId : null,
        kind, tournament, source, topic, safety,
      };
      return isNew ? createScript(body) : updateScript(item.id, body);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["scripts"] });
      toast.success("Сохранено");
      onClose();
    },
    onError: () => toast.error("Не удалось сохранить"),
  });

  const hasText = html.replace(/<[^>]*>/g, "").trim() || /<img/i.test(html);
  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>
            {isNew
              ? isRegulation
                ? "Новая инструкция"
                : "Новый скрипт"
              : isRegulation
                ? "Редактирование инструкции"
                : "Редактирование скрипта"}
          </DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <Input placeholder="Название" value={title} onChange={(e) => setTitle(e.target.value)} />
          <div className="grid gap-2 sm:grid-cols-2">
            <select
              className="h-9 rounded-md border bg-background px-3 text-sm"
              value={tournament}
              onChange={(e) => setTournament(e.target.value as Script["tournament"])}
            >
              {Object.entries(TOURNAMENT_OPTIONS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
            <select
              className="h-9 rounded-md border bg-background px-3 text-sm"
              value={source}
              onChange={(e) => setSource(e.target.value as Script["source"])}
            >
              {Object.entries(SOURCE_OPTIONS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
            <select
              className="h-9 rounded-md border bg-background px-3 text-sm"
              value={topic}
              onChange={(e) => setTopic(e.target.value as Script["topic"])}
            >
              {Object.entries(TOPIC_OPTIONS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
            <select
              className="h-9 rounded-md border bg-background px-3 text-sm"
              value={safety}
              onChange={(e) => setSafety(e.target.value as Script["safety"])}
            >
              {Object.entries(SAFETY_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </div>
          <RichEditor
            html={initialHtml}
            onChange={setHtml}
            onImageUpload={onImageUpload}
            placeholder={
              isRegulation ? "Текст инструкции…" : "Текст скрипта… (картинку — кнопкой в панели)"
            }
            rows={6}
          />
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Отмена
          </Button>
          <Button onClick={() => save.mutate()} disabled={!title.trim() || !hasText || save.isPending}>
            {save.isPending ? <Loader2 className="animate-spin" /> : null} Сохранить
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Section({ kind, empty, canEdit }: { kind: ScriptKind; empty: string; canEdit: boolean }) {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["scripts", kind], queryFn: () => listScripts(kind) });
  const items = data?.scripts ?? [];

  const [viewing, setViewing] = useState<Script | null>(null);
  const [editing, setEditing] = useState<Script | "new" | null>(null);
  const [ragOpen, setRagOpen] = useState(false);

  const remove = useMutation({
    mutationFn: (id: number) => deleteScript(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["scripts"] });
      toast.success("Удалено");
      setViewing(null);
    },
  });

  return (
    <>
      {canEdit && (
        <div className="mb-3 flex justify-end gap-2">
          {kind === "regulation" && (
            <Button size="sm" variant="outline" onClick={() => setRagOpen(true)}>
              <Network /> RAG
            </Button>
          )}
          <Button size="sm" onClick={() => setEditing("new")}>
            <Plus /> {SECTIONS.find((s) => s.kind === kind)?.add}
          </Button>
        </div>
      )}

      {isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-16 w-full rounded-xl" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed py-16 text-center text-muted-foreground">
          {kind === "regulation" ? <BookText className="h-6 w-6 opacity-60" /> : <FileText className="h-6 w-6 opacity-60" />}
          <p className="text-sm">
            {empty}
            {canEdit ? " — создайте первую запись." : "."}
          </p>
        </div>
      ) : (
        <div className="grid gap-2 sm:grid-cols-2">
          {items.map((item) => (
            <Card
              key={item.id}
              className="cursor-pointer transition-colors hover:border-primary/40"
              onClick={() => setViewing(item)}
            >
              <CardContent className="p-4">
                <div className="flex items-center gap-2 font-medium">
                  {item.title}
                  {item.image_media_id && <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />}
                </div>
                <p className="mt-1 line-clamp-2 text-sm text-muted-foreground">{item.preview || "—"}</p>
                <p className="mt-2 text-xs text-muted-foreground">
                  {tournamentLabel(item.tournament as TournamentScope)} · {item.source === "any" ? "любой источник" : SOURCE_LABELS[item.source]} ·{" "}
                  {topicLabel(item.topic) || "любая тема"} · {SAFETY_LABELS[item.safety]}
                </p>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Dialog open={viewing !== null} onOpenChange={(v) => !v && setViewing(null)}>
        <DialogContent className="sm:max-w-lg">
          {viewing && (
            <>
              <DialogHeader>
                <DialogTitle>{viewing.title}</DialogTitle>
              </DialogHeader>
              <div className="max-h-[50vh] overflow-y-auto rounded-lg border bg-muted/30 p-3 text-sm">
                <ScriptContent script={viewing} />
              </div>
              <DialogFooter className="sm:justify-between">
                <div className="flex gap-2">
                  <Button variant="outline" size="sm" onClick={() => copyWithFormatting(viewing.content)}>
                    <Copy /> Копировать
                  </Button>
                  {canEdit && (
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-destructive"
                      onClick={() => remove.mutate(viewing.id)}
                      disabled={remove.isPending}
                    >
                      <Trash2 /> Удалить
                    </Button>
                  )}
                </div>
                {canEdit && (
                  <Button
                    size="sm"
                    onClick={() => {
                      setEditing(viewing);
                      setViewing(null);
                    }}
                  >
                    <Pencil /> Редактировать
                  </Button>
                )}
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>

      {editing !== null && <ScriptEditor item={editing} kind={kind} onClose={() => setEditing(null)} />}
      {kind === "regulation" && canEdit && <RagDialog open={ragOpen} onClose={() => setRagOpen(false)} />}
    </>
  );
}

export default function Regulations() {
  const { user } = useAuth();
  const canEdit = user?.role === "superuser";
  const [tab, setTab] = useState<ScriptKind>("regulation");
  const section = SECTIONS.find((s) => s.kind === tab)!;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Регламент</h1>
        <p className="text-sm text-muted-foreground">{section.hint}</p>
      </div>

      <Tabs value={tab} onValueChange={(v) => setTab(v as ScriptKind)}>
        <TabsList>
          {SECTIONS.map((s) => (
            <TabsTrigger key={s.kind} value={s.kind}>
              {s.label}
            </TabsTrigger>
          ))}
        </TabsList>
        {SECTIONS.map((s) => (
          <TabsContent key={s.kind} value={s.kind}>
            <Section kind={s.kind} empty={s.empty} canEdit={canEdit} />
          </TabsContent>
        ))}
      </Tabs>
    </div>
  );
}
