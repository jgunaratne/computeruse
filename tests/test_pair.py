"""`computeruse pair`: the link in the QR code is the one the access gate accepts."""

from __future__ import annotations

import pytest

from computeruse import config
from computeruse.cli import main


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    # Settings are cached per process, so replace the cached object rather than the environment.
    monkeypatch.setattr(config, "_settings", config.Settings(access_token="tok-1"))


def test_link_for_an_address(tmp_path, capsys):
    assert main(["--data-dir", str(tmp_path), "pair", "--address", "127.0.0.1", "--port", "1"]) == 0
    out = capsys.readouterr()
    assert "http://127.0.0.1:1/?token=tok-1" in out.out
    assert "serve --host 0.0.0.0" in out.err  # nothing is listening, so say how to start it


def test_public_url_needs_a_scheme(tmp_path, capsys):
    assert main(["--data-dir", str(tmp_path), "pair", "--url", "cu.example.com"]) == 2
    assert main(["--data-dir", str(tmp_path), "pair", "--url", "http://127.0.0.1:1/"]) == 0
    assert "http://127.0.0.1:1/?token=tok-1" in capsys.readouterr().out
