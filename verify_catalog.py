"""Read-only check of specific GOG 1.0 CS switches. See README.md for usage.

Needs a trusted PCRecomp checkout, a numeric disasm32 catalogue and the user's
local executable. No generated C or game contents are written or printed.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path
import struct
import sys
from types import SimpleNamespace

import pefile


GOG = "484c7dc19a6f45e81af6a85e617761e01ec64ea784b17c45f8274fccf8f6a4c3"
MARINE = 0x49F644
JUMP = 0x49F687
# Regression observations for this exact image. Counts refer to slots, not
# unique destinations. Twelve cases have an immediate unsigned guard. Three
# have a separate shift and a sequence of contiguous pointers to code.
WIDTHS = {
    0x4729F3: 4, 0x472A2C: 9, JUMP: 13, 0x4A1FC2: 12, 0x4A2055: 12,
    0x4A2116: 19, 0x4A2311: 19, 0x4A26CA: 12, 0x4A275C: 12, 0x4A27EA: 12,
    0x4A28C5: 12, 0x4A290B: 19, 0x4A2A36: 19, 0x4A531F: 13, 0x50C0D7: 9,
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def classify(text, targets):
    local = {t for t in targets if f"if (_jt == GVA(0x{t:08X})) goto L_{t:08X};" in text}
    ext = {t for t in targets if f"if (_jt == GVA(0x{t:08X})) {{ dispatch(c, 0x{t:08X}u);" in text}
    require(not local & ext, "Conflicting destinations")
    return local, ext


def check():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("pcrecomp", "exe", "catalog"):
        ap.add_argument("--" + name, type=Path, required=True)
    ap.add_argument("--mode", choices=("stock", "patched", "seeded"), required=True)
    args = ap.parse_args()
    fixed = args.mode != "stock"
    raw = args.exe.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == GOG, "Expected GOG 1.0 outwars.exe")
    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    funcs = {r["address"]: r for r in catalog["functions"]}
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(args.pcrecomp.resolve() / "tools" / p) for p in ("disasm", "lift")]
    import disasm32
    import lift32_cpu

    pe = pefile.PE(data=raw, fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_BASERELOC"]])
    base = pe.OPTIONAL_HEADER.ImageBase
    sections = [SimpleNamespace(name=s.Name.decode().strip("\0"), virtual_address=s.VirtualAddress,
                                virtual_size=s.Misc_VirtualSize, raw_size=s.SizeOfRawData,
                                raw_offset=s.PointerToRawData, is_code=bool(s.Characteristics & 0x20))
                for s in pe.sections]
    ds = disasm32.Disassembler(raw, base, sections)
    lift32_cpu.IMAGE_BASE = base
    lift = lift32_cpu.Lifter(None, pe.OPTIONAL_HEADER.SizeOfImage, ds.read_bytes)
    lift.reloc_vas = {base + e.rva for b in pe.DIRECTORY_ENTRY_BASERELOC for e in b.entries if e.type == 3}
    for p in range(0x472A60, 0x472A78, 4):
        require(p in lift.reloc_vas and ds.is_code_address(int.from_bytes(ds.read_bytes(p, 4), "little")),
                f"Expected a relocated pointer to code at {p:#x}")

    omitted, slots, extents, overreads, recovered = [], 0, 0, 0, 0
    marine_auto = {}
    for va, count in WIDTHS.items():
        ins = next(ds.md.disasm(ds.read_bytes(va, 7), va))
        require(ins.mnemonic == "jmp" and "cs:[" in ins.op_str and ins.size == 7, f"Wrong site {va:#x}")
        table = ins.operands[0].mem.disp & 0xFFFFFFFF
        targets = list(struct.unpack(f"<{count}I", ds.read_bytes(table, 4 * count)))
        expected = targets if fixed else []
        hits = ds.jump_table_targets(ins)
        require(hits == expected, f"Descent mismatch at {va:#x}")
        recovered += len(hits)
        other = disasm32.table_entries(ds.read_bytes, table, ds.is_code_address,
                                       disasm32.table_limit(ds.read_bytes, va))
        overreads += len(other) > count
        require(other[:count] == targets and (not fixed or len(other) == count), f"Table limit at {va:#x}")
        # Probe each site even if the catalogue did not reach its enclosing function.
        prior = ds.read_bytes(va - 9, 9)
        guard = re.search(rb"\x83[\xf8-\xff]([\x00-\x7f])(?:\x77.|\x0f\x87....)\Z", prior, re.S)
        if guard:
            require(guard[1][0] + 1 == count, f"Guard count at {va:#x}")
            guard_len = len(guard[0])
        else:
            require(prior[-3:] == bytes((0xC1, 0xE0 + (ins.bytes[2] & 7), 2)), f"Shift at {va:#x}")
            guard_len = 3
        lift.lift_function(ds.read_bytes(va - guard_len, guard_len + 7), va - guard_len)
        require(lift.jumptables.get(va, []) == expected, f"CPU table mismatch at {va:#x}")
        # Independently check every automatic extent containing the complete jump.
        spans = [f for f in funcs.values() if f["address"] <= va and f["end"] >= va + 7]
        if not spans:
            omitted.append(va)
            continue
        slots += count
        for f in spans:
            start = f["address"]
            text = lift.lift_function(ds.read_bytes(start, f["size"]), start)
            require(f"/* {va:08X}: jmp " in text, f"Skipped jump at {va:#x} from {start:#x}")
            require(lift.jumptables.get(va, []) == expected, f"Automatic extent mismatch at {va:#x}")
            local, external = classify(text, targets)
            require(local | external == set(expected) and external <= funcs.keys(), f"Unresolved arm at {va:#x}")
            if va == JUMP and start == MARINE:
                marine_auto = dict(local=len(local), external=len(external))
            extents += 1

    require(omitted == ([] if args.mode == "seeded" else [0x4A2116, 0x4A2311]), "Unexpected omissions")
    require(overreads == (0 if fixed else 8), "Unexpected count of adjacent-table overreads")
    require(marine_auto == (dict(local=4, external=9) if fixed else dict(local=0, external=0)),
            "Unexpected automatic marine destinations")
    marine_targets = set(struct.unpack("<13I", ds.read_bytes(0x49F610, 52)))
    for light in (False, True):
        ds.light_operands = light
        fn = ds.disassemble_function(MARINE)
        require(fn.jump_targets & marine_targets == (marine_targets if fixed else set()), "Wrong marine arms")
        require(len(fn.blocks) == (128 if fixed else 3), "Wrong marine block count")
    full = lift.lift_function(ds.read_bytes(MARINE, 0x4A03C5 - MARINE), MARINE)
    local, ext = classify(full, marine_targets)
    require(not ext and local == (marine_targets if fixed else set()), "Wrong full-extent marine lift")
    print(json.dumps(dict(mode=args.mode, direct_sites=len(WIDTHS), direct_slots=sum(WIDTHS.values()),
                          recovered_direct_slots=recovered,
                          adjacent_overreads=overreads, catalog_sites=len(WIDTHS) - len(omitted),
                          catalog_slots=slots, catalog_extents=extents, omitted=[hex(i) for i in omitted],
                          marine_blocks=len(fn.blocks), marine_catalog=marine_auto,
                          marine_full_local=len(local), catalog_stats=catalog["stats"]), indent=2))


if __name__ == "__main__":
    check()
