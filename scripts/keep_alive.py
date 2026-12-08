import argparse
import os
import time
import urllib.error
import urllib.request

DEFAULT_URL = os.getenv("RENDER_APP_URL", "https://climate-5uni.onrender.com/")


def ping(url: str = DEFAULT_URL, timeout: int = 30) -> int:
    """Send a GET request to keep the web service awake and return the HTTP status code."""
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "keep-alive-pinger/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status


def main() -> None:
    parser = argparse.ArgumentParser(description="Ping the Render web app to keep it active.")
    parser.add_argument("--url", default=DEFAULT_URL, help="Target URL to ping")
    parser.add_argument("--interval", type=int, default=120, help="Seconds between pings when --loop is set")
    parser.add_argument("--loop", action="store_true", help="Continuously ping every --interval seconds")
    args = parser.parse_args()

    while True:
        try:
            status = ping(args.url)
            print(f"Ping {args.url} -> HTTP {status}")
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"Ping {args.url} failed: {exc}")
            if not args.loop:
                raise SystemExit(1) from exc

        if not args.loop:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()

