#!/usr/bin/env python3
"""Compare consecutive GOG Outwars squad ticks with PCRecomp on Linux i386.

Requires capstone, pefile and unicorn. See README.md for the exact inputs.
"""
import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from itertools import zip_longest
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

import capstone
import pefile
import unicorn
from unicorn.x86_const import UC_X86_REG_EFLAGS

import check as hunt


HERE = Path(__file__).resolve().parent
IMAGE, END, PAGE = 0x400000, 0x1442000, 4096
HEAP, STACK = 0x10000000, 0x0F100000
PLAYER, MATRIX = 0x72365C, 0x4C5DB0
MARINE, FLYER = 0x49EEC8, 0x432870
# Frame clock, squad table, player, HUD, pilot records, physics, shots,
# sounds and view state. All other image pages are read-only in the runner.
PAGES = (0x52C000, 0x530000, 0x723000, 0x725000, 0xA04000,
         0xF85000, 0xF86000, 0xF87000, 0xF8C000, 0xF8F000, 0xFA2000, 0x1329000)
MISSIONS = {
    "ANUB03": "88fba681d1167becb2ef97d8b210502a02b98237d056df81694d4a5cf04398bd",
    "Mik01": "eafc26bd7ccbdee0700e2694db8d95399c22dd61cb694e8270f71d83468efe61",
    "rag02": "cee246ceeda415bf027d79979c62db186fab6dde77d238ce6e525a88c02749cb",
}
TRACES = {
    "ANUB03_death": (346, "954e467a67a14a95be8b7297c1a05cc8ca71f624a51b6538005f20ba31a90841"),
    "ANUB03_glider": (500, "e8d29b1eb5bcaffb66fbc2395215a17aaead7c242e16715170a717bdd94ab62c"),
    "rag02_idle": (901, "3db924517540f4d60cc644522ec49d8fc52bd29f14652b390ca4d55f5a8bd310"),
    "Mik01_route": (1874, "e913f69d983d09059e796de8d0d7798bb70925571b41185de57a9d8275613d97"),
}


@dataclass(frozen=True)
class Case:
    trace: str
    squad: int
    members: int
    # Number of initial positions reproduced by this isolated fixture in OWTR.
    # The translation must agree with Unicorn for the ENTIRE sequence.
    prefix: int
    draws: int  # Observed in the isolated Unicorn run, including both members.


CASES = (
    Case("ANUB03_death", 0, 1, 346, 0),
    Case("ANUB03_glider", 0, 1, 500, 0),
    Case("ANUB03_death", 1, 1, 29, 20),
    Case("ANUB03_glider", 1, 1, 19, 403),
    Case("ANUB03_death", 14, 1, 346, 229),
    Case("ANUB03_glider", 14, 1, 17, 745),
    Case("rag02_idle", 3, 1, 5, 631),
    Case("Mik01_route", 15, 2, 12, 3100),
)


def inputs(exe, root):
    if hunt.digest(exe) != hunt.GOG or hunt.digest(exe.with_name("sintab.dat")) != hunt.SINTAB:
        raise ValueError("Expected retail GOG 1.0 outwars.exe and sintab.dat")
    missions = {f.stem.lower(): f for f in (exe.parent / "misn").iterdir()
                if f.suffix.lower() == ".mis"}
    for mission, expected in MISSIONS.items():
        if mission.lower() not in missions or hunt.digest(missions[mission.lower()]) != expected:
            raise ValueError(f"Unexpected mission data for {mission}")
    traces = {}
    for name, (count, expected) in TRACES.items():
        raw = (root / "traces" / "original" / (name + ".owtr")).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"Unexpected original trace {name}")
        header, *body = raw.decode("ascii").splitlines()
        meta = dict(k.split("=", 1) for k in header.split()[2:])
        rows = [line for line in body if line.startswith("T ")]
        if meta["mission"] != name.split("_")[0] or len(rows) != count:
            raise ValueError(f"Wrong mission or duration in {name}")
        traces[name] = meta, rows
    return traces


def observe_rand(em, eul):
    """Run the retail rand on both sides, checking its draws against the fixture LCG."""
    em.w32(HEAP, em.seed)  # first page reserved by Emu, before the first allocation
    em.stubs.pop(eul.RAND)
    em.stubs[0x4C65CF] = lambda: em._ret(HEAP)
    em.mu.hook_add(eul.UC_HOOK_CODE, em._stub, begin=0x4C65CF, end=0x4C65CF)

    def returned(mu, va, size, user):
        site = em.r32(mu.reg_read(eul.UC_X86_REG_ESP)) - 5
        value = mu.reg_read(eul.UC_X86_REG_EAX)
        em.seed = (em.seed * 0x41C64E6D + 0x3039) & 0xFFFFFFFF
        if em.r32(HEAP) != em.seed or value != (em.seed >> 16) & 0x7FFF:
            raise ValueError(f"Original RNG disagreed with the model at {site:#x}")
        em.draws.append((site, value))

    em.mu.hook_add(eul.UC_HOOK_CODE, returned, begin=0x4C65FC, end=0x4C65FC)

    def check_store(mu, access, addr, size, value, user):
        if (addr & -PAGE) not in PAGES or ((addr + size - 1) & -PAGE) not in PAGES:
            raise ValueError(f"Original wrote outside monitored image pages at {addr:#x}")

    em.mu.hook_add(unicorn.UC_HOOK_MEM_WRITE, check_store, begin=IMAGE, end=END - 1)
    em.mu.ctl_flush_tb()  # include code already executed during mission setup


def prepare(exe, case, meta):
    import emulate_marine_escort as marine
    import emulate_flying_assassin as flyer
    import emulate_unit_load as eul

    if case.squad == 0:
        # Keep the original isolated escort fixture's load seed of 1.
        em, actor, visual = marine.make_marine(exe)
        actors, kind = [actor], MARINE
    else:
        em, actors = flyer.make_squad(exe, meta["mission"], case.squad, int(meta["rng_at_load"], 16))
        visual, kind = em.r32(PLAYER + 4), FLYER
        if em.seed != int(meta["rng_after_load"], 16):
            raise ValueError("Flyer RNG after mission load differs from OWTR")
        if meta["mission"] in ("rag02", "Mik01"):
            # Long runs reach the weapon launcher. As in Shots.clear(), give
            # every initially empty projectile slot its own damage record.
            import emulate_projectiles as shots
            damage = em.alloc(16 * shots.POOL_SIZE)
            for i in range(shots.POOL_SIZE):
                em.w32(shots.POOL + i * shots.STRIDE + 0x1C, damage + 16 * i)
    if len(actors) != case.members or em.import_names.get(0x0D000AF0) != "lstrcpyA":
        raise ValueError("Unexpected actor count or import layout")
    observe_rand(em, eul)
    return em, actors, visual, kind


def initial_state(em, length, actors, visual, kind):
    """Send only nonzero image pages, once per process, before the first update."""
    mu = em.mu
    data = bytearray()
    block = 64 * PAGE
    empty = bytes(PAGE)
    for base in range(IMAGE, END, block):
        chunk = mu.mem_read(base, min(block, END - base))
        for offset in range(0, len(chunk), PAGE):
            page = chunk[offset:offset + PAGE]
            if page != empty:
                data.extend(struct.pack("<I", base + offset))
                data.extend(page)
    head = struct.pack("<10I", 0x3151574F, length, em.heap - HEAP, kind,
                       actors[0], actors[1] if len(actors) == 2 else 0, visual,
                       mu.reg_read(UC_X86_REG_EFLAGS), len(data) // (PAGE + 4), len(PAGES))
    return (head, struct.pack(f"<{len(PAGES)}I", *PAGES), data,
            mu.mem_read(HEAP, em.heap - HEAP), mu.mem_read(STACK - PAGE, PAGE))


def frame(line, tick, squad):
    head, _, units, *_ = line.split("|")
    f = head.split()
    if int(f[1]) != tick:
        raise ValueError(f"Missing tick {tick}")
    x, y, z, yaw, pitch, roll = map(int, f[7:13])
    unit, = [u.split(",") for u in units.strip().split(";") if u.startswith(f"{squad},")]
    return (struct.pack("<II3i3hBx", int(f[2]), int(f[3]), x, y, z, pitch, roll, yaw, int(f[21], 0) & 1),
            tuple(map(int, unit[1:4])))


def advance(em, actors, visual, kind, tick, packet):
    import emulate_unit_load as eul

    em.draws.clear()
    dt, us = struct.unpack_from("<II", packet)
    em.mu.mem_write(PLAYER + 0x24, packet[8:26])
    if kind == FLYER:
        em.mu.mem_write(PLAYER + 0x49, packet[26:27])
    matrix = em.call(MATRIX, PLAYER + 0x30, visual + 0xB4, limit=10000)
    eul.set_frame(em, tick, dt, us)
    returns = [em.call(kind, actor, dt, limit=60000) for actor in actors]
    if em.mu.reg_read(eul.UC_X86_REG_ESP) != STACK - 0x100:
        raise ValueError(f"Unbalanced original stack on tick {tick}")
    return matrix, returns[0], returns[1] if len(actors) == 2 else 0


def read_exact(pipe, n):
    data = pipe.read(n)
    if len(data) != n:
        raise RuntimeError(f"Expected {n} bytes from runner, received {len(data)}")
    return data


def compare_tick(em, pipe, expected, heap_size, corrupt):
    """Inspect a returned frame. Negative controls affect only the copy read here."""
    if em.heap != HEAP + heap_size:
        raise ValueError("Unexpected allocation during updates")
    result = list(struct.unpack("<6I", read_exact(pipe, 24)))
    n = result[4]
    if n > 256 or not 0 < result[5] <= 10000:
        raise ValueError("Invalid dispatch or draw count")
    draws = list(struct.iter_unpack("<2I", read_exact(pipe, 8 * n)))
    if corrupt == "returns":
        result[1] ^= 1
    elif corrupt == "seed":
        result[3] ^= 1
    elif corrupt == "draws":
        site, value = draws[0]
        draws[0] = (site ^ 1, value)
    errors = {}
    if tuple(result[:3]) != expected:
        errors["returns"] = [expected, result[:3]]
    if result[3] != em.seed:
        errors["seed"] = [em.seed, result[3]]
    if draws != em.draws:
        i, (left, right) = next((i, pair) for i, pair in enumerate(zip_longest(em.draws, draws))
                                if pair[0] != pair[1])
        errors["draws"] = dict(index=i, original=left, lifted=right)

    def compare(name, addr, size):
        actual = read_exact(pipe, size)
        original = em.mu.mem_read(addr, size)
        if name == corrupt:
            actual = actual[:-1] + bytes([actual[-1] ^ 1])
        if original != actual:
            i = next(i for i, (x, y) in enumerate(zip(original, actual)) if x != y)
            errors[name] = dict(address=hex(addr + i), original=original[i], lifted=actual[i])

    compare("heap", HEAP, heap_size)
    compare("stack", STACK - PAGE, PAGE)
    for addr in PAGES:
        compare(hex(addr), addr, PAGE)
    return errors, result[5]


def sequence(exe, runner, case, traces, entries, negative=False):
    meta, lines = traces[case.trace]
    em, actors, visual, kind = prepare(exe, case, meta)
    heap_size = em.heap - HEAP
    prefix = len(lines)
    matches = draws = calls = 0
    failures = []
    probes = {}
    if negative:
        probes = {1: "seed", 2: "heap", 3: "stack", 4: hex(PAGES[0]), len(lines) - 1: "returns"}
        if kind == FLYER:
            probes[0] = "draws"  # first health roll
    with subprocess.Popen(["timeout", "-k", "2", "90", runner],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        try:
            for chunk in initial_state(em, len(lines), actors, visual, kind):
                child.stdin.write(chunk)
            for t, line in enumerate(lines):
                packet, recorded = frame(line, t, case.squad)
                child.stdin.write(packet)
                child.stdin.flush()
                expected = advance(em, actors, visual, kind, t, packet)
                errors, count = compare_tick(em, child.stdout, expected, heap_size, probes.get(t))
                if errors:
                    failures.append({"tick": t, "differences": errors})
                    if not negative:
                        raise ValueError(f"tick {t}: {errors}")
                got = struct.unpack("<3i", em.mu.mem_read(actors[0] + 0x24, 12))
                if got != recorded:
                    prefix = min(prefix, t)
                matches += got == recorded
                calls += count
                draws += len(em.draws)
            freq = struct.unpack(f"<{len(entries)}I", read_exact(child.stdout, len(entries) * 4))
            if child.stdout.read(1) or child.wait(timeout=5) != 0:
                raise RuntimeError("Bad runner trailer or exit status")
        finally:
            child.stdin.close()
    if draws != case.draws:
        raise ValueError(f"Unexpected original draw count for {case}: {draws}")
    if prefix != case.prefix:
        raise ValueError(f"Unexpected original position prefix for {case}: {prefix}")
    if {f["tick"]: list(f["differences"]) for f in failures} != {k: [v] for k, v in probes.items()}:
        raise ValueError(f"Control failed for {case}: {failures[:8]}")
    counts = dict(zip(entries, freq))
    if (counts[f"{kind:06X}"] != len(actors) * len(lines) or counts["4C65D9"] != draws
            or counts["4C5DB0"] < len(lines)):
        raise ValueError(f"Unexpected entry counts for {case}")
    return dict(trace=case.trace, squad=case.squad, members=len(actors), ticks=len(lines),
                heap_bytes=heap_size, draws=draws, dispatches=calls, failures=failures,
                position_prefix=prefix, position_matches=matches), counts


def compile_runner(pc, exe, build, compiler):
    entries = {}
    end = 0
    for row in (HERE / "squads.tsv").read_text().splitlines():
        if row.strip() and not row.startswith("#"):
            lo, hi, name = row.split()
            addr, limit = int(lo, 16), int(hi, 16)
            if not end <= addr < limit:
                raise ValueError(f"Invalid or overlapping bounds: {row}")
            entries[lo] = f"0x{lo} {limit - addr} {name}\n"
            end = limit
    if len(entries) != 138:
        raise ValueError("Expected 138 entry points")
    (build / "bounds.txt").write_text("".join(entries.values()))
    lift = [sys.executable, "-B", pc / "tools/lift/lift32_cpu.py", exe, "bounds.txt", "lifted.c"]
    p = subprocess.run(lift, cwd=build, timeout=60, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(p.stderr or p.stdout or "Lift failed")
    code = (build / "lifted.c").read_text()
    # The X-macro order also defines the runner's coverage counters.
    header = (build / "lifted_list.h").read_text()
    addrs = [int(s, 16) for s in re.findall(r"X\(([0-9a-fA-F]+)\)", header)]
    if (addrs != [int(x, 16) for x in entries] or code.count("void L_") != len(entries)
            or "RECOMP_TODO(" in code):
        raise ValueError("Incomplete lift or unhandled instructions")
    subprocess.run([compiler, *hunt.CC_FLAGS, "-I", pc / "runtime/recomp32_cpu", "-I.",
                    HERE / "squad_runner.c", "-o", "runner", "-lm"],
                   cwd=build, check=True, timeout=90)
    return list(entries)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for flag in ("exe", "pcrecomp", "openoutwars", "work"):
        ap.add_argument("--" + flag, required=True, type=lambda s: Path(s).resolve())
    ap.add_argument("--cc", default="gcc", choices=("gcc", "clang"))
    choices = {f"{case.trace}/{case.squad}": case for case in CASES}
    ap.add_argument("--case", choices=choices, help="Run only the named trace and squad")
    ap.add_argument("--negative-control", action="store_true",
                    help="Flip bits in returned observations. Expect exit 1 with the exact injected failures.")
    args = ap.parse_args()
    pc, exe, root, work = args.pcrecomp, args.exe, args.openoutwars, args.work
    if any((d / ".git").exists() for d in (work, *work.parents)):
        ap.error("Use a build directory outside Git")
    work.mkdir(exist_ok=True, parents=True)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root / "tools"))
    traces = inputs(exe, root)
    rows, hits = [], Counter()
    with tempfile.TemporaryDirectory(prefix="squads-", dir=work) as tmp:
        build = Path(tmp)
        entries = compile_runner(pc, exe, build, args.cc)
        for case in ([choices[args.case]] if args.case else CASES):
            try:
                row, freq = sequence(exe, build / "runner", case, traces, entries, args.negative_control)
            except (OSError, ValueError, RuntimeError) as err:
                ap.exit(2, f"{case.trace} squad {case.squad}: {err}\n")
            rows.append(row)
            hits.update(freq)
    missing = [addr for addr in entries if not hits[addr]]
    if not args.case and missing:
        raise ValueError(f"Unexercised entries: {missing}")
    files = [pc / "tools/lift/lift32_cpu.py", pc / "runtime/recomp32_cpu/cpu.h",
             HERE / "squads.tsv", HERE / "squad_runner.c", HERE / "check_squads.py",
             HERE / "check.py", HERE / "hunt_cases.py"]
    files.extend(root / "tools" / (name + ".py") for name in
                 ("emulate_unit_load", "emulate_marine_escort", "emulate_flying_assassin",
                  "emulate_projectiles", "emulate_laborer_rules", "phase2_inventory",
                  "code_coverage_audit", "mis_tool", "unit_class_map"))
    ticks = sum(r["ticks"] for r in rows)
    failed = sum(len(r["failures"]) for r in rows)
    report = dict(exe_sha256=hunt.GOG, sintab_sha256=hunt.SINTAB, missions=MISSIONS,
                  traces_lf_sha256={k: v[1] for k, v in TRACES.items()},
                  inputs={f.name: hunt.digest(f) for f in files}, negative_control=args.negative_control,
                  python=sys.version.split()[0], flags=hunt.CC_FLAGS,
                  compiler=subprocess.check_output([args.cc, "--version"], text=True, timeout=5).splitlines()[0],
                  unicorn=unicorn.__version__, capstone=capstone.__version__, pefile=pefile.__version__,
                  translated=len(entries), executed=sum(n > 0 for n in hits.values()),
                  scope=args.case or "all", ticks=ticks, matched=ticks - failed,
                  actor_updates=sum(r["ticks"] * r["members"] for r in rows),
                  draws=sum(r["draws"] for r in rows), cases=rows, calls=hits)
    print(json.dumps(report, indent=2))
    return int(failed > 0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as err:
        print(err, file=sys.stderr)
        sys.exit(2)
