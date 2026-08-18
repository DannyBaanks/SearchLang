"""Tests para SEARCHQUINELANG (modo quine)."""

import pytest

from searchlang.search import (encode_candidate, verify_quine, quine_score,
                               beam_search_quine, exhaustive_search_quine,
                               space_sizes)
from searchlang.vm import parse_program, encode


# --- encode_candidate ---

def test_encode_candidate_roundtrip():
    """La serializacion es determinista y unica."""
    program = (encode("IN"), encode("OUT"))
    input_data = b"HI"
    source = encode_candidate(program, input_data)
    
    # Decodificar manualmente
    prog_len = source[0]
    prog_bytes = source[1:1+prog_len]
    input_len = source[1+prog_len]
    input_bytes = source[2+prog_len:]
    
    assert prog_bytes == bytes(program)
    assert input_bytes == input_data
    assert input_len == len(input_data)
    assert prog_len == len(program)


def test_encode_candidate_uniqueness():
    """Diferentes candidatos producen fuentes diferentes."""
    c1 = ((encode("IN"), encode("OUT")), b"HI")
    c2 = ((encode("IN"), encode("OUT")), b"HX")
    c3 = ((encode("INC"), encode("OUT")), b"HI")
    
    s1 = encode_candidate(*c1)
    s2 = encode_candidate(*c2)
    s3 = encode_candidate(*c3)
    
    assert s1 != s2
    assert s1 != s3
    assert s2 != s3


def test_encode_candidate_max_len():
    """Longitudes > 255 fallan (u8 limit)."""
    long_program = tuple([encode("INC")] * 300)
    with pytest.raises(ValueError):
        encode_candidate(long_program, b"")


# --- verify_quine ---

def test_verify_quine_exact_match():
    """Quine valida: output == source, halted."""
    # Programa que emite su propia serializacion
    # En espacio pequeno, no existe quine real conocida para WISA-SEARCH
    # Este test verifica que el verificador funciona correctamente
    program = (encode("HALT"),)  # output = b"", halted
    input_data = b""
    res = verify_quine(program, input_data, max_steps=10)
    
    assert res["halted"] is True
    assert res["quine_match"] is False  # output b"" != source


def test_verify_quine_rejects_near_match():
    """Rechaza output casi igual pero no exacto."""
    program = (encode("OUT"),)  # output = \x00
    input_data = b""
    res = verify_quine(program, input_data, max_steps=10)
    
    assert res["quine_match"] is False  # output != source


def test_verify_quine_rejects_extra_output():
    """Rechaza output con bytes extra."""
    program = (encode("OUT"), encode("OUT"))  # output = \x00\x00
    input_data = b""
    res = verify_quine(program, input_data, max_steps=10)
    
    assert res["quine_match"] is False


def test_verify_quine_rejects_truncated():
    """Rechaza output truncado."""
    program = (encode("OUT"),)  # output = \x00
    input_data = b""
    res = verify_quine(program, input_data, max_steps=10)
    
    assert res["quine_match"] is False


def test_verify_quine_rejects_non_halted():
    """Rechaza candidate que no halta (cut por max_steps)."""
    # Loop infinito: INC, JNZ 0
    program = (encode("INC"), encode("JNZ", 0))
    input_data = b""
    res = verify_quine(program, input_data, max_steps=5)
    
    assert res["halted"] is False
    assert res["quine_match"] is False


# --- quine_score ---

def test_quine_score_exact_dominates():
    """Match exacto domina cualquier aproximacion."""
    program = (encode("HALT"),)
    input_data = b""
    source = b"\x01\x00\x00\x00"  # encode((HALT,), b"")
    
    exact = quine_score(program, b"", source, 1, True, source)
    near = quine_score(program, b"", b"X", 1, True, source)
    
    assert exact > near
    assert exact >= 1_000_000


def test_quine_score_prefix_reward():
    """Progreso incremental hacia source."""
    program = (encode("HALT"),)
    input_data = b""
    source = b"HELLO"
    
    p4 = quine_score(program, b"", b"HELL", 1, True, source)
    p3 = quine_score(program, b"", b"HEL", 1, True, source)
    p1 = quine_score(program, b"", b"H", 1, True, source)
    
    assert p4 > p3 > p1


def test_quine_score_penalizes_extra():
    """Output con bytes extra penalizado."""
    program = (encode("HALT"),)
    input_data = b""
    source = b"HI"
    
    good = quine_score(program, b"", b"HI", 1, True, source)
    extra = quine_score(program, b"", b"HIX", 1, True, source)
    
    assert good > extra


def test_quine_score_penalizes_truncated():
    """Output truncado penalizado."""
    program = (encode("HALT"),)
    input_data = b""
    source = b"HELLO"
    
    trunc = quine_score(program, b"", b"HELL", 1, True, source)
    shorter = quine_score(program, b"", b"HEL", 1, True, source)
    
    assert trunc > shorter


def test_quine_score_rewards_halt():
    """Halt genuino bonifica."""
    program = (encode("HALT"),)
    input_data = b""
    source = b"X"
    
    halted = quine_score(program, b"", b"X", 1, True, source)
    cut = quine_score(program, b"", b"X", 1, False, source)
    
    assert halted > cut


# --- beam_search_quine ---

def test_beam_search_quine_deterministic():
    """Mismo seed -> mismo resultado."""
    kw = dict(mode="both", max_program_length=2, max_input_length=1,
              alphabet=list(b"ABC"), max_steps=100, beam=16, seed=42)
    
    r1 = beam_search_quine(**kw)
    r2 = beam_search_quine(**kw)
    
    assert (r1.best.program, r1.best.input_data, r1.best.score,
            r1.candidates_evaluated) == (r2.best.program, r2.best.input_data,
                                          r2.best.score, r2.candidates_evaluated)


def test_beam_search_quine_finds_none_in_tiny_space():
    """En espacio minimo no hay quines conocidas -> NOT FOUND."""
    res = beam_search_quine("both", 1, 1, list(b"A"), max_steps=100, beam=16)
    
    assert res.found is False
    assert res.best is not None


# --- exhaustive_search_quine ---

def test_exhaustive_search_quine_order():
    """Orden (len_program, len_input, lex) respetado."""
    res = exhaustive_search_quine("both", 2, 1, list(b"AB"), max_steps=100)
    
    # Si encuentra algo, debe ser el primero en orden documentado
    # En espacio minimo no hay quines, asi que NOT FOUND
    assert res.found is False
    assert res.candidates_evaluated > 0


def test_exhaustive_search_quine_counts_candidates():
    """Cuenta candidatos correctamente."""
    res = exhaustive_search_quine("both", 1, 1, list(b"AB"), max_steps=10)
    # programs: 24^0 + 24^1 = 25
    # inputs: 2^0 + 2^1 = 3
    # total: 25 * 3 = 75
    assert res.candidates_evaluated == 75


# --- space_sizes with quine mode ---

def test_space_sizes_both_mode():
    pspace, ispace, combined = space_sizes(2, 1, list(b"ABC"))
    assert pspace == 1 + 24 + 576  # 24^0 + 24^1 + 24^2
    assert ispace == 1 + 3  # 3^0 + 3^1
    assert combined == pspace * ispace


# --- integracion con verify_evidence ---

def test_evidence_quine_fields():
    """build_evidence incluye campos quine cuando hay source."""
    from searchlang.search import Candidate, build_evidence, verify_quine
    
    program = (encode("HALT"),)
    input_data = b""
    res = verify_quine(program, b"", max_steps=10)
    
    c = type('obj', (object,), {
        'program': program,
        'input_data': b'',
        'output': b'',
        'steps': 1,
        'halted': True,
        'score': 0.0,
        'source': res['source'],
        'quine_match': False,
    })()
    
    class Result:
        target = b""
        mode = "quine"
        method = "exhaustive"
        seed = 0
        randomized = False
        beam_width = 0
        max_program_length = 1
        max_input_length = 1
        alphabet = b"A"
        max_steps = 10
        generations = 0
        candidates_evaluated = 1
        found = False
        best = c
        runtime_s = 0.001
    
    config = {"engine_version": "0.1.0", "source_commit": "test"}
    from searchlang.search import build_evidence
    ev = build_evidence(Result(), config)
    
    assert ev["search_type"] == "quine"
    assert "quine_definition" in ev
    assert "quine_match" in ev
    assert "exact_match" in ev
    assert "source" in ev
    assert ev["program_length"] == 1
    assert ev["input_length"] == 0


# --- CLI tests ---

def test_cli_quine_help():
    from searchlang.cli import main
    import sys
    
    # Test que el modo quine existe en help
    try:
        main(["search", "quine", "--help"])
    except SystemExit as e:
        assert e.code == 0


def test_cli_quine_gate():
    """Gate funciona para quine."""
    from searchlang.cli import main
    import sys
    
    # Espacio grande sin --force -> exit 2
    with pytest.raises(SystemExit) as e:
        main(["search", "quine", "--program-length", "10", "--input-length", "8",
              "--input-alphabet", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"])
    assert e.value.code == 2
    
    # Con --force no falla por gate (pero puede no encontrar quine)
    # No testear ejecucion completa aqui para no ralentizar


if __name__ == "__main__":
    pytest.main([__file__, "-v"])