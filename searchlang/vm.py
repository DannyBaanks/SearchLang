"""SEARCHLANG - VM minimalista (9 opcodes, tape de 256 bytes, determinista)."""

ENGINE_VERSION = "0.1.0"

OPS = ("INC", "DEC", "LEFT", "RIGHT", "ZERO", "IN", "OUT", "HALT")
JNZ_BASE = len(OPS)              # 8
JNZ_TARGETS = 16                 # JNZ n, n in 0..15
VOCAB = JNZ_BASE + JNZ_TARGETS   # 24 encodings por posicion


def decode(ins):
    """int -> (opcode, operand|None)."""
    if 0 <= ins < JNZ_BASE:
        return OPS[ins], None
    if JNZ_BASE <= ins < VOCAB:
        return "JNZ", ins - JNZ_BASE
    raise ValueError(f"instruccion invalida: {ins}")


def encode(op, operand=0):
    """opcode+operand -> int."""
    if op == "JNZ":
        if not (0 <= operand < JNZ_TARGETS):
            raise ValueError(f"JNZ operand fuera de rango: {operand}")
        return JNZ_BASE + operand
    return OPS.index(op)


class RunResult:
    __slots__ = ("output", "steps", "halted")

    def __init__(self, output, steps, halted):
        self.output = output      # bytes
        self.steps = steps
        self.halted = halted      # True si HALT o fin natural (pc fuera de rango)


def run(program, data=b"", max_steps=1000):
    """Ejecuta `program` (tupla de ints) con input `data` (bytes).

    Semantica:
      - mem = bytearray(256); p y pc empiezan en 0; ip = 0.
      - pc fuera de rango (incremento o JNZ invalido) => fin natural = halted.
      - max_steps alcanzado sin halt => cut (halted=False).
    """
    mem = bytearray(256)
    pc = 0
    p = 0
    ip = 0
    out = bytearray()
    n = len(program)
    steps = 0
    while steps < max_steps:
        if pc < 0 or pc >= n:
            return RunResult(bytes(out), steps, True)
        ins = program[pc]
        if ins < JNZ_BASE:
            op = OPS[ins]
            if op == "INC":
                mem[p] = (mem[p] + 1) & 0xFF
            elif op == "DEC":
                mem[p] = (mem[p] - 1) & 0xFF
            elif op == "LEFT":
                p = (p - 1) & 0xFF
            elif op == "RIGHT":
                p = (p + 1) & 0xFF
            elif op == "ZERO":
                mem[p] = 0
            elif op == "IN":
                mem[p] = data[ip] if ip < len(data) else 0
                ip += 1
            elif op == "OUT":
                out.append(mem[p])
            else:  # HALT
                return RunResult(bytes(out), steps + 1, True)
            pc += 1
            steps += 1
        else:  # JNZ n
            if mem[p] != 0:
                pc = ins - JNZ_BASE
            else:
                pc += 1
            steps += 1
    return RunResult(bytes(out), steps, False)


class TraceStep:
    __slots__ = ("step", "ins_text", "ptr", "cell", "consumed", "produced")

    def __init__(self, step, ins_text, ptr, cell, consumed, produced):
        self.step = step
        self.ins_text = ins_text
        self.ptr = ptr
        self.cell = cell
        self.consumed = consumed
        self.produced = produced


def trace(program, data=b"", max_steps=1000):
    """Registro por paso para verificar resultados manualmente."""
    mem = bytearray(256)
    pc = 0
    p = 0
    ip = 0
    n = len(program)
    steps = 0
    rows = []
    while steps < max_steps:
        if pc < 0 or pc >= n:
            break
        ins = program[pc]
        op, operand = decode(ins)
        ins_text = f"JNZ {operand}" if op == "JNZ" else op
        consumed = ""
        produced = ""
        halted_here = False
        if op == "INC":
            mem[p] = (mem[p] + 1) & 0xFF
        elif op == "DEC":
            mem[p] = (mem[p] - 1) & 0xFF
        elif op == "LEFT":
            p = (p - 1) & 0xFF
        elif op == "RIGHT":
            p = (p + 1) & 0xFF
        elif op == "ZERO":
            mem[p] = 0
        elif op == "IN":
            consumed = chr(data[ip]) if ip < len(data) else "<EOF>"
            mem[p] = data[ip] if ip < len(data) else 0
            ip += 1
        elif op == "OUT":
            produced = chr(mem[p])
        elif op == "HALT":
            halted_here = True
        else:  # JNZ
            if mem[p] != 0:
                pc = operand
            else:
                pc += 1
        rows.append(TraceStep(steps + 1, ins_text, p, mem[p], consumed, produced))
        steps += 1
        if halted_here:
            break
        if op != "JNZ":
            pc += 1
    return rows


def program_to_text(program):
    lines = []
    for ins in program:
        op, operand = decode(ins)
        lines.append(f"JNZ {operand}" if op == "JNZ" else op)
    return "\n".join(lines)


def parse_program(text):
    """Parsea un .sl: una instruccion por linea, comentarios con #."""
    prog = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        op = parts[0].upper()
        if op == "JNZ":
            if len(parts) != 2:
                raise ValueError(f"JNZ requiere operando: {line!r}")
            prog.append(encode("JNZ", int(parts[1])))
        else:
            if len(parts) != 1:
                raise ValueError(f"instruccion sin operando esperado: {line!r}")
            prog.append(encode(op))
    return tuple(prog)
