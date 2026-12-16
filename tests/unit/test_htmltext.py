"""HTML text must come out the same whichever libxml2 version lxml was built with."""

from lxml import html

from taperecon.htmltext import element_text


def test_old_style_quotes_become_real_quotes() -> None:
    assert element_text(html.fromstring("<p>&#147;Trigger&#148;  means\n6.54%</p>")) == (
        "“Trigger” means 6.54%"
    )


def test_control_characters_from_an_older_libxml2_are_repaired() -> None:
    p = html.fromstring("<p></p>")
    p.text = "\x93Trigger\x94 \x96 Servicer\x92s \x95 item"  # what &#147; etc. used to give
    assert element_text(p) == "“Trigger” – Servicer’s • item"
