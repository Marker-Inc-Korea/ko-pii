import io
import json
import sys

import pytest

from ko_pii import PolicyProfile, __version__, contains, mask
from ko_pii.cli import _build_parser, main


def test_shortcuts_distinguish_detected_from_blocked():
    text = "010-1234-5678 demo@example.org"
    assert mask(text) == "[전화번호] [이메일]"
    assert mask(text, include=["PHONE"]) == "[전화번호] demo@example.org"
    assert contains(text) and not contains(text, include=["RRN"])
    assert contains("승시나는") and mask("승시나는") == "승시나는"
    assert not contains("")


def test_presets_are_portable_and_explicitly_narrow():
    text = "성명: 홍길동, 전화: 010-1234-5678"
    profile = PolicyProfile.preset("contact")
    assert PolicyProfile.from_dict(profile.to_dict()).fingerprint == profile.fingerprint
    assert profile.process(text).text == "성명: 홍길동, 전화: [전화번호]"
    assert PolicyProfile.preset("identifiers").process(text).text == text
    assert PolicyProfile.preset("redact").process(text).text == mask(text)
    with pytest.raises(ValueError):
        PolicyProfile.preset("unknown")


def test_doctor_no_stdin_or_paths(capsys, monkeypatch):
    assert main(["--doctor"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["core"] == "ok" and payload["version"] == __version__
    assert all(type(value) is bool for value in payload["modules_found"].values())

    def broken(*args):
        raise RuntimeError("private path")
    monkeypatch.setattr(PolicyProfile, "process", broken)
    assert main(["--doctor"]) == 1
    out = capsys.readouterr().out
    assert "private" not in out and json.loads(out)["core"] == "failed"


@pytest.mark.parametrize("args", [
    ["--doctor", "-"], ["--preset", "contact", "--mode", "strict", "-"],
    ["--policy", "a.json", "--preset", "redact", "-"],
    ["--preset", "contact", "--veil-model", "local", "-"],
    ["--batch", "--fail-on-unresolved", "-"],
])
def test_conflicting_flags_rejected_before_read(args):
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2


@pytest.mark.parametrize("fmt, text", [
    ("text", "demo@example.org https://example.org"),
    ("json", '{"contact":"demo@example.org","url":"https://example.org"}'),
    ("jsonl", '{"contact":"demo@example.org"}\n{"url":"https://example.org"}\n'),
])
def test_unresolved_withholds_entire_output(fmt, text, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    output = tmp_path / "output"
    output.write_text("previous")
    audit = tmp_path / "audit"
    assert main(["-", "--format", fmt, "--fail-on-unresolved", "--json-summary",
                 "--output", str(output), "--vault", str(tmp_path / "vault"),
                 "--audit-log", str(audit), "--explain", str(tmp_path / "explain")]) == 3
    captured = capsys.readouterr()
    assert not captured.out and "example.org" not in captured.err
    payload = json.loads(captured.err)
    assert payload["status"] == "withheld" and payload["unresolved"] == 1
    assert output.read_text() == "previous"
    assert "withheld" in audit.read_text()
    assert not (tmp_path / "vault").exists() and not (tmp_path / "explain").exists()


def test_cli_success_and_opt_in(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"x":"demo@example.org"}'))
    assert main(["-", "--format", "json", "--preset", "contact", "--fail-on-unresolved"]) == 0
    assert json.loads(capsys.readouterr().out) == {"x": "[이메일]"}
    monkeypatch.setattr(sys, "stdin", io.StringIO("승시나는"))
    assert main(["-", "--mode", "strict"]) == 0
    assert capsys.readouterr().out.strip() == "승시나는"
    assert not _build_parser().parse_args(["--no-recursive"]).recursive
