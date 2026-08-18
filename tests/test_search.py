"""Tests de busqueda: scoring, espacio, beam, exhaustive, evidencia, hashes."""

import copy
import json

import pytest

from searchlang.vm import parse_program, encode
from searchlang.search import (Candidate, compute_score, common_prefix_len,
                               space_sizes, beam_search, exhaustive_search,
                               prune_beam, expand_children, sort_key,
                               build_evidence, verify_evidence, sha256_of,
                               DEFAULT_WEIGHTS, VOCAB)

ECHO2 = parse_program("IN\nOUT\nIN\nOUT\n")


# --- prefix / scoring ---

def test_common_prefix_len():
    assert common_prefix_len(b"", b"HI") == 0
    assert common_prefix_len(b"H", b"HI") == 1
    assert common_prefix_len(b"HI", b"HI") == 2
    assert common_prefix_len(b"HI!", b"HI") == 2


def test_exact_match_dominates():
    exact = compute_score((), b"", b"HI", 10, True, b"HI")
    partial = compute_score((), b"", b"HX", 1, True, b"HI")
    assert exact > partial
    assert exact >= DEFAULT_WEIGHTS["exact"] - 1000


def test_prefix_reward():
    p2 = compute_score((), b"", b"HE", 1, True, b"HELLO")
    p1 = compute_score((), b"", b"H", 1, True, b"HELLO")
    assert p2 > p1


def test_extra_output_penalty():
    good = compute_score((), b"", b"HI", 1, True, b"HI")
    bad = compute_score((), b"", b"HII", 1, True, b"HI")
    assert good > bad


def test_step_program_input_penalties():
    cheap = compute_score((), b"", b"HI", 2, True, b"HI")
    expensive = compute_score((), b"", b"HI", 50, True, b"HI")
    assert cheap > expensive
    short_p = compute_score(ins_tuple(1, "INC"), b"", b"HI", 2, True, b"HI")
    long_p = compute_score(ins_tuple(3, "INC"), b"", b"HI", 2, True, b"HI")
    assert short_p > long_p
    short_i = compute_score((), b"H", b"HI", 2, True, b"HI")
    long_i = compute_score((), b"HI", b"HI", 2, True, b"HI")
    assert short_i > long_i


def ins_tuple(n, op):
    return tuple(encode(op) for _ in range(n))


def test_halted_bonus():
    a = compute_score((), b"", b"HI", 2, True, b"HI")
    b = compute_score((), b"", b"HI", 2, False, b"HI")
    assert a > b


def test_target_immutable():
    target = b"HI"
    compute_score((), b"", b"HI", 2, True, target)
    assert target == b"HI"


# --- espacio ---

def test_space_sizes():
    pspace, ispace, combined = space_sizes(1, 1, list(b"AB"))
    assert pspace == 24 ** 0 + 24 ** 1
    assert ispace == 2 ** 0 + 2 ** 1
    assert combined == pspace * ispace


def test_space_grows_explosively():
    p, i, c = space_sizes(8, 4, list(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    assert c > 1e12


# --- expansion ---

def test_expand_children_counts():
    root = Candidate((), b"")
    children = expand_children(root, "both", list(b"ABC"), 1, 1)
    assert len(children) == VOCAB + 3
    assert len(expand_children(root, "program", list(b"ABC"), 1, 1)) == VOCAB
    assert len(expand_children(root, "input", list(b"ABC"), 1, 1)) == 3


def test_expand_respects_length_caps():
    root = Candidate((encode("INC"),), b"A")
    assert expand_children(root, "both", list(b"ABC"), 1, 1) == []


# --- beam ---

def test_beam_finds_echo_in_tiny_space():
    res = beam_search(b"A", "both", 2, 1, list(b"ABC"), max_steps=64, beam=16)
    assert res.found
    assert res.best.input_data == b"A"
    assert res.best.output == b"A"


def test_beam_search_input_fixed_program():
    res = beam_search(b"HI", "input", 4, 2, list(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
                      max_steps=64, beam=32, fixed_program=ECHO2)
    assert res.found
    assert res.best.input_data == b"HI"


def test_beam_search_program_fixed_input():
    res = beam_search(b"HI", "program", 4, 2, list(b"AB"),
                      max_steps=64, beam=32, fixed_input=b"HI")
    assert res.found
    assert res.best.program == (encode("IN"), encode("OUT"),
                                encode("INC"), encode("OUT"))


def test_beam_deterministic():
    kw = dict(target=b"HI", mode="both", max_program_length=4, max_input_length=2,
              alphabet=list(b"ABHI"), max_steps=256, beam=16, seed=42)
    r1 = beam_search(**kw)
    r2 = beam_search(**kw)
    assert (r1.best.program, r1.best.input_data, r1.best.score,
            r1.candidates_evaluated) == (r2.best.program, r2.best.input_data,
                                         r2.best.score, r2.candidates_evaluated)


def test_beam_seed_ignored_when_not_randomized():
    r1 = beam_search(b"HI", "both", 4, 2, list(b"ABHI"), max_steps=256, beam=16, seed=0)
    r2 = beam_search(b"HI", "both", 4, 2, list(b"ABHI"), max_steps=256, beam=16, seed=999)
    assert r1.best.program == r2.best.program


def test_beam_randomized_deterministic_per_seed():
    kw = dict(target=b"HI", mode="both", max_program_length=4, max_input_length=2,
              alphabet=list(b"ABHI"), max_steps=256, beam=16, randomized=True)
    r1 = beam_search(**kw, seed=7)
    r2 = beam_search(**kw, seed=7)
    assert (r1.best.program, r1.best.input_data, r1.best.score,
            r1.candidates_evaluated) == (r2.best.program, r2.best.input_data,
                                         r2.best.score, r2.candidates_evaluated)


def test_beam_prune_diversity_first_then_fill():
    cs = [Candidate((), b"", output=b"", score=1.0) for _ in range(20)]
    cs += [Candidate((), b"", output=b"A", score=0.5) for _ in range(10)]
    admitted = prune_beam(cs, 16)
    assert len(admitted) == 16
    # diversidad primero: los primeros 4 son 2 de cada clase (cap = 16//8)
    assert sum(1 for c in admitted[:4] if c.output == b"") == 2
    assert sum(1 for c in admitted[:4] if c.output == b"A") == 2
    # relleno: el resto por score, sin saltarse candidatos
    assert admitted[0].score == 1.0


def test_beam_prune_keeps_best():
    cs = [Candidate((), b"", output=b"", score=float(i)) for i in range(10)]
    admitted = prune_beam(cs, 16)
    assert len(admitted) == 10  # diversidad (2) + relleno (8) = todos
    assert admitted[0].score == 9.0


def test_prune_diversity_cap():
    cs = ([Candidate((), b"", output=b"", score=1.0)] * 20 +
          [Candidate((), b"", output=b"A", score=0.5)] * 10)
    admitted = prune_beam(cs, 16)
    assert len(admitted) <= 16
    assert sum(1 for c in admitted if c.output == b"") <= 2
    assert sum(1 for c in admitted if c.output == b"A") <= 2


# --- exhaustive ---

def test_exhaustive_finds_echo():
    res = exhaustive_search(b"HI", "both", 4, 2, list(b"ABHI"), max_steps=256)
    assert res.found
    # solucion minima en el orden (len_program, len_input, lex):
    # IN OUT INC OUT + "H" produce "HI" en 4 pasos
    assert res.best.program == (encode("IN"), encode("OUT"),
                                encode("INC"), encode("OUT"))
    assert res.best.input_data == b"H"
    assert res.best.output == b"HI"


def test_exhaustive_is_minimal_order():
    res = exhaustive_search(b"A", "both", 3, 1, list(b"ABC"), max_steps=64)
    assert res.found
    # la primera solucion en orden (len_program, len_input, lex) debe ser IN OUT
    assert res.best.program == (encode("IN"), encode("OUT"))


def test_exhaustive_search_input():
    res = exhaustive_search(b"HI", "input", 4, 2,
                            list(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ"), max_steps=64,
                            fixed_program=ECHO2)
    assert res.found
    assert res.best.input_data == b"HI"


def test_exhaustive_search_program():
    res = exhaustive_search(b"HI", "program", 4, 2, list(b"AB"), max_steps=64,
                            fixed_input=b"HI")
    assert res.found
    # (IN,OUT,INC,OUT) con input fijo b"HI": H, I, I, I -> "HIII"? NO:
    # IN->H OUT->H INC->I OUT->I = "HI"
    assert res.best.program == (encode("IN"), encode("OUT"),
                                encode("INC"), encode("OUT"))
    assert res.best.output == b"HI"


def test_exhaustive_counts_candidates():
    res = exhaustive_search(b"Z", "both", 1, 1, list(b"ABC"), max_steps=16)
    assert res.candidates_evaluated > 0
    assert not res.found  # target imposible con max_steps=16? Z fuera de rango
    # len 0 (1) + len 1 (24) programas x (1 + 3) inputs => todo barrido
    assert res.candidates_evaluated == 25 * 4


def test_exhaustive_vs_beam_agree_on_echo():
    kw = dict(target=b"HI", mode="both", max_program_length=4, max_input_length=2,
              alphabet=list(b"ABHI"), max_steps=256)
    ex = exhaustive_search(**kw)
    bm = beam_search(**kw, beam=64)
    assert ex.found and bm.found
    # ambos convergen a la solucion minima (IN,OUT,INC,OUT)+"H"
    assert ex.best.program == bm.best.program == (encode("IN"), encode("OUT"),
                                                  encode("INC"), encode("OUT"))
    assert ex.best.input_data == bm.best.input_data == b"H"


# --- evidencia y hashes ---

def _config():
    return {"engine_version": "0.1.0", "target": "HI", "seed": 0, "extra": 1}


def test_evidence_has_all_hashes():
    res = exhaustive_search(b"HI", "both", 4, 2, list(b"ABHI"), max_steps=256)
    ev = build_evidence(res, _config())
    for k in ("config_hash", "program_hash", "input_hash", "output_hash",
              "evidence_hash"):
        assert k in ev and len(ev[k]) == 64


def test_evidence_verify_ok():
    res = exhaustive_search(b"HI", "both", 4, 2, list(b"ABHI"), max_steps=256)
    ev = build_evidence(res, _config())
    ok, errors = verify_evidence(ev)
    assert ok, errors


def test_evidence_verify_detects_tampering():
    res = exhaustive_search(b"HI", "both", 4, 2, list(b"ABHI"), max_steps=256)
    ev = build_evidence(res, _config())
    ev["output"] = "XX"
    ok, errors = verify_evidence(ev)
    assert not ok
    assert any("output" in e for e in errors)


def test_config_hash_changes_with_config():
    res = exhaustive_search(b"HI", "both", 4, 2, list(b"ABHI"), max_steps=256)
    ev1 = build_evidence(res, _config())
    ev2 = build_evidence(res, {"engine_version": "0.1.0", "target": "HI",
                               "seed": 1, "extra": 1})
    assert ev1["config_hash"] != ev2["config_hash"]


def test_sha256_canonical():
    assert sha256_of({"b": 1, "a": 2}) == sha256_of({"a": 2, "b": 1})
    assert sha256_of({"a": 2, "b": 1}) != sha256_of({"a": 2, "b": 2})


def test_evidence_hash_reproducible():
    kw = dict(target=b"HI", mode="both", max_program_length=4, max_input_length=2,
              alphabet=list(b"ABHI"), max_steps=256)
    ev1 = build_evidence(exhaustive_search(**kw), _config())
    ev2 = build_evidence(exhaustive_search(**kw), _config())
    assert ev1["evidence_hash"] == ev2["evidence_hash"]
    assert ev1["runtime_s"] != ev2["runtime_s"]  # runtime no entra en el hash


def test_evidence_json_serializable():
    res = exhaustive_search(b"HI", "both", 4, 2, list(b"ABHI"), max_steps=256)
    ev = build_evidence(res, _config())
    json.dumps(ev)  # no debe lanzar (nada de bytes)
