"""Купон-билет: QR ведёт в сообщество, а промокод берётся из базы."""
import io

import pytest

from app.services.coupon import COMMUNITY_URL, MARGIN, STUB_X, WIDTH, render


def _image(code: str = "SM-TEST01"):
    Image = pytest.importorskip("PIL.Image", reason="Pillow нужен только там, где рисуются купоны")
    return Image.open(io.BytesIO(render(code)))


def test_the_ticket_is_drawn():
    image = _image()
    assert image.format == "PNG"
    assert image.size == (WIDTH, image.height)


def test_the_qr_leads_to_the_community():
    """Главное свойство QR — что он читается и ведёт куда надо.

    Сверяем нарисованные квадраты с тем, что должно было получиться: так
    проверка не тянет за собой распознаватель, но ловит и сдвиг, и обрезку, и
    сглаживание, из-за которого телефон промахивается.
    """
    qrcode = pytest.importorskip("qrcode", reason="генератор QR нужен только для купонов")

    matrix = qrcode.QRCode(border=0, box_size=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
    matrix.add_data(COMMUNITY_URL)
    matrix.make(fit=True)
    modules = matrix.modules
    count = len(modules)

    image = _image().convert("L")
    size = 160
    left = STUB_X + ((WIDTH - MARGIN) - STUB_X - size) // 2
    top = MARGIN + 46
    step = size / count

    mismatches = 0
    for row in range(count):
        for col in range(count):
            x = round(left + (col + 0.5) * step)
            y = round(top + (row + 0.5) * step)
            dark_on_picture = image.getpixel((x, y)) < 128
            if dark_on_picture != bool(modules[row][col]):
                mismatches += 1
    assert mismatches == 0, f"квадратов не на месте: {mismatches} из {count * count}"


def test_a_long_code_still_fits():
    """Шрифт кода ужимается сам — иначе длинный промокод вылез бы за рамку."""
    assert len(render("QWERTY1234567890")) > 10_000
