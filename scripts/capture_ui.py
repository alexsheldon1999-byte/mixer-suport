"""Снимает поэлементные скриншоты интерфейса для пользовательской инструкции.

    python scripts/capture_ui.py

Нужны запущенные backend (:8000) и Vite (:5173). Кладёт кропы в docs/images/ui/.
Если элемента нет в текущих данных — печатает предупреждение и идёт дальше.
"""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173"
OUT = Path(__file__).resolve().parents[1] / "docs" / "images" / "ui"
SUPERUSER = ("admin", "admin12345")
CM = ("anna", "cm12345")


def crop(page, locator, name: str, pad: int = 10) -> bool:
    """Скриншот одного элемента с полями вокруг."""
    try:
        if locator.count() == 0:
            print(f"  ! пропущено (нет элемента): {name}")
            return False
        locator.first.scroll_into_view_if_needed(timeout=4000)
        page.wait_for_timeout(250)
        box = locator.first.bounding_box()
        if not box or box["width"] < 2 or box["height"] < 2:
            print(f"  ! пропущено (нет размеров): {name}")
            return False
        vw, vh = page.viewport_size["width"], page.viewport_size["height"]
        clip = {
            "x": max(box["x"] - pad, 0),
            "y": max(box["y"] - pad, 0),
            "width": min(box["width"] + pad * 2, vw - max(box["x"] - pad, 0)),
            "height": min(box["height"] + pad * 2, vh - max(box["y"] - pad, 0)),
        }
        OUT.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT / f"{name}.png"), clip=clip)
        print(f"  + {name}.png")
        return True
    except Exception as exc:
        print(f"  ! ошибка {name}: {exc}")
        return False


def login(page, username: str, password: str) -> None:
    page.goto(f"{BASE}/login")
    page.wait_for_selector("#username")
    page.fill("#username", username)
    page.fill("#password", password)
    page.click("button[type=submit]")
    page.wait_for_url(lambda url: "/login" not in url, timeout=15000)
    page.wait_for_timeout(1500)


def capture_login(page) -> None:
    print("вход")
    page.goto(f"{BASE}/login")
    page.wait_for_selector("#username")
    page.wait_for_timeout(600)
    crop(page, page.locator("form"), "login-form", pad=16)
    crop(page, page.locator("#username").locator(".."), "login-username")
    crop(page, page.locator("#password").locator(".."), "login-password")
    crop(page, page.locator("button[type=submit]"), "login-submit")

    # реальная ошибка входа
    page.fill("#username", "anna")
    page.fill("#password", "неверный-пароль")
    page.click("button[type=submit]")
    page.wait_for_timeout(1200)
    crop(page, page.locator("form p.text-destructive"), "login-error")


def capture_shell(page, role: str) -> None:
    crop(page, page.locator("header"), f"shell-header-{role}", pad=0)
    crop(page, page.locator("header nav"), f"nav-{role}")
    if role == "cm":
        crop(page, page.locator("header button").first, "theme-toggle")
        page.locator("header button").first.click()  # тёмная тема
        page.wait_for_timeout(900)
        page.screenshot(path=str(OUT / "dashboard-dark.png"))
        print("  + dashboard-dark.png")
        page.locator("header button").first.click()
        page.wait_for_timeout(900)
        crop(page, page.locator("header button").last, "user-menu-button")
        page.locator("header button").last.click()
        page.wait_for_timeout(500)
        crop(page, page.locator("[role=menu]"), "user-menu-open")
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)


def capture_cm(page) -> None:
    print("менеджер")
    login(page, *CM)
    capture_shell(page, "cm")

    # KPI
    kpi = page.locator("main .grid > .grid").first
    crop(page, kpi, "cm-kpi-grid")
    crop(page, kpi.locator("> *").first, "cm-kpi-card")

    # заявки на регистрацию
    reg = page.locator("main .lg\\:col-span-3 > div").first
    crop(page, reg, "registrations-card")
    row = reg.locator("div.rounded-lg.border").first
    crop(page, row, "registration-row")
    crop(page, row.locator("button").first.locator(".."), "registration-buttons")

    # переключатели списка
    crop(page, page.get_by_role("tab", name="Свободные").locator(".."), "cm-scope-tabs")
    crop(page, page.get_by_role("button", name="Telegram").locator(".."), "cm-source-filter")

    # строка тикета
    tickets = page.locator("main button.rounded-xl")
    crop(page, tickets.first, "ticket-row")
    page.wait_for_timeout(300)

    # страница «Тикеты»
    page.goto(f"{BASE}/tickets")
    page.wait_for_timeout(1500)
    crop(page, page.locator("[role=tablist]").first, "tickets-tabs")
    crop(page, page.locator("main"), "tickets-page", pad=0)

    # диалог свободного тикета (есть кнопка «Взять в работу»)
    page.locator("main button.rounded-xl").first.click()
    page.wait_for_timeout(2000)
    dialog = page.locator("[role=dialog]")
    crop(page, dialog, "dialog-full", pad=0)
    crop(page, dialog.locator("> div").first, "dialog-header")
    crop(page, dialog.locator(".overflow-y-auto").first, "dialog-messages")
    for sel, name in (
        (".justify-center > div", "bubble-system"),
        (".justify-start > div", "bubble-in"),
        (".justify-end > div", "bubble-out"),
    ):
        crop(page, dialog.locator(sel).first, name)
    crop(page, dialog.locator(".border-t").first, "dialog-composer", pad=6)
    crop(page, dialog.locator("textarea"), "dialog-textarea")
    crop(page, dialog.get_by_role("button", name="Взять в работу"), "dialog-btn-claim")
    crop(page, dialog.get_by_role("button", name="Закрыть тикет"), "dialog-btn-close")
    crop(page, dialog.locator('button[title="Прикрепить файл"]'), "dialog-btn-attach")
    crop(page, dialog.get_by_role("button", name="Отправить"), "dialog-btn-send")

    # меню категорий на кнопке «Закрыть тикет» (Escape закрывает меню, не тикет)
    dialog.get_by_role("button", name="Закрыть тикет").click()
    page.wait_for_timeout(500)
    crop(page, page.locator("[role=menu]"), "close-category-menu")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)

    # блок «Прошлые обращения» — раскрываем, если он есть у этого пользователя
    hist = dialog.locator("button", has_text="Прошлые обращения")
    if hist.count():
        hist.first.click()
        page.wait_for_timeout(500)
        crop(page, hist.first.locator(".."), "ticket-history", pad=0)

    page.keyboard.press("Escape")
    page.wait_for_timeout(600)

    # диалог своего тикета — там есть ответы менеджера (правые «пузыри»)
    page.get_by_role("tab", name="Мои").click()
    page.wait_for_timeout(1200)
    page.locator("main button.rounded-xl").first.click()
    page.wait_for_timeout(2000)
    dialog = page.locator("[role=dialog]")
    crop(page, dialog.locator(".justify-end > div").first, "bubble-out")
    crop(page, dialog, "dialog-mine", pad=0)
    page.keyboard.press("Escape")
    page.wait_for_timeout(600)

    capture_media(page)

    # История (вкладка есть у обеих ролей)
    page.goto(f"{BASE}/history")
    page.wait_for_timeout(1600)
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / "history-page.png"))
    print("  + history-page.png")
    crop(page, page.locator("main .rounded-xl.border").first, "history-filters", pad=0)


def capture_media(page) -> None:
    """Виды вложений — ищем тикет, где есть медиа всех типов."""
    print("вложения")
    rows = page.locator("main button.rounded-xl")
    for i in range(rows.count()):
        rows.nth(i).click()
        page.wait_for_timeout(1800)
        dialog = page.locator("[role=dialog]")
        media = {
            "media-photo": dialog.locator('img[alt="Фото"]'),
            "media-sticker": dialog.locator('img[alt="Стикер"], .justify-start video.max-h-40'),
            "media-gif": dialog.locator("video.max-h-64"),
            "media-video-note": dialog.locator("button.rounded-full").filter(has=page.locator("video")),
            "media-voice": dialog.locator("div.w-64").filter(has=page.locator("audio")),
        }
        found = 0
        for name, locator in media.items():
            if locator.count():
                # снимаем сам «пузырь» вокруг вложения — так виднее контекст
                crop(page, locator.first, name, pad=6)
                found += 1
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        if found >= 4:
            return
    print("  ! тикет со всеми типами вложений не найден")


def capture_superuser(page, ctx) -> None:
    print("супервайзер")
    ctx.clear_cookies()
    login(page, *SUPERUSER)
    capture_shell(page, "superuser")

    crop(page, page.locator("main .grid").first, "su-kpi-grid")
    crop(page, page.locator("main .rounded-xl.border").last, "su-tickets-card", pad=0)

    # менеджеры
    page.goto(f"{BASE}/cms")
    page.wait_for_timeout(1500)
    crop(page, page.locator("main > div").first, "cms-header")
    crop(page, page.get_by_role("button", name="Новый менеджер"), "cms-btn-new")
    row = page.locator("main .rounded-xl.border").first
    crop(page, row, "cms-row")
    crop(page, row.locator(".sm\\:flex").first, "cms-row-metrics")
    crop(page, row.get_by_role("button").last, "cms-btn-toggle")

    page.get_by_role("button", name="Новый менеджер").click()
    page.wait_for_timeout(800)
    page.fill("#dn", "Пётр Смирнов")
    page.fill("#un", "petr")
    page.fill("#pw", "vremenny-parol-123")
    page.wait_for_timeout(300)
    crop(page, page.locator("[role=dialog]"), "cms-dialog-new", pad=0)
    page.keyboard.press("Escape")
    page.wait_for_timeout(600)

    # карточка менеджера
    page.locator('a[href^="/cms/"]').first.click()
    page.wait_for_timeout(2200)
    crop(page, page.get_by_role("link", name="К менеджерам"), "cmdetail-back")
    crop(page, page.locator("main .grid").first, "cmdetail-metrics")

    # карточка графика = та, внутри которой есть сам recharts (у KPI-плитки тоже
    # есть текст «время реакции», поэтому фильтруем по содержимому)
    chart_card = page.locator("main .rounded-xl.border").filter(has=page.locator(".recharts-wrapper")).first
    crop(page, chart_card, "chart-card", pad=0)
    crop(page, page.get_by_role("tab", name="День").locator(".."), "chart-range-tabs")
    for label, name in (("День", "chart-day"), ("Неделя", "chart-week"), ("Месяц", "chart-month")):
        page.get_by_role("tab", name=label).first.click()
        page.wait_for_timeout(1600)
        crop(page, chart_card.locator(".recharts-wrapper").first, name)

    closed_card = page.locator("main .rounded-xl.border").filter(has_text="Закрытые тикеты").first
    crop(page, closed_card, "closed-card", pad=0)
    crop(page, page.get_by_role("tab", name="Сегодня").locator(".."), "closed-range-tabs")
    page.get_by_role("tab", name="Последняя неделя").click()
    page.wait_for_timeout(1400)
    crop(page, closed_card.locator("button.rounded-xl").first, "closed-row")

    # диалог только для чтения + время реакции в шапке
    closed_card.locator("button.rounded-xl").first.click()
    page.wait_for_timeout(1800)
    crop(page, page.locator("[role=dialog]"), "dialog-readonly", pad=0)
    crop(page, page.locator("[role=dialog] > div").first, "dialog-reaction")
    page.keyboard.press("Escape")


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 940}, device_scale_factor=2)
        page = ctx.new_page()
        capture_login(page)
        capture_cm(page)
        capture_superuser(page, ctx)
        browser.close()
    print(f"\nГотово: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
