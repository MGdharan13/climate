import html
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from scripts.generate_sample_data import generate
from src.analytics import get_sql_analytics
from src.config import DATA_DIR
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


def render_page(message="", page=1):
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

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Climate Data Lakehouse</title>
<style>
  :root {{ --ink: #0f172a; --muted: #64748b; --teal: #0f766e; --bg: #f1f5f9; --card: #ffffff; --border: #e2e8f0; }}
  * {{ box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }}
  body {{ margin: 0; background: var(--bg); color: var(--ink); }}
  .wrap {{ max-width: 1140px; margin: 24px auto; padding: 0 18px; }}
  .hero {{ background: linear-gradient(115deg, #0f2942, #0f766e); color: #fff; padding: 24px 28px; border-radius: 14px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }}
  .hero h1 {{ margin: 0; font-size: 26px; }}
  .hero p {{ margin: 4px 0 0; color: #cbd5e1; font-size: 14px; }}
  .badge {{ background: rgba(255,255,255,0.16); padding: 6px 12px; border-radius: 999px; font-size: 13px; }}
  .notice {{ background: #dcfce7; color: #166534; padding: 12px 16px; border-radius: 10px; margin-top: 16px; font-weight: 500; }}
  .notice.error {{ background: #fee2e2; color: #991b1b; }}
  .actions {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 20px; margin: 16px 0; display: flex; gap: 14px; flex-wrap: wrap; align-items: center; justify-content: space-between; }}
  .upload-box {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }}
  button, .btn-link {{ background: var(--teal); color: #fff; border: none; padding: 9px 16px; border-radius: 8px; cursor: pointer; font-weight: 600; font-size: 14px; text-decoration: none; display: inline-block; }}
  button:hover, .btn-link:hover {{ opacity: 0.92; }}
  .btn-disabled {{ background: #cbd5e1; color: #64748b; padding: 9px 16px; border-radius: 8px; font-weight: 600; font-size: 14px; }}
  .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; margin-bottom: 18px; }}
  .stat {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }}
  .stat span {{ font-size: 13px; color: var(--muted); }}
  .stat b {{ display: block; font-size: 26px; margin-top: 4px; color: var(--ink); }}
  .tabs {{ display: flex; gap: 8px; margin-bottom: 16px; flex-wrap: wrap; }}
  .tab {{ background: var(--card); color: var(--muted); border: 1px solid var(--border); }}
  .tab.active {{ background: var(--teal); color: #fff; border-color: var(--teal); }}
  .panel {{ display: none; }}
  .panel.active {{ display: block; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 20px; margin-bottom: 18px; }}
  .card h2 {{ margin: 0 0 14px; font-size: 18px; color: #0f2942; }}
  .query-card {{ border-top: 1px solid var(--border); padding-top: 16px; margin-top: 16px; }}
  .query-card:first-of-type {{ border-top: none; padding-top: 0; margin-top: 0; }}
  .query-card h3 {{ margin: 0 0 8px; font-size: 15px; }}
  details summary {{ cursor: pointer; color: var(--teal); font-weight: 600; font-size: 13px; margin-bottom: 8px; }}
  pre {{ background: #f8fafc; border: 1px solid var(--border); padding: 12px; border-radius: 8px; overflow-x: auto; font-size: 13px; margin: 6px 0 12px; }}
  .table-wrap {{ overflow-x: auto; border: 1px solid var(--border); border-radius: 8px; max-height: 420px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
  th, td {{ padding: 9px 12px; border-bottom: 1px solid var(--border); text-align: left; white-space: nowrap; }}
  th {{ background: #f8fafc; color: #334155; position: sticky; top: 0; font-weight: 600; }}
  tbody tr:nth-child(even) {{ background: #f8fafc; }}
  .pager {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 12px; }}
  .page-info {{ font-size: 14px; color: var(--muted); }}
  .go-form {{ display: flex; gap: 6px; align-items: center; margin: 0; }}
  .go-form input {{ width: 78px; padding: 8px; border: 1px solid var(--border); border-radius: 8px; }}
  .empty {{ color: var(--muted); font-size: 14px; margin: 8px 0; }}
  .chart {{ background: #f8fafc; border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; margin-bottom: 12px; }}
  .bar-row {{ display: flex; align-items: center; gap: 10px; margin: 6px 0; font-size: 13px; }}
  .bar-label {{ width: 130px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; color: #334155; }}
  .bar-track {{ flex: 1; background: #e2e8f0; height: 14px; border-radius: 7px; overflow: hidden; }}
  .bar-fill {{ height: 100%; background: linear-gradient(90deg, #0f766e, #14b8a6); border-radius: 7px; }}
  .bar-val {{ width: 75px; text-align: right; color: var(--muted); font-variant-numeric: tabular-nums; }}
  .col-chart {{ display: flex; gap: 10px; align-items: flex-end; height: 150px; overflow-x: auto; }}
  .col-item {{ flex: 1; min-width: 54px; display: flex; flex-direction: column; align-items: center; gap: 4px; height: 100%; }}
  .col-val {{ font-size: 11px; color: var(--muted); }}
  .col-track {{ flex: 1; width: 26px; background: #e2e8f0; border-radius: 6px; display: flex; align-items: flex-end; overflow: hidden; }}
  .col-fill {{ width: 100%; background: linear-gradient(180deg, #0284c7, #38bdf8); border-radius: 6px; }}
  .col-lbl {{ font-size: 11px; color: #334155; font-weight: 600; text-align: center; }}
  .pie-wrap {{ display: flex; align-items: center; gap: 20px; flex-wrap: wrap; }}
  .legend {{ display: flex; flex-direction: column; gap: 6px; font-size: 13px; }}
  .leg-item {{ display: flex; align-items: center; gap: 8px; }}
  .dot {{ width: 12px; height: 12px; border-radius: 50%; display: inline-block; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="hero">
    <div>
      <h1>🌦️ Climate Data Lakehouse</h1>
      <p>Bronze → Silver → Gold Pipeline · Snowflake &amp; SCD Type 2</p>
    </div>
    <div class="badge">{run_badge}</div>
  </div>

  {notice}
  <div id="upload-status" class="notice error" style="display:none;"></div>

  <div class="actions">
    <form action="/sample" method="POST" style="margin:0;"><button type="submit">Run Sample Data</button></form>
    <div class="upload-box">
      <input type="file" id="file" accept=".csv,.json,.parquet">
      <button type="button" id="upload-btn" onclick="upload()">Upload &amp; Run</button>
    </div>
  </div>

  <div class="stats">
    <div class="stat"><span>Bronze Rows</span><b>{metadata.get('bronze_rows', 0):,}</b></div>
    <div class="stat"><span>Silver Rows</span><b>{metadata.get('silver_rows', 0):,}</b></div>
    <div class="stat"><span>Rejected Rows</span><b>{metadata.get('rejected_rows', 0):,}</b></div>
    <div class="stat"><span>Cities</span><b>{len(summary):,}</b></div>
    <div class="stat"><span>Snowflake</span><b style="font-size:15px;">{html.escape(str(metadata.get('snowflake_status', 'Not run')))}</b></div>
  </div>

  <div class="tabs">
    <button type="button" class="tab active" onclick="showTab('overview', this)">Overview &amp; Daily Data</button>
    <button type="button" class="tab" onclick="showTab('analytics', this)">SQL Analytics (6 Queries)</button>
    <button type="button" class="tab" onclick="showTab('quality', this)">SCD Type 2 &amp; Quality</button>
  </div>

  <div id="overview" class="panel active">
    <div class="card">
      <h2>City Summary (Gold)</h2>
      {render_table(summary, limit=0)}
    </div>
    <div class="card" id="daily">
      <h2>Daily Climate Data (Gold)</h2>
      {pager}
      {render_table(daily, start=start, limit=page_size)}
    </div>
  </div>

  <div id="analytics" class="panel">
    <div class="card">
      <h2>SQL Analytics (6 Queries)</h2>
      {analytics_cards}
    </div>
  </div>

  <div id="quality" class="panel">
    <div class="card">
      <h2>City SCD Type 2 History (Gold)</h2>
      {render_table(list(reversed(scd)), limit=20)}
    </div>
    <div class="card">
      <h2>Rejected Records (Quarantine)</h2>
      {render_table(rejected, limit=50)}
    </div>
  </div>
</div>

<script>
function showTab(id, btn) {{
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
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

    def do_GET(self):
        query = urlparse(self.path)
        if query.path == "/health":
            self.send_page("OK", 200)
            return
        if query.path != "/":
            self.send_page("Page not found", 404)
            return
        params = parse_qs(query.query)
        message = params.get("msg", [""])[0]
        try:
            page = int(params.get("page", ["1"])[0])
        except ValueError:
            page = 1
        self.send_page(render_page(message, page))

    def do_POST(self):
        path = urlparse(self.path)
        try:
            if path.path == "/sample":
                run_pipeline(generate())
                self.send_response(303)
                self.send_header("Location", "/?msg=Sample+completed")
                self.end_headers()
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
            else:
                self.send_page("Page not found", 404)
        except Exception as exc:
            self.send_page(f"Pipeline failed: {exc}", 500)

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    print(f"Open http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), AppHandler).serve_forever()
