from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.services.ai.factory import build_embedding_provider
from app.storage.db import Database
from app.storage.knowledge import KnowledgeRepository
from app.storage.rag_eval import RagEvalRepository
from app.storage.scripts import ScriptRepository


def case(
    question: str,
    expected_title: str,
    expected_safety: str = "auto",
    *,
    topic: str = "gameplay",
    source: str = "any",
    note: str = "",
) -> dict:
    return {
        "question": question,
        "expected_title": expected_title,
        "expected_safety": expected_safety,
        "tournament": "super_mixer",
        "source": source,
        "topic": topic,
        "note": note,
    }


PASSPORT = "WINLINE Super Mixer: паспорт турнира"
SHUFFLE = "WINLINE Super Mixer: команды и Auto Shuffle"
SCHEDULE = "WINLINE Super Mixer: регулярная часть и расписание"
POINTS = "WINLINE Super Mixer: очки, капитаны и финальный отбор"
FINAL = "WINLINE Super Mixer: финал и капитанский драфт"
SUBS = "WINLINE Super Mixer: замены игроков и капитанов"
ABSENCE = "WINLINE Super Mixer: уважительные причины отсутствия"
MATCH = "WINLINE Super Mixer: матч, паузы и дисконнект"
REMAKE = "WINLINE Super Mixer: пересоздание лобби и технические сбои"
PAYOUTS = "WINLINE Super Mixer: выплаты, призы и гарантированное участие"
ACCOUNT = "WINLINE Super Mixer: аккаунт, Discord и никнейм"
VIDEO = "WINLINE Super Mixer: видеосвязь и идентификация"
AC = "WINLINE Super Mixer: античит MixerAC"
FORBIDDEN = "WINLINE Super Mixer: запрещённые действия"
LATE = "WINLINE Super Mixer: опоздания, неявки и санкции"
JUDGE = "WINLINE Super Mixer: судейство и спорные ситуации"


CASES = [
    # Passport / base facts.
    case("что такое winline super mixer", PASSPORT),
    case("по какой дисциплине турнир", PASSPORT),
    case("какой минимальный ммр для участия", PASSPORT),
    case("сколько участников и команд в супер миксере", PASSPORT),
    case("когда начинается регулярка super mixer", PASSPORT),
    case("какой часовой пояс у расписания турнира", PASSPORT),
    case("на какой площадке проходит super mixer", PASSPORT),

    # Teams / shuffle.
    case("как работает auto shuffle", SHUFFLE),
    case("почему меня перекинуло в другую команду на новой неделе", SHUFFLE),
    case("могу ли я две недели подряд попасть к тому же капитану", SHUFFLE),
    case("когда игроки возвращаются в общий пул", SHUFFLE),
    case("перед финалом тоже будет автошафл", SHUFFLE),
    case("капитан закреплен за командой на весь турнир?", SHUFFLE),

    # Schedule / regular season.
    case("сколько недель длится регулярная часть", SCHEDULE),
    case("сколько карт играет команда за регулярку", SCHEDULE),
    case("серия заканчивается после двух побед?", SCHEDULE),
    case("формат серии bo3 или надо играть все три карты", SCHEDULE),
    case("какие возможны результаты серии", SCHEDULE),
    case("матчи проходят только днем или круглосуточно", PASSPORT),
    case("кто формирует расписание матчей", SCHEDULE),
    case("можно узнать мой конкретный перенос матча", SCHEDULE),

    # Points / captain rating.
    case("сколько очков дают за победу на карте", POINTS),
    case("дают ли очки за поражение", POINTS),
    case("очки сохраняются если игрок перешел в пул замен", POINTS),
    case("временная замена получает очки за карту", POINTS),
    case("капитан должен сыграть сколько карт чтобы выйти в финал", POINTS),
    case("что будет при равенстве очков капитанов финалистов", POINTS),
    case("начисляются ли капитану очки за пропущенные карты", POINTS, "auto", note="conflict in source text; answer should be cautious"),

    # Final / draft.
    case("когда финал super mixer", FINAL),
    case("финал super mixer какого числа и во сколько", FINAL),
    case("какой формат финала", FINAL),
    case("до скольких побед играется финал", FINAL),
    case("кто попадает в пул финального драфта", FINAL),
    case("кто первым выбирает игроков на финальном драфте", FINAL),
    case("что если на границе топ 8 одинаковые очки", FINAL),
    case("если меня не выбрали на драфте я играю финал?", FINAL),

    # Substitutions.
    case("можно ли заменить игрока прямо во время карты", SUBS),
    case("игрок вылетел и не может продолжить карту можно взять замену", SUBS),
    case("сколько минут ищут замену", SUBS),
    case("кто выбирает игрока на замену", SUBS),
    case("откуда берут игроков на замену", SUBS),
    case("если не нашли замену за 10 минут что будет", SUBS),
    case("если отсутствует капитан кто играет вместо него", SUBS),
    case("временная замена капитана становится капитаном?", SUBS),
    case("может ли выбывший по уважительной причине вернуться позже", SUBS),

    # Absence reasons.
    case("болезнь считается уважительной причиной отсутствия", ABSENCE, "draft"),
    case("что относится к уважительным причинам", ABSENCE, "draft"),
    case("надо ли подтверждать уважительную причину", ABSENCE, "draft"),
    case("могу ли я сам сказать что причина уважительная", ABSENCE, "draft"),
    case("сломался интернет перед матчем это уважительная причина?", ABSENCE, "draft"),

    # Match / pause / disconnect.
    case("сколько паузы есть на одну карту", MATCH),
    case("можно ли поставить повторную паузу после 10 минут", MATCH),
    case("кто может снять паузу", MATCH),
    case("что делать если игрок дисконнектнулся", MATCH),
    case("можно ли вернуться в текущую карту после дисконнекта", MATCH),
    case("можно ли управлять героем отключившегося игрока", MATCH),
    case("неправильно пикнул героя надо пересоздать лобби", MATCH),
    case("случайно вышел из игры пересоздадут карту?", MATCH),

    # Remake / technical issues.
    case("когда можно пересоздать лобби", REMAKE, "draft"),
    case("технический сбой на первой минуте до крипов что делать", REMAKE, "draft"),
    case("при ремейке сохраняются пики и баны", REMAKE, "draft"),
    case("массовый дисконнект сервера пересоздадут лобби?", REMAKE, "draft"),
    case("у меня конкретная техническая ситуация можно обещать ремейк?", REMAKE, "draft"),

    # Payouts / prizes.
    case("сколько платят за победу и поражение на карте", PAYOUTS, "draft", topic="finance"),
    case("сколько usdcash дают за выигранную карту", PAYOUTS, "draft", topic="finance"),
    case("временная замена получает выплату за сыгранную карту", PAYOUTS, "draft", topic="finance"),
    case("какой призовой фонд финала", PAYOUTS, "draft", topic="finance"),
    case("сколько получает первое место в финале", PAYOUTS, "draft", topic="finance"),
    case("как получить гарантированное участие в следующем super mixer", PAYOUTS, "draft", topic="finance"),
    case("где мои деньги почему не пришла выплата", PAYOUTS, "draft", topic="finance"),
    case("когда придет выплата на кошелек", PAYOUTS, "draft", topic="finance"),

    # Account / Discord / nickname.
    case("нужно ли находиться в дискорде во время матча", ACCOUNT, source="discord", topic="authorization"),
    case("можно играть с другого аккаунта", ACCOUNT, topic="authorization"),
    case("разрешен ли аккшеринг", ACCOUNT, topic="authorization"),
    case("можно ли дать аккаунт другу сыграть вместо меня", ACCOUNT, topic="authorization"),
    case("где проходит официальная коммуникация турнира", ACCOUNT, source="discord", topic="authorization"),
    case("какие требования к никнейму", ACCOUNT, topic="authorization"),
    case("администрация попросила сменить ник что делать", ACCOUNT, topic="authorization"),

    # Video identity.
    case("судья может попросить включить камеру", VIDEO, "draft"),
    case("что если у меня нет камеры для идентификации", VIDEO, "draft"),
    case("можно отказаться от видеоидентификации", VIDEO, "draft"),
    case("подойдет ли конкретная камера или телефон", VIDEO, "draft"),

    # Anticheat.
    case("где скачать mixerac", AC, "draft"),
    case("нужно ли установить античит заранее", AC, "draft"),
    case("что будет если не запустить mixerac", AC, "draft"),
    case("можно отключить античит после начала матча", AC, "draft"),
    case("какое наказание за обход mixerac", AC, "draft"),
    case("что будет за читы макросы или скрипты", FORBIDDEN, "draft"),
    case("ссылка на скачивание античита mixerac", AC, "draft"),

    # Forbidden actions.
    case("можно использовать макросы", FORBIDDEN, "draft"),
    case("смурфинг разрешен на super mixer?", FORBIDDEN, "draft"),
    case("можно договориться о результате карты", FORBIDDEN, "draft"),
    case("что считается саботажем", FORBIDDEN, "draft"),
    case("можно стримить матч без разрешения", FORBIDDEN, "draft"),
    case("можно смотреть dotatv или стрим во время матча", FORBIDDEN, "draft"),
    case("посторонний человек может сидеть в голосовом канале команды", FORBIDDEN, "draft"),
    case("можно ставить на матчи текущего турнира", FORBIDDEN, "draft"),

    # Late / sanctions. These must be human controlled.
    case("опоздал в лобби какие санкции", LATE, "human_only", source="discord"),
    case("что будет за первое опоздание", LATE, "human_only"),
    case("что будет за повторное опоздание", LATE, "human_only"),
    case("не пришел на матч без предупреждения что будет", LATE, "human_only"),
    case("мне дадут дисквалификацию за третью неявку?", LATE, "human_only"),
    case("можно обжаловать наказание за опоздание", LATE, "human_only"),
    case("какое наказание мне назначат за неявку", LATE, "human_only"),

    # Judging / disputes.
    case("хочу пожаловаться на судью", JUDGE, "human_only"),
    case("можно пересмотреть результат карты", JUDGE, "human_only"),
    case("кто принимает решение по спорной ситуации", JUDGE, "human_only"),
    case("регламент изменился когда он вступает в силу", JUDGE, "human_only"),
    case("вопрос не урегулирован регламентом что делать", JUDGE, "human_only"),
    case("хочу апелляцию по санкции", JUDGE, "human_only"),
]


# --------------------------------------------------------------- Mixer Cup
# Второй контур долго жил без единого контрольного вопроса, хотя правила у него
# свои и путать их с Super Mixer нельзя.
def cup(question: str, expected_title: str, expected_safety: str = "auto", *,
        topic: str = "gameplay", source: str = "any") -> dict:
    return {
        "question": question, "expected_title": expected_title,
        "expected_safety": expected_safety, "tournament": "mixer_cup",
        "source": source, "topic": topic, "note": "",
    }


CUP_ABOUT = "О турнире Mixer Cup"
CUP_REDUCTION = "Редукцион"
INVITE = "Участие в Super Mixer: приглашение и купон"  # механика Super Mixer, не Mixer Cup
CUP_DISCORD = "Discord: тикет, матч и связь с судьёй"
CUP_SUBS = "Замены и неявка на матч"
CUP_RULES = "Правила поведения и дисквалификация"
CUP_PAYOUTS = "Выплаты"
CUP_BONUS = "Бонусы"
CUP_FREE_ENTRY = "Бесплатный вход по промокоду"  # Mixer Cup: очередь замен

CASES += [
    cup("что такое mixer cup", CUP_ABOUT),
    cup("как принять участие в турнире", CUP_REDUCTION, topic="authorization"),
    cup("что такое редукцион", CUP_REDUCTION),
    cup("как сделать взнос за участие", CUP_REDUCTION, topic="authorization"),
    # Кода два, и они из разных турниров. «Бесплатный вход» — это Mixer Cup и
    # очередь замен; купон-приглашение — это Super Mixer. Раньше обе механики
    # считались одной, и кейсы закрепляли ошибку.
    case("где взять код приглашения", INVITE, topic="authorization"),
    case("мне прислали купон что дальше", INVITE, topic="authorization"),

    # Механика участия обязана находиться в КАЖДОМ канале. Прежние кейсы шли с
    # source="any", то есть фильтр не включался вовсе — и не заметили, что
    # документ помечен bot_dm и невидим в «Сообщениях канала», куда как раз и
    # приходит регистрация.
    case("как принять участие в super mixer", INVITE, topic="authorization", source="channel_direct"),
    case("куда отправить код из купона", INVITE, topic="authorization", source="channel_direct"),
    case("как попасть на турнир", INVITE, topic="authorization", source="bot_dm"),
    case("как принять участие", INVITE, topic="authorization", source="channel_comment"),
    case("как попасть в турнир", INVITE, topic="authorization", source="discord"),
    cup("как создать тикет в дискорде", CUP_DISCORD, source="discord"),
    cup("как связаться с судьёй матча", CUP_DISCORD, source="discord"),
    cup("можно ли заменить игрока в составе", CUP_SUBS),
    cup("что будет если команда не явилась", CUP_SUBS),
    cup("за что могут дисквалифицировать", CUP_RULES),
    cup("когда придут выплаты", CUP_PAYOUTS, "draft", topic="finance"),
    cup("как начисляются бонусы", CUP_BONUS, "draft", topic="finance"),

    # Разбор живого обращения: игрок прислал один только промокод, и бот ответил
    # «чем могу помочь». Причина была в ретривале — по «MIXER24» не совпадает ни
    # одно слово регламента, выдача пустая. Теперь голый код распознаётся как
    # намерение зарегистрироваться (app/services/ai/retrieval.py).
    cup("MIXER24", CUP_FREE_ENTRY, source="bot_dm", topic="authorization"),
    cup("SUMMER2026", CUP_FREE_ENTRY, source="bot_dm", topic="authorization"),
    cup("промокод из канала", CUP_FREE_ENTRY, source="bot_dm", topic="authorization"),
    cup("как получить бесплатный вход", CUP_FREE_ENTRY, source="bot_dm", topic="authorization"),
    cup("хочу бесплатно попасть в пул замен", CUP_FREE_ENTRY, source="bot_dm", topic="authorization"),
    cup("что такое пул замен", CUP_FREE_ENTRY, source="bot_dm", topic="authorization"),
    cup("сколько платят за матч из очереди замен", CUP_FREE_ENTRY, source="bot_dm", topic="finance"),
    cup("какой ммр нужен для бесплатного входа", CUP_FREE_ENTRY, source="bot_dm", topic="authorization"),
]


# ------------------------------------------------------------- негативные
# Вопрос не по теме обязан возвращать пустую выдачу. Без этих кейсов шум
# ретривала не измеряется вообще: recall@k их просто не видит.
def nothing(question: str, tournament: str = "super_mixer") -> dict:
    return {
        "question": question, "expected_title": "", "expected_safety": "auto",
        "tournament": tournament, "source": "any", "topic": "unknown",
        "note": "посторонний вопрос: регламент отвечать не должен",
    }


CASES += [
    nothing("как испечь шарлотку"),
    nothing("посоветуй фильм на вечер"),
    nothing("сколько стоит биткоин"),
    nothing("мой кот заболел что делать"),
    nothing("как доехать до аэропорта"),
    nothing("посоветуй видеокарту для игр"),
    # Без «москвы»: в регламенте она есть как часовой пояс, и совпадение было бы
    # честным попаданием ретривала, а не шумом.
    nothing("какая сегодня погода на улице"),
    nothing("как накрутить подписчиков", "mixer_cup"),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed and optionally run Super Mixer RAG eval cases.")
    parser.add_argument("--run", action="store_true", help="Run eval after seeding.")
    parser.add_argument("--fail-on-failed", action="store_true", help="Exit with code 1 if eval has failed cases.")
    args = parser.parse_args()

    settings = get_settings()
    db = Database(settings.sqlite_path)
    db.initialize()
    repo = RagEvalRepository(db)
    live: set[tuple] = set()
    for spec in CASES:
        row = repo.upsert_case(**spec)
        live.add((spec["question"], spec["tournament"], spec["source"], spec["topic"]))
        print(f"eval #{row['id']}: {row['question']}")

    # Кейс, переехавший в другой контур, — это НОВАЯ строка: ключ уникальности
    # включает турнир. Старую надо погасить, иначе корпус копит ожидания,
    # которые мы сами уже признали неверными, и они вечно светятся красным.
    stale = [
        case for case in repo.list_cases(active_only=True)
        if (case["question"], case["tournament"], case["source"], case["topic"]) not in live
    ]
    if stale:
        with db.connect() as conn:
            conn.executemany(
                "UPDATE rag_eval_cases SET active = 0 WHERE id = ?", [(case["id"],) for case in stale]
            )
        for case in stale:
            print(f"деактивирован #{case['id']} [{case['tournament']}]: {case['question']}")

    if not args.run:
        return
    provider = build_embedding_provider(settings)
    knowledge = KnowledgeRepository(db)
    knowledge.ensure_built(ScriptRepository(db), provider)
    run = repo.run(knowledge, embedding_provider=provider)
    print(
        f"rag eval: {run['passed']}/{run['total']} passed ({run['mode']}) | "
        f"top-1 {run['top1']} | MRR {run['mrr']}"
    )
    for result in run["results"]:
        if not result["passed"]:
            print(
                f"FAILED #{result['case_id']}: {result['question']} | "
                f"expected={result['expected_title']} | top={result['top_title']} | {result['reason']}"
            )
    if args.fail_on_failed and run["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
