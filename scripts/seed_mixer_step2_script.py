from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.core.config import get_settings
from app.services.richtext import SCRIPT_IMAGE_MARKER, sanitize_telegram_html
from app.storage.db import Database, utc_now_iso
from app.storage.media import MediaStore


def _font(name: str, size: int) -> ImageFont.ImageFont:
    path = Path("C:/Windows/Fonts") / name
    return ImageFont.truetype(str(path), size) if path.exists() else ImageFont.load_default()


def build_image(path: Path) -> None:
    width, height = 900, 1500
    img = Image.new("RGB", (width, height), "#f4f7f8")
    d = ImageDraw.Draw(img)

    bold = _font("arialbd.ttf", 38)
    text = _font("arial.ttf", 24)
    small = _font("arial.ttf", 20)
    semi = _font("arialbd.ttf", 22)

    teal = "#00e0d4"
    dark = "#10232b"
    green = "#58d779"
    white = "#ffffff"
    black = "#111111"
    muted = "#65727a"

    phone_x, phone_y, phone_w, phone_h = 210, 20, 520, 1460
    d.rounded_rectangle((phone_x, phone_y, phone_x + phone_w, phone_y + phone_h), radius=34, fill=white)

    x, y = phone_x + 28, phone_y + 22
    d.rounded_rectangle((x, y, x + 464, y + 330), radius=22, fill=dark)
    d.text((x + 34, y + 22), "PARI", fill=white, font=bold)
    d.text((x + 152, y + 28), "MIXER CUP", fill=teal, font=semi)
    d.ellipse((x + 410, y + 22, x + 440, y + 52), fill="#2b6770")
    d.rectangle((x + 26, y + 92, x + 438, y + 185), fill="#1d3943")
    d.text((x + 44, y + 122), "PARI MIXER CUP", fill=white, font=bold)
    d.rounded_rectangle((x + 42, y + 225, x + 424, y + 292), radius=28, fill=teal)
    d.text((x + 160, y + 244), "УЧАСТВОВАТЬ", fill=black, font=semi)

    cy = y + 345
    d.rounded_rectangle((x, cy, x + 464, cy + 285), radius=24, fill=white, outline="#d6dce0", width=2)
    d.text((x + 26, cy + 24), "ВХОД ЧЕРЕЗ\nПРИЛОЖЕНИЕ", fill=black, font=bold, spacing=2)
    d.text((x + 26, cy + 105), "Для быстрой авторизации выбери приложение", fill=muted, font=small)
    for i, label in enumerate(("tb+", "Paycash")):
        yy = cy + 142 + i * 70
        d.rounded_rectangle((x + 26, yy, x + 438, yy + 52), radius=18, fill="#fbfbfb", outline="#e5e8eb")
        d.ellipse((x + 48, yy + 10, x + 80, yy + 42), fill="#101820" if label == "tb+" else "#d4a12b")
        d.text((x + 98, yy + 14), label, fill=black, font=semi)
        d.text((x + 405, yy + 14), ">", fill=black, font=semi)

    wy = cy + 302
    d.rounded_rectangle((x, wy, x + 464, wy + 260), radius=22, fill="#253238")
    d.text((x + 28, wy + 25), "Авторизация\nна https://mixer-cup.gg", fill=white, font=bold, spacing=2)
    d.text((x + 28, wy + 112), "Подтверди действие в приложении\nкошелька и вернись в браузер.", fill="#d7dde0", font=text, spacing=4)
    d.rounded_rectangle((x + 48, wy + 198, x + 416, wy + 242), radius=18, fill=green)
    d.text((x + 178, wy + 209), "Подтвердить", fill=black, font=semi)

    py = wy + 278
    d.rounded_rectangle((x, py, x + 464, py + 335), radius=22, fill=white, outline="#e5e8eb")
    d.ellipse((x + 184, py + 28, x + 280, py + 124), fill="#e8ebf1")
    d.ellipse((x + 218, py + 50, x + 246, py + 78), fill="#aeb5c1")
    d.pieslice((x + 196, py + 72, x + 268, py + 138), 200, -20, fill="#aeb5c1")
    d.text((x + 180, py + 138), "НИКНЕЙМ", fill=black, font=bold)
    for i, label in enumerate(("Мой профиль", "История транзакций", "Выйти из аккаунта")):
        yy = py + 195 + i * 58
        d.rounded_rectangle((x + 28, yy, x + 436, yy + 42), radius=16, fill="#f5f6fa")
        d.text((x + 82, yy + 10), label, fill=black, font=semi if i == 2 else text)

    for n, yy in [(1, y + 28), (2, y + 238), (3, cy + 30), (4, wy + 35), (5, py + 44)]:
        bx = 70
        d.ellipse((bx, yy, bx + 54, yy + 54), fill=teal)
        d.text((bx + 19, yy + 12), str(n), fill=black, font=semi)

    img.save(path)


def main() -> None:
    settings = get_settings()
    db = Database(settings.sqlite_path)
    db.initialize()
    MediaStore(settings.media_dir)

    media_id = "mixer_cup_login_step2"
    image_path = settings.media_dir / f"{media_id}.png"
    build_image(image_path)

    before = """<b>Шаг 2 из 3. Войди на Mixer Cup</b>
Теперь нужно авторизоваться на сайте Mixer Cup через созданный кошелёк.

1. Открой сайт <a href="https://mixer-cup.gg/">mixer-cup.gg</a>
2. Нажми <b>«Участвовать в турнире»</b> или иконку профиля в верхней части сайта.
3. Для авторизации выбери приложение, в котором создал кошелёк: <b>Tb+ или PayCash</b>.
4. На телефоне автоматически откроется приложение кошелька. Подтверди авторизацию на сайте Mixer Cup."""

    after = """<b>После подтверждения самостоятельно вернись в браузер.</b> Если всё прошло успешно, в верхней части сайта появится иконка твоего профиля.

Когда войдёшь, вернись в чат и напиши:
<blockquote>Я авторизовался</blockquote>
Если приложение не открылось или вход не сработал, пришли скриншот экрана, на котором остановился."""

    content = sanitize_telegram_html(before) + "\n" + SCRIPT_IMAGE_MARKER + "\n" + sanitize_telegram_html(after)
    title = "Шаг 2 из 3. Войди на Mixer Cup"
    now = utc_now_iso()

    with db.connect() as conn:
        existing = conn.execute("SELECT id FROM scripts WHERE title = ?", (title,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE scripts SET content = ?, image_media_id = ?, updated_at_utc = ? WHERE id = ?",
                (content, media_id, now, existing["id"]),
            )
            script_id = existing["id"]
        else:
            pos = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 AS p FROM scripts").fetchone()["p"]
            cur = conn.execute(
                "INSERT INTO scripts (title, content, image_media_id, position, created_at_utc, updated_at_utc) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (title, content, media_id, pos, now, now),
            )
            script_id = cur.lastrowid

    print(f"script_id={script_id} image_media_id={media_id} image_path={image_path}")


if __name__ == "__main__":
    main()
