
import html
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from scripts.generate_sample_data import generate
from src.config import DATA_DIR
from src.pipeline import read_csv, run_pipeline

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8501"))


# Display records in an HTML table
def render_table(rows, start=0, limit=20):
    if not rows:
        return "<p>No records available.</p>"

    columns = rows[0].keys()

    header = "".join(
        f"<th>{html.escape(str(col))}</th>"
        for col in columns
    )

    body = ""
    end = start + limit if limit else len(rows)

    for row in rows[start:end]:
        cells = "".join(
            f"<td>{html.escape(str(row.get(col, '')))}</td>"
            for col in columns
        )
        body += f"<tr>{cells}</tr>"

    return f"<table><tr>{header}</tr>{body}</table>"


# Create the dashboard page
def render_page(message="", page=1):
    metadata_file = DATA_DIR / "metadata" / "latest_run.json"

    if metadata_file.exists():
        metadata = json.loads(metadata_file.read_text())
    else:
        metadata = {}

    summary = read_csv(DATA_DIR / "gold" / "city_summary")
    daily = read_csv(DATA_DIR / "gold" / "daily_city_climate")
    rejected = read_csv(DATA_DIR / "quarantine" / "rejected_records")
    scd = read_csv(DATA_DIR / "gold" / "dim_city_scd2")

    page_size = 20
    total_pages = max(1, (len(daily) + page_size - 1) // page_size)
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size

    prev_btn = (
        f'<a href="/?page={page - 1}#daily"><button type="button">Previous</button></a>'
        if page > 1 else '<button type="button" disabled style="opacity:0.5">Previous</button>'
    )
    next_btn = (
        f'<a href="/?page={page + 1}#daily"><button type="button">Next</button></a>'
        if page < total_pages else '<button type="button" disabled style="opacity:0.5">Next</button>'
    )
    pager = (
        f'<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:10px;">'
        f'{prev_btn}'
        f'<span>Page {page} of {total_pages} ({len(daily)} rows)</span>'
        f'{next_btn}'
        f'<form method="GET" action="/#daily" style="display:flex;gap:6px;align-items:center;margin:0;">'
        f'<input type="number" name="page" min="1" max="{total_pages}" value="{page}" style="width:80px;padding:8px;">'
        f'<button type="submit">Go</button>'
        f'</form></div>'
        if daily else ""
    )

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Climate Data Lakehouse</title>

        <style>
            body {{
                font-family: Arial, sans-serif;
                max-width: 1000px;
                margin: 30px auto;
                padding: 20px;
                background: #f5f7fa;
            }}

            h1, h2 {{
                color: #155e75;
            }}

            .card {{
                background: white;
                padding: 20px;
                margin: 15px 0;
                border-radius: 10px;
            }}

            button {{
                background: #0f766e;
                color: white;
                padding: 10px 15px;
                border: none;
                border-radius: 5px;
                cursor: pointer;
            }}

            table {{
                width: 100%;
                border-collapse: collapse;
                background: white;
            }}

            th, td {{
                padding: 10px;
                border: 1px solid #ddd;
                text-align: left;
            }}

            th {{
                background: #e0f2fe;
            }}
        </style>
    </head>

    <body>
        <h1>Climate Data Lakehouse</h1>
        <p>Bronze → Silver → Gold</p>

        <div class="card">
            <p>{html.escape(message)}</p>

            <form action="/sample" method="POST">
                <button>Run Sample Data</button>
            </form>

            <br>

            <input type="file" id="file" accept=".csv,.json">
            <button onclick="upload()">Upload & Run</button>
        </div>

        <div class="card">
            <h2>Pipeline Statistics</h2>

            <p>Bronze: {metadata.get('bronze_rows', 0)}</p>
            <p>Silver: {metadata.get('silver_rows', 0)}</p>
            <p>Rejected: {metadata.get('rejected_rows', 0)}</p>
            <p>Cities: {len(summary)}</p>
        </div>

        <div class="card">
            <h2>City Summary</h2>
            {render_table(summary, limit=0)}
        </div>

        <div class="card">
            <h2>City SCD Type 2 History</h2>
            {render_table(list(reversed(scd)), limit=20)}
        </div>

        <div class="card">
            <h2>Rejected Records</h2>
            {render_table(rejected)}
        </div>

        <div class="card" id="daily">
            <h2>Daily Climate Data</h2>
            {pager}
            {render_table(daily, start=start, limit=page_size)}
        </div>

        <script>
            async function upload() {{
                const file = document.getElementById("file").files[0];

                if (!file) {{
                    alert("Select a file first.");
                    return;
                }}

                const response = await fetch(
                    "/upload?filename=" + encodeURIComponent(file.name),
                    {{
                        method: "POST",
                        body: await file.text()
                    }}
                );

                if (response.ok) {{
                    location.href = "/?msg=Pipeline+completed";
                }} else {{
                    alert(await response.text());
                }}
            }}
        </script>
    </body>
    </html>
    """


# Handle browser requests
class AppHandler(BaseHTTPRequestHandler):

    def send_page(self, content, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(content.encode("utf-8"))

    # Open dashboard
    def do_GET(self):
        query = urlparse(self.path)

        if query.path == "/":
            params = parse_qs(query.query)
            message = params.get("msg", [""])[0]
            try:
                page = int(params.get("page", ["1"])[0])
            except ValueError:
                page = 1
            self.send_page(render_page(message, page))
        else:
            self.send_page("Page not found", 404)

    # Run pipeline actions
    def do_POST(self):
        path = urlparse(self.path)

        try:
            if path.path == "/sample":
                run_pipeline(generate())

                self.send_response(303)
                self.send_header("Location", "/?msg=Sample+completed")
                self.end_headers()

            elif path.path == "/upload":
                filename = parse_qs(path.query).get(
                    "filename", ["upload.csv"]
                )[0]

                filename = Path(filename).name

                if Path(filename).suffix.lower() not in [".csv", ".json"]:
                    self.send_page("Only CSV and JSON files are supported.", 400)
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

        except Exception:
            self.send_page("Pipeline failed. Check the terminal for details.", 500)

    def log_message(self, format, *args):
        pass


# Start the web application
if __name__ == "__main__":
    print(f"Open http://{HOST}:{PORT}")

    server = HTTPServer((HOST, PORT), AppHandler)
    server.serve_forever()
