"""Tests del VM (DESIGN.md secciones 1-3, 22)."""

import pytest

from searchlang.vm import (run, trace, decode, encode, parse_program,
                           program_to_text, OPS, JNZ_BASE, JNZ_TARGETS, VOCAB)


def ins(op, operand=0):
    return encode(op, operand)


# --- encoding / decoding ---

def test_decode_all_opcodes():
    for i, op in enumerate(OPS):
        assert decode(i) == (op, None)


def test_decode_jnz_range():
    for n in range(JNZ_TARGETS):
        assert decode(JNZ_BASE + n) == ("JNZ", n)


def test_decode_invalid():
    with pytest.raises(ValueError):
        decode(VOCAB)
    with pytest.raises(ValueError):
        decode(-1)


def test_encode_jnz_operand_bounds():
    with pytest.raises(ValueError):
        encode("JNZ", JNZ_TARGETS)
    with pytest.raises(ValueError):
        encode("JNZ", -1)


def test_roundtrip():
    for i in range(VOCAB):
        op, operand = decode(i)
        assert encode(op, operand or 0) == i


# --- parser ---

def test_parse_program_basic():
    p = parse_program("INC\nDEC\nJNZ 3\n# comentario\n\nOUT\n")
    assert p == (ins("INC"), ins("DEC"), ins("JNZ", 3), ins("OUT"))


def test_parse_program_errors():
    with pytest.raises(ValueError):
        parse_program("JNZ\n")
    with pytest.raises(ValueError):
        parse_program("FOO\n")


def test_program_to_text_roundtrip():
    p = (ins("IN"), ins("OUT"), ins("JNZ", 9), ins("HALT"))
    assert parse_program(program_to_text(p)) == p


# --- semantica de opcodes ---

def test_inc():
    r = run((ins("INC"), ins("OUT")), b"")
    assert r.output == b"\x01"


def test_inc_wraps_255_to_0():
    prog = (ins("ZERO"), ins("DEC"), ins("OUT"))
    r = run(prog, b"")
    assert r.output == b"\xff"


def test_dec():
    r = run((ins("DEC"), ins("OUT")), b"")
    assert r.output == b"\xff"


def test_left_right():
    # escribe en celda 0, mueve a 1, escribe 1, mueve de vuelta, lee
    prog = (ins("INC"), ins("RIGHT"), ins("INC"), ins("INC"),
            ins("LEFT"), ins("OUT"))
    r = run(prog, b"")
    assert r.output == b"\x01"


def test_pointer_wraps_255_to_0():
    prog = tuple([ins("LEFT")] * 255 + [ins("INC"), ins("OUT")])
    r = run(prog, b"")
    assert r.output == b"\x01"


def test_zero():
    prog = (ins("INC"), ins("INC"), ins("ZERO"), ins("OUT"))
    r = run(prog, b"")
    assert r.output == b"\x00"


def test_in_reads_byte_and_advances():
    prog = (ins("IN"), ins("OUT"), ins("IN"), ins("OUT"))
    r = run(prog, b"HI")
    assert r.output == b"HI"
    assert r.steps == 4


def test_in_eof_is_zero():
    prog = (ins("IN"), ins("IN"), ins("OUT"))
    r = run(prog, b"X")
    assert r.output == b"\x00"


def test_out_emits_current_cell():
    prog = (ins("IN"), ins("OUT"))
    r = run(prog, b"A")
    assert r.output == b"A"
    assert r.halted is True  # fin natural tras OUT (pc fuera de rango)


# --- halt / cut ---

def test_halt_explicit():
    prog = (ins("INC"), ins("HALT"), ins("INC"))
    r = run(prog, b"")
    assert r.output == b""
    assert r.halted is True
    assert r.steps == 2


def test_natural_end_off_program():
    r = run((ins("INC"), ins("OUT")), b"")
    assert r.halted is True
    assert r.output == b"\x01"


def test_cut_at_max_steps():
    # loop infinito real: INC (mem!=0) + JNZ 0
    r = run((ins("INC"), ins("JNZ", 0)), b"", max_steps=10)
    assert r.halted is False
    assert r.steps == 10


def test_empty_program_halts_immediately():
    r = run((), b"")
    assert r.halted is True
    assert r.steps == 0
    assert r.output == b""


# --- JNZ ---

def test_jnz_taken_when_nonzero():
    prog = (ins("INC"), ins("JNZ", 3), ins("INC"), ins("OUT"))
    r = run(prog, b"")
    assert r.output == b"\x01"  # salto a OUT, no pasa por el 2o INC


def test_jnz_not_taken_when_zero():
    prog = (ins("JNZ", 3), ins("INC"), ins("OUT"))
    r = run(prog, b"")
    assert r.output == b"\x01"


def test_loop_terminates():
    # contador en celda 0 = 3; decrementa y salta hasta 0
    prog = (ins("ZERO"), ins("INC"), ins("INC"), ins("INC"),
            ins("JNZ", 5),   # top del loop (saltara a DEC)
            ins("DEC"),
            ins("JNZ", 5),   # si != 0, vuelve al DEC
            ins("OUT"))
    r = run(prog, b"", max_steps=1000)
    assert r.output == b"\x00"
    assert r.halted is True


# --- trace ---

def test_trace_rows():
    rows = trace((ins("IN"), ins("OUT")), b"A")
    assert [t.ins_text for t in rows] == ["IN", "OUT"]
    assert rows[0].consumed == "A"
    assert rows[0].produced == ""
    assert rows[1].produced == "A"
    assert rows[1].step == 2


def test_trace_jnz_text():
    rows = trace((ins("JNZ", 7),), b"", max_steps=3)
    assert rows[0].ins_text == "JNZ 7"


def test_trace_matches_run_output():
    prog = (ins("IN"), ins("OUT"), ins("IN"), ins("OUT"))
    rows = trace(prog, b"HI")
    produced = "".join(t.produced for t in rows)
    assert produced == "HI"
    assert run(prog, b"HI").output == b"HI"


# --- determinismo ---

def test_run_deterministic():
    prog = (ins("IN"), ins("INC"), ins("OUT"))
    a = run(prog, b"A")
    b = run(prog, b"A")
    assert (a.output, a.steps, a.halted) == (b.output, b.steps, b.halted)
