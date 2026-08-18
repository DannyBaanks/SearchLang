# SEARCHLANG — EXPERIMENT REPORT (§26)

**Fecha**: 2026-08-17
**Engine version**: 0.1.0
**Estado**: PLAN (DESIGN.md) + CODER completados; todos los tests verdes; bench FASE 1-5 + QUINE Q1-Q4 ejecutado con evidencia verificada.

---

## 1. STATUS

| Componente | Estado |
|-----------|--------|
| VM (9 opcodes, tape 256B, determinista) | COMPLETE |
| Parser / trace / text round-trip | COMPLETE |
| Scoring (§4) | COMPLETE |
| Beam search con diversidad estructural + relleno (§5) | COMPLETE |
| Exhaustive en orden (len_program, len_input, lex) (§7) | COMPLETE |
| Gate de espacio + `--force` (exit 2) | COMPLETE |
| Evidencia + hashes sha256 reproducibles (§8) | COMPLETE |
| CLI (run/search/inspect/trace/bench/verify) | COMPLETE |
| FASE 1-4 | PASS |
| FASE 5 ("HELLO") | NOT FOUND (honesto, documentado) |
| QUINE Q1-Q4 | NOT FOUND (honesto, documentado) |
| Comparación con Malbolge | CONCEPTUAL (no ejecutado) |

## 2. TESTS

`python -m pytest tests` → **93 passed** (45s). Cubren: parser, VM (cada opcode,
wrap, EOF, HALT, fin natural, cut por max_steps, loops, determinismo), scoring
(exact/prefix/extra/penalties/halted bonus, target inmutable), espacio,
expansión, beam (found, determinismo, seed, prune: diversidad-first + relleno),
exhaustive (orden mínimo, contabilidad de candidatos), concurrencia
exhaustive==beam, evidencia (hashes presentes, verify OK, tamper detectado,
reproducibilidad), CLI (run/trace/search/input-mode/gates/force/verify/inspect),
**quine** (encode_candidate, verify_quine, quine_score, beam_search_quine,
exhaustive_search_quine, evidence, verify, tamper detection, CLI).

## 3. SEARCH RESULTS

Ver README.md tabla FASE 1-5 + QUINE Q1-Q4. Destacados:

- **FASE 2**: beam (6,397 candidatos, 0.03s) vs exhaustive (925,032, 2.73s) →
  **~145x menos candidatos, ~90x más rápido**, misma solución.
- **FASE 4** (experimento central, BOTH, beam 256, alphabet AZ, plen 8, ilen 4):
  FOUND "HI" en 105,627 candidatos / 0.83s → solución mínima
  `IN OUT INC OUT` + input `H`.
- **FASE 5**: NOT FOUND honesto. Mejor candidato: `IN OUT JNZ 0 JNZ 0` + input
  `HELLO` → output `HELLO\x00` (score 5374; le falta el corte final del EOF).
- **QUINE Q1-Q4**: NOT FOUND honesto en todos los espacios explorados.
  - Q1 (plen≤1, ilen≤1): exhaustive 675, beam 395 candidatos
  - Q2 (plen≤2, ilen≤1): exhaustive 16,227, beam 1,659
  - Q3 (plen≤3, ilen≤2): exhaustive 10,140,775, beam 7,935 → **beam ~1270x más rápido**
  - Q4 (plen≤4, ilen≤2, beam 256): 32,039 candidatos / 0.29s
- **Determinismo**: dos ejecuciones idénticas → mismo `evidence_hash`
  (`f37da2bc...` en test manual).

## 4. EVIDENCE

- `results/search_*.json`: una por búsqueda; `bench_batch_20260817_175150.json`
  con `batch_hash: f1f2ecc8634ad56e43aead390d2b179fb5b4c095996fd01a4ce3bbb3f46f1b5f`.
- Campos: target, mode, method, seed, beam, longitudes, alphabet, max_steps,
  generations, candidates_evaluated, best_score, found, program, input, output,
  steps, runtime_s, search_space, weights, engine_version, source_commit.
- **QUINE fields**: `search_type: "quine"`, `quine_definition`, `source`,
  `quine_match`, `exact_match`, `program_length`, `input_length`.
- Hashes: config/program/input/output/evidence (payload sin `_hash` y sin
  `runtime_s` → reproducible). `verify_evidence` re-ejecuta y re-computa:
  **todas las evidencias del bench verifican OK**.
- Tampering detectado por verify (tests + test manual).

## 5. HALLAZGOS DE DISEÑO (durante CODER)

1. **Cap de diversidad por output era un filtro duro que mataba semillas**:
   `(IN,..)` (output vacío) perdía contra `(INC,..)` en el desempate lex. Fix:
   clase de diversidad `(output, frozenset(opcodes))` + **relleno** por score
   si la diversidad no llena el beam → semillas prometedoras siempre entran.
2. **El primer loop de diversidad no limitaba a beam_width** → explosión de
   memoria en FASE 4 (beam 256). Fix: break en beam_width.
3. **Solución mínima "HI" ≠ echo clásico**: `IN OUT INC OUT` + `H` produce
   "HI" en 4 pasos (H=72, INC→73=I). El orden documentado de exhaustive la
   encontró primero; beam converge a la misma → consistencia validada.
4. **`runtime_s` rompía la reproducibilidad del evidence_hash** → excluido del
   payload con hash (documentado en DESIGN.md §8).
5. **WISA-SEARCH v0.1 formalizada**: ISA de 9 opcodes, serialización canónica
   u8, definición formal de quine sobre punto fijo ejecutable.
5. **SEARCHQUINELANG integrado**: verifier puro, quine scoring, beam/exhaustive
   quine, evidence extendida, verify extendido, CLI, benchmarks Q1-Q4.

## 6. LIMITATIONS

- FASE 5: no found para "HELLO" con beam 256/plen 8/ilen 6 (mejor: `HELLO\x00`).
- QUINE Q1-Q4: no found en espacios explorados; no se puede afirmar inexistencia
  absoluta de quines en WISA-SEARCH v0.1.
- Comparación con Malbolge es conceptual (literatura), no ejecutada aquí: el
  objetivo era demostrar medición honesta, no reimplementar Malbolge.
- Exhaustive solo factible en espacios pequeños (gate 2e6 sin `--force`).
- Python: ~12.8k ejecuciones de VM por generación con beam 256; suficiente para
  estos presupuestos, no para escalar mucho más.
