# SEARCHLANG — DESIGN (PLAN Fase)

> Esolang experimental donde **programa e input son ambos variables de búsqueda**.
> Antítesis arquitectónica de ISyCo: 3 módulos, cero abstracciones empresariales.

## 1. WISA-SEARCH v0.1 — La ISA de SEARCHLANG

**WISA = Workload Instruction Set Architecture** — frontera semántica que define qué trabajo debe realizarse; el sustrato (Python VM, futuro Zig, futuro Autobolge) decide cómo ejecutarlo.

**WISA-SEARCH v0.1** es la ISA definida por este proyecto. No es un estándar universal; es la frontera contractual de SEARCHLANG.

### 1.1 Instrucciones (9 opcodes, vocab=24)

| # | Nombre | Semántica |
|---|--------|-----------|
| 0 | `INC` | `mem[p] = (mem[p] + 1) mod 256` |
| 1 | `DEC` | `mem[p] = (mem[p] - 1) mod 256` |
| 2 | `LEFT` | `p = (p - 1) mod 256` |
| 3 | `RIGHT` | `p = (p + 1) mod 256` |
| 4 | `ZERO` | `mem[p] = 0` |
| 5 | `IN` | `mem[p] = data[ip]; ip += 1` (EOF → 0) |
| 6 | `OUT` | `out.append(mem[p])` |
| 7 | `HALT` | detener |
| 8..23 | `JNZ n` | si `mem[p] != 0`: `pc = n` (target absoluto 0..15) |

- **Encoding**: cada posición de programa = entero `0..23` (24 instrucciones). `vocab = 24`.
- **Memoria**: bytearray de 256 celdas (wrap). Puntero `p` y PC wrap 0..255.
- **Input**: bytes (alphabet finito). **Output**: bytes.
- **PC** fuera de rango (por incremento o por `JNZ` inválido) → terminación natural = halt.
- **Presupuesto**: si `steps == max_steps` sin halt → estado `cut` (no-halted).

### 1.2 VM (Máquina Virtual Determinista)

- **Estado**: `(pc, p, mem[256], ip, out)` — determinista, sin RNG, sin aleatoriedad.
- `run(program, input, max_steps) -> RunResult{output, steps, halted}`.
- `trace(...)` → registro por paso para verificar que el resultado no es falso.

### 1.3 Serialización Canónica de Candidato (WISA-SEARCH v0.1)

```
encode_candidate(program, input) -> bytes
    = <program_len:u8><program_bytes><input_len:u8><input_bytes>
```

- Determinista, inequívoca, reproducible.
- `program_len` y `input_len` como u8 (máx 255 cada uno).
- Self-delimiting, no ambiguo.

### 1.4 Definición Formal de Quine sobre WISA-SEARCH

Un candidato `C = (program, input)` es **QUINE** si y solo si:

```
halted == true  AND  output == encode_candidate(program, input)
```

Donde:
- `output` = `run(program, input, max_steps).output`
- `encode_candidate(program, input)` = serialización canónica (1.3)

**No se aceptan**: prefix match, output + basura, output truncado, output con `\0` adicional, candidate que no halt.

---

## 2. VM (referencia a 1.2)

- Estado: `(pc, p, mem[256], ip, out)` — determinista, sin RNG, sin aleatoriedad.
- `run(program, input, max_steps) -> RunResult{output, steps, halted}`.
- `trace(...)` → registro por paso (step, instrucción, ptr, cell, in, out) para verificar que el resultado no es falso.

## 3. Espacio de búsqueda (calculado ANTES, mostrado por el CLI)

- `program space = Σ_{l=0}^{L} 24^l` (todas las longitudes hasta `max_program_length`)
- `input space  = Σ_{l=0}^{I} |alphabet|^l`
- `combined = program_space × input_space` (solo en BOTH; en PROGRAM se fija el input, en INPUT se fija el programa)
- **Gate**: si `combined > 1e12` → `SEARCH SPACE TOO LARGE` + exige `--force` (exit 2).
  Exhaustive además exige `combined ≤ 2e6` sin `--force`.

## 4. Scoring (cada término justificado)

```
score = SIM(output, target)
        − steps×1.0            [penalidad de pasos: soluciones cortas = más baratas, menos ruido]
        − |program|×1.0        [penalidad de longitud de programa: navaja de Occam]
        − |input|×1.0          [penalidad de longitud de input: misma razón]
        + 500 si halted        [un output cortado por max_steps es un veredicto arbitrario;
                                 un output que halta es genuino → +0.5 chars de progreso]

SIM:
  output == target → 1,000,000        [dominio total: un match exacto SIEMPRE gana]
  si no → prefix_len(output, target)×1000 − max(0, |output|−|target|)×100
          [progreso incremental: cada char correcto vale 1000 ≫ cualquier penalidad
           realista; chars extra (basura) penalizados para no inflar output]
```

- Empate (orden total determinista): `score desc → halted desc → |program| asc → |input| asc → programa lex → input lex`.
- **Target inmutable**: jamás se modifica; solo se lee.

## 5. Beam search (algoritmo documentado)

1. Beam inicial: `(program=(), input=())` ejecutado.
2. Por generación:
   - **Expansión** (según modo): PROGRAM → 24 hijos (append instrucción); INPUT → |alphabet| hijos (append char); BOTH → 24 + |alphabet| hijos.
   - **Ejecutar** todos los hijos (max_steps).
   - **Score** + dedupe exacto de `(program, input)`.
   - **Sort** por orden total.
   - **Diversidad estructural**: por clase `(output, frozenset(opcodes del programa))`, admite como máximo `max(1, beam//8)` candidatos por clase. Evita que el beam colapse en copias del mismo programa sin descartar semillas prometedoras (un `(IN,...)` con output vacío se distingue de un `(INC,...)`).
   - **Relleno**: si la diversidad no llena el beam, se admiten el resto por score (orden total) hasta `beam_width`. Documentado: el cap es prioridad, no filtro duro.
   - **Keep top K** (`beam_width`).
3. Termina cuando: `FOUND` (output == target), beam vacío, o `generations > max_program_length + max_input_length` (cada generación añade a lo sumo una unidad).
4. Se conserva el **mejor candidato global** de todas las generaciones (append puede bajar score por las penalidades de longitud).
5. Modo determinista puro. `--random`: reordenar expansión con `rng(seed)` (experimento separado, mismo seed → mismo resultado).

## 6. Modos (existentes)

- `SEARCH PROGRAM`: input fijo (vacío por defecto), target fijo → varía programa.
- `SEARCH INPUT`: programa fijo (dado), target fijo → varía input.
- `SEARCH BOTH`: ambos varían (experimento central).

## 7. Exhaustive (solo espacios pequeños)

Enumeración en orden `(len_program, len_input, encoding lex, input lex)` — la primera solución encontrada es **mínima en ese orden documentado** (≈ "solución más corta"). Se usa para comparar optimalidad vs beam.

## 8. Evidencia (agregada, no gigabytes)

Cada búsqueda escribe `results/search_<target>_<mode>_<seed>_<ts>.json` con: target, mode, seed, beam, longitudes, alphabet, max_steps, generations, candidates_evaluated, best_score, found, program (texto), input, output, steps, runtime, engine_version, source_commit.
Hashes (sha256 de JSON canónico): `config_hash`, `program_hash`, `input_hash`, `output_hash`, `evidence_hash` (del payload sin hashes y sin `runtime_s` — no determinista; el resto de campos sí lo son → hash reproducible). Batch: `batch_hash` (concat de evidencias), `evidence_root_hash`.
`searchlang verify` re-ejecuta programa+input, compara output y re-computa hashes → detección de manipulación.

## 9. Riesgos y mitigaciones

| Riesgo | Mitigación |
|--------|-----------|
| Beam colapsa en una clase de output | diversity cap por clase (output + opcodes), beam//8, con relleno por score |
| Gradiente de score plano ("HI" exige 2 chars exactos) | prefix×1000 por char → el beam sube char a char |
| Explosión combinatoria accidental | gate de espacio + `--force` explícito |
| Rendimiento Python (candidates × max_steps) | benches pequeños, stop temprano en FOUND, presupuestos cortos |
| Soluciones degeneradas (echo: `IN OUT`) | legítimas (ambos son variables de búsqueda) y documentadas |
| Beam encuentra solución ≠ óptima | exhaustive en espacios pequeños da la referencia de optimalidad |
| Trampa (hardcode) | prohibido en el engine; tests con fixtures separadas |

## 10. Comparación conceptual con Malbolge (§19)

Tabla en evidencia con métricas **medidas** de SEARCHLANG + referencias **cualitativas de literatura** de Malbolge (no ejecutado aquí): Malbolge = 3 ops + self-modifying, programas mínimos de ~100 instrucciones, espacio ~1e50+ para 100 instr (literatura). SEARCHLANG: vocab 24, branching bajo, soluciones de 2-12 instrucciones. Métricas: solución más corta, candidatos evaluados, tiempo, branching factor, beam survival.

---

## 11. SEARCHQUINELANG — Motor de Quines sobre WISA-SEARCH

SEARCHQUINELANG no es un proyecto nuevo: es el **modo QUINE** añadido al engine existente de SEARCHLANG. Busca **puntos fijos ejecutables** sobre WISA-SEARCH v0.1.

### 11.1 Pregunta experimental

¿Existe un par `(program, input)` cuya ejecución produzca exactamente su propia representación canónica?

Formalmente:

```
F(program, input) == encode_candidate(program, input)
```

Donde:
- `F(program, input)` = `run(program, input, max_steps).output`
- `encode_candidate` = serialización canónica WISA-SEARCH v0.1 (§1.3)

Una solución es QUINE **solo si**:
- `halted == true`
- `output == source` (igualdad exacta byte a byte)

No se aceptan: prefix match, output + basura, output truncado, output con `\0` adicional, candidate que no halt.

### 11.2 Target = Self-Target

En modos existentes (PROGRAM/INPUT/BOTH), el target es **externo e inmutable** (ej: "HI").
En modo QUINE, el target **es el propio candidato**:

```
target(C) = encode_candidate(C.program, C.input)
```

Cada candidato tiene su propio target. No existe target global fijo.

### 11.3 Verificador Puro (FASE 3)

```python
def verify_quine(program, input_data, max_steps=1000) -> QuineResult:
    r = run(program, input_data, max_steps)
    source = encode_candidate(program, input_data)
    return QuineResult(
        program=program, input_data=input_data,
        source=source, output=r.output,
        steps=r.steps, halted=r.halted,
        quine_match=(r.halted and r.output == source)
    )
```

- **Puro**: no usa scoring, solo igualdad exacta + halt.
- El scoring solo guía la búsqueda; la verificación exacta manda.

### 11.4 Quine Scoring (FASE 4)

```python
QUINE_WEIGHTS = {
    "exact": 1_000_000.0,   # match exacto domina
    "prefix": 1_000.0,      # progreso incremental hacia source
    "extra": 100.0,         # chars extra penalizados
    "step": 1.0,
    "program_len": 1.0,
    "input_len": 1.0,
    "halted": 500.0,        # bonus por halt genuino
}

def quine_score(program, input_data, output, steps, halted, source):
    if output == source:
        sim = QUINE_WEIGHTS["exact"]
    else:
        prefix = common_prefix_len(output, source)
        extra = max(0, len(output) - len(source))
        sim = prefix * QUINE_WEIGHTS["prefix"] - extra * QUINE_WEIGHTS["extra"]
    s = sim
    s -= steps * QUINE_WEIGHTS["step"]
    s -= len(program) * QUINE_WEIGHTS["program_len"]
    s -= len(input_data) * QUINE_WEIGHTS["input_len"]
    if halted:
        s += QUINE_WEIGHTS["halted"]
    return s
```

- Target = `source` del candidato (calculado por candidato, no global).
- `exact` domina cualquier aproximación.
- Penaliza: output extra, truncado, no-halt.

### 11.5 Beam Search Quine (FASE 5)

Reutiliza infraestructura existente:
- `expand_children`, `prune_beam`, `diversity_key`, `sort_key`
- Root: `Candidate((), b"")` para BOTH
- Por generación: expand → run → `verify_quine` → `quine_score` → dedupe → prune
- `found = best.quine_match` (no `best.output == target`)
- Conserva mejor global como modo existente

### 11.6 Exhaustive Quine (FASE 7)

Orden: `(len_program, len_input, program_lex, input_lex)`
Primera quine = mínima en ese orden.
Gate: `combined ≤ EXHAUSTIVE_LIMIT` (2e6).

### 11.7 Evidencia Extendida (FASE 10)

Campos adicionales en `build_evidence`:
```json
{
  "search_type": "quine",
  "quine_definition": "encode_candidate = <program_len><program><input_len><input>",
  "source": "...",
  "quine_match": true,
  "exact_match": true,
  "program_length": 4,
  "input_length": 2
}
```

Mantiene hashes existentes (`config_hash`, `program_hash`, `input_hash`, `output_hash`, `evidence_hash`). `runtime_s` excluido del evidence_hash (ya implementado).

### 11.8 Verify Extendido (FASE 11)

`searchlang verify` re-ejecuta:
1. `run(program, input, max_steps)`
2. Reconstruye `source = encode_candidate(program, input)`
3. Compara `output == source`
4. Comprueba `halted`
5. Re-computa hashes
6. Detecta tampering

No confía en `quine_match: true` almacenado; recalcula.

### 11.9 CLI (FASE 12)

```bash
python -m searchlang.cli search quine \
    --program-length 4 \
    --input-length 2 \
    --beam 256 \
    --max-steps 1000 \
    --method beam|exhaustive \
    --force
```

- No usa `--target` (target = self)
- Modo implícito: BOTH (programa + input varían)
- Gate por espacio combinado

### 11.10 Benchmarks de Investigación (FASE 16)

| FASE | program_len | input_len | method | objetivo |
|------|-------------|-----------|--------|----------|
| Q1 | ≤1 | ≤1 | exhaustive + beam | validar verifier |
| Q2 | ≤2 | ≤1 | exhaustive + beam | primera búsqueda real |
| Q3 | ≤3 | ≤2 | exhaustive + beam | búsqueda con input |
| Q4 | ≤4 | ≤2 | beam | espacio mayor |

Cada aumento registrado. No saltar a espacios gigantes.

### 11.11 Oracle Test (FASE 9)

Si no existe quine conocida para WISA-SEARCH v0.1:
- Tests negativos: near-quine, exacto pero no halt, halt pero output incorrecto, output con byte extra, output truncado
- Verificar que todas son rechazadas

### 11.12 Comparación Beam vs Exhaustive (FASE 15)

En espacios donde exhaustive cabe:
- Comparar: found, candidate, program_length, input_length, candidates_evaluated, runtime, steps
- Si ambos encuentran la misma solución mínima → consistencia documentada
- No afirmar optimalidad del beam fuera del espacio oracle

### 11.13 No Hacer Trampa (FASE 14)

PROHIBIDO:
- Leer propio archivo desde filesystem durante ejecución
- Acceder a source externo desde la VM
- Hardcodear target
- Modificar target después de generar candidato
- Aceptar output aproximado como quine
- Usar información externa durante ejecución
- Alterar VM para favorecer quines
- Introducir estado oculto o RNG en camino determinista

La quine debe producirse únicamente por: `program + input + VM` según reglas WISA-SEARCH.

---

## 12. Documentación actualizada

- **DESIGN.md**: este documento (WISA-SEARCH v0.1 + SEARCHQUINELANG)
- **README.md**: uso `search quine`
- **EXPERIMENT_REPORT.md**: resultados FASE Q1-Q4
