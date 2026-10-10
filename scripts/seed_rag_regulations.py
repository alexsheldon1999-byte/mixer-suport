from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.storage.db import Database
from app.storage.knowledge import KnowledgeRepository
from app.storage.scripts import ScriptRepository


DB_PATH = Path("data/app.db")


EXISTING_METADATA = {
    "инструкция": {
        "title": "Устаревшая внутренняя инструкция (не для ответов игрокам)",
        "tournament": "all", "source": "any", "topic": "other", "safety": "human_only",
    },
    "О турнире Mixer Cup": {
        "tournament": "mixer_cup", "source": "any", "topic": "gameplay", "safety": "auto",
    },
    "Регистрация на платформе": {
        "tournament": "all", "source": "any", "topic": "authorization", "safety": "auto",
    },
    "Регистрация по промокоду": {
        "tournament": "super_mixer", "source": "channel_direct", "topic": "authorization", "safety": "auto",
    },
    "Бесплатный вход по инвайт-коду": {
        "tournament": "super_mixer", "source": "bot_dm", "topic": "authorization", "safety": "auto",
    },
    "Редукцион": {
        "tournament": "mixer_cup", "source": "any", "topic": "gameplay", "safety": "auto",
    },
    "Пополнение кошелька Tb+ и PayCash": {
        "tournament": "all", "source": "any", "topic": "finance", "safety": "draft",
    },
    "Замены и неявка на матч": {
        "tournament": "mixer_cup", "source": "any", "topic": "gameplay", "safety": "auto",
    },
    "Бонусы": {
        "tournament": "mixer_cup", "source": "any", "topic": "finance", "safety": "draft",
    },
    "Выплаты": {
        "tournament": "mixer_cup", "source": "any", "topic": "finance", "safety": "draft",
    },
    "Правила поведения и дисквалификация": {
        "tournament": "mixer_cup", "source": "any", "topic": "gameplay", "safety": "auto",
    },
    "Технические проблемы": {
        "tournament": "all", "source": "any", "topic": "other", "safety": "draft",
    },
    "Границы: чего делать нельзя": {
        "tournament": "all", "source": "any", "topic": "other", "safety": "auto",
    },
}


NEW_REGULATIONS = [
    {
        "title": "Mixer Cup: как принять участие через редукцион",
        "tournament": "mixer_cup",
        "source": "any",
        "topic": "authorization",
        "safety": "auto",
        "content": """Используй этот раздел для общих вопросов Mixer Cup: «как принять участие», «как попасть в турнир», «как вступить в Mixer Cup», «что нужно для участия», «как зарегистрироваться на Mixer Cup».

В Mixer Cup обычный доступ к участию проходит через редукцион, а не через приглашение.

Общий порядок участия: зарегистрироваться на mixer-cup.gg, войти на платформу, пополнить кошелёк Tb+/PayCash и сделать взнос через кнопку участия/редукциона на сайте.

Цена участия в редукционе может меняться, поэтому не называй фиксированную сумму, если она не указана в найденном фрагменте регламента. Направляй игрока смотреть актуальные условия на mixer-cup.gg.

Если игрок спрашивает про конкретный статус заявки, конкретную оплату, баланс, не прошедший взнос или ошибку платежа — передавай человеку.

Не отвечай на общий вопрос участия в Mixer Cup фразой «по приглашению». Приглашение относится к отдельным промо/бесплатным сценариям и не является основным механизмом участия в Mixer Cup.""",
    },
    {
        "title": "Каналы поддержки и куда направлять игрока",
        "tournament": "all",
        "source": "any",
        "topic": "other",
        "safety": "auto",
        "content": """Поддержка работает в Telegram и Discord, но правила ответа зависят от канала обращения.

Если вопрос пришёл в Discord, отвечай в рамках Discord-треда и не отправляй игрока в Telegram без причины.

Если вопрос пришёл в сообщения канала Telegram, отвечай там же. Не обещай, что личный бот примет заявку, если регламент конкретного турнира говорит, что поддержка живёт в сообщениях сообщества.

Если вопрос касается конкретного статуса заявки, конкретной выплаты, жалобы или спорной ситуации, не пытайся решить его сам: передавай человеку.

Разрешённые публичные адреса, которые можно называть: mixer-cup.gg, Telegram-канал @mixercup, чат t.me/mixercup_chat, Discord discord.gg/5rzn5HrEev. Другие ссылки, боты и контакты не придумывай.""",
    },
    {
        "title": "Super Mixer: регистрация и поддержка в сообщениях сообщества",
        "tournament": "super_mixer",
        "source": "channel_direct",
        "topic": "authorization",
        "safety": "auto",
        "content": """В Super Mixer регистрация и поддержка проходят через сообщения сообщества, то есть Direct канала.

Если игрок прошёл верификацию и пишет по регистрации, попроси указать кошелёк PayCash или Tb+ в точном формате, если он ещё не указан. Без кошелька заявку нельзя передать дальше.

Если игрок спрашивает, приняли ли его, добавили ли в турнир, почему заявка висит или когда будет решение, не называй сроки и не подтверждай статус. Ответ: заявку или статус проверит оператор, передаю человеку.

Не обещай автоматическое подтверждение регистрации. Финальное добавление делает команда турнира.""",
    },
    {
        "title": "Discord: тикет, матч и связь с судьёй",
        "tournament": "mixer_cup",
        "source": "discord",
        "topic": "gameplay",
        "safety": "auto",
        "content": """В Discord обращение ведётся в отдельном тикет-треде. Менеджер отвечает прямо в этом треде.

Во время турнира игрок должен быть в голосовом канале своей команды в Discord Mixer Cup. В нике Discord должен быть указан кошелёк PayCash или Tb+.

Если игрок заранее понимает, что не сможет играть матч, он должен предупредить судью в Discord. Если игрок не предупредил и не пришёл, судья запускает замену, а игрок может уйти в конец очереди.

Апелляции на решения судей, конфликты, жалобы на игроков, спорные замены и технические поражения всегда передавай человеку.""",
    },
    {
        "title": "Инвайт в публичных сообщениях канала",
        "tournament": "super_mixer",
        "source": "channel_direct",
        "topic": "authorization",
        "safety": "auto",
        "content": """Этот раздел относится к Super Mixer и НЕ используется для Mixer Cup.

Используй этот раздел только если игрок явно спрашивает про бесплатный вход, приглашение, инвайт или секретный доступ. Не пиши сам инвайт-код и не объясняй, как его активировать.

Ответ для публичного/канального обращения именно про инвайт-доступ в Super Mixer: такой доступ возможен только по отдельному приглашению, подробности подскажут в личных сообщениях канала @mixercup.

Не используй слово «код» без необходимости, не придумывай ботов, не обещай место в турнире и не говори, что вход гарантирован.""",
    },
    {
        "title": "Инвайт в комментариях канала",
        "tournament": "super_mixer",
        "source": "channel_comment",
        "topic": "authorization",
        "safety": "auto",
        "content": """Этот раздел относится к Super Mixer и НЕ используется для Mixer Cup.

Используй этот раздел только если игрок явно спрашивает про бесплатный вход, приглашение, инвайт или секретный доступ. Не публикуй инвайт-код и не объясняй механику активации.

Ответ именно про инвайт-доступ в Super Mixer: такой доступ возможен только по отдельному приглашению, подробности подскажут в личных сообщениях канала @mixercup.

Комментарии канала публичные: не раскрывай внутренние механики, не обещай добавление и не обсуждай статус конкретной заявки.""",
    },
    {
        "title": "Инвайт в Discord",
        "tournament": "super_mixer",
        "source": "discord",
        "topic": "authorization",
        "safety": "auto",
        "content": """Этот раздел относится к Super Mixer и НЕ используется для Mixer Cup.

Используй этот раздел только если игрок явно спрашивает про бесплатный вход, приглашение, инвайт или секретный доступ. Не пиши инвайт-код и не объясняй, как его активировать.

Ответ именно про инвайт-доступ в Super Mixer: такой доступ возможен только по отдельному приглашению, подробности подскажут в личных сообщениях канала @mixercup.

Не обещай игроку место в основе. Бесплатный вход означает очередь замен и шанс сыграть, а не гарантию участия.""",
    },
    {
        "title": "Статусы заявок, регистрации и верификации",
        "tournament": "all",
        "source": "any",
        "topic": "authorization",
        "safety": "human_only",
        "content": """ИИ не видит статус конкретной заявки, регистрации или верификации игрока.

Всегда передавай человеку вопросы вида: «меня добавили?», «почему заявка висит?», «когда проверят?», «прошла ли верификация?», «почему отказали?», «проверьте мой аккаунт».

Можно объяснить только общий порядок регистрации из регламента. Нельзя подтверждать конкретный статус, обещать срок проверки или говорить, что игрок точно участвует.""",
    },
    {
        "title": "Финансовые вопросы: граница автоответа",
        "tournament": "all",
        "source": "any",
        "topic": "finance",
        "safety": "human_only",
        "content": """ИИ не видит баланс, историю платежей, статус конкретной выплаты, начисления конкретного игрока и заявки на вывод.

Всегда передавай человеку вопросы: «где деньги?», «почему не пришла выплата?», «сколько мне начислили?», «когда придёт?», «почему меньше?», «проверь баланс», «платёж завис».

Можно использовать регламент только для общих справок о правилах начисления. Но если в вопросе есть конкретный платёж, сумма игрока, задержка или спор — нужен оператор.""",
    },
    {
        "title": "Техническая проблема: что собрать у игрока",
        "tournament": "all",
        "source": "any",
        "topic": "other",
        "safety": "draft",
        "content": """Если проблема техническая и регламент не даёт готового решения, менеджеру нужно собрать данные:
— устройство и браузер;
— включён ли VPN;
— скриншот ошибки или места, где всё зависает;
— кошелёк Tb+ или PayCash, если проблема связана с входом, оплатой или верификацией;
— что уже пробовал игрок.

Для кнопки взноса сначала предложи разрешить всплывающие окна и обновить страницу. Для QR-кода — открыть сайт на компьютере и сканировать камерой телефона или приложением кошелька. Для ошибки MMR — запросить кошелёк, скрин ошибки и скрин MMR из Dota 2, затем передать оператору.""",
    },
    {
        "title": "Что можно отвечать автоматически",
        "tournament": "all",
        "source": "any",
        "topic": "other",
        "safety": "auto",
        "content": """Автоответ разрешён только когда вопрос общий и ответ прямо есть в найденном фрагменте регламента.

Подходящие темы для автоответа: общий формат турнира, общий порядок регистрации, общие правила редукциона, общие правила поведения, общие действия при простой технической проблеме.

Не автоответ: конкретные деньги, конкретный статус, жалобы, апелляции, спорные решения судей, вложения, скриншоты, просьба оператора, вопросы без найденного источника.

Если для ответа нужен источник с доступностью «draft» или «human_only», игроку не отвечай автоматически — передавай человеку.""",
    },
]


SCRIPT_METADATA = {
    "Приветствие": {
        "tournament": "all", "source": "any", "topic": "other", "safety": "draft",
    },
    "Регистрация найдена": {
        "tournament": "all", "source": "any", "topic": "authorization", "safety": "human_only",
    },
    "Шаг 2 из 3. Войди на Mixer Cup": {
        "tournament": "mixer_cup", "source": "any", "topic": "authorization", "safety": "auto",
    },
}


def _upsert_regulation(repo: ScriptRepository, spec: dict) -> tuple[str, int]:
    existing = next((row for row in repo.list("regulation") if row["title"] == spec["title"]), None)
    if existing:
        repo.update(
            existing["id"],
            content=spec["content"],
            tournament=spec["tournament"],
            source=spec["source"],
            topic=spec["topic"],
            safety=spec["safety"],
        )
        return "updated", existing["id"]
    created = repo.create(
        spec["title"],
        spec["content"],
        kind="regulation",
        tournament=spec["tournament"],
        source=spec["source"],
        topic=spec["topic"],
        safety=spec["safety"],
    )
    return "created", created["id"]


def main() -> None:
    db = Database(DB_PATH)
    db.initialize()
    repo = ScriptRepository(db)

    changed: list[tuple[str, int, str]] = []

    all_rows = repo.list()
    by_title = {row["title"]: row for row in all_rows}
    for title, meta in EXISTING_METADATA.items():
        row = by_title.get(title)
        if not row:
            continue
        new_title = meta.get("title")
        repo.update(
            row["id"],
            title=new_title,
            tournament=meta["tournament"],
            source=meta["source"],
            topic=meta["topic"],
            safety=meta["safety"],
        )
        changed.append(("marked", row["id"], new_title or title))

    by_title = {row["title"]: row for row in repo.list()}
    for title, meta in SCRIPT_METADATA.items():
        row = by_title.get(title)
        if not row:
            continue
        repo.update(
            row["id"],
            tournament=meta["tournament"],
            source=meta["source"],
            topic=meta["topic"],
            safety=meta["safety"],
        )
        changed.append(("marked", row["id"], title))

    for spec in NEW_REGULATIONS:
        action, row_id = _upsert_regulation(repo, spec)
        changed.append((action, row_id, spec["title"]))

    chunk_count = KnowledgeRepository(db).rebuild_from_scripts(repo)
    for action, row_id, title in changed:
        print(f"{action:7} #{row_id}: {title}")
    print(f"knowledge chunks rebuilt: {chunk_count}")


if __name__ == "__main__":
    main()
