"""SEARCHLANG - Algoritmo Genético para síntesis de programas.

Complementa beam search: población diversa + crossover salta mínimos locales.
Target FASE 5: "HELLO" (program + input co-evolucionan).
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from .vm import run, VOCAB, OPS, JNZ_BASE, JNZ_TARGETS, decode, encode
from .search import (
    Candidate,
    compute_score,
    encode_candidate,
    DEFAULT_WEIGHTS,
    SearchResult,
    git_commit,
)


# --- Utilidades genómicas ---

GENOME = Tuple[int, ...]  # (program_tuple, input_bytes)


def genome_to_candidate(genome: GENOME, fixed_program=None, fixed_input=None) -> Candidate:
    """Convierte genoma (program, input) a Candidate."""
    program, input_data = genome
    if fixed_program is not None:
        program = fixed_program
    if fixed_input is not None:
        input_data = fixed_input
    return Candidate(tuple(program), bytes(input_data))


def candidate_to_genome(c: Candidate) -> GENOME:
    return (c.program, c.input_data)


# Sesgo: ops que producen output / flujo de control
OUTPUT_OPS = {6}  # OUT
FLOW_OPS = {8 + i for i in range(16)}  # JNZ 0-15
SIMPLE_OPS = {0, 1, 2, 3, 4, 5, 7}  # INC, DEC, LEFT, RIGHT, ZERO, IN, HALT

OUTPUT_BIAS = 0.3   # 30% OUT
FLOW_BIAS = 0.2     # 20% JNZ
SIMPLE_BIAS = 0.5   # 50% resto


# Plantillas base que SÍ producen output
SEED_TEMPLATES = [
    (6, 7),                    # OUT HALT -> outputs 0
    (0, 6, 7),                 # INC OUT HALT -> outputs 1
    (0, 0, 6, 7),              # INC INC OUT HALT -> outputs 2
    (5, 6, 7),                 # IN OUT HALT -> outputs input[0]
    (0, 6, 8, 0, 7),           # INC OUT JNZ 0 HALT -> loop 1..255
    (5, 6, 8, 0, 7),           # IN OUT JNZ 0 HALT -> loop input times
    # Plantillas FASE 5: HELLO (5 OUTs explícitos)
    (5, 6, 5, 6, 5, 6, 5, 6, 5, 6, 7),  # IN OUT x5 HALT -> 5 chars from input
    (5, 6, 8, 5, 6, 8, 5, 6, 8, 5, 6, 8, 5, 6, 7),  # (IN OUT JNZ 1) x4 IN OUT HALT
]


def biased_random_instruction() -> int:
    """Genera instrucción con sesgo hacia OUT y JNZ."""
    r = random.random()
    if r < OUTPUT_BIAS:
        return 6  # OUT
    elif r < OUTPUT_BIAS + FLOW_BIAS:
        return 8 + random.randint(0, 15)  # JNZ
    else:
        return random.choice(list(SIMPLE_OPS))


def random_genome(max_program_length: int, max_input_length: int,
                  alphabet: bytes, fixed_program=None, fixed_input=None) -> GENOME:
    """Genera genoma aleatorio válido con sesgo hacia output + plantillas semilla."""
    if fixed_program is not None:
        prog = tuple(fixed_program)
    else:
        # 70% usa plantilla semilla (prioriza las que funcionan para targets largos)
        if random.random() < 0.7:
            # Pesos: plantillas largas (FASE 5) tienen 3x probabilidad
            weights = [1, 1, 1, 1, 1, 1, 3, 3]  # últimas 2 son para HELLO
            template = random.choices(SEED_TEMPLATES, weights=weights)[0]
            prog = template
            # No extender plantillas FASE 5 (ya son completas)
            if template not in SEED_TEMPLATES[-2:] and len(prog) < max_program_length and random.random() < 0.3:
                extra = tuple(biased_random_instruction() 
                             for _ in range(random.randint(1, max_program_length - len(prog))))
                prog = prog + extra
        else:
            plen = random.randint(2, max_program_length)
            prog = tuple(biased_random_instruction() for _ in range(plen))
    
    if fixed_input is not None:
        inp = bytes(fixed_input)
    else:
        ilen = random.randint(0, max_input_length)
        inp = bytes(random.choice(alphabet) for _ in range(ilen))
    
    return (prog, inp)


# --- Fitness ---

def levenshtein(a: bytes, b: bytes) -> int:
    """Distancia de Levenshtein (edit distance)."""
    if len(a) < len(b):
        a, b = b, a
    if len(b) == 0:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        curr = [i + 1]
        for j, cb in enumerate(b):
            curr.append(min(
                prev[j + 1] + 1,          # delete
                curr[j] + 1,              # insert
                prev[j] + (ca != cb)      # substitute
            ))
        prev = curr
    return prev[-1]


def fitness_function(target: bytes, weights=DEFAULT_WEIGHTS) -> Callable[[Candidate], float]:
    """Factory: devuelve función fitness(c) -> float (mayor = mejor).
    
    Alineado con compute_score de search.py pero con Levenshtein para gradiente.
    """
    def fitness(c: Candidate) -> float:
        if c.output == target:
            sim = weights["exact"]
        else:
            # Prefijo común (como compute_score original)
            prefix = 0
            for a, b in zip(c.output, target):
                if a == b:
                    prefix += 1
                else:
                    break
            extra = max(0, len(c.output) - len(target))
            sim = prefix * weights["prefix"] - extra * weights["extra"]
            
            # Bonus gradual por Levenshtein (para gradiente entre prefijos)
            if prefix < len(target):
                dist = levenshtein(c.output, target)
                max_len = max(len(c.output), len(target))
                if max_len > 0:
                    sim += (1.0 - dist / max_len) * weights["prefix"] * 0.1
        
        s = sim
        s -= c.steps * weights["step"]
        s -= len(c.program) * weights["program_len"]
        s -= len(c.input_data) * weights["input_len"]
        
        # Halted bonus SOLO si output no vacío (evita programas triviales)
        if c.halted and (c.output or not target):
            s += weights["halted"]
        return s
    return fitness


# --- Operadores genéticos ---

def crossover(genome1: GENOME, genome2: GENOME,
              max_program_length: int, max_input_length: int) -> GENOME:
    """Crossover de un punto en program y en input independientemente."""
    prog1, inp1 = genome1
    prog2, inp2 = genome2
    
    # Crossover programa
    if prog1 and prog2:
        cut = random.randint(0, min(len(prog1), len(prog2)))
        child_prog = prog1[:cut] + prog2[cut:]
    else:
        child_prog = prog1 or prog2
    
    # Crossover input
    if inp1 and inp2:
        cut = random.randint(0, min(len(inp1), len(inp2)))
        child_inp = inp1[:cut] + inp2[cut:]
    else:
        child_inp = inp1 or inp2
    
    # Truncar si excede límites
    child_prog = child_prog[:max_program_length]
    child_inp = child_inp[:max_input_length]
    
    return (child_prog, child_inp)


def mutate(genome: GENOME, max_program_length: int, max_input_length: int,
           alphabet: bytes, mutation_rate: float = 0.1,
           fixed_program=None, fixed_input=None) -> GENOME:
    """Mutación puntual: insert/delete/replace en program e input (sesgada)."""
    prog, inp = list(genome[0]), list(genome[1])
    
    # Mutar programa
    if fixed_program is None and prog and random.random() < mutation_rate:
        op = random.choice(["insert", "delete", "replace"])
        if op == "insert" and len(prog) < max_program_length:
            prog.insert(random.randint(0, len(prog)), biased_random_instruction())
        elif op == "delete":
            prog.pop(random.randint(0, len(prog) - 1))
        elif op == "replace":
            prog[random.randint(0, len(prog) - 1)] = biased_random_instruction()
    
    # Mutar input
    if fixed_input is None and inp and random.random() < mutation_rate:
        op = random.choice(["insert", "delete", "replace"])
        if op == "insert" and len(inp) < max_input_length:
            inp.insert(random.randint(0, len(inp)), random.choice(alphabet))
        elif op == "delete":
            inp.pop(random.randint(0, len(inp) - 1))
        elif op == "replace":
            inp[random.randint(0, len(inp) - 1)] = random.choice(alphabet)
    
    return (tuple(prog), bytes(inp))


def smart_mutate(genome: GENOME, max_program_length: int, max_input_length: int,
                 alphabet: bytes, mutation_rate: float = 0.15,
                 fixed_program=None, fixed_input=None) -> GENOME:
    """Mutación semántica: prefiere ops estructurales (JNZ, loops) + sesgo OUT."""
    prog, inp = list(genome[0]), list(genome[1])
    
    if fixed_program is None and prog and random.random() < mutation_rate:
        # 40% insert JNZ (crea loops), 30% insert biased, 30% replace biased
        r = random.random()
        if r < 0.4 and len(prog) < max_program_length:
            # Insert JNZ hacia atrás (crea loop)
            pos = random.randint(0, len(prog))
            target = random.randint(0, min(15, pos))
            prog.insert(pos, encode("JNZ", target))
        elif r < 0.7:
            pos = random.randint(0, len(prog))
            prog.insert(pos, biased_random_instruction())
        else:
            prog[random.randint(0, len(prog) - 1)] = biased_random_instruction()
    
    if fixed_input is None and inp and random.random() < mutation_rate:
        op = random.choice(["insert", "delete", "replace"])
        if op == "insert" and len(inp) < max_input_length:
            inp.insert(random.randint(0, len(inp)), random.choice(alphabet))
        elif op == "delete":
            inp.pop(random.randint(0, len(inp) - 1))
        else:
            inp[random.randint(0, len(inp) - 1)] = random.choice(alphabet)
    
    return (tuple(prog), bytes(inp))


# --- Selección ---

def tournament_selection(population: List[Candidate], fitness_fn: Callable,
                         k: int = 3) -> Candidate:
    """Selección por torneo (presiona diversidad)."""
    contestants = random.sample(population, min(k, len(population)))
    return max(contestants, key=fitness_fn)


def fitness_proportionate_selection(population: List[Candidate], fitness_fn: Callable) -> Candidate:
    """Ruleta ponderada por fitness (shift para evitar negativos)."""
    fits = [fitness_fn(c) for c in population]
    min_fit = min(fits)
    shifted = [f - min_fit + 1e-6 for f in fits]
    total = sum(shifted)
    r = random.random() * total
    cum = 0.0
    for c, f in zip(population, shifted):
        cum += f
        if cum >= r:
            return c
    return population[-1]


# --- Búsqueda Genética Principal ---

@dataclass
class GeneticConfig:
    population_size: int = 100
    elite_size: int = 10
    max_generations: int = 500
    crossover_rate: float = 0.8
    mutation_rate: float = 0.15
    tournament_k: int = 3
    smart_mutation: bool = True
    stagnation_limit: int = 50  # Generaciones sin mejora -> reinyección aleatoria
    verbose: bool = True


def genetic_search(
    target: bytes,
    mode: str,  # "program", "input", "both"
    max_program_length: int,
    max_input_length: int,
    alphabet: bytes,
    max_steps: int = 1000,
    config: Optional[GeneticConfig] = None,
    seed: int = 0,
    weights=DEFAULT_WEIGHTS,
    fixed_program=None,
    fixed_input=None,
) -> SearchResult:
    """Algoritmo genético para búsqueda de programas SearchLang."""
    if isinstance(target, str):
        target = target.encode("utf-8")
    
    cfg = config or GeneticConfig()
    rng = random.Random(seed)
    
    fitness_fn = fitness_function(target, weights)
    
    # Inicializar población
    population = []
    for _ in range(cfg.population_size):
        genome = random_genome(max_program_length, max_input_length, alphabet,
                               fixed_program, fixed_input)
        c = genome_to_candidate(genome, fixed_program, fixed_input)
        r = run(c.program, c.input_data, max_steps)
        c.output = r.output
        c.steps = r.steps
        c.halted = r.halted
        c.score = fitness_fn(c)
        population.append(c)
    
    population.sort(key=lambda c: -c.score)
    best = population[0]
    
    evaluated = cfg.population_size
    gen = 0
    stagnation = 0
    t0 = time.time()
    
    if cfg.verbose:
        print(f"Genetic Search: target={target!r} mode={mode}")
        print(f"  pop={cfg.population_size} elite={cfg.elite_size} "
              f"crossover={cfg.crossover_rate} mut={cfg.mutation_rate}")
        print(f"  gen=0 best={best.score:.1f} prog_len={len(best.program)} "
              f"in_len={len(best.input_data)} out={best.output!r}")
    
    mutate_fn = smart_mutate if cfg.smart_mutation else mutate
    
    while gen < cfg.max_generations:
        gen += 1
        new_population = []
        
        # Elitismo: copiar mejores sin cambios
        new_population.extend(population[:cfg.elite_size])
        
        # Generar offspring
        while len(new_population) < cfg.population_size:
            if rng.random() < cfg.crossover_rate and len(population) >= 2:
                parent1 = tournament_selection(population, fitness_fn, cfg.tournament_k)
                parent2 = tournament_selection(population, fitness_fn, cfg.tournament_k)
                child_genome = crossover(
                    candidate_to_genome(parent1), candidate_to_genome(parent2),
                    max_program_length, max_input_length)
            else:
                parent = tournament_selection(population, fitness_fn, cfg.tournament_k)
                child_genome = candidate_to_genome(parent)
            
            child_genome = mutate_fn(
                child_genome, max_program_length, max_input_length, alphabet,
                cfg.mutation_rate, fixed_program, fixed_input)
            
            child = genome_to_candidate(child_genome, fixed_program, fixed_input)
            r = run(child.program, child.input_data, max_steps)
            child.output = r.output
            child.steps = r.steps
            child.halted = r.halted
            child.score = fitness_fn(child)
            new_population.append(child)
            evaluated += 1
        
        population = new_population
        population.sort(key=lambda c: -c.score)
        
        # Verificar mejora
        if population[0].score > best.score:
            best = population[0]
            stagnation = 0
        else:
            stagnation += 1
        
        # Reinyección si estancamiento
        if stagnation >= cfg.stagnation_limit:
            if cfg.verbose:
                print(f"  gen={gen} stagnation -> random injection")
            # Reemplazar peor 30% con aleatorios
            replace_count = cfg.population_size // 3
            for i in range(replace_count):
                idx = cfg.population_size - 1 - i
                genome = random_genome(max_program_length, max_input_length, alphabet,
                                       fixed_program, fixed_input)
                c = genome_to_candidate(genome, fixed_program, fixed_input)
                r = run(c.program, c.input_data, max_steps)
                c.output = r.output
                c.steps = r.steps
                c.halted = r.halted
                c.score = fitness_fn(c)
                population[idx] = c
            population.sort(key=lambda c: -c.score)
            stagnation = 0
        
        if cfg.verbose and gen % 25 == 0:
            print(f"  gen={gen} best={best.score:.1f} out={best.output!r} "
                  f"prog_len={len(best.program)} in_len={len(best.input_data)}")
        
        # Terminar si encontramos target exacto
        if best.output == target:
            if cfg.verbose:
                print(f"  FOUND at gen={gen}")
            break
    
    runtime = time.time() - t0
    
    return SearchResult(
        target=target, mode=mode, method="genetic", seed=seed, beam_width=0,
        max_program_length=max_program_length, max_input_length=max_input_length,
        alphabet=alphabet, max_steps=max_steps, max_generations=cfg.max_generations,
        found=best.output == target, best=best, generations=gen,
        candidates_evaluated=evaluated, runtime_s=runtime, randomized=True)


# --- Helper para CLI / bench ---

def run_genetic_bench(target="HELLO", mode="both", max_plen=8, max_ilen=6,
                      alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ", beam=256,
                      max_steps=512, pop=100, gens=200, seed=42):
    """Ejecución rápida para experimentos."""
    cfg = GeneticConfig(
        population_size=pop,
        max_generations=gens,
        elite_size=max(1, pop // 10),
        verbose=True,
    )
    result = genetic_search(
        target.encode() if isinstance(target, str) else target,
        mode, max_plen, max_ilen, alphabet.encode(),
        max_steps=max_steps, config=cfg, seed=seed)
    
    print(f"\n{'='*50}")
    print(f"GENETIC SEARCH RESULT")
    print(f"{'='*50}")
    print(f"Target: {target!r}")
    print(f"Found: {result.found}")
    print(f"Generations: {result.generations}")
    print(f"Candidates evaluated: {result.candidates_evaluated:,}")
    print(f"Best score: {result.best.score:.2f}")
    print(f"Best program: {result.best.program}")
    print(f"Best input: {result.best.input_data!r}")
    print(f"Best output: {result.best.output!r}")
    print(f"Runtime: {result.runtime_s:.2f}s")
    return result


def coevolution_search(
    target: bytes,
    max_program_length: int,
    max_input_length: int,
    alphabet: bytes,
    max_steps: int = 1000,
    config: Optional[GeneticConfig] = None,
    seed: int = 0,
    weights=DEFAULT_WEIGHTS,
    phases: int = 5,
    generations_per_phase: int = 50,
) -> Tuple[SearchResult, SearchResult]:
    """Co-evolución alternada con plantillas progresivas: empieza simple, crece hacia target.
    
    Fase 1: template 1-OUT → input 1-char
    Fase 2: template 2-OUT → input 2-char
    ...
    Fase N: template 5-OUT (HELLO) → input 5-char
    """
    if isinstance(target, str):
        target = target.encode("utf-8")
    
    cfg = config or GeneticConfig()
    phase_cfg = GeneticConfig(
        population_size=cfg.population_size,
        max_generations=generations_per_phase,
        elite_size=cfg.elite_size,
        crossover_rate=cfg.crossover_rate,
        mutation_rate=cfg.mutation_rate,
        tournament_k=cfg.tournament_k,
        smart_mutation=cfg.smart_mutation,
        verbose=cfg.verbose,
    )
    
    rng = random.Random(seed)
    target_len = len(target)
    
    # Plantillas progresivas: 1-OUT, 2-OUT, ..., target_len-OUT
    templates = []
    for n in range(1, target_len + 1):
        # IN OUT x n HALT
        t = []
        for _ in range(n):
            t.extend([5, 6])  # IN OUT
        t.append(7)  # HALT
        templates.append(tuple(t))
    
    best_input = b""
    best_program = templates[0]
    
    for phase in range(min(phases, target_len)):
        if cfg.verbose:
            print(f"\n{'='*50}")
            print(f"CO-EVOLUTION PHASE {phase + 1}/{min(phases, target_len)}: {phase+1}-OUT template")
            print(f"{'='*50}")
        
        # Usar plantilla de esta fase (crece progresivamente)
        best_program = templates[phase]
        
        # Optimizar INPUT con programa actual (fase n = n OUTs)
        if cfg.verbose:
            print(f"  Optimizando input con prog={best_program} ({len(best_program)} instr)")
        result_input = genetic_search(
            target, "input", len(best_program), max_input_length, alphabet,
            max_steps=max_steps, config=phase_cfg, seed=rng.randint(0, 2**31-1),
            weights=weights, fixed_program=best_program
        )
        best_input = result_input.best.input_data
        if cfg.verbose:
            print(f"  Best input: {best_input!r} -> out={result_input.best.output!r} (target prefix: {target[:phase+1]!r})")
        
        if result_input.found:
            if cfg.verbose:
                print(f"  FOUND exact match!")
            return result_input, SearchResult(
                target=target, mode="program", method="genetic", seed=seed,
                max_program_length=len(best_program), max_input_length=len(best_input),
                alphabet=alphabet, max_steps=max_steps, max_generations=generations_per_phase,
                found=True, best=result_input.best, generations=phase+1,
                candidates_evaluated=result_input.candidates_evaluated,
                runtime_s=result_input.runtime_s, randomized=True
            )
        
        # Optimizar PROGRAM con input actual (permite mutar plantilla)
        if cfg.verbose:
            print(f"  Optimizando programa con input={best_input!r}")
        result_prog = genetic_search(
            target, "program", max_program_length, len(best_input), alphabet,
            max_steps=max_steps, config=phase_cfg, seed=rng.randint(0, 2**31-1),
            weights=weights, fixed_input=best_input
        )
        best_program = result_prog.best.program
        if cfg.verbose:
            print(f"  Best program: {best_program} ({len(best_program)} instr) -> out={result_prog.best.output!r}")
        
        if result_prog.found:
            if cfg.verbose:
                print(f"  FOUND exact match!")
            return result_prog, result_prog
    
    # Fase final: usar plantilla completa target_len-OUT
    if cfg.verbose:
        print(f"\n{'='*50}")
        print(f"FASE FINAL: plantilla completa {target_len}-OUT")
        print(f"{'='*50}")
    
    best_program = templates[-1]
    result_input = genetic_search(
        target, "input", len(best_program), max_input_length, alphabet,
        max_steps=max_steps, config=phase_cfg, seed=rng.randint(0, 2**31-1),
        weights=weights, fixed_program=best_program
    )
    best_input = result_input.best.input_data
    
    result_prog = genetic_search(
        target, "program", max_program_length, len(best_input), alphabet,
        max_steps=max_steps, config=phase_cfg, seed=rng.randint(0, 2**31-1),
        weights=weights, fixed_input=best_input
    )
    
    return result_input, result_prog


if __name__ == "__main__":
    # Quick test
    result = run_genetic_bench("HI", max_plen=6, max_ilen=3, pop=50, gens=100)