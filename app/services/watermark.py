"""Отметка смотрящего, впечатанная в скан документа.

Защиты от копирования не бывает: что видно на экране, то можно сфотографировать.
Смысл в другом — в атрибуции. Утёкший скриншот перестаёт быть анонимным, потому
что на нём написано, из чьей сессии он сделан и когда. Для данных под NDA это
основной сдерживающий механизм, и работает он именно тем, что виден.

Отметка ставится **на сервере**, при отдаче картинки. На стороне браузера её
можно было бы снять инструментами разработчика за десять секунд.
"""
from __future__ import annotations

import io

# Шрифты с кириллицей, которые обычно есть в Linux. Без них имя смотрящего
# превратится в квадраты, поэтому в отметку идёт ещё и латинский логин.
_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
)


class WatermarkUnavailable(RuntimeError):
    """Отметку поставить нечем. Отдавать документ без неё нельзя."""


def _font(size: int):
    from PIL import ImageFont

    for path in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10 не принимает размер
        return ImageFont.load_default()


def stamp(image_bytes: bytes, lines: list[str]) -> bytes:
    """Вернуть PNG с диагональной сеткой отметок и подписью внизу.

    Падает, а не отдаёт картинку без отметки: беззвучный отказ означал бы, что
    документ ушёл неподписанным, и никто бы этого не заметил.
    """
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:  # pragma: no cover - на сервере Pillow есть
        raise WatermarkUnavailable("Pillow не установлен") from exc

    try:
        base = Image.open(io.BytesIO(image_bytes))
        base.load()
    except Exception as exc:
        raise WatermarkUnavailable(f"не удалось прочитать изображение: {exc}") from exc

    base = base.convert("RGBA")
    width, height = base.size
    caption = "  ·  ".join(lines)

    # Диагональная сетка по всей площади: обрезать её кадрированием бессмысленно,
    # придётся резать и сам документ.
    tile_font = _font(max(14, width // 45))
    overlay = Image.new("RGBA", (width * 2, height * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    step_x = max(240, width // 2)
    step_y = max(120, height // 6)
    for row, y in enumerate(range(0, height * 2, step_y)):
        for x in range(0, width * 2, step_x):
            draw.text((x + (row % 2) * step_x // 2, y), caption,
                      font=tile_font, fill=(255, 0, 0, 46))
    overlay = overlay.rotate(30, resample=Image.BICUBIC, center=(width, height))
    overlay = overlay.crop((width // 2, height // 2, width // 2 + width, height // 2 + height))
    base = Image.alpha_composite(base, overlay)

    # Плашка внизу — чтобы отметку было видно и на мелком превью.
    bar_font = _font(max(13, width // 60))
    bar_height = max(24, width // 34)
    stamped = Image.new("RGBA", (width, height + bar_height), (17, 17, 17, 255))
    stamped.paste(base, (0, 0))
    ImageDraw.Draw(stamped).text(
        (8, height + bar_height // 2), caption, font=bar_font,
        fill=(255, 255, 255, 255), anchor="lm",
    )

    out = io.BytesIO()
    stamped.convert("RGB").save(out, format="PNG")
    return out.getvalue()
