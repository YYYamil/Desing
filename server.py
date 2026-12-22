#!/usr/bin/env python3
r"""
Arranque del servidor web de llaveros.

Uso:
  python server.py
  python server.py --host 0.0.0.0 --port 8765 --no-browser
"""

from __future__ import annotations

import argparse
import os
import socketserver
import sys
import threading
import webbrowser
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

from app import application
import core


class ThreadingWSGIServer(socketserver.ThreadingMixIn, WSGIServer):
    daemon_threads = True
    allow_reuse_address = True


class QuietHandler(WSGIRequestHandler):
    def log_message(self, fmt: str, *args: object) -> None:
        sys.stdout.write("[web] " + (fmt % args) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Servidor web para generar llaveros STL.")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"), help="Host de escucha (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")), help="Puerto (default: 8765).")
    parser.add_argument("--no-browser", action="store_true", help="No abrir el navegador automáticamente.")
    args = parser.parse_args(argv)

    if not core.find_openscad():
        print("AVISO: no se encontró OpenSCAD en el PATH; la web abrirá pero no podrá generar STL.", file=sys.stderr)

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{display_host}:{args.port}/"
    print(f"Servidor de llaveros: {url}")
    print(f"Escuchando en: {args.host}:{args.port}")
    print("Ctrl+C para detener.")

    local = args.host in ("127.0.0.1", "localhost", "::1")
    if not args.no_browser and local:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        from waitress import serve  # type: ignore

        serve(application, host=args.host, port=args.port, threads=8)
    except ImportError:
        httpd = ThreadingWSGIServer((args.host, args.port), QuietHandler)
        httpd.set_app(application)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nCerrando...")
        finally:
            httpd.server_close()
    except KeyboardInterrupt:
        print("\nCerrando...")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
