#!/usr/bin/env python3
"""Check a bounded pcrecomp build against OpenOutwars' original-code fixtures."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from collections import Counter

import capstone
import pefile
import unicorn

from hunt_cases import assassin_hunt, mortar_hunt

HERE = Path(__file__).resolve().parent
GOG = "484c7dc19a6f45e81af6a85e617761e01ec64ea784b17c45f8274fccf8f6a4c3"
SINTAB = "e62ff1754774e689d4719cdff313deb6c5ec5552da7fd9e569824bd9563f4535"
CASES = {0x41B2A4: 12, 0x41B59C: 13, 0x41C58C: 15,
         0x4243E0: 14, 0x424690: 14, 0x424EC8: 14}
CC_FLAGS = ["-m32", "-O2", "-fno-strict-aliasing", "-fwrapv"]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compile_runner(pc, exe, build, flags):
    spec = []
    for row in (HERE / "functions.tsv").read_text().splitlines():
        if not row.strip() or row.startswith("#"):
            continue
        lo, hi, name = row.split()
        spec.append(f"0x{lo} {int(hi, 16) - int(lo, 16)} {name}\n")
    if len(spec) != 37:
        sys.exit("Expected 37 function bounds")
    (build / "bounds.txt").write_text("".join(spec))
    lift = [sys.executable, "-B", pc / "tools/lift/lift32_cpu.py", exe, "bounds.txt", "lifted.c"]
    p = subprocess.run(lift, cwd=build, timeout=45, capture_output=True, text=True)
    if p.returncode:
        sys.exit(p.stderr or p.stdout or "Lifter failed")
    code = (build / "lifted.c").read_text()
    if code.count("void L_") != len(spec) or "RECOMP_TODO(" in code:
        sys.exit("Incomplete lift or unhandled instructions")
    subprocess.run(["gcc", *flags, "-I", pc / "runtime/recomp32_cpu", "-I.",
                    HERE / "runner.c", "-o", "runner", "-lm"],
                   cwd=build, check=True, timeout=45)
    return len(spec)


def compare(rules, exe, runner):
    """Run the same calls at the same actor addresses, one process per sample."""
    results = []

    def test_call(machine, fn, eax, edx):
        if fn not in CASES:
            raise ValueError(f"Unexpected fixture entry {fn:#x}")
        mu = machine.mu
        start = rules.eul.HEAP_BASE + 0x1000
        size = machine.heap - start
        if size != 1928:
            raise ValueError("Unexpected test heap extent")
        initial = bytes(mu.mem_read(start, size))
        # The input cache is the one writable image byte in the fixtures.
        cached_input = bytes(mu.mem_read(0xfa28ac, 1))
        seed = machine.seed
        count = len(machine.draws)
        # Record only the image data words actually read by this call. Neither
        # instruction pages nor game assets are emitted as fixture files.
        data = {(0xfa28ac, 1): cached_input}

        def access_data(uc, access, addr, length, value, user):
            if 0x400000 <= addr < 0x1400000:
                if access == unicorn.UC_MEM_WRITE and (addr, length) != (0xfa28ac, 1):
                    raise ValueError(f"Unexpected global write at {addr:#x}")
                data.setdefault((addr, length), bytes(uc.mem_read(addr, length)))

        hook = mu.hook_add(unicorn.UC_HOOK_MEM_READ | unicorn.UC_HOOK_MEM_WRITE, access_data)
        try:
            ret = machine.call(fn, eax, edx)
        finally:
            mu.hook_del(hook)
        packet = bytearray(struct.pack("<6I", fn, eax, edx, seed, size, len(data)))
        packet.extend(initial)
        for (addr, length), word in data.items():
            packet.extend(struct.pack("<2I", addr, length))
            packet.extend(word)
        p = subprocess.run([runner], input=packet, stdout=subprocess.PIPE, timeout=5)
        i = len(results)
        if p.returncode or len(p.stdout) != 20 + size:
            sys.exit(f"fixture {i} at {fn:#x} failed, status {p.returncode}")
        got, end_seed, draws, calls, cached = struct.unpack_from("<5I", p.stdout)
        cache_ok = cached == mu.mem_read(0xfa28ac, 1)[0]
        expected = bytes(mu.mem_read(start, size))
        observed = p.stdout[20:]
        delta = [k for k in range(size) if expected[k] != observed[k]]
        success = (ret, machine.seed, len(machine.draws) - count) == (got, end_seed, draws) and not delta and cache_ok
        results.append({"case": i, "routine": hex(fn), "matched": success,
                        "heap_bytes": size, "first_differing_offsets": delta[:8],
                        "return_matched": ret == got, "end_seed_matched": machine.seed == end_seed,
                        "draws": draws, "expected_draws": len(machine.draws) - count,
                        "dispatches": calls, "input_cache_matched": cache_ok})
        return ret

    rows = assassin_hunt(rules, exe, test_call)
    rows.extend(mortar_hunt(rules, exe, test_call))
    counts = Counter(int(r["routine"], 16) for r in results)
    if counts != CASES or len(results) != len(rows):
        sys.exit("Incomplete fixture coverage")
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for flag in ("exe", "pcrecomp", "openoutwars", "work"):
        ap.add_argument("--" + flag, required=True, type=lambda s: Path(s).resolve())
    ap.add_argument("--negative-control", action="store_true",
                    help="Flip a returned seed bit in four assassin calls and all 14 mortar end calls. Expected exit status 1.")
    args = ap.parse_args()
    pc, exe, root, work = args.pcrecomp, args.exe, args.openoutwars, args.work
    if digest(exe) != GOG:
        sys.exit("Expected the GOG 1.0 executable")
    table = exe.with_name("sintab.dat")
    if not table.is_file() or digest(table) != SINTAB:
        sys.exit("Expected GOG 1.0 sintab.dat next to outwars.exe")
    if any((d / ".git").exists() for d in (work, *work.parents)):
        sys.exit("Use an external build directory")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root / "tools"))
    import emulate_laborer_rules as rules
    work.mkdir(exist_ok=True, parents=True)
    flags = CC_FLAGS + (["-DNEGATIVE_CONTROL"] if args.negative_control else [])
    with tempfile.TemporaryDirectory(prefix="hunt-", dir=work) as tmp:
        build = Path(tmp)
        n = compile_runner(pc, exe, build, flags)
        results = compare(rules, exe, build / "runner")
    files = [pc / "tools/lift/lift32_cpu.py", pc / "runtime/recomp32_cpu/cpu.h",
             root / "tools/emulate_laborer_rules.py", root / "tools/emulate_unit_load.py",
             root / "tools/code_coverage_audit.py", root / "tools/phase2_inventory.py",
             root / "tools/mis_tool.py", root / "tools/unit_class_map.py",
             HERE / "hunt_cases.py", HERE / "functions.tsv", HERE / "runner.c", HERE / "check.py"]
    report = {"exe_sha256": GOG, "sintab_sha256": SINTAB,
              "negative_control": args.negative_control, "python": sys.version.split()[0],
              "inputs": {f.name: digest(f) for f in files},
              "compiler": subprocess.check_output(["gcc", "-dumpfullversion"], text=True, timeout=5).strip(),
              "flags": flags, "unicorn": unicorn.__version__, "translated": n,
              "pefile": pefile.__version__, "capstone": capstone.__version__,
              "matched": sum(r["matched"] for r in results), "samples": results}
    print(json.dumps(report, indent=2))
    return int(report["matched"] != len(results))


if __name__ == "__main__":
    sys.exit(main())
