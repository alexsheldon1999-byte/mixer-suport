"""Чтение решения по проверке — и защита от тех, что не отвечают вовсе.

Замер на боевых данных: выгрузка по 202 людям шла 168 секунд, из них 156 —
шесть проверок, которые молчат. Прокси обрывает запрос на сотне секунд, и
кнопка выгрузки отвечала ошибкой 524. Поэтому молчаливую проверку спрашивают
один раз за час, а не в каждом файле заново.
"""
import httpx
import pytest

from app.services.didit import DiditClient, DiditError

SESSION = "11111111-2222-3333-4444-555555555555"


def client_with(handler) -> DiditClient:
    client = DiditClient("test-key", "wf-1")
    client._client = httpx.Client(transport=httpx.MockTransport(handler))
    return client


def test_a_decision_is_read(client_with_ok=None):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"session_id": SESSION, "status": "Approved"})

    assert client_with(handler).decision(SESSION)["status"] == "Approved"
    assert calls == [f"/v3/session/{SESSION}/decision/"]


def test_a_missing_check_is_not_an_error():
    """404 — «такой проверки нет», и это обычный ответ, а не сбой."""
    assert client_with(lambda r: httpx.Response(404)).decision(SESSION) is None


def test_a_silent_check_is_asked_only_once():
    """Главное утверждение файла: молчун спрашивается один раз, а не в каждой
    выгрузке заново. Иначе шесть таких съедают весь запас времени прокси."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise httpx.ReadTimeout("не дождались", request=request)

    didit = client_with(handler)
    with pytest.raises(DiditError):
        didit.decision(SESSION)
    asked_once = len(calls)

    # Второй и третий раз наружу не ходим вовсе.
    for _ in range(2):
        with pytest.raises(DiditError):
            didit.decision(SESSION)
    assert len(calls) == asked_once, f"сходили наружу повторно: {calls}"


def test_a_silent_check_is_not_retried_within_one_call():
    """Повтор мёртвой сессии только удваивает ожидание: она не отвечает ни с
    первого раза, ни со второго."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise httpx.ReadTimeout("не дождались", request=request)

    with pytest.raises(DiditError):
        client_with(handler).decision(SESSION)
    assert len(calls) == 1, f"попыток было {len(calls)}"


def test_muting_one_check_does_not_silence_the_others():
    """Молчание запоминается по конкретной проверке, а не вообще."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if SESSION in request.url.path:
            raise httpx.ReadTimeout("не дождались", request=request)
        return httpx.Response(200, json={"status": "Approved"})

    didit = client_with(handler)
    with pytest.raises(DiditError):
        didit.decision(SESSION)
    assert didit.decision("good-session")["status"] == "Approved"
    with pytest.raises(DiditError):
        didit.decision(SESSION)      # этот по-прежнему молчит, но без похода
    assert sum(1 for p in seen if SESSION in p) == 1


def test_the_mute_expires():
    """Временный сбой сети должен зажить сам, без перезапуска панели."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadTimeout("не дождались", request=request)
        return httpx.Response(200, json={"status": "Approved"})

    didit = client_with(handler)
    with pytest.raises(DiditError):
        didit.decision(SESSION)
    # Срок молчания вышел — спрашиваем снова, и на этот раз платформа отвечает.
    didit._muted[SESSION] = 0.0
    assert didit.decision(SESSION)["status"] == "Approved"


def test_a_server_error_is_not_mistaken_for_silence():
    """HTTP 500 — это ответ, пусть и плохой: платформа жива и через минуту,
    возможно, ответит нормально. Запирать проверку на час за кратковременный
    сбой значит обнулить всю выгрузку, а не ускорить её."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(500)

    didit = client_with(handler)
    for _ in range(3):
        with pytest.raises(DiditError):
            didit.decision(SESSION)
    assert SESSION not in didit._muted
    assert len(calls) == 3, "после пятисотки спрашиваем снова"


def test_the_client_goes_through_the_egress_proxy_when_given_one():
    """Напрямую провайдер замораживает ответы длиннее ~16 КБ — решение по
    проверке обрывалось на середине. Через туннель приходит целиком.
    Проверяем, что настройка доезжает до транспорта, а не теряется по дороге."""
    pytest.importorskip("socksio")   # httpx[socks] из requirements.txt
    direct = DiditClient("k", "wf")
    proxied = DiditClient("k", "wf", proxy="socks5h://127.0.0.1:1081")
    assert not any(direct._client._mounts.values())
    assert any(proxied._client._mounts.values())
