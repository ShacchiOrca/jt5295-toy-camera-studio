"""
OpenRISC 1000 (or1knd, 32-bit Little-Endian, no delay slots) Assembler & CPU Simulator.
"""
import struct


class Or1kAsm:
    def __init__(self, base_addr: int):
        self.base = base_addr
        self.items = []
        self.labels = {}
        self.pc = base_addr

    def label(self, name: str):
        self.labels[name] = self.pc

    def align(self, n: int):
        rem = self.pc % n
        if rem:
            pad = n - rem
            self.items.append(("data", b"\x00" * pad))
            self.pc += pad

    def emit_bytes(self, data: bytes):
        self.items.append(("data", data))
        self.pc += len(data)

    def _inst(self, fn):
        pc = self.pc
        self.items.append(("inst", pc, fn))
        self.pc += 4

    def _imm16(self, v):
        return v & 0xFFFF

    def _branch(self, op, target):
        def enc(pc, labels):
            t = labels[target] if isinstance(target, str) else target
            disp = (t - pc) >> 2
            assert -(1 << 25) <= disp < (1 << 25), f"Branch out of range: {target}"
            return (op << 26) | (disp & 0x03FFFFFF)
        self._inst(enc)

    def j(self, target): self._branch(0x00, target)
    def jal(self, target): self._branch(0x01, target)
    def bnf(self, target): self._branch(0x03, target)
    def bf(self, target): self._branch(0x04, target)
    def nop(self, imm=0): self._inst(lambda pc, l: (0x05 << 26) | (imm & 0xFFFF))
    def movhi(self, rD, imm): self._inst(lambda pc, l: (0x06 << 26) | (rD << 21) | (imm & 0xFFFF))
    def jr(self, rB): self._inst(lambda pc, l: (0x11 << 26) | (rB << 11))

    def mov32(self, rD, target):
        def enc_hi(pc, labels):
            v = labels[target] if isinstance(target, str) else target
            return (0x06 << 26) | (rD << 21) | ((v >> 16) & 0xFFFF)
        def enc_lo(pc, labels):
            v = labels[target] if isinstance(target, str) else target
            return (0x2A << 26) | (rD << 21) | (rD << 16) | (v & 0xFFFF)
        self._inst(enc_hi)
        self._inst(enc_lo)

    def lwz(self, rD, imm, rA): self._inst(lambda pc, l: (0x21 << 26) | (rD << 21) | (rA << 16) | self._imm16(imm))
    def lbz(self, rD, imm, rA): self._inst(lambda pc, l: (0x23 << 26) | (rD << 21) | (rA << 16) | self._imm16(imm))
    def lbs(self, rD, imm, rA): self._inst(lambda pc, l: (0x24 << 26) | (rD << 21) | (rA << 16) | self._imm16(imm))
    def addi(self, rD, rA, imm): self._inst(lambda pc, l: (0x27 << 26) | (rD << 21) | (rA << 16) | self._imm16(imm))
    def andi(self, rD, rA, imm): self._inst(lambda pc, l: (0x29 << 26) | (rD << 21) | (rA << 16) | self._imm16(imm))
    def ori(self, rD, rA, imm): self._inst(lambda pc, l: (0x2A << 26) | (rD << 21) | (rA << 16) | self._imm16(imm))
    def xori(self, rD, rA, imm): self._inst(lambda pc, l: (0x2B << 26) | (rD << 21) | (rA << 16) | self._imm16(imm))

    def slli(self, rD, rA, sh): self._inst(lambda pc, l: (0x2E << 26) | (rD << 21) | (rA << 16) | (0 << 6) | (sh & 0x1F))
    def srli(self, rD, rA, sh): self._inst(lambda pc, l: (0x2E << 26) | (rD << 21) | (rA << 16) | (1 << 6) | (sh & 0x1F))
    def srai(self, rD, rA, sh): self._inst(lambda pc, l: (0x2E << 26) | (rD << 21) | (rA << 16) | (2 << 6) | (sh & 0x1F))

    def _sfxxi(self, sub, rA, imm): self._inst(lambda pc, l: (0x2F << 26) | (sub << 21) | (rA << 16) | self._imm16(imm))
    def sfeqi(self, rA, imm): self._sfxxi(0, rA, imm)
    def sfnei(self, rA, imm): self._sfxxi(1, rA, imm)
    def sfgtui(self, rA, imm): self._sfxxi(2, rA, imm)
    def sfgeui(self, rA, imm): self._sfxxi(3, rA, imm)
    def sfltui(self, rA, imm): self._sfxxi(4, rA, imm)
    def sfleui(self, rA, imm): self._sfxxi(5, rA, imm)
    def sfgtsi(self, rA, imm): self._sfxxi(10, rA, imm)
    def sfgesi(self, rA, imm): self._sfxxi(11, rA, imm)
    def sfltsi(self, rA, imm): self._sfxxi(12, rA, imm)
    def sflesi(self, rA, imm): self._sfxxi(13, rA, imm)

    def _sfxx(self, sub, rA, rB): self._inst(lambda pc, l: (0x39 << 26) | (sub << 21) | (rA << 16) | (rB << 11))
    def sfeq(self, rA, rB): self._sfxx(0, rA, rB)
    def sfne(self, rA, rB): self._sfxx(1, rA, rB)
    def sfgtu(self, rA, rB): self._sfxx(2, rA, rB)
    def sfgeu(self, rA, rB): self._sfxx(3, rA, rB)
    def sfltu(self, rA, rB): self._sfxx(4, rA, rB)
    def sfleu(self, rA, rB): self._sfxx(5, rA, rB)
    def sfgts(self, rA, rB): self._sfxx(10, rA, rB)
    def sfges(self, rA, rB): self._sfxx(11, rA, rB)
    def sflts(self, rA, rB): self._sfxx(12, rA, rB)
    def sfles(self, rA, rB): self._sfxx(13, rA, rB)

    def _st(self, op, imm, rA, rB):
        im = imm & 0xFFFF
        self._inst(lambda pc, l: (op << 26) | ((im >> 11) << 21) | (rA << 16) | (rB << 11) | (im & 0x7FF))
    def sw(self, imm, rA, rB): self._st(0x35, imm, rA, rB)
    def sb(self, imm, rA, rB): self._st(0x36, imm, rA, rB)

    def _alu(self, sub, rD, rA, rB):
        self._inst(lambda pc, l: (0x38 << 26) | (rD << 21) | (rA << 16) | (rB << 11) | sub)
    def add(self, rD, rA, rB): self._alu(0x000, rD, rA, rB)
    def sub(self, rD, rA, rB): self._alu(0x002, rD, rA, rB)
    def and_(self, rD, rA, rB): self._alu(0x003, rD, rA, rB)
    def or_(self, rD, rA, rB): self._alu(0x004, rD, rA, rB)
    def xor(self, rD, rA, rB): self._alu(0x005, rD, rA, rB)
    def sll(self, rD, rA, rB): self._alu(0x008, rD, rA, rB)
    def srl(self, rD, rA, rB): self._alu(0x048, rD, rA, rB)
    def sra(self, rD, rA, rB): self._alu(0x088, rD, rA, rB)
    def mul(self, rD, rA, rB): self._alu(0x306, rD, rA, rB)

    def build(self) -> bytes:
        out = bytearray()
        for item in self.items:
            if item[0] == "data":
                out += item[1]
            else:
                _, pc, fn = item
                out += struct.pack("<I", fn(pc, self.labels))
        return bytes(out)


def simulate_or1k(code: bytes, code_base: int, y_buf: bytearray, uv_buf: bytearray, w: int, h: int, filter_id: int, config_mem: dict = None, extra_ro: list = None) -> int:
    STACK_BASE = 0x03000000
    STACK_SIZE = 4096
    Y_BASE = 0x04000000
    UV_BASE = 0x05000000
    RET_SENTINEL = 0xDEADBEEF
    config_mem = config_mem or {}
    extra_ro = extra_ro or []

    stack = bytearray(STACK_SIZE)
    sdram = bytearray(code)
    regs = [0] * 32
    regs[1] = STACK_BASE + STACK_SIZE - 64
    regs[3] = Y_BASE
    regs[4] = UV_BASE
    regs[5] = w
    regs[6] = h
    regs[7] = filter_id
    regs[9] = RET_SENTINEL
    saved_regs = [2, 14, 16, 18, 20, 22, 24, 26, 28, 30]
    for r in saved_regs:
        regs[r] = 0xCAFE0000 + r
    init_sp = regs[1]

    def mem_read(addr, size):
        if code_base <= addr and addr + size <= code_base + len(sdram):
            o = addr - code_base
            return sdram[o:o + size]
        if STACK_BASE <= addr and addr + size <= STACK_BASE + STACK_SIZE:
            o = addr - STACK_BASE
            return stack[o:o + size]
        if Y_BASE <= addr and addr + size <= Y_BASE + len(y_buf):
            o = addr - Y_BASE
            return y_buf[o:o + size]
        if UV_BASE <= addr and addr + size <= UV_BASE + len(uv_buf):
            o = addr - UV_BASE
            return uv_buf[o:o + size]
        if size == 4 and addr in config_mem:
            return struct.pack("<I", config_mem[addr] & 0xFFFFFFFF)
        for ro_base, ro_buf in extra_ro:
            if ro_base <= addr and addr + size <= ro_base + len(ro_buf):
                o = addr - ro_base
                return ro_buf[o:o + size]
        raise MemoryError(f"OOB read @ 0x{addr:08X} size={size}")

    def mem_write(addr, data):
        size = len(data)
        if code_base <= addr and addr + size <= code_base + len(sdram):
            o = addr - code_base
            sdram[o:o + size] = data
            return
        if STACK_BASE <= addr and addr + size <= STACK_BASE + STACK_SIZE:
            o = addr - STACK_BASE
            stack[o:o + size] = data
            return
        if Y_BASE <= addr and addr + size <= Y_BASE + len(y_buf):
            o = addr - Y_BASE
            y_buf[o:o + size] = data
            return
        if UV_BASE <= addr and addr + size <= UV_BASE + len(uv_buf):
            o = addr - UV_BASE
            uv_buf[o:o + size] = data
            return
        raise MemoryError(f"OOB write @ 0x{addr:08X} size={size}")

    def s32(v): return v - 0x100000000 if v & 0x80000000 else v
    def s16(v): return v - 0x10000 if v & 0x8000 else v

    pc = code_base
    flag = False
    steps = 0
    while pc != RET_SENTINEL:
        steps += 1
        if steps > 5_000_000:
            raise RuntimeError("Infinite loop detected in OR1K simulation!")
        w32 = struct.unpack("<I", mem_read(pc, 4))[0]
        op = (w32 >> 26) & 0x3F
        rD = (w32 >> 21) & 31
        rA = (w32 >> 16) & 31
        rB = (w32 >> 11) & 31
        imm = w32 & 0xFFFF
        simm = s16(imm)
        n26 = w32 & 0x03FFFFFF
        sn26 = n26 - 0x04000000 if n26 & 0x02000000 else n26
        nxt = pc + 4

        if op == 0x00: nxt = (pc + sn26 * 4) & 0xFFFFFFFF
        elif op == 0x01: regs[9] = pc + 4; nxt = (pc + sn26 * 4) & 0xFFFFFFFF
        elif op == 0x03:
            if not flag: nxt = (pc + sn26 * 4) & 0xFFFFFFFF
        elif op == 0x04:
            if flag: nxt = (pc + sn26 * 4) & 0xFFFFFFFF
        elif op == 0x05: pass
        elif op == 0x06: regs[rD] = (imm << 16) & 0xFFFFFFFF
        elif op == 0x11: nxt = regs[rB]
        elif op == 0x21: regs[rD] = struct.unpack("<I", mem_read((regs[rA] + simm) & 0xFFFFFFFF, 4))[0]
        elif op == 0x23: regs[rD] = mem_read((regs[rA] + simm) & 0xFFFFFFFF, 1)[0]
        elif op == 0x24:
            b = mem_read((regs[rA] + simm) & 0xFFFFFFFF, 1)[0]
            regs[rD] = (b - 256 if b & 0x80 else b) & 0xFFFFFFFF
        elif op == 0x27: regs[rD] = (regs[rA] + simm) & 0xFFFFFFFF
        elif op == 0x29: regs[rD] = regs[rA] & imm
        elif op == 0x2A: regs[rD] = regs[rA] | imm
        elif op == 0x2B: regs[rD] = regs[rA] ^ imm
        elif op == 0x2E:
            sh = imm & 0x1F; st = (imm >> 6) & 3
            if st == 0: regs[rD] = (regs[rA] << sh) & 0xFFFFFFFF
            elif st == 1: regs[rD] = (regs[rA] & 0xFFFFFFFF) >> sh
            elif st == 2: regs[rD] = (s32(regs[rA]) >> sh) & 0xFFFFFFFF
            else: raise ValueError(f"Unknown shift type {st}")
        elif op == 0x2F:
            a_u, b_u = regs[rA] & 0xFFFFFFFF, simm & 0xFFFFFFFF
            a_s, b_s = s32(regs[rA]), simm
            if rD == 0: flag = (a_u == b_u)
            elif rD == 1: flag = (a_u != b_u)
            elif rD == 2: flag = (a_u > b_u)
            elif rD == 3: flag = (a_u >= b_u)
            elif rD == 4: flag = (a_u < b_u)
            elif rD == 5: flag = (a_u <= b_u)
            elif rD == 10: flag = (a_s > b_s)
            elif rD == 11: flag = (a_s >= b_s)
            elif rD == 12: flag = (a_s < b_s)
            elif rD == 13: flag = (a_s <= b_s)
            else: raise ValueError(f"Unknown sfxxi {rD}")
        elif op == 0x39:
            a_u, b_u = regs[rA] & 0xFFFFFFFF, regs[rB] & 0xFFFFFFFF
            a_s, b_s = s32(regs[rA]), s32(regs[rB])
            if rD == 0: flag = (a_u == b_u)
            elif rD == 1: flag = (a_u != b_u)
            elif rD == 2: flag = (a_u > b_u)
            elif rD == 3: flag = (a_u >= b_u)
            elif rD == 4: flag = (a_u < b_u)
            elif rD == 5: flag = (a_u <= b_u)
            elif rD == 10: flag = (a_s > b_s)
            elif rD == 11: flag = (a_s >= b_s)
            elif rD == 12: flag = (a_s < b_s)
            elif rD == 13: flag = (a_s <= b_s)
            else: raise ValueError(f"Unknown sfxx {rD}")
        elif op == 0x35:
            si = s16(((w32 >> 10) & 0xF800) | (w32 & 0x7FF))
            mem_write((regs[rA] + si) & 0xFFFFFFFF, struct.pack("<I", regs[rB] & 0xFFFFFFFF))
        elif op == 0x36:
            si = s16(((w32 >> 10) & 0xF800) | (w32 & 0x7FF))
            mem_write((regs[rA] + si) & 0xFFFFFFFF, bytes([regs[rB] & 0xFF]))
        elif op == 0x38:
            sub = w32 & 0x3FF
            if sub == 0x000: regs[rD] = (regs[rA] + regs[rB]) & 0xFFFFFFFF
            elif sub == 0x002: regs[rD] = (regs[rA] - regs[rB]) & 0xFFFFFFFF
            elif sub == 0x003: regs[rD] = regs[rA] & regs[rB]
            elif sub == 0x004: regs[rD] = regs[rA] | regs[rB]
            elif sub == 0x005: regs[rD] = regs[rA] ^ regs[rB]
            elif sub == 0x008: regs[rD] = (regs[rA] << (regs[rB] & 31)) & 0xFFFFFFFF
            elif sub == 0x048: regs[rD] = (regs[rA] & 0xFFFFFFFF) >> (regs[rB] & 31)
            elif sub == 0x088: regs[rD] = (s32(regs[rA]) >> (regs[rB] & 31)) & 0xFFFFFFFF
            elif sub == 0x306: regs[rD] = (s32(regs[rA]) * s32(regs[rB])) & 0xFFFFFFFF
            else: raise ValueError(f"Unknown ALU sub 0x{sub:X}")
        else:
            raise ValueError(f"Unsupported opcode 0x{op:02X} @ 0x{pc:08X}")

        regs[0] = 0
        pc = nxt

    assert regs[1] == init_sp, f"Stack pointer leaked: 0x{regs[1]:X} != 0x{init_sp:X}"
    for r in saved_regs:
        assert regs[r] == 0xCAFE0000 + r, f"Callee-saved reg r{r} clobbered!"
    return steps
