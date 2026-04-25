import http.server
import os
import socket
import socketserver
import subprocess
import threading
import time
import webbrowser
from pathlib import Path

VISUALIZER_DIST = Path(__file__).parent.parent / "visualizer_dist"
VIS_PORT = 5173  # default Vite dev server port (fallback)

# Keep strong references so servers/processes stay alive
_running_instances: list[dict] = []


def is_port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("localhost", port)) != 0


def _get_free_port() -> int:
    # Bind to port 0 to let OS pick an available port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("localhost", 0))
        return int(s.getsockname()[1])


class CORSHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Adds CORS headers so the Vite frontend can fetch local log files."""

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        super().end_headers()

    def log_message(self, format, *args):
        pass  # suppress request logs


def start_file_server(serve_dir: Path, port: int | None = None) -> int:
    """Start a dedicated background CORS file server for serve_dir. Returns the chosen port."""
    serve_dir = serve_dir.resolve()
    chosen_port = int(port) if port is not None else _get_free_port()

    handler = lambda *args, **kwargs: CORSHTTPRequestHandler(*args, directory=str(serve_dir), **kwargs)
    httpd = socketserver.TCPServer(("localhost", chosen_port), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    _running_instances.append({"type": "file_server", "httpd": httpd, "thread": thread, "dir": serve_dir, "port": chosen_port})
    return chosen_port


def start_visualizer_server(port: int | None = None) -> int:
    """
    Start a dedicated visualizer server instance.

    - Prefer serving the pre-built visualizer dist/ on a fresh port (supports multiple instances).
    - Fallback: launch Vite dev server on a fresh port (also supports multiple instances).

    Returns the chosen port.
    """
    chosen_port = int(port) if port is not None else _get_free_port()

    if VISUALIZER_DIST.exists() and (VISUALIZER_DIST / "index.html").exists():
        dist_dir = str(VISUALIZER_DIST)

        def serve_static():
            handler = lambda *a, **kw: http.server.SimpleHTTPRequestHandler(*a, directory=dist_dir, **kw)
            with socketserver.TCPServer(("localhost", chosen_port), handler) as httpd:
                httpd.serve_forever()

        thread = threading.Thread(target=serve_static, daemon=True)
        thread.start()
        _running_instances.append({"type": "visualizer_static", "thread": thread, "port": chosen_port})
        return chosen_port

    # Fall back to Vite dev server
    vis_src = Path(__file__).parent.parent / "vendor" / "xeeshan_backtester" / "visualizer"
    if not vis_src.exists():
        raise FileNotFoundError(f"Visualizer source not found: {vis_src}")

    # Vite supports custom ports. "--strictPort" avoids silently switching ports.
    vite_proc = subprocess.Popen(
        ["npm", "run", "dev", "--", "--port", str(chosen_port), "--strictPort"],
        cwd=str(vis_src),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=(os.name == "nt"),
    )
    time.sleep(3)
    _running_instances.append({"type": "visualizer_vite", "proc": vite_proc, "port": chosen_port})
    return chosen_port


def open_for_log(log_path: Path):
    """Open the visualizer in the browser with the log file auto-loaded."""
    run_dir = log_path.parent
    filename = log_path.name

    file_port = start_file_server(run_dir)
    time.sleep(0.5)
    vis_port = start_visualizer_server()
    time.sleep(1)

    file_url = f"http://localhost:{file_port}/{filename}"
    # Xeeshan's visualizer uses the ?open= query param to auto-load a log URL
    vis_url = f"http://localhost:{vis_port}/?open={file_url}"

    webbrowser.open(vis_url)
    print(f"  Visualizer: {vis_url}")
    print(f"  File server: {file_url}")


def open_for_dashboard(dashboard_json_path: Path):
    """Open the visualizer with a Monte Carlo dashboard.json auto-loaded."""
    run_dir = dashboard_json_path.parent
    file_port = start_file_server(run_dir)
    time.sleep(0.5)
    vis_port = start_visualizer_server()
    time.sleep(1)

    file_url = f"http://localhost:{file_port}/{dashboard_json_path.name}"
    vis_url = f"http://localhost:{vis_port}/?open={file_url}"

    webbrowser.open(vis_url)
    print(f"  Dashboard visualizer: {vis_url}")
