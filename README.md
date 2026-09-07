# SearchLang

Esolang experimental donde **programa e input son ambos variables de busqueda**:
dado un target, un algoritmo de busqueda (beam o exhaustive) encuentra el par
`(programa, input)` cuyo output lo produce.

Incluye **SEARCHQUINELANG**: motor de busqueda de quines (puntos fijos ejecutables)
sobre WISA-SEARCH v0.1.

Diseno completo y justificacion: [DESIGN.md](DESIGN.md).

## Instalacion / uso

```
python -m searchlang.cli --help
python -m searchlang.cli search both --target HI --program-length 4 --input-length 2
python -m searchlang.cli search quine --program-length 4 --input-length 2 --beam 256 --max-steps 1000
python -m searchlang.cli run programa.sl input.txt
python -m searchlang.cli trace programa.sl input.txt
python -m searchlang.cli verify results/search_*.json
```

Pruebas: `python -m pytest tests` (93 pruebas).

## ISA (9 opcodes) — WISA-SEARCH v0.1

`INC`, `DEC`, `LEFT`, `RIGHT`, `ZERO`, `IN`, `OUT`, `HALT`, `JNZ n` (n=0..15).
Memoria: 256 bytes con wrap; IN regresa 0 en EOF; pc fuera de rango = fin
natural; `max_steps` sin halt = corte. Encoding de busqueda: entero 0..23 por
posicion (VOCAB=24).

### Serializacion canonica de candidato (WISA-SEARCH v0.1)

```
encode_candidate(program, input) = <program_len:u8><program_bytes><input_len:u8><input_bytes>
```

### Definicion formal de Quine

Un candidato `C = (program, input)` es QUINE si y solo si:

```
halted == true  AND  output == encode_candidate(program, input)
```

## Resultados (FASE 1-5 + QUINE Q1-Q4, 2026-08-17)

| FASE | Busqueda | target | metodo | found | candidatos | tiempo |
|------|----------|--------|--------|-------|-----------|--------|
| 1 | BOTH | "A" | exhaustive | YES | 4,528 | 0.01s |
| 1 | BOTH | "A" | beam | YES | 4,323 | 0.01s |
| 2 | BOTH | "HI" | exhaustive | YES | 925,032 | 2.73s |
| 2 | BOTH | "HI" | beam | YES | 6,397 | 0.03s |
| 3 | INPUT | "HI" | exhaustive | YES | 218 | 0.00s |
| 3 | INPUT | "HI" | beam | YES | 703 | 0.00s |
| 4 | BOTH | "HI" | beam (256) | YES | 105,627 | 0.83s |
| 5 | BOTH | "HELLO" | beam (256) | **NO** | 143,606 | 1.25s |
| Q1 | QUINE | (self) | exhaustive | NO | 675 | 0.00s |
| Q1 | QUINE | (self) | beam | NO | 395 | 0.00s |
| Q2 | QUINE | (self) | exhaustive | NO | 16,227 | 0.08s |
| Q2 | QUINE | (self) | beam | NO | 1,659 | 0.01s |
| Q3 | QUINE | (self) | exhaustive | NO | 10,140,775 | 58.57s |
| Q3 | QUINE | (self) | beam | NO | 7,935 | 0.06s |
| Q4 | QUINE | (self) | beam (256) | NO | 32,039 | 0.29s |

- Solucion minima "HI": `IN OUT INC OUT` + input `H` (4 pasos) — valida el
  orden de exhaustive y el resultado del beam.
- FASE 5: el mejor candidato produce `HELLO\x00` (le falta cortar el 6to char)
  — resultado honesto de no-found.
- QUINE Q1-Q4: no se encontraron quines en espacios explorados; beam es
  ~1000x mas rapido que exhaustive en Q3 (7,935 vs 10,140,775 candidatos).
- Evidencia JSON por busqueda con hashes sha256; todas verifican
  (`searchlang verify` re-ejecuta y re-computa).
- Determinismo: misma busqueda → mismo `evidence_hash` (reproducible).

## Uso QUINE

```bash
# Exhaustive en espacio diminuto
python -m searchlang.cli search quine --program-length 2 --input-length 1 --input-alphabet AB --max-steps 100 --method exhaustive --force

# Beam en espacio mayor
python -m searchlang.cli search quine --program-length 4 --input-length 2 --beam 256 --max-steps 1000 --force
```

## Estructura

```
searchlang/
  vm.py       # VM minimalista (run, trace, parser)
  search.py   # scoring, beam, exhaustive, evidencia + hashes + quine
  cli.py      # run / search / trace / inspect / bench / verify
  bench.py    # FASE 1-5 + QUINE Q1-Q4 + comparacion Malbolge
tests/        # 93 pruebas (VM, busqueda, CLI, evidencia, quine)
results/      # evidencias generadas + batch summary con batch_hash
```
