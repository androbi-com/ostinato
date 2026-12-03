"""Ostinato's own settings: settings.json, with environment variables on top."""
import json

from ostinato import settings as S


def test_defaults_file_and_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("OSTINATO_CONFIG_DIR", str(tmp_path))
    for var in S.ENV.values():
        monkeypatch.delenv(var, raising=False)
    assert S.get("staff_names") is False and S.get("http_port") == 5317 and S.get("auto_virtual") is True

    conf = S.Settings.save({"staff_names": True, "http_port": 80, "log_level": "debug", "midi_port": " FM-1 "})
    assert (tmp_path / "settings.json").exists()
    assert conf.values["http_port"] == 5317 and any("http_port" in n for n in conf.notes)  # (out of range)
    assert S.get("staff_names") is True and S.get("log_level") == "DEBUG" and S.get("midi_port") == "FM-1"
    assert json.loads((tmp_path / "settings.json").read_text())["_doc"]  # (the comments kept)

    monkeypatch.setenv("OSTINATO_STAFF_NAMES", "0")
    monkeypatch.setenv("OSTINATO_HTTP_PORT", "5400")
    assert S.get("staff_names") is False and S.get("http_port") == 5400
    assert any("OSTINATO_HTTP_PORT" in n for n in S.Settings.describe()["notes"])

    S.Settings.reset()
    monkeypatch.delenv("OSTINATO_STAFF_NAMES")
    assert S.get("staff_names") is False and not (tmp_path / "settings.json").exists()
