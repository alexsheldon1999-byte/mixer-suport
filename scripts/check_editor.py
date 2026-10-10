"""Проверяет форматирование в редакторе ответа: стиль применяется только к
выделению, а не ко всему тексту.

    python scripts/check_editor.py

Нужны запущенные backend (:8000) и Vite (:5173). Падает с AssertionError, если
кнопка форматирования снова начнёт захватывать весь текст.
"""
from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173"
SUPERUSER = ("admin", "admin12345")

# Выделяет символы [start, end) по всему тексту редактора, как это делает мышь.
SELECT = """(args) => {
    const ed = document.querySelector(".rich-editor");
    const walker = document.createTreeWalker(ed, NodeFilter.SHOW_TEXT);
    const nodes = []; let n; while ((n = walker.nextNode())) nodes.push(n);
    let start = null, end = null, offset = 0;
    for (const node of nodes) {
        if (!start && offset + node.length >= args[0]) start = [node, args[0] - offset];
        if (!end && offset + node.length >= args[1]) end = [node, args[1] - offset];
        offset += node.length;
    }
    const range = document.createRange();
    range.setStart(...start); range.setEnd(...end);
    const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range);
}"""


def main() -> int:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(f"{BASE}/login")
        page.fill("#username", SUPERUSER[0])
        page.fill("#password", SUPERUSER[1])
        page.get_by_role("button", name="Войти").click()
        page.wait_for_timeout(1200)

        def fresh_editor(text: str = "один два три"):
            page.goto(f"{BASE}/scripts")
            page.wait_for_timeout(900)
            page.get_by_role("button", name="Новый скрипт").click()
            editor = page.locator(".rich-editor")
            editor.click()
            page.keyboard.type(text)
            return editor

        editor = fresh_editor()
        page.evaluate(SELECT, [5, 8])
        page.get_by_title("Цитата").click()
        assert editor.inner_html() == "один <blockquote>два</blockquote> три", editor.inner_html()

        page.get_by_title("Цитата").click()  # повторный клик снимает цитату
        assert editor.inner_html() == "один два три", editor.inner_html()

        editor = fresh_editor()
        page.evaluate(SELECT, [0, 4])
        page.get_by_title("Жирный").click()
        page.evaluate(SELECT, [9, 12])
        page.get_by_title("Курсив").click()
        html = editor.inner_html()
        assert html == "<b>один</b> два <i>три</i>", html

        browser.close()
    print("editor formatting OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
