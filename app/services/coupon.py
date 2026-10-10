"""Купон-приглашение: билет с промокодом, который менеджер отправляет игроку.

Билет рисуется кодом, а не берётся готовой картинкой: промокод впечатывается в
момент выдачи, поэтому купон нельзя «нарисовать заранее» и потерять
соответствие с базой. Фирменная текстура и костяной хук лежат в репозитории
отдельными файлами.

ponytail: рисуем на каждый запрос, не кешируя. Билет собирается за десятки
миллисекунд, а купонов — единицы в день. Понадобится массовая выдача —
кешировать по коду в media-хранилище.
"""
from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"
TEXTURE = ASSETS / "coupon_bg.jpg"
HOOK = ASSETS / "coupon_hook.jpg"

# Куда ведёт QR-код на корешке: директ сообщества, где живут игроки.
COMMUNITY_URL = "https://t.me/supermixercup"

WIDTH, HEIGHT = 1200, 520
MARGIN = 26          # поле вокруг билета: на нём видны вырезы перфорации
STUB_X = 900         # линия отрыва
PAGE = (10, 10, 12)  # подложка, на которой лежит билет
TICKET = (17, 17, 20)
GOLD = (214, 168, 79)
WHITE = (245, 245, 245)
MUTED = (150, 146, 138)

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/arial.ttf",
)


@lru_cache(maxsize=12)
def _font(size: int):
    from PIL import ImageFont

    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _spaced(draw, text: str, x: int, y: int, font, fill, spacing: int) -> None:
    """Разрядка: так набирают надписи на билетах, и так они читаются как штамп."""
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + spacing


def _wordmark(canvas, x: int, y: int, size: int = 74) -> None:
    """«SUPER» золотом, «MIXER» белым, с фирменным наклоном.

    Набираем шрифтом: готового логотипа Super Mixer в репозитории нет, а чужой
    (Mixer Cup) на приглашении смотрелся бы ошибкой. Наклон делаем сдвигом
    слоя — он получается при любом шрифте.
    """
    from PIL import Image, ImageDraw

    layer = Image.new("RGBA", (760, size * 2 + 40), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font = _font(size)
    for text, color, line_y in (("SUPER", GOLD, 0), ("MIXER", WHITE, size + 12)):
        _spaced(draw, text, 0, line_y, font, color, 8)

    shear = 0.2
    layer = layer.transform(
        layer.size, Image.AFFINE, (1, shear, -shear * layer.height / 2, 0, 1, 0),
        resample=Image.BICUBIC,
    )
    canvas.paste(layer, (x, y), layer)


def _hook(canvas, x: int, y: int, height: int, opacity: float, clip_x: int):
    """Костяной хук — приглушённым намёком в глубине билета.

    Складываем осветлением: фон у файла чёрный, а чёрное при таком сложении
    ничего не меняет — вырезание без альфа-канала и без ручной маски.

    `clip_x` обрезает хук по линии отрыва: перетекая на корешок, он выглядел бы
    не задумкой, а огрехом вёрстки.
    """
    from PIL import Image, ImageChops, ImageDraw

    hook = Image.open(HOOK).convert("RGB")
    scale = height / hook.height
    hook = hook.resize((round(hook.width * scale), height), Image.LANCZOS)
    hook = Image.blend(Image.new("RGB", hook.size, (0, 0, 0)), hook, opacity)

    layer = Image.new("RGB", canvas.size, (0, 0, 0))
    layer.paste(hook, (x, y))
    ImageDraw.Draw(layer).rectangle([clip_x, 0, canvas.width, canvas.height], fill=(0, 0, 0))
    return ImageChops.lighter(canvas, layer)


def _qr(canvas, url: str, x: int, y: int, size: int) -> None:
    """QR на корешке — ведёт в сообщество турнира.

    Тёмные квадраты на светлой подложке, а не наоборот: инвертированный код
    читают не все телефоны, а билет нужен для того, чтобы по нему перешли, а не
    чтобы он красиво смотрелся.
    """
    import qrcode
    from PIL import Image, ImageDraw

    matrix = qrcode.QRCode(border=0, box_size=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
    matrix.add_data(url)
    matrix.make(fit=True)
    code = matrix.make_image(fill_color="#111111", back_color="#f2f2f2").convert("RGB")
    # NEAREST: квадраты обязаны остаться квадратами, сглаживание размывает края
    # и телефон начинает промахиваться.
    code = code.resize((size, size), Image.NEAREST)

    pad = 12
    plate = Image.new("RGB", (size + pad * 2, size + pad * 2), (242, 242, 242))
    plate.paste(code, (pad, pad))
    mask = Image.new("L", plate.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, plate.width - 1, plate.height - 1], radius=14, fill=255)
    canvas.paste(plate, (x - pad, y - pad), mask)


def _vertical(canvas, text: str, x: int, y: int, font, fill) -> None:
    """Надпись вдоль корешка — как серийный номер на настоящем билете."""
    from PIL import Image, ImageDraw

    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    layer = Image.new(
        "RGBA", (round(probe.textlength(text, font=font)) + 12, font.size + 14), (0, 0, 0, 0)
    )
    ImageDraw.Draw(layer).text((0, 0), text, font=font, fill=fill)
    layer = layer.rotate(90, expand=True)
    canvas.paste(layer, (x, y), layer)


def render(code: str, *, title: str = "ПРИГЛАШЕНИЕ НА ТУРНИР",
           hint: str = "Отправьте код боту поддержки Super Mixer") -> bytes:
    """PNG-билет с промокодом. Возвращает готовые байты."""
    from PIL import Image, ImageDraw

    code = code.upper()
    canvas = Image.new("RGB", (WIDTH, HEIGHT), PAGE)

    # Тело билета: скруглённый прямоугольник с приглушённой фирменной текстурой.
    box = (MARGIN, MARGIN, WIDTH - MARGIN, HEIGHT - MARGIN)
    texture = Image.open(TEXTURE).convert("RGB").resize(
        (box[2] - box[0], box[3] - box[1]), Image.LANCZOS
    )
    body = Image.new("RGB", (WIDTH, HEIGHT), PAGE)
    body.paste(Image.blend(Image.new("RGB", texture.size, TICKET), texture, 0.3), (box[0], box[1]))
    mask = Image.new("L", (WIDTH, HEIGHT), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius=28, fill=255)
    canvas.paste(body, (0, 0), mask)

    canvas = _hook(canvas, STUB_X - 330, MARGIN + 44, HEIGHT - 2 * MARGIN - 88, 0.17, STUB_X - 24)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(box, radius=28, outline=GOLD, width=3)

    # Линия отрыва с вырезами — без них билет не выглядит билетом.
    for cy in (MARGIN, HEIGHT - MARGIN):
        draw.ellipse([STUB_X - 22, cy - 22, STUB_X + 22, cy + 22], fill=PAGE, outline=GOLD, width=3)
    dash_y = MARGIN + 32
    while dash_y < HEIGHT - MARGIN - 32:
        draw.line([(STUB_X, dash_y), (STUB_X, dash_y + 12)], fill=GOLD, width=2)
        dash_y += 24

    # Левая часть: кто зовёт и куда.
    _spaced(draw, title, 78, 72, _font(26), GOLD, 5)
    _wordmark(canvas, 70, 116)
    draw = ImageDraw.Draw(canvas)

    # Промокод — то, что человек будет переписывать.
    plate = (78, 320, 600, 422)
    draw.rounded_rectangle(plate, radius=16, outline=GOLD, width=3)
    code_font = _font(64)
    while draw.textlength(code, font=code_font) > plate[2] - plate[0] - 48 and code_font.size > 22:
        code_font = _font(code_font.size - 6)
    width = draw.textlength(code, font=code_font)
    draw.text(
        ((plate[0] + plate[2] - width) / 2,
         plate[1] + (plate[3] - plate[1] - code_font.size * 1.3) / 2),
        code, font=code_font, fill=WHITE,
    )
    draw.text((82, 444), f"{hint} · код одноразовый", font=_font(21), fill=MUTED)

    # Корешок: QR в сообщество и номер вдоль края.
    qr_size = 160
    qr_x = STUB_X + ((WIDTH - MARGIN) - STUB_X - qr_size) // 2
    _qr(canvas, COMMUNITY_URL, qr_x, MARGIN + 46, qr_size)
    draw = ImageDraw.Draw(canvas)
    caption = "СООБЩЕСТВО"
    caption_font = _font(19)
    caption_width = draw.textlength(caption, font=caption_font) + 4 * (len(caption) - 1)
    _spaced(draw, caption, round(qr_x + (qr_size - caption_width) / 2), MARGIN + 226,
            caption_font, GOLD, 4)
    _vertical(canvas, "ПРОМОКОД", STUB_X + 46, MARGIN + 268, _font(20), GOLD)
    _vertical(canvas, code, STUB_X + 104, MARGIN + 268, _font(26), MUTED)

    out = io.BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue()
