import { useMemo, useState } from "react";
import { motion } from "framer-motion";
import Layout from "../components/Layout";
import CountUp from "../components/CountUp";
import { broadcast } from "../lib/api";

interface Row {
  username: string;
  first_name: string;
  last_name: string;
  chat_id: number | string;
  direct_messages_topic_id: number | string;
  status: string;
  reason: string;
}

interface Report {
  requested: number;
  resolved: number;
  success: Row[];
  failed: Row[];
  dry_run: boolean;
}

function buildReport(data: any): Report {
  const byTopic = new Map<string, any>();
  for (const item of data.lookup.found) byTopic.set(`${item.chat_id}:${item.direct_messages_topic_id}`, item);

  const success: Row[] = [];
  const failed: Row[] = [];
  const sentTopics = new Set<string>();

  for (const r of data.results || []) {
    const key = `${r.chat_id}:${r.direct_messages_topic_id}`;
    sentTopics.add(key);
    const meta = byTopic.get(key) || {};
    const row: Row = {
      username: r.username || meta.username || "",
      first_name: meta.first_name || "",
      last_name: meta.last_name || "",
      chat_id: r.chat_id,
      direct_messages_topic_id: r.direct_messages_topic_id,
      status: r.status,
      reason: r.error || r.status,
    };
    (r.status === "sent" || r.status === "dry_run" ? success : failed).push(row);
  }

  if (!(data.results || []).length) {
    for (const item of data.lookup.found) {
      success.push({
        username: item.username || "",
        first_name: item.first_name || "",
        last_name: item.last_name || "",
        chat_id: item.chat_id,
        direct_messages_topic_id: item.direct_messages_topic_id,
        status: data.dry_run ? "dry_run" : "resolved",
        reason: data.dry_run ? "ready" : "resolved",
      });
    }
  } else {
    for (const item of data.lookup.found) {
      if (!sentTopics.has(`${item.chat_id}:${item.direct_messages_topic_id}`))
        failed.push({
          username: item.username || "",
          first_name: "",
          last_name: "",
          chat_id: item.chat_id,
          direct_messages_topic_id: item.direct_messages_topic_id,
          status: "not_sent",
          reason: "no send result",
        });
    }
  }
  for (const u of data.lookup.missing)
    failed.push({ username: u, first_name: "", last_name: "", chat_id: "", direct_messages_topic_id: "", status: "missing", reason: "not found" });
  for (const item of data.lookup.ambiguous || [])
    failed.push({ username: item.username, first_name: "", last_name: "", chat_id: "", direct_messages_topic_id: "", status: "ambiguous", reason: "multiple topics" });

  return {
    requested: data.lookup.requested_usernames.length,
    resolved: data.lookup.found.length,
    success,
    failed,
    dry_run: data.dry_run,
  };
}

function Stat({ value, label, tone = "text-ink" }: { value: number; label: string; tone?: string }) {
  return (
    <div className="rounded-card border border-line-soft bg-bg/40 p-3.5">
      <CountUp value={value} className={`tnum block text-[22px] font-semibold leading-none ${tone}`} />
      <span className="mt-1.5 block text-2xs text-muted">{label}</span>
    </div>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="mb-4">
      <div className="mb-1.5 flex items-baseline justify-between">
        <label className="text-[13px] font-medium text-muted">{label}</label>
        {hint && <span className="text-2xs text-faint">{hint}</span>}
      </div>
      {children}
    </div>
  );
}

export default function Broadcast() {
  const [usernames, setUsernames] = useState("");
  const [message, setMessage] = useState("");
  const [delay, setDelay] = useState("2");
  const [chat, setChat] = useState("");
  const [status, setStatus] = useState("Ожидание");
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<Report | null>(null);
  const [tab, setTab] = useState<"success" | "failed">("success");
  const [rawError, setRawError] = useState("");

  const count = usernames.split(/[\n,;]+/).map((v) => v.trim()).filter(Boolean).length;
  const list = report ? (tab === "success" ? report.success : report.failed) : [];
  const pct = useMemo(() => {
    if (!report) return { ok: 0, fail: 0 };
    const total = Math.max(report.requested, 1);
    const ok = Math.round((report.success.length / total) * 100);
    return { ok, fail: Math.max(0, 100 - ok) };
  }, [report]);

  function parsedUsernames() {
    return usernames.split(/[\n,;]+/).map((v) => v.trim()).filter(Boolean);
  }

  async function submit(dryRun: boolean) {
    setBusy(true);
    setRawError("");
    setStatus(dryRun ? "Проверка…" : "Отправка…");
    try {
      const data = await broadcast({
        text: message,
        usernames: parsedUsernames(),
        direct_chat_id: chat.trim() ? Number(chat) : null,
        dry_run: dryRun,
        delay_seconds: Number(delay || 0),
      });
      const r = buildReport(data);
      setReport(r);
      setTab(r.success.length ? "success" : "failed");
      setStatus(dryRun ? `Найдено ${data.lookup.found.length}, нет ${data.lookup.missing.length}` : `Отправлено ${data.sent}, ошибок ${data.failed}`);
    } catch (e: any) {
      setRawError(e?.message || String(e));
      setStatus("Ошибка");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Layout>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[26px] font-semibold tracking-tight">Прямая рассылка</h1>
          <p className="mt-1 text-[13px] text-muted">Личные сообщения по списку @username</p>
        </div>
        <span className="chip border-brand/25 bg-brand/10 text-brand">production contour</span>
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,400px)_minmax(0,1fr)]">
        {/* Form */}
        <section className="surface p-5">
          <Field label="Получатели" hint={count ? `${count} в списке` : "по одному в строке"}>
            <textarea
              className="field h-auto min-h-[104px] resize-y py-2.5 font-mono text-[13px]"
              spellCheck={false}
              placeholder={"@username\nanother_username"}
              value={usernames}
              onChange={(e) => setUsernames(e.target.value)}
            />
          </Field>
          <Field label="Текст сообщения" hint={`${message.length} симв.`}>
            <textarea
              className="field h-auto min-h-[128px] resize-y py-2.5 leading-relaxed"
              placeholder="Что отправляем пользователям…"
              value={message}
              onChange={(e) => setMessage(e.target.value)}
            />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Интервал, сек">
              <input className="field tnum" type="number" min={0} max={60} step={0.5} value={delay} onChange={(e) => setDelay(e.target.value)} />
            </Field>
            <Field label="Direct chat id">
              <input className="field tnum" placeholder="-207…" value={chat} onChange={(e) => setChat(e.target.value)} />
            </Field>
          </div>
          <div className="mt-1 grid grid-cols-2 gap-2.5">
            <motion.button className="btn-ghost" whileTap={{ scale: 0.98 }} onClick={() => submit(true)} disabled={busy || !count}>
              Проверить
            </motion.button>
            <motion.button
              className="btn-solid"
              whileTap={{ scale: 0.98 }}
              disabled={busy || !count}
              onClick={() => confirm("Отправить реальные сообщения в Telegram?") && submit(false)}
            >
              Отправить
            </motion.button>
          </div>
        </section>

        {/* Report */}
        <section className="surface flex flex-col overflow-hidden">
          <div className="flex items-center justify-between border-b border-line-soft px-5 py-3.5">
            <strong className="text-sm">Получатели</strong>
            <span className="flex items-center gap-2 text-[13px] text-muted">
              <span className={`h-1.5 w-1.5 rounded-full ${busy ? "bg-amber" : report ? "bg-success" : "bg-faint"}`} />
              {status}
            </span>
          </div>

          <div className="max-h-[660px] overflow-auto p-5">
            {rawError ? (
              <div className="rounded-card border border-coral/25 bg-coral/5 p-4 text-[13px] text-coral">{rawError}</div>
            ) : !report ? (
              <div className="flex flex-col items-center gap-2 py-16 text-center text-muted">
                <div className="grid h-11 w-11 place-items-center rounded-full border border-line bg-surface-2 text-faint">↗</div>
                Запустите «Проверить» перед отправкой
              </div>
            ) : (
              <>
                <div className="mb-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                  <Stat value={report.requested} label="в списке" />
                  <Stat value={report.resolved} label="найдены topic id" tone="text-azure" />
                  <Stat value={report.success.length} label={report.dry_run ? "готовы" : "успешно"} tone="text-brand" />
                  <Stat value={report.failed.length} label="неуспешно" tone="text-coral" />
                </div>

                <div className="mb-4 rounded-card border border-line-soft bg-bg/40 p-4">
                  <div className="flex h-2.5 overflow-hidden rounded-full bg-surface-3">
                    <motion.div className="bg-brand" initial={{ width: 0 }} animate={{ width: `${pct.ok}%` }} transition={{ duration: 0.6, ease: [0.2, 0.6, 0.2, 1] }} />
                    <motion.div className="bg-coral" initial={{ width: 0 }} animate={{ width: `${pct.fail}%` }} transition={{ duration: 0.6, ease: [0.2, 0.6, 0.2, 1] }} />
                  </div>
                  <div className="mt-3 flex gap-5 text-2xs text-muted">
                    <span className="flex items-center gap-1.5">
                      <span className="h-2 w-2 rounded-full bg-brand" />
                      <strong className="tnum text-sm text-ink">{pct.ok}%</strong> {report.dry_run ? "готовы" : "успешно"}
                    </span>
                    <span className="flex items-center gap-1.5">
                      <span className="h-2 w-2 rounded-full bg-coral" />
                      <strong className="tnum text-sm text-ink">{pct.fail}%</strong> неуспешно
                    </span>
                  </div>
                </div>

                <div className="mb-3 inline-flex rounded-ctl border border-line-soft bg-bg/40 p-1">
                  {(["success", "failed"] as const).map((k) => (
                    <button
                      key={k}
                      onClick={() => setTab(k)}
                      className={
                        "rounded-[7px] px-3 py-1.5 text-[13px] font-medium transition-colors " +
                        (tab === k ? "bg-surface-3 text-ink shadow-sm" : "text-muted hover:text-ink")
                      }
                    >
                      {k === "success" ? `Успешные · ${report.success.length}` : `Неуспешные · ${report.failed.length}`}
                    </button>
                  ))}
                </div>

                <div className="overflow-x-auto rounded-card border border-line-soft">
                  <table className="w-full border-collapse text-[13px]">
                    <thead>
                      <tr className="bg-surface-2/50 text-left text-2xs text-faint">
                        <th className="px-3 py-2.5 font-semibold">Username</th>
                        <th className="px-3 py-2.5 font-semibold">Имя</th>
                        <th className="px-3 py-2.5 font-semibold">Chat</th>
                        <th className="px-3 py-2.5 font-semibold">Topic</th>
                        <th className="px-3 py-2.5 font-semibold">Статус</th>
                      </tr>
                    </thead>
                    <tbody>
                      {list.length ? (
                        list.map((r, i) => (
                          <tr key={i} className="border-t border-line-soft align-top">
                            <td className="px-3 py-2.5">
                              <span className="inline-block rounded-full bg-brand/10 px-2 py-0.5 font-mono text-brand">@{r.username}</span>
                            </td>
                            <td className="px-3 py-2.5 text-ink/90">{[r.first_name, r.last_name].filter(Boolean).join(" ")}</td>
                            <td className="tnum px-3 py-2.5 text-muted">{r.chat_id || ""}</td>
                            <td className="tnum px-3 py-2.5 text-muted">{r.direct_messages_topic_id || ""}</td>
                            <td className="px-3 py-2.5 text-muted">{r.reason || r.status}</td>
                          </tr>
                        ))
                      ) : (
                        <tr>
                          <td colSpan={5} className="px-3 py-6 text-center text-muted">
                            Пусто
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        </section>
      </div>
    </Layout>
  );
}
