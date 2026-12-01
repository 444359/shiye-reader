"""Seed the local library with one web article, one EPUB and one HTML folder."""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import api_test as t  # noqa: E402


def main() -> None:
    status, _, body = t.request(
        "/api/import/url",
        method="POST",
        payload={"url": "http://127.0.0.1:8899/index.html"},
    )
    print(status, body.decode("utf-8"))

    for name in ("sample.epub", "山中来信.zip"):
        path = t.FIX / name
        payload, headers = t.multipart_upload(
            [(name, path.read_bytes())], [name]
        )
        status, _, body = t.request(
            "/api/import/upload", method="POST", payload=payload, headers=headers
        )
        print(status, body.decode("utf-8"))


if __name__ == "__main__":
    main()
