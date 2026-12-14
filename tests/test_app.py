from app import render_page, render_table


def test_render_table():
    html_out = render_table([{"city": "Chennai", "temp": 30}])
    assert "Chennai" in html_out
    assert "<table>" in html_out


def test_render_page():
    page = render_page("Hello")
    assert "Climate Data Lakehouse" in page
    assert "Cleaned Dataset Assistant (LangGraph)" in page
    assert "Hello" in page

