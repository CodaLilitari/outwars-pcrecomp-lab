"""Compile and execute an artificial x86 switch at two image bases. No PE or game files.
Run with Python 3 and Capstone in a trusted checkout.
Linux with multilib: python3 -B test_generated_switch.py /path/to/pcrecomp [gcc|clang]
Visual Studio x86 tools prompt: py -3 -B test_generated_switch.py PATH_TO_PCRECOMP cl
The test needs a temporary directory outside Git.
"""
import sys
import subprocess
import tempfile
from pathlib import Path

pc = Path(sys.argv[1]).resolve()
cc = sys.argv[2] if len(sys.argv) > 2 else "gcc"
if cc not in ("gcc", "clang", "cl"):
    sys.exit("Expected gcc, clang or cl")
tmp_root = Path(tempfile.gettempdir()).resolve()
if any((d / ".git").exists() for d in (tmp_root, *tmp_root.parents)):
    sys.exit("Set the temporary directory to a location outside Git")
sys.dont_write_bytecode = True
sys.path.insert(0, str(pc / "tools/lift"))
import lift32_cpu as lift

harness = r'''
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include "cpu.h"
_Static_assert(sizeof(void *) == 4, "use a 32-bit target");
uint32_t g_image_delta;
static uint32_t live[4], stack[4], hits[2];
static void dispatch(CPU *c, uint32_t pc) {
    if (pc != ARM3) exit(90);
    ++hits[0];
    c->eax = 0x1234;
    c->esp += 4;
}
static void dispatch_jmp(CPU *c, uint32_t pc) {
    if (pc != GVA(OTHER)) exit(91);
    ++hits[1];
    c->eax = 0x5678;
    c->esp += 4;
}
#include "lifted.c"
int main(void) {
    uint32_t expected[4] = {101, 99, 0x1234, 0x5678};
    g_image_delta = (uint32_t)(uintptr_t)live - TABLE;
    live[0] = GVA(START + 10);
    live[1] = GVA(START + 12);
    live[2] = GVA(ARM3);
    live[3] = GVA(OTHER); /* changed after lifting, use the computed fallback */
    for (unsigned i = 0; i < 4; i++) {
        CPU c = {0};
        c.eax = 100;
        c.ecx = i;
        c.esp = (uint32_t)(uintptr_t)stack;
        ENTER(&c);
        if (c.eax != expected[i] || c.esp != (uintptr_t)stack + 4) return 1;
    }
    return hits[0] != 1 || hits[1] != 1;
}
'''

for base in (0x400000, 0xB1000000):
    lift.IMAGE_BASE = base
    start, table = base + 0x1000, base + 0x2000
    targets = (start + 10, start + 12, start + 0x80, start + 10)
    words = b"".join(t.to_bytes(4, "little") for t in targets)

    def read(a, n):
        return words[a - table:a - table + n]

    gen = lift.Lifter(None, 0x10000, read)
    body = b"\xc1\xe1\x02\x2e\xff\xa1" + table.to_bytes(4, "little") + b"\x40\xc3\x48\xc3"
    lifted = gen.lift_function(body, start)
    with tempfile.TemporaryDirectory(prefix="test_cs_") as tmp:
        scratch = Path(tmp)
        (scratch / "lifted.c").write_text(lifted)
        (scratch / "check.c").write_text(harness)
        macros = {"START": start, "TABLE": table, "ARM3": targets[2], "OTHER": start + 0x100}
        defs = [f"-D{k}=0x{v:08x}u" for k, v in macros.items()] + [f"-DENTER=L_{start:08X}"]
        headers = pc / "runtime/recomp32_cpu"
        if cc == "cl":
            command = [cc, "/nologo", "/std:c11", "/O2", "/I" + str(headers), *defs,
                       "check.c", "/Fe:check.exe"]
            exe = scratch / "check.exe"
        else:
            command = [cc, "-m32", "-std=c11", "-O2", "-I", headers, *defs,
                       "check.c", "-o", "check", "-lm"]
            exe = scratch / "check"
        subprocess.run(command, check=True, cwd=scratch, timeout=30)
        rc = subprocess.run([exe], timeout=5, cwd=scratch).returncode
        if rc == 91:
            sys.exit(f"{cc} {base:#x}: unexpected computed dispatch (local arm missed)")
        if rc:
            sys.exit(f"{cc} {base:#x}: failed with status {rc}")
    print(f"{cc} {base:#x}: two local arms, one external arm, changed target and stack OK")
