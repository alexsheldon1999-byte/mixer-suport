"""Отметка смотрящего на скане документа.

Локально Pillow может быть не установлен — тогда набор пропускается. На сервере,
где отметка и наносится, он есть, и проверки выполняются.
"""
import io

import pytest

from app.services.watermark import WatermarkUnavailable, stamp

Image = pytest.importorskip("PIL.Image", reason="Pillow не установлен")

MARKS = ["Ирина Соколова", "@analyst1", "07.09.2026 15:00 UTC", "6a96ca73414cdc065efd313f"]


def sample(width: int = 400, height: int = 300) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (240, 240, 240)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_the_scan_comes_back_a_valid_image():
    out = stamp(sample(), MARKS)
    restored = Image.open(io.BytesIO(out))
    restored.load()
    assert restored.format == "PNG"


def test_the_mark_changes_the_picture():
    original = sample()
    assert stamp(original, MARKS) != original


def test_a_caption_bar_is_added_below():
    """Плашка внизу нужна, чтобы отметку было видно даже на мелком превью."""
    original = sample(400, 300)
    marked = Image.open(io.BytesIO(stamp(original, MARKS)))
    assert marked.width == 400
    assert marked.height > 300


def test_broken_input_is_refused_not_passed_through():
    """Отдать документ без отметки нельзя даже при кривой картинке."""
    with pytest.raises(WatermarkUnavailable):
        stamp(b"not-an-image-at-all", MARKS)


def test_a_tiny_image_does_not_break_it():
    assert stamp(sample(8, 8), MARKS)
