"""Запросы к Discord действительно уходят в локальный прокси.

Провайдер режет Discord по имени в TLS-приветствии, и весь контур ходит через
локальный SOCKS5, который это приветствие переупаковывает. Молчаливый откат на
прямое соединение выглядел бы как «всё настроено», а тикеты бы не создавались —
поэтому проверяем сам факт: куда пошло соединение и какое имя запрошено.

Поднимаем крошечный поддельный SOCKS5-сервер: он разбирает приветствие клиента,
запоминает запрошенный адрес и отвечает отказом. Дальше рукопожатие TLS, конечно,
не состоится — нам это и не нужно.
"""
import socket
import threading

import pytest

from app.channels.discord import DiscordClient, socks_opener


def test_without_a_proxy_nothing_changes():
    import urllib.request

    assert socks_opener("") is urllib.request.urlopen


class _FakeSocks:
    """SOCKS5-сервер ровно настолько, чтобы записать адрес и посчитать попытки."""

    def __init__(self) -> None:
        self.requested: tuple[str, int] | None = None
        self.attempts = 0
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:  # сервер закрыт — работа окончена
                return
            self.attempts += 1
            with conn:
                try:
                    greeting = conn.recv(64)  # версия + список методов
                    if not greeting or greeting[0] != 0x05:
                        continue
                    conn.sendall(b"\x05\x00")  # SOCKS5, без аутентификации
                    request = conn.recv(512)   # версия, команда, тип адреса, адрес
                    if len(request) < 5 or request[3] != 0x03:  # 0x03 — имя хоста
                        continue
                    length = request[4]
                    host = request[5:5 + length].decode()
                    port = int.from_bytes(request[5 + length:7 + length], "big")
                    self.requested = (host, port)
                    # Отвечаем отказом: дальше TLS нам не нужен, важен сам адрес.
                    conn.sendall(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
                except OSError:
                    continue

    def close(self) -> None:
        self._sock.close()


def test_request_goes_to_the_proxy_and_asks_for_discord():
    pytest.importorskip("socks", reason="PySocks ставится только там, где включён обход")

    proxy = _FakeSocks()
    client = DiscordClient("token", f"socks5h://127.0.0.1:{proxy.port}")
    try:
        with pytest.raises(Exception):  # прокси отвечает отказом — так и задумано
            client.create_message(123, "привет")
    finally:
        proxy.close()

    assert proxy.requested == ("discord.com", 443), (
        "запрос должен уйти в прокси с именем Discord: имя разбирает именно он, "
        "а при разрешении на нашей стороне обход не сработает"
    )


def test_a_broken_connection_is_retried():
    """Обход блокировки срабатывает не с первой попытки примерно раз из двадцати.

    Повтор безопасен: соединение ещё не установлено, ни одного байта запроса не
    ушло — дубля сообщения в переписке возникнуть не может. Без повтора менеджер
    видел «не удалось отправить ответ» на ровном месте.
    """
    pytest.importorskip("socks", reason="PySocks ставится только там, где включён обход")

    proxy = _FakeSocks()  # отказывает всем попыткам подряд
    client = DiscordClient("token", f"socks5h://127.0.0.1:{proxy.port}")
    try:
        with pytest.raises(Exception):
            client.create_message(123, "привет")
    finally:
        proxy.close()

    assert proxy.attempts == 3, "одной попытки мало, повторов должно быть три"
