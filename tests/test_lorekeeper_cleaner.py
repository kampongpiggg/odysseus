"""Homebrewery recap cleaner (services/lorekeeper/cleaner.py)."""

from services.lorekeeper.cleaner import clean_recap


def test_strips_page_and_column_breaks():
    out = clean_recap("Intro line\n\\page\nMore text\n\\column\nEnd")
    assert "\\page" not in out and "\\column" not in out
    assert "Intro line" in out and "More text" in out and "End" in out


def test_strips_multiline_brace_block_keeps_content():
    md = "{{wide\nThe party reached **Port M'Kaze**.\n}}\nNext paragraph."
    out = clean_recap(md)
    assert "{{" not in out and "}}" not in out
    assert "The party reached **Port M'Kaze**." in out
    assert "Next paragraph." in out


def test_strips_inline_brace_block_keeps_content():
    out = clean_recap("{{note Vilde revealed her true parentage.}}")
    assert "{{" not in out and "}}" not in out
    assert "Vilde revealed her true parentage." in out


def test_strips_html_wrappers_and_comments():
    md = '<div class="cols">\n<!-- DM note: hidden -->\nThey fought the dragon.<br>\n</div>'
    out = clean_recap(md)
    assert "<div" not in out and "</div>" not in out and "<br>" not in out
    assert "DM note" not in out  # comment removed
    assert "They fought the dragon." in out


def test_preserves_headings_lists_and_links():
    md = "## Session 14\n\n- met [[Senator Arianwen Amadeus]]\n- visited [Port](2.%20The%20World/Port.md)"
    out = clean_recap(md)
    assert "## Session 14" in out
    assert "[[Senator Arianwen Amadeus]]" in out
    assert "[Port](2.%20The%20World/Port.md)" in out


def test_collapses_excess_blank_lines_and_trims():
    out = clean_recap("A\n\n\n\n\nB\n\n\n")
    assert "A\n\nB\n" == out


def test_empty_input():
    assert clean_recap("") == ""
