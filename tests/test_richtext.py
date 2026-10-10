from app.services.richtext import html_to_plain, sanitize_telegram_html


def test_keeps_allowed_and_folds_aliases():
    assert sanitize_telegram_html("<strong>Привет</strong>") == "<b>Привет</b>"
    assert sanitize_telegram_html("<em>x</em>") == "<i>x</i>"
    assert sanitize_telegram_html("<del>x</del>") == "<s>x</s>"


def test_drops_unknown_tags_keeps_text():
    assert sanitize_telegram_html('<span style="color:red">важно</span>') == "важно"
    assert sanitize_telegram_html('<script>alert(1)</script>привет') == "привет"


def test_block_and_br_become_newlines():
    assert sanitize_telegram_html("<div>раз</div><div>два</div>") == "раз\nдва"
    assert sanitize_telegram_html("строка1<br>строка2") == "строка1\nстрока2"


def test_links_require_safe_href():
    assert sanitize_telegram_html('<a href="https://mixer-cup.gg">тут</a>') == '<a href="https://mixer-cup.gg">тут</a>'
    # javascript: and empty hrefs are stripped to plain text
    assert sanitize_telegram_html('<a href="javascript:alert(1)">x</a>') == "x"


def test_escapes_stray_text():
    assert sanitize_telegram_html("1 < 2 & 3 > 0") == "1 &lt; 2 &amp; 3 &gt; 0"


def test_nested_formatting():
    assert sanitize_telegram_html("<b>жирный <i>и курсив</i></b>") == "<b>жирный <i>и курсив</i></b>"


def test_blockquote():
    assert sanitize_telegram_html("<blockquote>цитата</blockquote>") == "<blockquote>цитата</blockquote>"


def test_html_to_plain_strips_tags():
    assert html_to_plain('<b>Шаг 1</b><br>Открой сайт <a href="https://x">x</a>') == "Шаг 1\nОткрой сайт x"


def test_empty():
    assert sanitize_telegram_html("") == ""
    assert sanitize_telegram_html(None) == ""
