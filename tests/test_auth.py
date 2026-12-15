from app import render_login_page, render_page
from src.auth import (
    SESSION_COOKIE_NAME,
    authenticate_user,
    create_session_token,
    get_current_user,
    register_user,
    verify_session_token,
)


def test_register_and_authenticate_user(tmp_path):
    ok, msg = register_user("giri", "secret123", data_dir=tmp_path)
    assert ok is True
    assert msg == "giri"

    # Duplicate username should fail
    ok_dup, err_dup = register_user("giri", "otherpass", data_dir=tmp_path)
    assert ok_dup is False
    assert "already exists" in err_dup

    assert authenticate_user("giri", "secret123", data_dir=tmp_path) == "giri"
    assert authenticate_user("giri", "wrong", data_dir=tmp_path) is None


def test_session_token_roundtrip(tmp_path):
    token = create_session_token("giri", data_dir=tmp_path)
    assert verify_session_token(token, data_dir=tmp_path) == "giri"
    assert verify_session_token(token + "tampered", data_dir=tmp_path) is None

    headers = {"Cookie": f"{SESSION_COOKIE_NAME}={token}"}
    assert get_current_user(headers, data_dir=tmp_path) == "giri"


def test_login_and_dashboard_render_username():
    login_html = render_login_page(error="Invalid credentials")
    assert "Sign In" in login_html
    assert "Create Account" in login_html
    assert "Invalid credentials" in login_html

    dash_html = render_page("Welcome", username="giri")
    assert "giri" in dash_html
    assert "/logout" in dash_html

