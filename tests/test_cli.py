"""Tests del CLI (DESIGN.md seccion 14, 22): run, search, gate, inspect, verify, trace."""

import json
import os

import pytest

from searchlang.cli import main
from searchlang.vm import encode

TMP = "tmp_cli_test"


@pytest.fixture(autouse=True)
def _tmp(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "results").mkdir()
    (tmp_path / "echo.sl").write_text("IN\nOUT\nIN\nOUT\n", encoding="utf-8")
    (tmp_path / "input.txt").write_bytes(b"HI")


def test_run_command(capsys):
    main(["run", "echo.sl", "input.txt"])
    out = capsys.readouterr().out
    assert "halted" in out
    assert "HI" in out


def test_trace_command(capsys):
    main(["trace", "echo.sl", "input.txt"])
    out = capsys.readouterr().out
    assert "IN" in out and "OUT" in out
    assert "STEP" in out


def test_search_found_and_evidence(capsys):
    main(["search", "both", "--target", "HI", "--program-length", "4",
          "--input-length", "2", "--input-alphabet", "ABHI", "--max-steps", "256",
          "--method", "exhaustive", "--force"])
    out = capsys.readouterr().out
    assert "FOUND" in out
    assert "HI" in out
    files = os.listdir("results")
    assert len(files) == 1
    ev = json.load(open(os.path.join("results", files[0]), encoding="utf-8"))
    assert ev["found"] is True
    assert ev["program"] == "IN OUT INC OUT"
    assert ev["input"] == "H"
    assert ev["output"] == "HI"


def test_search_input_mode_fixed_program(capsys):
    main(["search", "input", "--target", "HI", "--input-length", "2",
          "--input-alphabet", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "--max-steps", "64",
          "--method", "exhaustive", "--program", "echo.sl"])
    out = capsys.readouterr().out
    assert "FOUND" in out
    assert "HI" in out


def test_gate_blocks_huge_space():
    with pytest.raises(SystemExit) as e:
        main(["search", "both", "--target", "HI", "--program-length", "10",
              "--input-length", "8", "--input-alphabet",
              "ABCDEFGHIJKLMNOPQRSTUVWXYZ"])
    assert e.value.code == 2


def test_gate_exhaustive_blocks_without_force():
    with pytest.raises(SystemExit) as e:
        main(["search", "both", "--target", "HI", "--program-length", "4",
              "--input-length", "2", "--input-alphabet",
              "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "--method", "exhaustive"])
    assert e.value.code == 2


def test_gate_force_overrides(capsys):
    main(["search", "both", "--target", "A", "--program-length", "2",
          "--input-length", "1", "--input-alphabet", "ABC", "--max-steps", "16",
          "--method", "exhaustive", "--force"])
    assert "FOUND" in capsys.readouterr().out


def test_verify_command_ok(capsys):
    main(["search", "both", "--target", "A", "--program-length", "2",
          "--input-length", "1", "--input-alphabet", "ABC", "--max-steps", "16",
          "--method", "exhaustive"])
    f = os.listdir("results")[0]
    main(["verify", os.path.join("results", f)])
    assert "VERIFY OK" in capsys.readouterr().out


def test_verify_command_detects_tampering(tmp_path):
    main(["search", "both", "--target", "A", "--program-length", "2",
          "--input-length", "1", "--input-alphabet", "ABC", "--max-steps", "16",
          "--method", "exhaustive"])
    f = os.path.join("results", os.listdir("results")[0])
    ev = json.load(open(f, encoding="utf-8"))
    ev["output"] = "TAMPERED"
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(ev), encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        main(["verify", str(tampered)])
    assert e.value.code == 1


def test_inspect_command(capsys):
    main(["search", "both", "--target", "A", "--program-length", "2",
          "--input-length", "1", "--input-alphabet", "ABC", "--max-steps", "16",
          "--method", "exhaustive"])
    f = os.path.join("results", os.listdir("results")[0])
    main(["inspect", f])
    out = capsys.readouterr().out
    assert "VERIFY" in out and "evidence_hash" in out


def test_no_command_prints_help(capsys):
    with pytest.raises(SystemExit) as e:
        main([])
    assert e.value.code == 1
    assert "usage" in capsys.readouterr().out.lower()
