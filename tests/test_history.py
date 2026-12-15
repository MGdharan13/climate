from app import render_page
from src.history import append_chat_message, clear_chat_history, get_chat_history


def test_chat_history_persistence_per_user(tmp_path):
    append_chat_message(
        "giri",
        "Which city is hottest?",
        {"answer": "Coimbatore (31.31°C)", "engine": "langgraph + ollama", "cache_status": "miss", "cache_backend": "redis", "timings": {"total_ms": 120.0}},
        data_dir=tmp_path,
    )
    append_chat_message(
        "alice",
        "How many cities?",
        {"answer": "5 cities", "engine": "langgraph + ollama"},
        data_dir=tmp_path,
    )

    giri_hist = get_chat_history("giri", data_dir=tmp_path)
    alice_hist = get_chat_history("alice", data_dir=tmp_path)
    assert len(giri_hist) == 1
    assert giri_hist[0]["question"] == "Which city is hottest?"
    assert giri_hist[0]["answer"] == "Coimbatore (31.31°C)"
    assert len(alice_hist) == 1
    assert alice_hist[0]["question"] == "How many cities?"

    clear_chat_history("giri", data_dir=tmp_path)
    assert get_chat_history("giri", data_dir=tmp_path) == []
    assert len(get_chat_history("alice", data_dir=tmp_path)) == 1


def test_render_page_includes_history_tab():
    html_out = render_page("Hello", username="giri", active_tab="history")
    assert "Saved Chat History" in html_out
    assert "/history/clear" in html_out

