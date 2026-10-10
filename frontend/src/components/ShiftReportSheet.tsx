import type { ShiftReport } from "@/lib/api";
import { formatDuration } from "@/lib/format";
import { REACTION_COLORS, TOPIC_COLORS } from "@/lib/shiftReport";
import { TOURNAMENTS, type TournamentId } from "@/lib/tournaments";

/** Печатный лист отчёта — то, что уходит в PDF.
 *
 *  Отдельная разметка, а не печать самого окна: диалог фиксирован, обрезан по
 *  высоте и живёт внутри трансформа, и на листе от него оставалась одна шапка.
 *  Здесь обычный поток, явные цвета (тёмная тема не должна залить лист) и
 *  никакой библиотеки графиков: в скрытом контейнере ей нечего измерять.
 */
export function ShiftReportSheet({ report, cmName, scopeLabel }: {
  report: ShiftReport;
  cmName?: string | null;
  // Контур, по которому собран лист. Пусто — оба.
  scopeLabel?: string | null;
}) {
  const period = `${new Date(report.opened_at_utc).toLocaleString("ru-RU", {
    day: "2-digit", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit",
  })} — ${new Date(report.closed_at_utc).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}`;

  const figures: [string, string | number][] = [
    ["KPI по SLA", report.kpi?.percent != null ? `${report.kpi.percent}%` : "—"],
    ["Взято в работу", report.claimed],
    ["Закрыто", report.closed],
    ["Первых ответов", report.answered],
    ["Средняя реакция", formatDuration(report.avg_reaction_seconds) || "—"],
    ["Худшая реакция", formatDuration(report.worst_reaction_seconds) || "—"],
    ["Длительность смены", formatDuration(report.duration_seconds) || "—"],
  ];

  const section = (
    title: string,
    rows: ShiftReport["by_source"],
    color: (row: ShiftReport["by_source"][number], i: number) => string,
  ) => {
    const total = rows.reduce((sum, r) => sum + r.count, 0);
    return (
      <section style={{ marginTop: 18, breakInside: "avoid" }}>
        <h2 style={{ fontSize: 12, textTransform: "uppercase", letterSpacing: "0.06em", color: "#666", margin: "0 0 8px" }}>
          {title}
        </h2>
        {total === 0 ? (
          <p style={{ margin: 0, fontSize: 13, color: "#666" }}>нет данных</p>
        ) : (
          rows.map((row, i) => (
            <div key={row.key} style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
              <span style={{ width: 190, fontSize: 13 }}>{row.label}</span>
              <span style={{ flex: 1, height: 10, background: "#eee", borderRadius: 999 }}>
                <span
                  style={{
                    display: "block", height: "100%", borderRadius: 999,
                    width: `${(row.count / total) * 100}%`, background: color(row, i),
                  }}
                />
              </span>
              <span style={{ width: 70, textAlign: "right", fontSize: 13, fontVariantNumeric: "tabular-nums" }}>
                {row.count} · {Math.round((row.count / total) * 100)}%
              </span>
            </div>
          ))
        )}
      </section>
    );
  };

  return (
    <div style={{ color: "#111", background: "#fff", fontSize: 14, lineHeight: 1.45 }}>
      <h1 style={{ fontSize: 20, margin: 0 }}>
        Отчёт по смене{cmName ? ` — ${cmName}` : ""}{scopeLabel ? ` · ${scopeLabel}` : ""}
      </h1>
      <p style={{ margin: "4px 0 0", color: "#666", fontSize: 13 }}>{period}</p>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 10, marginTop: 18 }}>
        {figures.map(([label, value]) => (
          <div key={label} style={{ border: "1px solid #e5e5e5", borderRadius: 8, padding: "8px 10px" }}>
            <div style={{ fontSize: 11, color: "#666" }}>{label}</div>
            <div style={{ fontSize: 18, fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>{value}</div>
          </div>
        ))}
      </div>

      {report.kpi && report.kpi.failures.length > 0 && (
        <section style={{ marginTop: 18 }}>
          <h2 style={{ fontSize: 12, textTransform: "uppercase", letterSpacing: "0.06em", color: "#666", margin: "0 0 8px" }}>
            Вне SLA: {report.kpi.failures.length} из {report.kpi.total}
          </h2>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
            <thead>
              <tr style={{ textAlign: "left", color: "#666" }}>
                <th style={{ padding: "4px 0", fontWeight: 500 }}>Код</th>
                <th style={{ padding: "4px 0", fontWeight: 500 }}>Контур</th>
                <th style={{ padding: "4px 0", fontWeight: 500 }}>Первая реакция</th>
                <th style={{ padding: "4px 0", fontWeight: 500 }}>Решение</th>
              </tr>
            </thead>
            <tbody>
              {report.kpi.failures.map((fail) => (
                <tr key={fail.ticket_id} style={{ borderTop: "1px solid #eee" }}>
                  <td style={{ padding: "5px 0", fontVariantNumeric: "tabular-nums" }}>
                    {fail.ticket_code || `#${fail.ticket_id}`}
                  </td>
                  <td style={{ padding: "5px 0", color: "#666" }}>
                    {fail.tournament ? TOURNAMENTS[fail.tournament as TournamentId] ?? fail.tournament : "—"}
                  </td>
                  <td style={{ padding: "5px 0", color: fail.first_response_ok ? "#111" : "#dc2626" }}>
                    {formatDuration(fail.reaction_seconds)}
                  </td>
                  <td style={{ padding: "5px 0", color: fail.resolution_ok ? "#111" : "#dc2626" }}>
                    {fail.resolution_seconds != null ? formatDuration(fail.resolution_seconds) : "не отправлено"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {section("Время реакции", report.by_reaction, (row) => REACTION_COLORS[row.key] || "#64748b")}
      {section("Темы обращений", report.by_topic, (_, i) => TOPIC_COLORS[i % TOPIC_COLORS.length])}
      {section("Источники", report.by_source, () => "#4f7cff")}

      <section style={{ marginTop: 18 }}>
        <h2 style={{ fontSize: 12, textTransform: "uppercase", letterSpacing: "0.06em", color: "#666", margin: "0 0 8px" }}>
          Передаётся смещику: {report.open_tails.length}
        </h2>
        {report.open_tails.length === 0 ? (
          <p style={{ margin: 0, fontSize: 13, color: "#666" }}>незакрытых обращений нет</p>
        ) : (
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
            <thead>
              <tr style={{ textAlign: "left", color: "#666" }}>
                <th style={{ padding: "4px 0", fontWeight: 500 }}>Код</th>
                <th style={{ padding: "4px 0", fontWeight: 500 }}>Контур</th>
                <th style={{ padding: "4px 0", fontWeight: 500 }}>Пользователь</th>
                <th style={{ padding: "4px 0", fontWeight: 500 }}>Последняя активность</th>
              </tr>
            </thead>
            <tbody>
              {report.open_tails.map((tail) => (
                <tr key={tail.id} style={{ borderTop: "1px solid #eee" }}>
                  <td style={{ padding: "5px 0", fontVariantNumeric: "tabular-nums" }}>
                    {tail.ticket_code || `#${tail.id}`}
                  </td>
                  <td style={{ padding: "5px 0" }}>{tail.display_name || "—"}</td>
                  <td style={{ padding: "5px 0", color: "#666" }}>
                    {new Date(tail.last_activity_at_utc).toLocaleString("ru-RU", {
                      day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
                    })}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
