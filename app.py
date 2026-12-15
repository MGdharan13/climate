import html
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from scripts.generate_sample_data import generate
from src.analytics import get_sql_analytics
from src.assistant import ask_dataset_assistant
from src.auth import (
    SESSION_COOKIE_NAME,
    authenticate_user,
    create_session_token,
    get_current_user,
    register_user,
)
from src.config import DATA_DIR
from src.history import append_chat_message, clear_chat_history, get_chat_history
from src.pipeline import read_csv, run_pipeline

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8501"))


def render_table(rows, start=0, limit=20):
    if not rows:
        return "<p class='empty'>No records available.</p>"

    columns = list(rows[0].keys())
    header = "".join(f"<th>{html.escape(str(col))}</th>" for col in columns)
    end = start + limit if limit else len(rows)

    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(row.get(col, '')))}</td>" for col in columns) + "</tr>"
        for row in rows[start:end]
    )
    return f"<div class='table-wrap'><table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table></div>"


def render_chart(rows, label_key, value_key, unit="", chart_type="bar"):
    if not rows:
        return ""
    sample = rows[:10]

    if chart_type == "pie":
        counts = {}
        for r in rows:
            k = str(r.get(label_key, "Unknown"))
            counts[k] = counts.get(k, 0) + 1
        colors = ["#0f766e", "#0284c7", "#ea580c", "#7c3aed", "#e11d48"]
        total = sum(counts.values()) or 1
        circ = 251.2
        offset = 0.0
        slices, legend = "", ""
        for idx, (k, v) in enumerate(counts.items()):
            c = colors[idx % len(colors)]
            dash = (v / total) * circ
            slices += f"<circle r='40' cx='60' cy='60' fill='transparent' stroke='{c}' stroke-width='20' stroke-dasharray='{dash:.1f} {circ}' stroke-dashoffset='-{offset:.1f}' transform='rotate(-90 60 60)'/>"
            offset += dash
            legend += f"<div class='leg-item'><span class='dot' style='background:{c}'></span>{html.escape(k)}: <b>{v}</b></div>"
        return f"<div class='chart pie-wrap'><svg width='120' height='120'>{slices}</svg><div class='legend'>{legend}</div></div>"

    nums = []
    for r in sample:
        try:
            nums.append(float(r.get(value_key, 0) or 0))
        except (TypeError, ValueError):
            nums.append(0.0)
    max_val = max(nums) if nums and max(nums) > 0 else 1.0

    if chart_type == "column":
        cols = ""
        for r, val in zip(sample, nums):
            label = html.escape(str(r.get(label_key, ""))[:10])
            pct = max(5, int((val / max_val) * 100))
            cols += (
                f"<div class='col-item'>"
                f"<span class='col-val'>{val:g}</span>"
                f"<div class='col-track'><div class='col-fill' style='height:{pct}%'></div></div>"
                f"<span class='col-lbl'>{label}</span>"
                f"</div>"
            )
        return f"<div class='chart col-chart'>{cols}</div>"

    if chart_type == "line":
        w, h, pad = 560, 140, 22
        n = len(sample)
        pts = []
        for i, val in enumerate(nums):
            x = pad + (i * (w - 2 * pad) / max(1, n - 1)) if n > 1 else w / 2
            y = h - pad - ((val / max_val) * (h - 2 * pad))
            pts.append((x, y, val, str(sample[i].get(label_key, ""))[:7]))
        poly = " ".join(f"{x:.1f},{y:.1f}" for x, y, _, _ in pts)
        dots = "".join(
            f"<circle cx='{x:.1f}' cy='{y:.1f}' r='4' fill='#ea580c'/>"
            f"<text x='{x:.1f}' y='{y - 8:.1f}' text-anchor='middle' font-size='10' fill='#334155'>{v:g}</text>"
            f"<text x='{x:.1f}' y='{h - 4}' text-anchor='middle' font-size='10' fill='#64748b'>{html.escape(lbl)}</text>"
            for x, y, v, lbl in pts
        )
        return f"<div class='chart'><svg viewBox='0 0 {w} {h}' width='100%' height='150'><polyline fill='none' stroke='#ea580c' stroke-width='2.5' points='{poly}'/>{dots}</svg></div>"

    bars = ""
    for r, val in zip(sample, nums):
        label = html.escape(str(r.get(label_key, "")))
        pct = max(3, int((val / max_val) * 100))
        bars += (
            f"<div class='bar-row'>"
            f"<span class='bar-label'>{label}</span>"
            f"<div class='bar-track'><div class='bar-fill' style='width:{pct}%'></div></div>"
            f"<span class='bar-val'>{val:g} {html.escape(unit)}</span>"
            f"</div>"
        )
    return f"<div class='chart'>{bars}</div>"


def render_login_page(error="", notice="", mode="login"):
    err_html = f"<div class='alert error'>{html.escape(error)}</div>" if error else ""
    msg_html = f"<div class='alert ok'>{html.escape(notice)}</div>" if notice else ""
    login_active = "active" if mode != "register" else ""
    reg_active = "active" if mode == "register" else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign In · Climate Data Lakehouse</title>
<style>
  * {{ box-sizing: border-box; font-family: Inter, system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }}
  body {{
    margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 20px;
    background: linear-gradient(135deg, #0f172a 0%, #134e4a 100%);
    color: #0f172a;
  }}
  .auth-card {{
    width: 100%; max-width: 420px; background: #ffffff; border-radius: 16px;
    padding: 28px; box-shadow: 0 20px 45px rgba(15, 23, 42, 0.35);
  }}
  .auth-brand {{ display: flex; align-items: center; gap: 12px; margin-bottom: 18px; }}
  .auth-icon {{ width: 42px; height: 42px; border-radius: 11px; background: #ccfbf1; display: grid; place-items: center; font-size: 22px; }}
  .auth-brand h1 {{ margin: 0; font-size: 19px; color: #0f172a; }}
  .auth-brand p {{ margin: 2px 0 0; font-size: 12.5px; color: #64748b; }}
  .auth-tabs {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 16px; background: #f1f5f9; padding: 4px; border-radius: 10px; }}
  .auth-tab {{
    border: none; background: transparent; padding: 9px; border-radius: 8px; cursor: pointer;
    font-weight: 600; font-size: 13.5px; color: #64748b;
  }}
  .auth-tab.active {{ background: #ffffff; color: #0f172a; box-shadow: 0 1px 3px rgba(15,23,42,0.1); }}
  .auth-panel {{ display: none; }}
  .auth-panel.active {{ display: block; }}
  .field {{ margin-bottom: 13px; }}
  .field label {{ display: block; font-size: 12.5px; font-weight: 600; color: #334155; margin-bottom: 5px; }}
  .field input {{
    width: 100%; padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 14px;
  }}
  .field input:focus {{ outline: 2px solid #0d9488; border-color: transparent; }}
  .submit-btn {{
    width: 100%; background: #0d9488; color: #fff; border: none; padding: 11px;
    border-radius: 9px; font-size: 14px; font-weight: 600; cursor: pointer; margin-top: 4px;
  }}
  .submit-btn:hover {{ background: #0f766e; }}
  .alert {{ padding: 10px 12px; border-radius: 8px; font-size: 13px; font-weight: 500; margin-bottom: 14px; }}
  .alert.error {{ background: #fee2e2; color: #991b1b; border: 1px solid #fecaca; }}
  .alert.ok {{ background: #dcfce7; color: #166534; border: 1px solid #bbf7d0; }}
</style>
</head>
<body>
<div class="auth-card">
  <div class="auth-brand">
    <div class="auth-icon">🌦️</div>
    <div>
      <h1>Climate Data Lakehouse</h1>
      <p>Sign in to access pipelines &amp; LangGraph AI</p>
    </div>
  </div>
  {err_html}
  {msg_html}
  <div class="auth-tabs">
    <button type="button" class="auth-tab {login_active}" onclick="switchAuth('login', this)">Sign In</button>
    <button type="button" class="auth-tab {reg_active}" onclick="switchAuth('register', this)">Create Account</button>
  </div>
  <form id="auth-login" class="auth-panel {login_active}" method="POST" action="/login">
    <div class="field">
      <label for="login-user">Username</label>
      <input id="login-user" name="username" type="text" required autocomplete="username" placeholder="Enter username">
    </div>
    <div class="field">
      <label for="login-pass">Password</label>
      <input id="login-pass" name="password" type="password" required autocomplete="current-password" placeholder="Enter password">
    </div>
    <button type="submit" class="submit-btn">Sign In</button>
  </form>
  <form id="auth-register" class="auth-panel {reg_active}" method="POST" action="/register">
    <div class="field">
      <label for="reg-user">Choose Username</label>
      <input id="reg-user" name="username" type="text" required minlength="3" maxlength="40" autocomplete="username" placeholder="At least 3 characters">
    </div>
    <div class="field">
      <label for="reg-pass">Choose Password</label>
      <input id="reg-pass" name="password" type="password" required minlength="4" autocomplete="new-password" placeholder="At least 4 characters">
    </div>
    <button type="submit" class="submit-btn">Create Account</button>
  </form>
</div>
<script>
function switchAuth(mode, btn) {{
  document.querySelectorAll('.auth-panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.auth-tab').forEach(t => t.classList.remove('active'));
  document.getElementById('auth-' + mode).classList.add('active');
  btn.classList.add('active');
}}
</script>
</body>
</html>"""


def _render_history_items(history_rows):
    if not history_rows:
        return "<p class='empty'>No chat history saved yet. Ask a question in the assistant panel to start.</p>"
    cards = []
    for item in history_rows:
        t = item.get("timings") or {}
        perf = (
            f" | Cache: {html.escape(str(item.get('cache_status') or 'miss'))} ({html.escape(str(item.get('cache_backend') or 'memory'))})"
            f" | Total: {t.get('total_ms', 0)} ms"
            if t.get("total_ms") is not None
            else ""
        )
        sql_block = (
            f"<details><summary>View Generated SQL</summary><pre><code>{html.escape(str(item['sql']))}</code></pre></details>"
            if item.get("sql")
            else ""
        )
        cards.append(
            "<div class='qa-msg'>"
            f"<div class='qa-q'>Q: {html.escape(str(item.get('question', '')))}</div>"
            f"<div class='qa-a'>{html.escape(str(item.get('answer', '')))}</div>"
            f"{sql_block}"
            f"<div class='qa-meta'>{html.escape(str(item.get('timestamp', '')))} · "
            f"Engine: {html.escape(str(item.get('engine', 'langgraph')))}{perf}</div>"
            "</div>"
        )
    return "".join(cards)


def render_page(message="", page=1, username="", active_tab="overview"):
    metadata_file = DATA_DIR / "metadata" / "latest_run.json"
    metadata = json.loads(metadata_file.read_text(encoding="utf-8")) if metadata_file.exists() else {}

    summary = read_csv(DATA_DIR / "gold" / "city_summary")
    daily = read_csv(DATA_DIR / "gold" / "daily_city_climate")
    rejected = read_csv(DATA_DIR / "quarantine" / "rejected_records")
    scd = read_csv(DATA_DIR / "gold" / "dim_city_scd2")
    silver = read_csv(DATA_DIR / "silver" / "climate_clean")

    page_size = 20
    total_pages = max(1, (len(daily) + page_size - 1) // page_size)
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size

    prev_btn = (
        f'<a class="btn-link" href="/?page={page - 1}#daily">Previous</a>'
        if page > 1 else '<span class="btn-disabled">Previous</span>'
    )
    next_btn = (
        f'<a class="btn-link" href="/?page={page + 1}#daily">Next</a>'
        if page < total_pages else '<span class="btn-disabled">Next</span>'
    )
    pager = (
        f'<div class="pager">{prev_btn}'
        f'<span class="page-info">Page <b>{page}</b> of <b>{total_pages}</b> ({len(daily):,} rows)</span>'
        f'{next_btn}'
        f'<form method="GET" action="/#daily" class="go-form">'
        f'<input type="number" name="page" min="1" max="{total_pages}" value="{page}">'
        f'<button type="submit">Go</button></form></div>'
        if daily else ""
    )

    analytics_cards = "".join(
        f"<div class='query-card'>"
        f"<h3>{html.escape(item['title'])}</h3>"
        f"<details><summary>View SQL Query</summary><pre><code>{html.escape(item['sql'])}</code></pre></details>"
        f"{render_chart(item['rows'], item['label_key'], item['value_key'], item['unit'], item['chart_type'])}"
        f"{render_table(item['rows'], limit=10)}"
        f"</div>"
        for item in get_sql_analytics(silver, daily, summary, scd, rejected)
    )

    notice = f"<div class='notice'>{html.escape(message)}</div>" if message else ""
    run_badge = f"Last run: {html.escape(metadata.get('input_file', 'None'))}" if metadata else "No runs yet"
    sf_status = str(metadata.get("snowflake_status", "Not run"))
    sf_ok = sf_status.lower() == "saved"
    assistant_ready = bool(silver)
    history_rows = get_chat_history(username) if username else []
    history_html = _render_history_items(history_rows)
    assistant_seed_html = _render_history_items(history_rows[:10]) if history_rows else (
        "<div class='qa-msg' style='color:#64748b;'>"
        + ("Validation complete. Ask any question about the cleaned datasets above." if assistant_ready else "Run sample data or upload a file to unlock dataset Q&A.")
        + "</div>"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Climate Data Lakehouse</title>
<style>
  :root {{
    --ink: #0f172a;
    --muted: #64748b;
    --teal: #0d9488;
    --teal-dark: #0f766e;
    --navy: #0f172a;
    --bg: #f1f5f9;
    --card: #ffffff;
    --border: #e2e8f0;
    --soft: #f8fafc;
  }}
  * {{ box-sizing: border-box; font-family: Inter, system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }}
  body {{ margin: 0; background: var(--bg); color: var(--ink); }}
  .app-shell {{ display: grid; grid-template-columns: 270px 1fr; min-height: 100vh; }}
  .sidebar {{
    background: linear-gradient(180deg, #0f172a 0%, #132a3e 100%);
    color: #e2e8f0;
    padding: 22px 18px;
    display: flex;
    flex-direction: column;
    gap: 20px;
    border-right: 1px solid #1e293b;
  }}
  .brand {{ display: flex; align-items: center; gap: 10px; padding-bottom: 14px; border-bottom: 1px solid rgba(255,255,255,0.1); }}
  .brand-icon {{ width: 38px; height: 38px; border-radius: 10px; background: rgba(20,184,166,0.2); display: grid; place-items: center; font-size: 20px; }}
  .brand h1 {{ margin: 0; font-size: 16px; color: #fff; line-height: 1.2; }}
  .brand p {{ margin: 2px 0 0; font-size: 11.5px; color: #94a3b8; }}
  .side-section {{ display: flex; flex-direction: column; gap: 8px; }}
  .side-label {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; color: #94a3b8; font-weight: 700; margin-bottom: 2px; }}
  .nav-btn {{
    width: 100%; text-align: left; background: transparent; color: #cbd5e1;
    border: 1px solid transparent; padding: 10px 12px; border-radius: 9px;
    font-size: 13.5px; font-weight: 600; cursor: pointer; display: flex; align-items: center; gap: 8px;
  }}
  .nav-btn:hover {{ background: rgba(255,255,255,0.08); color: #fff; opacity: 1; }}
  .nav-btn.active {{ background: rgba(13,148,136,0.25); border-color: rgba(45,212,191,0.4); color: #fff; }}
  .side-card {{
    background: rgba(255,255,255,0.06);
    border: 1px solid rgba(255,255,255,0.1);
    border-radius: 12px;
    padding: 14px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .file-drop {{
    border: 1px dashed rgba(148,163,184,0.45);
    border-radius: 8px;
    padding: 10px;
    background: rgba(15,23,42,0.4);
    font-size: 12px;
  }}
  .file-drop input[type="file"] {{ width: 100%; color: #cbd5e1; font-size: 12px; }}
  .main {{ padding: 22px 26px; max-width: 1480px; width: 100%; }}
  .topbar {{
    display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px;
    margin-bottom: 18px;
  }}
  .topbar-title h2 {{ margin: 0; font-size: 21px; color: var(--ink); }}
  .topbar-title p {{ margin: 3px 0 0; font-size: 13px; color: var(--muted); }}
  .pill-row {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }}
  .badge {{ background: #fff; border: 1px solid var(--border); color: var(--ink); padding: 6px 12px; border-radius: 999px; font-size: 12.5px; font-weight: 600; }}
  .badge.ok {{ background: #dcfce7; border-color: #bbf7d0; color: #166534; }}
  .badge.warn {{ background: #fef3c7; border-color: #fde68a; color: #92400e; }}
  .notice {{ background: #dcfce7; border: 1px solid #bbf7d0; color: #166534; padding: 11px 15px; border-radius: 10px; margin-bottom: 16px; font-weight: 500; font-size: 13.5px; }}
  .notice.error {{ background: #fee2e2; border-color: #fecaca; color: #991b1b; }}
  button, .btn-link {{
    background: var(--teal); color: #fff; border: none; padding: 9px 15px;
    border-radius: 8px; cursor: pointer; font-weight: 600; font-size: 13.5px; text-decoration: none; display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  }}
  button:hover, .btn-link:hover {{ background: var(--teal-dark); }}
  button:disabled {{ opacity: 0.55; cursor: not-allowed; }}
  .btn-secondary {{ background: #1e293b; border: 1px solid #334155; color: #f8fafc; width: 100%; }}
  .btn-secondary:hover {{ background: #334155; }}
  .btn-full {{ width: 100%; }}
  .btn-disabled {{ background: #e2e8f0; color: #94a3b8; padding: 8px 14px; border-radius: 8px; font-weight: 600; font-size: 13px; }}
  .stats {{ display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 14px; margin-bottom: 20px; }}
  .stat {{
    background: var(--card); border: 1px solid var(--border); border-top: 3px solid var(--teal);
    border-radius: 12px; padding: 14px 16px; box-shadow: 0 1px 2px rgba(15,23,42,0.04);
  }}
  .stat.warn {{ border-top-color: #ea580c; }}
  .stat.info {{ border-top-color: #0284c7; }}
  .stat span {{ font-size: 12px; color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; }}
  .stat b {{ display: block; font-size: 24px; margin-top: 6px; color: var(--ink); font-variant-numeric: tabular-nums; }}
  .workspace {{ display: grid; grid-template-columns: minmax(0, 1.65fr) minmax(320px, 1fr); gap: 18px; align-items: start; }}
  .panel {{ display: none; }}
  .panel.active {{ display: block; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px 20px; margin-bottom: 18px; box-shadow: 0 1px 2px rgba(15,23,42,0.04); }}
  .card-head {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 14px; }}
  .card h2 {{ margin: 0; font-size: 16.5px; color: #0f172a; }}
  .analytics-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 16px; }}
  .query-card {{ border: 1px solid var(--border); background: var(--soft); border-radius: 10px; padding: 14px; }}
  .query-card h3 {{ margin: 0 0 8px; font-size: 14.5px; color: #0f172a; }}
  details summary {{ cursor: pointer; color: var(--teal-dark); font-weight: 600; font-size: 12.5px; margin-bottom: 8px; }}
  pre {{ background: #fff; border: 1px solid var(--border); padding: 10px; border-radius: 8px; overflow-x: auto; font-size: 12px; margin: 6px 0 10px; }}
  .table-wrap {{ overflow-x: auto; border: 1px solid var(--border); border-radius: 8px; max-height: 380px; background: #fff; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }}
  th, td {{ padding: 8px 11px; border-bottom: 1px solid var(--border); text-align: left; white-space: nowrap; }}
  th {{ background: #f8fafc; color: #334155; position: sticky; top: 0; font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: 0.03em; }}
  tbody tr:nth-child(even) {{ background: #f8fafc; }}
  .pager {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-bottom: 12px; }}
  .page-info {{ font-size: 13px; color: var(--muted); }}
  .go-form {{ display: flex; gap: 6px; align-items: center; margin: 0; }}
  .go-form input {{ width: 70px; padding: 7px; border: 1px solid var(--border); border-radius: 8px; }}
  .empty {{ color: var(--muted); font-size: 13.5px; margin: 8px 0; }}
  .chart {{ background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 12px; margin-bottom: 10px; }}
  .bar-row {{ display: flex; align-items: center; gap: 10px; margin: 6px 0; font-size: 12.5px; }}
  .bar-label {{ width: 110px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; color: #334155; }}
  .bar-track {{ flex: 1; background: #e2e8f0; height: 12px; border-radius: 6px; overflow: hidden; }}
  .bar-fill {{ height: 100%; background: linear-gradient(90deg, #0d9488, #2dd4bf); border-radius: 6px; }}
  .bar-val {{ width: 68px; text-align: right; color: var(--muted); }}
  .col-chart {{ display: flex; gap: 8px; align-items: flex-end; height: 140px; overflow-x: auto; }}
  .col-item {{ flex: 1; min-width: 48px; display: flex; flex-direction: column; align-items: center; gap: 4px; height: 100%; }}
  .col-val {{ font-size: 11px; color: var(--muted); }}
  .col-track {{ flex: 1; width: 22px; background: #e2e8f0; border-radius: 6px; display: flex; align-items: flex-end; overflow: hidden; }}
  .col-fill {{ width: 100%; background: linear-gradient(180deg, #0284c7, #38bdf8); border-radius: 6px; }}
  .col-lbl {{ font-size: 11px; color: #334155; font-weight: 600; text-align: center; }}
  .pie-wrap {{ display: flex; align-items: center; gap: 18px; flex-wrap: wrap; }}
  .legend {{ display: flex; flex-direction: column; gap: 6px; font-size: 12.5px; }}
  .leg-item {{ display: flex; align-items: center; gap: 8px; }}
  .dot {{ width: 11px; height: 11px; border-radius: 50%; display: inline-block; }}
  .assistant-card {{
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 18px; position: sticky; top: 18px; box-shadow: 0 2px 6px rgba(15,23,42,0.05);
    display: flex; flex-direction: column; gap: 12px;
  }}
  .assistant-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; flex-wrap: wrap; }}
  .assistant-head h2 {{ margin: 0; font-size: 16px; color: #0f172a; }}
  .assistant-sub {{ margin: 2px 0 0; font-size: 12px; color: var(--muted); }}
  .assistant-pill {{ background: #e0f2fe; color: #0369a1; font-size: 11.5px; font-weight: 700; padding: 4px 9px; border-radius: 999px; }}
  .assistant-pill.ready {{ background: #dcfce7; color: #166534; }}
  .assistant-form {{ display: flex; gap: 8px; }}
  .assistant-form input {{ flex: 1; min-width: 0; padding: 10px 12px; border: 1px solid var(--border); border-radius: 8px; font-size: 13.5px; }}
  .chips {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .chip {{ background: #f1f5f9; color: #334155; border: 1px solid var(--border); font-size: 11.5px; font-weight: 600; padding: 5px 9px; border-radius: 999px; }}
  .chip:hover {{ background: #e2e8f0; color: #0f172a; }}
  .assistant-log {{ display: flex; flex-direction: column; gap: 10px; max-height: 430px; overflow-y: auto; }}
  .qa-msg {{ background: var(--soft); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; font-size: 13px; line-height: 1.48; }}
  .qa-q {{ font-weight: 700; color: #0f172a; margin-bottom: 5px; }}
  .qa-a {{ color: #1e293b; }}
  .qa-meta {{ margin-top: 6px; font-size: 11px; color: var(--muted); }}
  @media (max-width: 1100px) {{
    .workspace {{ grid-template-columns: 1fr; }}
    .assistant-card {{ position: static; }}
    .stats {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  }}
  @media (max-width: 820px) {{
    .app-shell {{ grid-template-columns: 1fr; }}
    .sidebar {{ border-right: none; border-bottom: 1px solid #1e293b; }}
  }}
</style>
</head>
<body>
<div class="app-shell">
  <aside class="sidebar">
    <div class="brand">
      <div class="brand-icon">🌦️</div>
      <div>
        <h1>Climate Data Lakehouse</h1>
        <p>Bronze → Silver → Gold · SCD2</p>
      </div>
    </div>

    <div class="side-section">
      <div class="side-label">Workspace Views</div>
      <button type="button" class="nav-btn {'active' if active_tab == 'overview' else ''}" onclick="showTab('overview', this)">📊 Overview &amp; Gold Data</button>
      <button type="button" class="nav-btn {'active' if active_tab == 'analytics' else ''}" onclick="showTab('analytics', this)">🔎 SQL Analytics (6)</button>
      <button type="button" class="nav-btn {'active' if active_tab == 'quality' else ''}" onclick="showTab('quality', this)">🛡️ SCD Type 2 &amp; Quality</button>
      <button type="button" class="nav-btn {'active' if active_tab == 'history' else ''}" onclick="showTab('history', this)">🕒 History (<span id="history-count">{len(history_rows)}</span>)</button>
    </div>

    <div class="side-section">
      <div class="side-label">Pipeline Ingestion</div>
      <div class="side-card">
        <form action="/sample" method="POST" style="margin:0;">
          <button type="submit" class="btn-secondary">⚡ Run Sample Data</button>
        </form>
        <div class="file-drop">
          <input type="file" id="file" accept=".csv,.json,.parquet">
        </div>
        <button type="button" id="upload-btn" class="btn-full" onclick="upload()">Upload &amp; Run</button>
      </div>
    </div>

    <div class="side-section" style="margin-top:auto;">
      <div class="side-label">Runtime Stack</div>
      <div class="side-card" style="font-size:12px; color:#cbd5e1; gap:5px;">
        <div><b>Engine:</b> Medallion Python</div>
        <div><b>AI:</b> LangGraph + Ollama (qwen3:4b)</div>
        <div><b>Warehouse:</b> Snowflake</div>
      </div>
    </div>
  </aside>

  <main class="main">
    <div class="topbar">
      <div class="topbar-title">
        <h2>Lakehouse Operations &amp; Analytics</h2>
        <p>Automated validation, quarantine isolation, Gold aggregations, and AI dataset Q&amp;A</p>
      </div>
      <div class="pill-row">
        <span class="badge">{run_badge}</span>
        <span class="badge {'ok' if sf_ok else 'warn'}">Snowflake: {html.escape(sf_status)}</span>
        {f'<span class="badge">👤 {html.escape(username)}</span><form action="/logout" method="POST" style="margin:0;"><button type="submit" style="background:#334155;padding:6px 12px;font-size:12.5px;">Logout</button></form>' if username else ''}
      </div>
    </div>

    {notice}
    <div id="upload-status" class="notice error" style="display:none;"></div>

    <div class="stats">
      <div class="stat"><span>Bronze Rows</span><b>{metadata.get('bronze_rows', 0):,}</b></div>
      <div class="stat"><span>Silver Validated</span><b>{metadata.get('silver_rows', 0):,}</b></div>
      <div class="stat warn"><span>Rejected Rows</span><b>{metadata.get('rejected_rows', 0):,}</b></div>
      <div class="stat info"><span>Cities Tracked</span><b>{len(summary):,}</b></div>
      <div class="stat info"><span>SCD2 Versions</span><b>{len(scd):,}</b></div>
    </div>

    <div class="workspace">
      <div class="workspace-main">
        <div id="overview" class="panel {'active' if active_tab == 'overview' else ''}">
          <div class="card">
            <div class="card-head">
              <h2>City Summary (Gold)</h2>
            </div>
            {render_table(summary, limit=0)}
          </div>
          <div class="card" id="daily">
            <div class="card-head">
              <h2>Daily Climate Data (Gold)</h2>
            </div>
            {pager}
            {render_table(daily, start=start, limit=page_size)}
          </div>
        </div>

        <div id="analytics" class="panel {'active' if active_tab == 'analytics' else ''}">
          <div class="card">
            <div class="card-head">
              <h2>SQL Analytics (6 Queries)</h2>
            </div>
            <div class="analytics-grid">
              {analytics_cards}
            </div>
          </div>
        </div>

        <div id="quality" class="panel {'active' if active_tab == 'quality' else ''}">
          <div class="card">
            <div class="card-head">
              <h2>City SCD Type 2 History (Gold)</h2>
            </div>
            {render_table(list(reversed(scd)), limit=20)}
          </div>
          <div class="card">
            <div class="card-head">
              <h2>Rejected Records (Quarantine)</h2>
            </div>
            {render_table(rejected, limit=50)}
          </div>
        </div>

        <div id="history" class="panel {'active' if active_tab == 'history' else ''}">
          <div class="card">
            <div class="card-head">
              <h2>🕒 Saved Chat History ({html.escape(username) if username else 'Guest'})</h2>
              <form action="/history/clear" method="POST" style="margin:0;">
                <button type="submit" style="background:#ef4444;padding:7px 12px;font-size:12.5px;">Clear History</button>
              </form>
            </div>
            <div id="history-list" class="assistant-log" style="max-height:none;">
              {history_html}
            </div>
          </div>
        </div>
      </div>

      <aside class="assistant-card" id="assistant-panel">
        <div class="assistant-head">
          <div>
            <h2>🤖 Cleaned Dataset Assistant (LangGraph)</h2>
            <p class="assistant-sub">Ask questions about validated Silver &amp; Gold tables</p>
          </div>
          <span class="assistant-pill {'ready' if assistant_ready else ''}">{'Ready · ' + f'{len(silver):,} rows' if assistant_ready else 'Run validation first'}</span>
        </div>
        <form class="assistant-form" onsubmit="askAssistant(event)">
          <input type="text" id="assistant-input" placeholder="Ask about cities, rainfall, quality..." {'disabled' if not assistant_ready else ''}>
          <button type="submit" id="assistant-btn" {'disabled' if not assistant_ready else ''}>Ask</button>
        </form>
        <div class="chips">
          <button type="button" class="chip" onclick="quickAsk('Which city is hottest?')" {'disabled' if not assistant_ready else ''}>Hottest city?</button>
          <button type="button" class="chip" onclick="quickAsk('Which city had the most rainfall?')" {'disabled' if not assistant_ready else ''}>Most rainfall?</button>
          <button type="button" class="chip" onclick="quickAsk('Why were rows rejected?')" {'disabled' if not assistant_ready else ''}>Rejected rows?</button>
          <button type="button" class="chip" onclick="quickAsk('Show SCD Type 2 bands')" {'disabled' if not assistant_ready else ''}>SCD2 bands</button>
        </div>
        <div id="assistant-log" class="assistant-log">
          {assistant_seed_html}
        </div>
      </aside>
    </div>
  </main>
</div>

<script>
function showTab(id, btn) {{
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(t => t.classList.remove('active'));
  document.getElementById(id).classList.add('active');
  btn.classList.add('active');
}}

function showUploadError(msg) {{
  const box = document.getElementById("upload-status");
  box.textContent = msg || "Upload failed.";
  box.style.display = "block";
}}

async function upload() {{
  const box = document.getElementById("upload-status");
  box.style.display = "none";
  const file = document.getElementById("file").files[0];
  if (!file) return showUploadError("Select a CSV, JSON, or Parquet file first.");
  const btn = document.getElementById("upload-btn");
  btn.disabled = true;
  btn.textContent = "Running...";
  try {{
    const response = await fetch("/upload?filename=" + encodeURIComponent(file.name), {{
      method: "POST",
      body: file
    }});
    if (response.ok) {{
      location.href = "/?msg=Pipeline+completed";
      return;
    }}
    const text = (await response.text()).trim();
    showUploadError(text || ("Upload failed (HTTP " + response.status + ")."));
  }} catch (err) {{
    showUploadError("Upload failed: " + (err && err.message ? err.message : "Network error"));
  }} finally {{
    btn.disabled = false;
    btn.textContent = "Upload & Run";
  }}
}}
function quickAsk(text) {{
  const input = document.getElementById("assistant-input");
  input.value = text;
  askAssistant(new Event("submit"));
}}

async function askAssistant(event) {{
  event.preventDefault();
  const input = document.getElementById("assistant-input");
  const btn = document.getElementById("assistant-btn");
  const log = document.getElementById("assistant-log");
  const question = input.value.trim();
  if (!question) return;
  btn.disabled = true;
  btn.textContent = "Thinking...";
  try {{
    const response = await fetch("/ask", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ question }})
    }});
    const payload = await response.json();
    const item = document.createElement("div");
    item.className = "qa-msg";
    const qEl = document.createElement("div");
    qEl.className = "qa-q";
    qEl.textContent = "Q: " + question;
    const aEl = document.createElement("div");
    aEl.className = "qa-a";
    aEl.textContent = payload.answer || payload.error || "No answer returned.";
    item.appendChild(qEl);
    item.appendChild(aEl);
    if (payload.engine) {{
      const metaEl = document.createElement("div");
      metaEl.className = "qa-meta";
      const t = payload.timings || {{}};
      const perf = t.total_ms !== undefined
        ? ` | Cache: ${{payload.cache_status || 'miss'}} (${{payload.cache_backend || 'memory'}}) | Total: ${{t.total_ms}} ms (Ctx: ${{t.context_ms || 0}} ms, NLU: ${{t.llm_nlu_ms || 0}} ms, SQL: ${{t.sql_ms || 0}} ms, LLM: ${{t.llm_answer_ms || 0}} ms)`
        : "";
      metaEl.textContent = "Engine: " + payload.engine + perf;
      item.appendChild(metaEl);
    }}
    log.prepend(item);
    const histList = document.getElementById("history-list");
    if (histList) {{
      const emptyMsg = histList.querySelector(".empty");
      if (emptyMsg) emptyMsg.remove();
      histList.prepend(item.cloneNode(true));
      const cnt = document.getElementById("history-count");
      if (cnt) cnt.textContent = String(parseInt(cnt.textContent || "0", 10) + 1);
    }}
    input.value = "";
  }} catch (err) {{
    const item = document.createElement("div");
    item.className = "qa-msg";
    item.textContent = "Assistant error: " + (err && err.message ? err.message : "Network error");
    log.prepend(item);
  }} finally {{
    btn.disabled = false;
    btn.textContent = "Ask";
  }}
}}
</script>
</body>
</html>"""


class AppHandler(BaseHTTPRequestHandler):
    def send_page(self, content, status=200):
        data = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, payload, status=200):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, location, cookie_header=None):
        self.send_response(303)
        self.send_header("Location", location)
        if cookie_header:
            self.send_header("Set-Cookie", cookie_header)
        self.end_headers()

    def _read_form(self):
        size = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(size).decode("utf-8") if size else ""
        parsed = parse_qs(raw, keep_blank_values=True)
        return {k: v[0] for k, v in parsed.items()}

    def do_GET(self):
        query = urlparse(self.path)
        if query.path == "/health":
            self.send_page("OK", 200)
            return

        user = get_current_user(self.headers)
        if query.path == "/login":
            if user:
                self._redirect("/")
                return
            params = parse_qs(query.query)
            self.send_page(
                render_login_page(
                    error=params.get("err", [""])[0],
                    notice=params.get("msg", [""])[0],
                    mode=params.get("mode", ["login"])[0],
                )
            )
            return

        if query.path not in ("/", "/history"):
            self.send_page("Page not found", 404)
            return

        if not user:
            self._redirect("/login")
            return

        params = parse_qs(query.query)
        message = params.get("msg", [""])[0]
        active_tab = "history" if query.path == "/history" else params.get("tab", ["overview"])[0]
        try:
            page = int(params.get("page", ["1"])[0])
        except ValueError:
            page = 1
        self.send_page(render_page(message, page, username=user, active_tab=active_tab))

    def do_POST(self):
        path = urlparse(self.path)
        try:
            if path.path == "/login":
                form = self._read_form()
                user = authenticate_user(form.get("username", ""), form.get("password", ""))
                if not user:
                    self.send_page(render_login_page(error="Invalid username or password."), 401)
                    return
                token = create_session_token(user)
                self._redirect("/", f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/")
                return

            if path.path == "/register":
                form = self._read_form()
                ok, info = register_user(form.get("username", ""), form.get("password", ""))
                if not ok:
                    self.send_page(render_login_page(error=info, mode="register"), 400)
                    return
                token = create_session_token(info)
                self._redirect("/?msg=Account+created", f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/")
                return

            if path.path == "/logout":
                self._redirect("/login?msg=Signed+out", f"{SESSION_COOKIE_NAME}=; Max-Age=0; HttpOnly; SameSite=Lax; Path=/")
                return

            user = get_current_user(self.headers)
            if not user:
                if path.path == "/ask":
                    self.send_json({"error": "Please sign in first."}, 401)
                elif path.path == "/upload":
                    self.send_page("Please sign in first.", 401)
                else:
                    self._redirect("/login")
                return

            if path.path == "/history/clear":
                clear_chat_history(user)
                self._redirect("/?tab=history&msg=Chat+history+cleared")
            elif path.path == "/sample":
                run_pipeline(generate())
                self._redirect("/?msg=Sample+completed")
            elif path.path == "/upload":
                filename = Path(parse_qs(path.query).get("filename", ["upload.csv"])[0]).name
                if Path(filename).suffix.lower() not in [".csv", ".json", ".parquet"]:
                    self.send_page("Only CSV, JSON, and Parquet files are supported.", 400)
                    return
                size = int(self.headers.get("Content-Length", 0))
                if size > 10 * 1024 * 1024:
                    self.send_page("File must be smaller than 10 MB.", 400)
                    return
                content = self.rfile.read(size)
                folder = DATA_DIR / "bronze" / "manual_uploads"
                folder.mkdir(parents=True, exist_ok=True)
                target = folder / filename
                target.write_bytes(content)
                run_pipeline(target)
                self.send_page("Pipeline completed successfully.")
            elif path.path == "/ask":
                size = int(self.headers.get("Content-Length", 0))
                if size > 64 * 1024:
                    self.send_json({"error": "Question is too long."}, 400)
                    return
                raw_body = self.rfile.read(size).decode("utf-8") if size else "{}"
                body = json.loads(raw_body or "{}")
                question = body.get("question", "")
                result = ask_dataset_assistant(question)
                if question.strip():
                    append_chat_message(user, question.strip(), result)
                self.send_json(result, 200)
            else:
                self.send_page("Page not found", 404)
        except Exception as exc:
            self.send_page(f"Pipeline failed: {exc}", 500)

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    print(f"Open http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), AppHandler).serve_forever()
