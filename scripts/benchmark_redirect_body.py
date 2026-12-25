"""Compare two versions of services/url_safety.py on one loopback HTTP server."""

import argparse
import importlib.util
import socket
import statistics
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/ok":
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"OK")
            return

        self.send_response(302)
        self.send_header("Location", "/ok")
        slow = self.path == "/slow"
        self.send_header("Content-Length", "65536" if slow else "0")
        self.end_headers()
        if slow:
            try:
                for _ in range(64):
                    self.wfile.write(b"x" * 1024)
                    time.sleep(0.020)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True


def load_fetcher(name, path, server_port):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)

    def resolve_fixture(host, port):
        if (host, port) != ("127.0.0.1", server_port):
            raise AssertionError("unexpected fixture destination")
        return ((socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, (host, port)),)

    module._resolve_host = resolve_fixture
    return module.request_public_http_url


def benchmark(before, after, samples, control_samples):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        fetchers = [
            load_fetcher(name, path, server.server_port)
            for name, path in [("before", before), ("after", after)]
        ]
        base = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            for path, count in [
                ("/ok", control_samples),
                ("/empty", control_samples),
                ("/slow", samples),
            ]:
                durations = [[], []]
                for sample in range(count):
                    order = (0, 1) if sample % 2 == 0 else (1, 0)
                    for index in order:
                        start = time.perf_counter()
                        response = fetchers[index](base + path)
                        durations[index].append((time.perf_counter() - start) * 1000)
                        assert (response.status, response.url, response.body) == (
                            200,
                            base + "/ok",
                            b"OK",
                        )
                original, fixed = map(statistics.median, durations)
                print(
                    f"{path}  before {original:.3f} ms  after {fixed:.3f} ms"
                    f"  {original / fixed:.2f}x"
                )
                for name, values in zip(("before", "after"), durations):
                    print(f"  {name} ms: " + ", ".join(f"{v:.3f}" for v in values))
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="path to the original url_safety.py")
    parser.add_argument(
        "--after",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "services/url_safety.py",
    )
    parser.add_argument("--samples", type=int, default=7)
    parser.add_argument("--control-samples", type=int, default=101)
    args = parser.parse_args()
    if min(args.samples, args.control_samples) < 1:
        parser.error("sample counts must be positive")
    benchmark(args.before, args.after, args.samples, args.control_samples)
