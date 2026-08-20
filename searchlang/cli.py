"""SEARCHLANG - CLI.

  searchlang run PROGRAM.sl INPUT.txt [--max-steps N]
  searchlang search {program|input|both|quine} [--target S] [--beam N]
                    [--program-length N] [--input-length N] [--input-alphabet S]
                    [--max-steps N] [--seed N] [--max-generations N]
                    [--method beam|exhaustive] [--random] [--force]
                    [--program PROGRAM.sl] [--input INPUT.txt] [--out PATH]
  searchlang genetic [--target S] [--pop N] [--gens N] [--phases N]
                     [--program-length N] [--input-length N] [--input-alphabet S]
                     [--max-steps N] [--seed N] [--method coevolution|input|program|both]
  searchlang inspect EVIDENCE.json
  searchlang trace PROGRAM.sl INPUT.txt [--max-steps N]
  searchlang bench
  searchlang verify EVIDENCE.json
"""

import argparse
import json
import os
import sys
import time

from . import ENGINE_VERSION
from .vm import run, trace, parse_program, program_to_text
from .search import (beam_search, exhaustive_search, build_evidence, verify_evidence,
                     beam_search_quine, exhaustive_search_quine,
                     space_sizes, SPACE_LIMIT, EXHAUSTIVE_LIMIT, git_commit,
                     DEFAULT_WEIGHTS)
from .genetic_search import genetic_search, coevolution_search, GeneticConfig, run_genetic_bench


def _alphabet_bytes(s):
    return list(s.encode("utf-8"))


def _print_space_header(target, mode, max_plen, max_ilen, alpha_s, method):
    pspace, ispace, combined = space_sizes(max_plen, max_ilen, _alphabet_bytes(alpha_s))
    print("SEARCHLANG")
    print("-" * 40)
    print(f"target: {target}")
    print(f"mode: {mode.upper()}")
    print(f"method: {method}")
    print()
    print(f"program space: {pspace:,}  (24^{max_plen} ...) ")
    print(f"input space:   {ispace:,}  (alphabet={len(alpha_s)}^{max_ilen} ...)")
    if mode == "both":
        print(f"combined space: {combined:,.0f}")
    print()
    return pspace, ispace, combined


def _gate(combined, method, force):
    if combined > SPACE_LIMIT and not force:
        print("SEARCH SPACE TOO LARGE")
        print(f"combined space {combined:,.0f} > limit {SPACE_LIMIT:,.0f}")
        print("use --force to run anyway")
        sys.exit(2)
    if method == "exhaustive" and combined > EXHAUSTIVE_LIMIT and not force:
        print("SEARCH SPACE TOO LARGE (exhaustive)")
        print(f"combined space {combined:,.0f} > exhaustive limit {EXHAUSTIVE_LIMIT:,.0f}")
        print("use --force to run anyway")
        sys.exit(2)


def cmd_run(args):
    program = parse_program(open(args.program, encoding="utf-8").read())
    with open(args.input, "rb") as f:
        data = f.read()
    r = run(program, data, args.max_steps)
    print(f"status: {'halted' if r.halted else 'cut(max_steps)'}")
    print(f"steps: {r.steps}")
    print(f"output: {r.output!r}")
    print(f"output text: {r.output.decode('utf-8', errors='replace')}")


def cmd_trace(args):
    program = parse_program(open(args.program, encoding="utf-8").read())
    with open(args.input, "rb") as f:
        data = f.read()
    rows = trace(program, data, args.max_steps)
    print(f"{'STEP':>4} {'INS':<8} {'PTR':>3} {'CELL':>4}  IN     OUT")
    for t in rows:
        print(f"{t.step:04d} {t.ins_text:<8} {t.ptr:3d} {t.cell:4d}  {t.consumed!r:<6} {t.produced!r}")


def _run_search(args, method, mode):
    alpha_s = args.input_alphabet
    pspace, ispace, combined = _print_space_header(
        args.target, mode, args.program_length, args.input_length, alpha_s, method)
    if mode == "input":
        combined = ispace
    elif mode == "program":
        combined = pspace
    _gate(combined, method, args.force)

    fixed_program = None
    fixed_input = b""
    if mode == "input":
        fixed_program = parse_program(open(args.program, encoding="utf-8").read())
    elif mode == "program" and args.input:
        with open(args.input, "rb") as f:
            fixed_input = f.read()

    config = {
        "engine_version": ENGINE_VERSION,
        "source_commit": git_commit(),
        "target": args.target, "mode": mode, "method": method,
        "seed": args.seed, "randomized": args.random,
        "beam_width": args.beam, "max_program_length": args.program_length,
        "max_input_length": args.input_length, "input_alphabet": alpha_s,
        "max_steps": args.max_steps, "max_generations": args.max_generations,
        "fixed_program_text": program_to_text(fixed_program) if fixed_program is not None else None,
        "fixed_input_text": fixed_input.decode("utf-8", errors="replace") if mode == "program" and args.input else None,
    }

    print(f"seed: {args.seed}")
    print()
    if method == "beam":
        result = beam_search(
            args.target, mode, args.program_length, args.input_length,
            _alphabet_bytes(alpha_s), max_steps=args.max_steps, beam=args.beam,
            seed=args.seed, randomized=args.random,
            max_generations=args.max_generations,
            fixed_program=fixed_program, fixed_input=fixed_input)
    else:
        result = exhaustive_search(
            args.target, mode, args.program_length, args.input_length,
            _alphabet_bytes(alpha_s), max_steps=args.max_steps,
            fixed_program=fixed_program, fixed_input=fixed_input)

    gen_display = result.generations or "-"
    print(f"generations: {gen_display}")
    print(f"candidates evaluated: {result.candidates_evaluated:,}")
    print(f"best score: {result.best.score:.1f}" if result.best else "best score: -")
    print(f"runtime: {result.runtime_s:.2f}s")
    print()
    if result.found:
        print("FOUND")
        print(f"program: {program_to_text(result.best.program)}")
        print(f"input: {result.best.input_data!r}")
        print(f"output: {result.best.output!r}")
        print(f"steps: {result.best.steps}")
    else:
        print("NOT FOUND")
        best = result.best
        best_input = repr(best.input_data) if best else "-"
        best_output = repr(best.output) if best else "-"
        print(f"best program: {program_to_text(best.program) if best else '-'}")
        print(f"best input: {best_input}")
        print(f"best output: {best_output}")

    ev = build_evidence(result, config)
    out_path = args.out
    if not out_path:
        ts = time.strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(args.results_dir, f"search_{args.target}_{mode}_{ts}.json")
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(ev, f, indent=2, ensure_ascii=False)
    print()
    print(f"evidence: {out_path}")
    print(f"evidence hash: {ev['evidence_hash']}")


def cmd_inspect(args):
    ev = json.load(open(args.path, encoding="utf-8"))
    ok, errors = verify_evidence(ev)
    print(json.dumps(ev, indent=2, ensure_ascii=False))
    print(f"\nVERIFY: {'OK' if ok else 'FAILED'}")
    for e in errors:
        print(f"  - {e}")


def cmd_verify(args):
    ev = json.load(open(args.path, encoding="utf-8"))
    ok, errors = verify_evidence(ev)
    if ok:
        print(f"VERIFY OK: {args.path}")
        print(f"  found={ev['found']} output={ev['output']!r} target={ev['target']!r}")
    else:
        print(f"VERIFY FAILED: {args.path}")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)


def cmd_bench(args):
    from .bench import run_bench
    run_bench(args.results_dir)


def cmd_genetic(args):
    target = args.target.encode("utf-8") if isinstance(args.target, str) else args.target
    alphabet = list(args.input_alphabet.encode("utf-8"))
    alpha_bytes = bytes(alphabet)

    if args.method == "bench":
        result = run_genetic_bench(
            args.target, max_plen=args.program_length, max_ilen=args.input_length,
            pop=args.pop, gens=args.gens, seed=args.seed)
        print(f"\nevidence: (bench mode, no file)")
        return

    config = GeneticConfig(
        population_size=args.pop,
        max_generations=args.gens,
        elite_size=max(1, args.pop // 10),
        verbose=True,
    )

    print("SEARCHLANG GENETIC")
    print("-" * 40)
    print(f"target: {args.target!r}")
    print(f"method: {args.method}")
    print(f"population: {args.pop}  generations: {args.gens}")
    print(f"program length: {args.program_length}  input length: {args.input_length}")
    print(f"alphabet: {args.input_alphabet!r}")
    print()

    if args.method == "coevolution":
        result_input, result_prog = coevolution_search(
            target, args.program_length, args.input_length, alpha_bytes,
            max_steps=args.max_steps, config=config, seed=args.seed,
            phases=args.phases, generations_per_phase=args.gens // max(1, args.phases))
        result = result_prog  # Use program result for evidence
    else:
        fixed_program = None
        fixed_input = None
        if args.method == "input" and args.program_file:
            fixed_program = parse_program(open(args.program_file, encoding="utf-8").read())
        elif args.method == "program" and args.input_file:
            with open(args.input_file, "rb") as f:
                fixed_input = f.read()

        result = genetic_search(
            target, args.method if args.method in ("input", "program", "both") else "both",
            args.program_length, args.input_length, alpha_bytes,
            max_steps=args.max_steps, config=config, seed=args.seed,
            fixed_program=fixed_program, fixed_input=fixed_input)

    print()
    print(f"generations: {result.generations}")
    print(f"candidates evaluated: {result.candidates_evaluated:,}")
    print(f"best score: {result.best.score:.1f}" if result.best else "best score: -")
    print(f"runtime: {result.runtime_s:.2f}s")
    print()
    if result.found:
        print("FOUND")
        print(f"program: {program_to_text(result.best.program)}")
        print(f"input: {result.best.input_data!r}")
        print(f"output: {result.best.output!r}")
        print(f"steps: {result.best.steps}")
    else:
        print("NOT FOUND")
        best = result.best
        print(f"best program: {program_to_text(best.program) if best else '-'}")
        print(f"best input: {repr(best.input_data) if best else '-'}")
        print(f"best output: {repr(best.output) if best else '-'}")

    # Save evidence
    ev_config = {
        "engine_version": ENGINE_VERSION,
        "source_commit": git_commit(),
        "target": args.target, "mode": args.method, "method": "genetic",
        "seed": args.seed, "population": args.pop, "generations": args.gens,
        "phases": args.phases if args.method == "coevolution" else None,
    }
    ev = build_evidence(result, ev_config)
    out_path = args.out
    if not out_path:
        ts = time.strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(args.results_dir, f"genetic_{args.target}_{args.method}_{ts}.json")
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(ev, f, indent=2, ensure_ascii=False)
    print()
    print(f"evidence: {out_path}")
    print(f"evidence hash: {ev['evidence_hash']}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="searchlang", description="SEARCHLANG esolang")
    p.add_argument("--results-dir", default="results",
                   help="directorio de evidencia (default: results/)")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("run")
    sp.add_argument("program")
    sp.add_argument("input")
    sp.add_argument("--max-steps", type=int, default=1000)
    sp.set_defaults(fn=cmd_run)

    sp = sub.add_parser("search")
    sp.add_argument("mode", choices=["program", "input", "both", "quine"])
    sp.add_argument("--target", default="A")
    sp.add_argument("--beam", type=int, default=64)
    sp.add_argument("--program-length", type=int, default=8)
    sp.add_argument("--input-length", type=int, default=4)
    sp.add_argument("--input-alphabet", default="ABC")
    sp.add_argument("--max-steps", type=int, default=1000)
    sp.add_argument("--seed", type=int, default=0)
    sp.add_argument("--max-generations", type=int, default=None)
    sp.add_argument("--method", choices=["beam", "exhaustive"], default="beam")
    sp.add_argument("--random", action="store_true")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--program", default=None, help="programa fijo (mode=input)")
    sp.add_argument("--input", default=None, help="input fijo (mode=program)")
    sp.add_argument("--out", default=None)
    sp.set_defaults(fn=_cmd_search_dispatch)

    sp = sub.add_parser("inspect")
    sp.add_argument("path")
    sp.set_defaults(fn=cmd_inspect)

    sp = sub.add_parser("trace")
    sp.add_argument("program")
    sp.add_argument("input")
    sp.add_argument("--max-steps", type=int, default=1000)
    sp.set_defaults(fn=cmd_trace)

    sp = sub.add_parser("bench")
    sp.set_defaults(fn=cmd_bench)

    sp = sub.add_parser("genetic")
    sp.add_argument("--target", default="A")
    sp.add_argument("--method", choices=["coevolution", "input", "program", "both", "bench"],
                    default="coevolution")
    sp.add_argument("--pop", type=int, default=200, help="tamaño de población")
    sp.add_argument("--gens", type=int, default=200, help="generaciones (o por fase en coevolution)")
    sp.add_argument("--phases", type=int, default=5, help="fases en co-evolución")
    sp.add_argument("--program-length", type=int, default=15)
    sp.add_argument("--input-length", type=int, default=10)
    sp.add_argument("--input-alphabet", default="ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    sp.add_argument("--max-steps", type=int, default=1000)
    sp.add_argument("--seed", type=int, default=0)
    sp.add_argument("--program-file", default=None, help="programa fijo (mode=input)")
    sp.add_argument("--input-file", default=None, help="input fijo (mode=program)")
    sp.add_argument("--out", default=None)
    sp.set_defaults(fn=cmd_genetic)

    sp = sub.add_parser("verify")
    sp.add_argument("path")
    sp.set_defaults(fn=cmd_verify)

    args = p.parse_args(argv)
    if not getattr(args, "fn", None):
        p.print_help()
        sys.exit(1)
    args.fn(args)


def _cmd_search_dispatch(args):
    if args.mode == "quine":
        _run_quine_search(args, args.method)
    else:
        _run_search(args, args.method, args.mode)


def _run_quine_search(args, method):
    alpha_s = args.input_alphabet
    pspace, ispace, combined = _print_space_header(
        "", "quine", args.program_length, args.input_length, alpha_s, method)
    if combined > SPACE_LIMIT and not args.force:
        print("SEARCH SPACE TOO LARGE")
        print(f"combined space {combined:,.0f} > limit {SPACE_LIMIT:,.0f}")
        print("use --force to run anyway")
        sys.exit(2)
    if method == "exhaustive" and combined > EXHAUSTIVE_LIMIT and not args.force:
        print("SEARCH SPACE TOO LARGE (exhaustive)")
        print(f"combined space {combined:,.0f} > exhaustive limit {EXHAUSTIVE_LIMIT:,.0f}")
        print("use --force to run anyway")
        sys.exit(2)

    config = {
        "engine_version": ENGINE_VERSION,
        "source_commit": git_commit(),
        "target": "", "mode": "quine", "method": method,
        "seed": args.seed, "randomized": args.random,
        "beam_width": args.beam, "max_program_length": args.program_length,
        "max_input_length": args.input_length, "input_alphabet": alpha_s,
        "max_steps": args.max_steps, "max_generations": args.max_generations,
    }

    print(f"seed: {args.seed}")
    print()
    if method == "beam":
        result = beam_search_quine(
            "both", args.program_length, args.input_length,
            _alphabet_bytes(alpha_s), max_steps=args.max_steps, beam=args.beam,
            seed=args.seed, randomized=args.random,
            max_generations=args.max_generations)
    else:
        result = exhaustive_search_quine(
            "both", args.program_length, args.input_length,
            _alphabet_bytes(alpha_s), max_steps=args.max_steps)

    gen_display = result.generations or "-"
    print(f"generations: {gen_display}")
    print(f"candidates evaluated: {result.candidates_evaluated:,}")
    print(f"best score: {result.best.score:.1f}" if result.best else "best score: -")
    print(f"runtime: {result.runtime_s:.2f}s")
    print()
    if result.found:
        print("QUINE FOUND")
        print(f"program: {program_to_text(result.best.program)}")
        print(f"input: {result.best.input_data!r}")
        print(f"output: {result.best.output!r}")
        print(f"source: {result.best.source!r}")
        print(f"steps: {result.best.steps}")
        print(f"halted: {result.best.halted}")
    else:
        print("NO QUINE FOUND")
        best = result.best
        best_input = repr(best.input_data) if best else "-"
        best_output = repr(best.output) if best else "-"
        print(f"best program: {program_to_text(best.program) if best else '-'}")
        print(f"best input: {best_input}")
        print(f"best output: {best_output}")
        if best and hasattr(best, 'source'):
            print(f"best source: {best.source!r}")

    ev = build_evidence(result, config)
    out_path = args.out
    if not out_path:
        ts = time.strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(args.results_dir, f"search_quine_{ts}.json")
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(ev, f, indent=2, ensure_ascii=False)
    print()
    print(f"evidence: {out_path}")
    print(f"evidence hash: {ev['evidence_hash']}")


if __name__ == "__main__":
    main()
