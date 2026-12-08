"""Start the 拾页 Python HTTP server inside the Android app."""

from __future__ import annotations

import os
import threading
import time
import traceback

_lock = threading.Lock()
_server = None


def start(data_dir: str, static_dir: str) -> bool:
    """Start one local server and return immediately.

    The app uses a fixed loopback port.  Android's WebView and the native sync
    client both talk to 127.0.0.1:8765, so the Python side must not scan to a
    different port.
    """
    global _server
    with _lock:
        if _server is not None:
            return True
        os.environ["SHIYE_DATA_DIR"] = str(data_dir)
        os.environ["SHIYE_STATIC_DIR"] = str(static_dir)

        import logutil
        import server
        import store

        logutil.setup()
        store.ensure_dirs()
        store.purge_trash()

        # Android may kill and restart the process while old sockets linger in
        # TIME_WAIT; allow rebinding the fixed loopback port.
        class AndroidReaderServer(server.ReaderServer):
            allow_reuse_address = True
            allow_reuse_port = True

        srv = None
        last_error = None
        for _attempt in range(5):
            try:
                srv = AndroidReaderServer(("127.0.0.1", 8765), server.Handler)
                break
            except OSError as exc:
                last_error = exc
                time.sleep(0.4)
        if srv is None:
            try:
                with open(os.path.join(data_dir, "boot_error.txt"), "w",
                          encoding="utf-8") as handle:
                    traceback.print_exc(file=handle)
            except OSError:
                pass
            raise last_error or OSError("cannot bind local server")
        srv.daemon_threads = True
        _server = srv
        thread = threading.Thread(
            target=srv.serve_forever,
            kwargs={"poll_interval": 0.4},
            name="shiye-http",
            daemon=True,
        )
        thread.start()
        return True


def stop() -> None:
    global _server
    with _lock:
        srv = _server
        _server = None
    if srv is not None:
        srv.shutdown()
        srv.server_close()
