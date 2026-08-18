"""SEARCHLANG - bench: FASE 1..5, comparacion exhaustive vs beam, evidencia.

Solo para espacios pequenos (FASE 1-3); FASE 4-5 con parametros contenidos.
Escribe un JSON por busqueda + un resumen de batch con batch_hash.
"""

import json
import os
import time

from . import ENGINE_VERSION
from .vm import parse_program
from .search import (beam_search, exhaustive_search, build_evidence,
                     verify_evidence, sha256_of, evidence_payload,
                     git_commit, DEFAULT_WEIGHTS,
                     beam_search_quine, exhaustive_search_quine)

# programas fixtures honestos (usados en tests y bench, no en el engine)
ECHO2 = parse_program("IN\nOUT\nIN\nOUT\n")            # hace eco de 2 chars

ALPHA_AZ = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
ALPHA_SMALL = "ABHI"   # exhaustive factible (4^2=21 inputs) y contiene el target


def _save(results_dir, ev):
    os.makedirs(results_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    path = os.path.join(results_dir, f"search_{ev['target']}_{ev['mode']}_{ev['method']}_{ts}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(ev, f, indent=2, ensure_ascii=False)
    return path


def run_bench(results_dir="results"):
    rows = []

    def run_one(name, target, mode, method, max_plen, max_ilen, alpha, beam=64,
                max_steps=1000, seed=0, randomized=False, fixed_program=None,
                fixed_input=b""):
        config = {
            "engine_version": ENGINE_VERSION,
            "source_commit": git_commit(),
            "target": target, "mode": mode, "method": method,
            "seed": seed, "randomized": randomized, "beam_width": beam,
            "max_program_length": max_plen, "max_input_length": max_ilen,
            "input_alphabet": alpha, "max_steps": max_steps,
            "fixed_program_text": None, "fixed_input_text": None,
        }
        if mode == "quine":
            if method == "beam":
                res = beam_search_quine("both", max_plen, max_ilen, list(alpha.encode()),
                                        max_steps=max_steps, beam=beam, seed=seed,
                                        randomized=randomized)
            else:
                res = exhaustive_search_quine("both", max_plen, max_ilen, list(alpha.encode()),
                                              max_steps=max_steps)
        else:
            if method == "beam":
                res = beam_search(target, mode, max_plen, max_ilen, list(alpha.encode()),
                                  max_steps=max_steps, beam=beam, seed=seed,
                                  randomized=randomized, fixed_program=fixed_program,
                                  fixed_input=fixed_input)
            else:
                res = exhaustive_search(target, mode, max_plen, max_ilen, list(alpha.encode()),
                                        max_steps=max_steps, fixed_program=fixed_program,
                                        fixed_input=fixed_input)
        ev = build_evidence(res, config)
        ev["bench_name"] = name
        # el hash debe cubrir el payload final escrito a disco
        ev["evidence_hash"] = sha256_of(evidence_payload(ev))
        path = _save(results_dir, ev)
        ok, errors = verify_evidence(ev)
        rows.append((name, res, ev, path, ok, errors))
        print(f"[bench] {name}: {'FOUND' if res.found else 'not found'} "
              f"cand={res.candidates_evaluated:,} best={res.best.score:.1f} "
              f"t={res.runtime_s:.2f}s verify={'OK' if ok else 'FAIL'}")
        return res, ev, path

    # FASE 1: target "A", espacio diminuto, exhaustive vs beam
    run_one("FASE1_A_exhaustive", "A", "both", "exhaustive",
            max_plen=3, max_ilen=1, alpha=ALPHA_AZ, max_steps=64)
    run_one("FASE1_A_beam", "A", "both", "beam",
            max_plen=3, max_ilen=1, alpha=ALPHA_AZ, max_steps=64)

    # FASE 2: target "HI", ambos metodos (alfabeto ABHI -> exhaustive factible)
    run_one("FASE2_HI_exhaustive", "HI", "both", "exhaustive",
            max_plen=4, max_ilen=2, alpha=ALPHA_SMALL, max_steps=256)
    run_one("FASE2_HI_beam", "HI", "both", "beam",
            max_plen=4, max_ilen=2, alpha=ALPHA_SMALL, max_steps=256)

    # FASE 3: SEARCH INPUT, programa fijo (echo), buscar input "HI"
    run_one("FASE3_HI_search_input", "HI", "input", "exhaustive",
            max_plen=4, max_ilen=2, alpha=ALPHA_AZ, max_steps=64,
            fixed_program=ECHO2)
    run_one("FASE3_HI_search_input_beam", "HI", "input", "beam",
            max_plen=4, max_ilen=2, alpha=ALPHA_AZ, max_steps=64, beam=64,
            fixed_program=ECHO2)

    # FASE 4: SEARCH BOTH, target "HI", beam (espacio mayor, gate avisa sin --force)
    run_one("FASE4_HI_both_beam", "HI", "both", "beam",
            max_plen=8, max_ilen=4, alpha=ALPHA_AZ, max_steps=512, beam=256)

    # FASE 5: SEARCH BOTH, target "HELLO", beam (experimento honesto, puede no encontrarlo)
    run_one("FASE5_HELLO_both_beam", "HELLO", "both", "beam",
            max_plen=8, max_ilen=6, alpha=ALPHA_AZ, max_steps=512, beam=256)

    # FASE Q1: quine program_length <= 1, input_length <= 1
    run_one("FASEQ1_quine_exhaustive", "", "quine", "exhaustive",
            max_plen=1, max_ilen=1, alpha=ALPHA_AZ, max_steps=64)
    run_one("FASEQ1_quine_beam", "", "quine", "beam",
            max_plen=1, max_ilen=1, alpha=ALPHA_AZ, max_steps=64, beam=16)

    # FASE Q2: quine program_length <= 2, input_length <= 1
    run_one("FASEQ2_quine_exhaustive", "", "quine", "exhaustive",
            max_plen=2, max_ilen=1, alpha=ALPHA_AZ, max_steps=100)
    run_one("FASEQ2_quine_beam", "", "quine", "beam",
            max_plen=2, max_ilen=1, alpha=ALPHA_AZ, max_steps=100, beam=32)

    # FASE Q3: quine program_length <= 3, input_length <= 2
    run_one("FASEQ3_quine_exhaustive", "", "quine", "exhaustive",
            max_plen=3, max_ilen=2, alpha=ALPHA_AZ, max_steps=256)
    run_one("FASEQ3_quine_beam", "", "quine", "beam",
            max_plen=3, max_ilen=2, alpha=ALPHA_AZ, max_steps=256, beam=64)

    # FASE Q4: quine program_length <= 4, input_length <= 2 (beam only)
    run_one("FASEQ4_quine_beam", "", "quine", "beam",
            max_plen=4, max_ilen=2, alpha=ALPHA_AZ, max_steps=512, beam=256)

    summary = {
        "engine_version": ENGINE_VERSION,
        "source_commit": git_commit(),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "runs": [
            {
                "name": n, "target": r.target.decode("utf-8", errors="replace"),
                "mode": r.mode, "method": r.method,
                "found": r.found, "candidates_evaluated": r.candidates_evaluated,
                "best_score": round(r.best.score, 4), "steps": r.best.steps,
                "runtime_s": round(r.runtime_s, 4),
                "program": ev["program"], "input": ev["input"], "output": ev["output"],
                "evidence_file": os.path.basename(path), "evidence_hash": ev["evidence_hash"],
                "verify": ok,
            }
            for (n, r, ev, path, ok, errors) in rows
        ],
    }
    batch_payload = {k: v for k, v in summary.items() if k != "batch_hash"}
    summary["batch_hash"] = sha256_of(batch_payload)
    path = os.path.join(results_dir, f"bench_batch_{time.strftime('%Y%m%d_%H%M%S')}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(f"\nbatch summary: {path}")
    print(f"batch hash: {summary['batch_hash']}")

    _print_comparison(rows, summary)
    return summary


def _print_comparison(rows, summary):
    print()
    print("=" * 72)
    print("COMPARACION DE BUSQUEDA (SEARCHLANG, medido)")
    print("=" * 72)
    print(f"{'experiment':<26} {'found':<6} {'cand':>10} {'steps':>6} {'time_s':>8}")
    for n, r, ev, path, ok, _ in rows:
        print(f"{n:<26} {'YES' if r.found else 'no ':<6} {r.candidates_evaluated:>10,} "
              f"{r.best.steps:>6} {r.runtime_s:>8.2f}")
    print()
    print("COMPARACION CONCEPTUAL CON MALBOLGE (literatura, NO medido aqui)")
    print("-" * 72)
    print("metricas SEARCHLANG  vs  Malbolge")
    print("- branching factor: 24 (vocab) vs 3 ops con crazy-op / auto-modificacion")
    print("- programa minimo 'HI': 2-4 instr (medido) vs ~100 instr (literatura)")
    print("- espacio tipico: 24^L vs ~1e50+ para programas de ~100 instr (literatura)")
    print("- beam survival: medido en evidence (candidates_evaluated/generations)")
