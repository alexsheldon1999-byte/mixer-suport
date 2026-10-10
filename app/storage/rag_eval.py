from __future__ import annotations

import json
from typing import Any

from app.services.ai.retrieval import retrieval_query
from app.storage.db import Database, utc_now_iso


class RagEvalRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert_case(
        self, *, question: str, expected_title: str, expected_safety: str = "auto",
        tournament: str = "all", source: str = "any", topic: str = "unknown", note: str = "",
        kind: str = "",
    ) -> dict[str, Any]:
        # Пустой ожидаемый заголовок и есть негативный кейс: правильный ответ на
        # такой вопрос — пустая выдача.
        kind = kind or ("negative" if not expected_title else "positive")
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO rag_eval_cases
                    (question, expected_title, expected_safety, tournament, source, topic, note,
                     kind, created_at_utc, updated_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(question, tournament, source, topic) DO UPDATE SET
                    expected_title = excluded.expected_title,
                    expected_safety = excluded.expected_safety,
                    note = excluded.note,
                    kind = excluded.kind,
                    active = 1,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (question, expected_title, expected_safety, tournament, source, topic, note, kind, now, now),
            )
            row = conn.execute(
                """
                SELECT * FROM rag_eval_cases
                WHERE question = ? AND tournament = ? AND source = ? AND topic = ?
                """,
                (question, tournament, source, topic),
            ).fetchone()
            return dict(row)

    def list_cases(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        where = "WHERE active = 1" if active_only else ""
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM rag_eval_cases {where} ORDER BY tournament, topic, id"
            ).fetchall()
            return [dict(row) for row in rows]

    def latest_run(self) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            run = conn.execute("SELECT * FROM rag_eval_runs ORDER BY id DESC LIMIT 1").fetchone()
            if not run:
                return None
            results = conn.execute(
                """
                SELECT r.*, c.question, c.tournament, c.source, c.topic
                FROM rag_eval_results r
                JOIN rag_eval_cases c ON c.id = r.case_id
                WHERE r.run_id = ?
                ORDER BY r.id
                """,
                (run["id"],),
            ).fetchall()
            return {**dict(run), "results": [_result_dict(row) for row in results]}

    def run(self, knowledge, *, embedding_provider=None, limit: int = 5) -> dict[str, Any]:
        """Прогон контрольных вопросов.

        Меряется не только recall@k. Модель читает выдачу сверху, поэтому важно,
        на какой позиции оказался нужный документ: отсюда top-1 и MRR. И столь же
        важно, что ретривал возвращает на посторонний вопрос — для этого
        существуют негативные кейсы, где ожидаемая выдача пуста.
        """
        cases = self.list_cases(active_only=True)
        mode = "hybrid" if embedding_provider is not None else "fts"
        results = []
        passed = top1 = 0
        reciprocal = 0.0

        for case in cases:
            rows = knowledge.hybrid_search(
                # Тем же преобразованием, что и воркер: иначе прогон меряет
                # индекс, а не рабочий путь, и улучшения на уровне запроса
                # (контекст диалога, распознавание голого кода) ему не видны.
                retrieval_query([("user", case["question"])], case["question"]),
                embedding_provider,
                limit=limit,
                tournament=case["tournament"],
                source=case["source"],
                topic=case["topic"],
            )
            top = rows[0] if rows else None
            negative = not case["expected_title"]
            titles = [row.get("title") for row in rows]
            rank = titles.index(case["expected_title"]) + 1 if case["expected_title"] in titles else None
            safety_ok = any(
                row.get("title") == case["expected_title"] and row.get("safety") == case["expected_safety"]
                for row in rows
            )
            if negative:
                ok = not rows
            else:
                ok = rank is not None and safety_ok
                if rank == 1:
                    top1 += 1
                if rank:
                    reciprocal += 1.0 / rank
            passed += int(ok)
            results.append({
                "case": case,
                "passed": ok,
                "rank": rank,
                "expected_title": case["expected_title"],
                "expected_safety": case["expected_safety"],
                "top_title": top.get("title") if top else None,
                "top_safety": top.get("safety") if top else None,
                "retrieved": [_compact(row) for row in rows],
                "reason": "ok" if ok else _reason(case, top, rank is not None, safety_ok, negative),
            })

        positives = sum(1 for case in cases if case["expected_title"]) or 1
        now = utc_now_iso()
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO rag_eval_runs (at_utc, mode, total, passed, failed, top1, mrr)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (now, mode, len(cases), passed, len(cases) - passed, top1, round(reciprocal / positives, 4)),
            )
            run_id = int(cur.lastrowid)
            for result in results:
                conn.execute(
                    """
                    INSERT INTO rag_eval_results
                        (run_id, case_id, passed, expected_title, expected_safety, top_title,
                         top_safety, retrieved_json, reason, rank)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, result["case"]["id"], int(result["passed"]),
                        result["expected_title"], result["expected_safety"],
                        result["top_title"], result["top_safety"],
                        json.dumps(result["retrieved"], ensure_ascii=False),
                        result["reason"], result["rank"],
                    ),
                )
        return self.latest_run() or {"id": run_id, "at_utc": now, "mode": mode}


def _compact(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "chunk_id": row.get("chunk_id"),
        "title": row.get("title"),
        "safety": row.get("safety"),
        "score": row.get("score", row.get("fts_score", 0)),
        "fts_score": row.get("fts_score", 0),
        "vector_score": row.get("vector_score", 0),
    }


def _result_dict(row) -> dict[str, Any]:
    return {
        **dict(row),
        "passed": bool(row["passed"]),
        "retrieved": json.loads(row["retrieved_json"] or "[]"),
    }


def _reason(case: dict[str, Any], top: dict[str, Any] | None, title_ok: bool,
            safety_ok: bool, negative: bool = False) -> str:
    if negative:
        return "unexpected_results"  # на посторонний вопрос выдача обязана быть пустой
    if top is None:
        return "no_results"
    if not title_ok:
        return "expected_title_not_retrieved"
    if not safety_ok:
        return "expected_safety_mismatch"
    return "failed"
