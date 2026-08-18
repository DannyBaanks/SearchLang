"""SEARCHLANG - busqueda: scoring, beam, exhaustive, evidencia, hashes.

Diseno completo en DESIGN.md (seccion 4-8).
"""

import hashlib
import itertools
import json
import random
import subprocess
import time

from .vm import run, VOCAB, decode, program_to_text, ENGINE_VERSION

DEFAULT_WEIGHTS = {
    "exact": 1_000_000.0,   # match exacto domina absolutamente
    "prefix": 1_000.0,      # cada char correcto del prefijo
    "extra": 100.0,         # chars de output por encima del target (basura)
    "step": 1.0,            # penalidad por paso ejecutado
    "program_len": 1.0,     # penalidad por instruccion
    "input_len": 1.0,       # penalidad por char de input
    "halted": 500.0,        # bonus por halt genuino (vs cut por max_steps)
}

# Quine-specific weights (FASE 4)
QUINE_WEIGHTS = {
    "exact": 1_000_000.0,   # match exacto domina
    "prefix": 1_000.0,      # progreso incremental hacia source
    "extra": 100.0,         # chars extra penalizados
    "step": 1.0,
    "program_len": 1.0,
    "input_len": 1.0,
    "halted": 500.0,        # bonus por halt genuino
}

SPACE_LIMIT = 1e12          # gate por defecto para cualquier busqueda
EXHAUSTIVE_LIMIT = 2_000_000  # exhaustive sin --force debe caber aqui


def encode_candidate(program, input_data):
    """
    Serializacion canonica WISA-SEARCH v0.1 (DESIGN.md 1.3).
    = <program_len:u8><program_bytes><input_len:u8><input_bytes>
    """
    prog_bytes = bytes(program)
    # u8 limits: max 255 bytes each (suficiente para experimentos)
    if len(prog_bytes) > 255 or len(input_data) > 255:
        raise ValueError("candidato excede longitud maxima u8 (255)")
    return (len(prog_bytes).to_bytes(1, "little") + prog_bytes +
            len(input_data).to_bytes(1, "little") + input_data)


def verify_quine(program, input_data, max_steps=1000):
    """
    Verificador puro de quine (FASE 3).
    NO usa scoring; solo igualdad exacta + halt.
    """
    from .vm import run
    r = run(program, input_data, max_steps)
    source = encode_candidate(program, input_data)
    return {
        "program": program,
        "input_data": input_data,
        "source": source,
        "output": r.output,
        "steps": r.steps,
        "halted": r.halted,
        "quine_match": (r.halted and r.output == source),
    }


def quine_score(program, input_data, output, steps, halted, source, weights=QUINE_WEIGHTS):
    """Score especifico para quines (FASE 4). Target = source del candidato."""
    if output == source:
        sim = weights["exact"]
    else:
        prefix = common_prefix_len(output, source)
        extra = max(0, len(output) - len(source))
        sim = prefix * weights["prefix"] - extra * weights["extra"]
    s = sim
    s -= steps * weights["step"]
    s -= len(program) * weights["program_len"]
    s -= len(input_data) * weights["input_len"]
    if halted:
        s += weights["halted"]
    return s


def common_prefix_len(a, b):
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def compute_score(program, input_data, output, steps, halted, target, weights=DEFAULT_WEIGHTS):
    """Score segun DESIGN.md seccion 4. Target es solo lectura (inmutable)."""
    if output == target:
        sim = weights["exact"]
    else:
        prefix = common_prefix_len(output, target)
        extra = max(0, len(output) - len(target))
        sim = prefix * weights["prefix"] - extra * weights["extra"]
    s = sim
    s -= steps * weights["step"]
    s -= len(program) * weights["program_len"]
    s -= len(input_data) * weights["input_len"]
    if halted:
        s += weights["halted"]
    return s


class Candidate:
    __slots__ = ("program", "input_data", "output", "steps", "halted", "score", "source", "quine_match")

    def __init__(self, program, input_data, output=b"", steps=0, halted=True, score=0.0):
        self.program = program          # tupla de ints 0..23
        self.input_data = input_data    # bytes
        self.output = output            # bytes
        self.steps = steps
        self.halted = halted
        self.score = score
        self.source = None              # bytes: encode_candidate(program, input)
        self.quine_match = False        # bool: halted AND output == source

    def key(self):
        return (self.program, self.input_data)

    def __repr__(self):
        return f"Candidate(pgm={len(self.program)} in={self.input_data!r} out={self.output!r} s={self.score:.1f})"


def sort_key(c):
    return (-c.score, not c.halted, len(c.program), len(c.input_data), c.program, c.input_data)


def space_sizes(max_program_length, max_input_length, alphabet):
    """program space / input space / combined, sumando todas las longitudes 0..L."""
    pspace = sum(VOCAB ** l for l in range(max_program_length + 1))
    alpha = len(alphabet)
    ispace = sum(alpha ** l for l in range(max_input_length + 1))
    return pspace, ispace, pspace * ispace


def expand_children(c, mode, alphabet, max_program_length, max_input_length):
    children = []
    if mode in ("program", "both") and len(c.program) < max_program_length:
        base = c.program
        for ins in range(VOCAB):
            children.append(Candidate(base + (ins,), c.input_data))
    if mode in ("input", "both") and len(c.input_data) < max_input_length:
        base = c.input_data
        for ch in alphabet:
            children.append(Candidate(c.program, base + bytes([ch])))
    return children


def _run_and_score(c, target, max_steps, weights):
    r = run(c.program, c.input_data, max_steps)
    c.output = r.output
    c.steps = r.steps
    c.halted = r.halted
    c.score = compute_score(c.program, c.input_data, r.output, r.steps, r.halted, target, weights)
    return c


def diversity_key(ch):
    """Clase de diversidad: (output, opcodes del programa).

    Output solo no distingue candidatos prometedores (todo b"" al inicio);
    los opcodes capturan estructura (IN/OUT/JNZ) sin colapsar todo.
    """
    ops = frozenset(decode(i)[0] for i in ch.program)
    return (ch.output, ops)


def prune_beam(executed, beam_width):
    """Diversidad primero (cap por clase), luego relleno por score (DESIGN.md sec 5).

    El cap evita que una clase monopolice el beam; el relleno garantiza que
    los candidatos prometedores no se pierdan cuando la diversidad es escasa.
    Determinista.
    """
    executed.sort(key=sort_key)
    cap = max(1, beam_width // 8)
    caps = {}
    admitted = []
    for ch in executed:
        k = diversity_key(ch)
        if caps.get(k, 0) < cap:
            caps[k] = caps.get(k, 0) + 1
            admitted.append(ch)
            if len(admitted) >= beam_width:
                break
    if len(admitted) < beam_width:
        seen = {id(c) for c in admitted}
        for ch in executed:
            if id(ch) in seen:
                continue
            admitted.append(ch)
            if len(admitted) >= beam_width:
                break
    return admitted


class SearchResult:
    __slots__ = ("target", "mode", "method", "seed", "beam_width", "max_program_length",
                 "max_input_length", "alphabet", "max_steps", "max_generations",
                 "found", "best", "generations", "candidates_evaluated",
                 "runtime_s", "randomized")

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


def beam_search(target, mode, max_program_length, max_input_length, alphabet,
                max_steps=1000, beam=64, seed=0, randomized=False,
                max_generations=None, weights=DEFAULT_WEIGHTS, fixed_program=None,
                fixed_input=b""):
    """Beam search segun DESIGN.md seccion 5.

    `target` debe ser bytes.
    `fixed_program`: solo para SEARCH INPUT (no varía).
    `fixed_input`: solo para SEARCH PROGRAM (no varía).
    Determinista salvo `randomized=True` (reorden de expansion con rng(seed)).
    """
    if isinstance(target, str):
        target = target.encode("utf-8")
    rng = random.Random(seed) if randomized else None
    if max_generations is None:
        max_generations = max_program_length + max_input_length
    t0 = time.time()

    if mode == "input":
        root = Candidate(fixed_program, b"")
    else:
        root = Candidate((), fixed_input)
    _run_and_score(root, target, max_steps, weights)
    beam_list = [root]
    evaluated = 1
    best = root
    gen = 0

    while gen < max_generations and beam_list:
        children = []
        for c in beam_list:
            children.extend(expand_children(c, mode, alphabet, max_program_length, max_input_length))
        if not children:
            break
        if rng is not None:
            rng.shuffle(children)
        seen = set()
        executed = []
        for ch in children:
            k = ch.key()
            if k in seen:
                continue
            seen.add(k)
            _run_and_score(ch, target, max_steps, weights)
            executed.append(ch)
            evaluated += 1
            if sort_key(ch) < sort_key(best):
                best = ch
        beam_list = prune_beam(executed, beam)
        gen += 1

    return SearchResult(
        target=target, mode=mode, method="beam", seed=seed, beam_width=beam,
        max_program_length=max_program_length, max_input_length=max_input_length,
        alphabet=bytes(alphabet), max_steps=max_steps, max_generations=max_generations,
        found=best.output == target, best=best, generations=gen,
        candidates_evaluated=evaluated, runtime_s=time.time() - t0, randomized=randomized)


def exhaustive_search(target, mode, max_program_length, max_input_length, alphabet,
                      max_steps=1000, weights=DEFAULT_WEIGHTS, fixed_program=None,
                      fixed_input=b""):
    """Enumeracion exhaustiva en orden (len_program, len_input, encoding, input) lex.

    La primera solucion encontrada es minima en ese orden documentado.
    Solo para espacios pequenos (gate en el CLI).
    `target` debe ser bytes.
    """
    if isinstance(target, str):
        target = target.encode("utf-8")
    t0 = time.time()
    evaluated = 0
    best = None
    alpha = bytes(alphabet)

    def consider(program, input_data):
        nonlocal evaluated, best
        c = Candidate(program, input_data)
        _run_and_score(c, target, max_steps, weights)
        evaluated += 1
        if best is None or sort_key(c) < sort_key(best):
            best = c
        return c.output == target

    found = False
    if mode == "input":
        for ilen in range(max_input_length + 1):
            for inp in itertools.product(alpha, repeat=ilen):
                found = consider(tuple(fixed_program), bytes(inp))
                if found:
                    break
            if found:
                break
    elif mode == "program":
        for plen in range(max_program_length + 1):
            for p in itertools.product(range(VOCAB), repeat=plen):
                found = consider(p, fixed_input)
                if found:
                    break
            if found:
                break
    else:  # both
        for plen in range(max_program_length + 1):
            for ilen in range(max_input_length + 1):
                for p in itertools.product(range(VOCAB), repeat=plen):
                    for inp in itertools.product(alpha, repeat=ilen):
                        found = consider(p, bytes(inp))
                        if found:
                            break
                    if found:
                        break
                if found:
                    break
            if found:
                break

    return SearchResult(
        target=target, mode=mode, method="exhaustive", seed=0, beam_width=0,
        max_program_length=max_program_length, max_input_length=max_input_length,
        alphabet=alpha, max_steps=max_steps, max_generations=0,
        found=found, best=best, generations=0, candidates_evaluated=evaluated,
        runtime_s=time.time() - t0, randomized=False)


def _run_and_score_quine(c, max_steps, weights):
    """Ejecuta candidato y computa quine score usando source como target."""
    from .vm import run
    r = run(c.program, c.input_data, max_steps)
    c.output = r.output
    c.steps = r.steps
    c.halted = r.halted
    c.source = encode_candidate(c.program, c.input_data)
    c.quine_match = (c.halted and c.output == c.source)
    c.score = quine_score(c.program, c.input_data, c.output, c.steps, c.halted, c.source, weights)
    return c


def beam_search_quine(mode, max_program_length, max_input_length, alphabet,
                      max_steps=1000, beam=64, seed=0, randomized=False,
                      max_generations=None, weights=QUINE_WEIGHTS):
    """
    Beam search para quines (FASE 5).
    Target = source del candidato (self-target).
    """
    rng = random.Random(seed) if randomized else None
    if max_generations is None:
        max_generations = max_program_length + max_input_length
    t0 = time.time()

    root = Candidate((), b"")
    _run_and_score_quine(root, max_steps, weights)
    beam_list = [root]
    evaluated = 1
    best = root
    gen = 0

    while gen < max_generations and beam_list:
        children = []
        for c in beam_list:
            children.extend(expand_children(c, mode, alphabet, max_program_length, max_input_length))
        if not children:
            break
        if rng is not None:
            rng.shuffle(children)
        seen = set()
        executed = []
        for ch in children:
            k = ch.key()
            if k in seen:
                continue
            seen.add(k)
            _run_and_score_quine(ch, max_steps, weights)
            executed.append(ch)
            evaluated += 1
            if sort_key(ch) < sort_key(best):
                best = ch
        beam_list = prune_beam(executed, beam)
        gen += 1

    return SearchResult(
        target=b"", mode=mode, method="beam", seed=seed, beam_width=beam,
        max_program_length=max_program_length, max_input_length=max_input_length,
        alphabet=bytes(alphabet), max_steps=max_steps, max_generations=max_generations,
        found=best.quine_match, best=best, generations=gen,
        candidates_evaluated=evaluated, runtime_s=time.time() - t0, randomized=randomized)


def exhaustive_search_quine(mode, max_program_length, max_input_length, alphabet,
                            max_steps=1000, weights=QUINE_WEIGHTS):
    """Enumeracion exhaustiva para quines (FASE 7)."""
    t0 = time.time()
    evaluated = 0
    best = None
    alpha = bytes(alphabet)

    def consider(program, input_data):
        nonlocal evaluated, best
        c = Candidate(program, input_data)
        _run_and_score_quine(c, max_steps, weights)
        evaluated += 1
        if best is None or sort_key(c) < sort_key(best):
            best = c
        return c.quine_match

    found = False
    for plen in range(max_program_length + 1):
        for ilen in range(max_input_length + 1):
            for p in itertools.product(range(VOCAB), repeat=plen):
                for inp in itertools.product(alpha, repeat=ilen):
                    found = consider(p, bytes(inp))
                    if found:
                        break
                if found:
                    break
            if found:
                break
        if found:
            break

    return SearchResult(
        target=b"", mode=mode, method="exhaustive", seed=0, beam_width=0,
        max_program_length=max_program_length, max_input_length=max_input_length,
        alphabet=alpha, max_steps=max_steps, max_generations=0,
        found=found, best=best, generations=0, candidates_evaluated=evaluated,
        runtime_s=time.time() - t0, randomized=False)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def sha256_of(obj):
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def git_commit():
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                             timeout=5, check=True)
        return out.stdout.decode().strip()
    except Exception:
        return "unknown"


def program_to_text_line(program):
    return " ".join(f"JNZ {op}" if op == "JNZ" else op for op in
                    (decode(i)[0] for i in program)) if program else ""


def evidence_payload(ev):
    """Payload canonico del evidence_hash: todo salvo los _hash y runtime_s.

    runtime_s no es determinista entre ejecuciones; los demas campos (config,
    score, candidates, program, input, output) si lo son -> hash reproducible.
    """
    return {k: v for k, v in ev.items()
            if not k.endswith("_hash") and k != "runtime_s"}


def build_evidence(result, config, weights=None):
    """Evidencia agregada + hashes (DESIGN.md seccion 8)."""
    c = result.best
    config_hash = sha256_of(config)
    program_hash = hashlib.sha256(canonical(list(c.program)).encode()).hexdigest()
    input_hash = hashlib.sha256(canonical(list(c.input_data)).encode()).hexdigest()
    output_hash = hashlib.sha256(canonical(list(c.output)).encode()).hexdigest()
    pspace, ispace, combined = space_sizes(result.max_program_length,
                                           result.max_input_length, result.alphabet)
    ev = {
        "engine_version": ENGINE_VERSION,
        "source_commit": git_commit(),
        "target": result.target.decode("utf-8", errors="replace"),
        "mode": result.mode,
        "method": result.method,
        "seed": result.seed,
        "randomized": result.randomized,
        "beam_width": result.beam_width,
        "max_program_length": result.max_program_length,
        "max_input_length": result.max_input_length,
        "alphabet": "".join(chr(b) for b in result.alphabet),
        "max_steps": result.max_steps,
        "generations": result.generations,
        "candidates_evaluated": result.candidates_evaluated,
        "best_score": round(c.score, 6),
        "found": result.found,
        "program": program_to_text_line(c.program),
        "program_text": program_to_text(c.program),
        "input": c.input_data.decode("utf-8", errors="replace"),
        "output": c.output.decode("utf-8", errors="replace"),
        "steps": c.steps,
        "halted": c.halted,
        "runtime_s": round(result.runtime_s, 4),
        "search_space": {
            "program_space": pspace,
            "input_space": ispace,
            "combined": combined,
        },
        "weights": weights or DEFAULT_WEIGHTS,
        "config_hash": config_hash,
        "program_hash": program_hash,
        "input_hash": input_hash,
        "output_hash": output_hash,
    }
    # Campos adicionales para modo quine (FASE 10)
    if getattr(c, "source", None) is not None:
        ev["source"] = c.source.decode("utf-8", errors="replace")
        ev["quine_match"] = getattr(c, "quine_match", False)
        ev["exact_match"] = (c.output == c.source)
        ev["search_type"] = "quine"
        ev["quine_definition"] = "encode_candidate = <program_len><program><input_len><input>"
        ev["program_length"] = len(c.program)
        ev["input_length"] = len(c.input_data)
    ev["evidence_hash"] = sha256_of(evidence_payload(ev))
    return ev


def verify_evidence(ev):
    """Re-ejecuta programa+input y re-computa hashes. Devuelve (ok, lista de errores)."""
    from .vm import parse_program
    errors = []
    try:
        program = parse_program(ev["program_text"])
    except Exception as e:
        return False, [f"program_text invalido: {e}"]
    input_data = ev["input"].encode("utf-8")
    r = run(program, input_data, ev["max_steps"])
    
    # Verificacion comun
    if r.output.decode("utf-8", errors="replace") != ev["output"]:
        errors.append(f"output no coincide: {r.output!r} != {ev['output']!r}")
    
    # Verificacion especifica por tipo de busqueda
    if ev.get("search_type") == "quine":
        # Verificacion quine: reconstruir source y comparar
        source = encode_candidate(program, input_data)
        # Solo error si la evidencia DICE que es quine_match pero no lo es
        if ev.get("quine_match", False):
            if r.output != source:
                errors.append(f"quine_match falla: output={r.output!r} != source={source!r}")
        # Si halted en evidencia, verificar que re-ejecucion también halte
        if ev.get("halted") and not r.halted:
            errors.append("evidencia dice halted pero re-ejecucion no halt")
    else:
        # Verificacion modo clasico
        if ev["found"] and r.output.decode("utf-8", errors="replace") != ev["target"]:
            errors.append("found=True pero output != target")
    
    recomputed = hashlib.sha256(canonical(list(program)).encode()).hexdigest()
    if recomputed != ev["program_hash"]:
        errors.append("program_hash no coincide")
    recomputed_ev = sha256_of(evidence_payload(ev))
    if recomputed_ev != ev["evidence_hash"]:
        errors.append("evidence_hash no coincide")
    return len(errors) == 0, errors
