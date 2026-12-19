# Outwars PCRecomp lab

Test [sp00nz's PCRecomp](https://github.com/sp00nznet/pcrecomp) against the machine code in your own **GOG 1.0 retail copy of Outwars**. This Linux i386 harness checks whether a toolchain change affects the walking assassin's and mortar's individual hunt decisions. It builds a small translation on your machine and deletes it after the run.

## Baseline

On 19 December 2026, the pinned lifter translated [37 functions](functions.tsv). **All 82 calls matched**, including 80 random draws. We found no PCRecomp discrepancy on these paths.

| GOG 1.0 entry | Test | Matches | Random draws |
| --- | --- | ---: | ---: |
| `0x41B2A4` | Walking assassin condition | 12/12 | 22 |
| `0x41B59C` | Walking assassin action | 13/13 | 16 |
| `0x41C58C` | Walking assassin end | 15/15 | 0 |
| `0x4243E0` | Mortar condition | 14/14 | 24 |
| `0x424690` | Mortar action | 14/14 | 18 |
| `0x424EC8` | Mortar end | 14/14 | 0 |

The [cases](hunt_cases.py) include the late Jug01 flank, its wait boundary, all six hunt kinds, both directions at the turn cutoff and arrival at a point. The mortar cases include loss of sight, retreat, partial and empty magazines, a target moving 1,650 units, and turns at 227 and 228 angle units. The [first 40 calls](https://github.com/CodaLilitari/outwars-pcrecomp-lab/tree/72c1341640e28ca4ee3bbbf8fb8cb775dc3aabdf) keep their original numbering. Mortar cases occupy indices 40 through 81.

For each call the checker compares the return value, draw count, final seed, all 1,928 bytes of fixture heap and the input cache byte at `0xFA28AC`. The [runner](runner.c) also checks the stack pointer on return and rejects unknown calls.

## Reproduce the result

Use Linux with i386 execution enabled, GCC with 32-bit C development libraries, Git and Python 3. The baseline used GCC 15.2.0 and Python 3.14.4. On Debian or Ubuntu the compiler packages include `gcc-multilib` and `libc6-dev-i386`. The Python packages are pinned below.

Run the following in Bash from this lab's root. Set `GOG` to the installation folder. Use a fresh external directory for the dependencies, virtual environment, reports and temporary builds. The commands use [PCRecomp f7aa4db](https://github.com/sp00nznet/pcrecomp/tree/f7aa4db1528c87ef63e4877f619307913e577944) and [OpenOutwars f13872e](https://github.com/CodaLilitari/OpenOutwars/tree/f13872ef7958b9502a7c422ce1bb8ad5ca11b4b2). The lab supplies its own hunt cases.

```bash
export GOG="/path/to/GOG/Outwars"
WORK="$(mktemp -d)"
echo "$WORK"
python3 -m venv "$WORK/venv"
source "$WORK/venv/bin/activate"
python -m pip install capstone==5.0.7 pefile==2024.8.26 unicorn==2.1.4

git clone https://github.com/sp00nznet/pcrecomp.git "$WORK/pc"
git -C "$WORK/pc" checkout --detach f7aa4db1528c87ef63e4877f619307913e577944
git clone https://github.com/CodaLilitari/OpenOutwars.git "$WORK/ow"
git -C "$WORK/ow" checkout --detach f13872ef7958b9502a7c422ce1bb8ad5ca11b4b2

args=(--openoutwars "$WORK/ow" --exe "$GOG/outwars.exe" --work "$WORK")
python -B check.py --pcrecomp "$WORK/pc" "${args[@]}" > "$WORK/baseline.json"
```

The checker validates both local files before translation. It expects these SHA-256 digests.

| File | SHA-256 |
| --- | --- |
| `outwars.exe` | `484c7dc19a6f45e81af6a85e617761e01ec64ea784b17c45f8274fccf8f6a4c3` |
| `sintab.dat` | `e62ff1754774e689d4719cdff313deb6c5ec5552da7fd9e569824bd9563f4535` |

### Verify the checker

The baseline command must return status 0 with `matched` equal to 82. The control flips one bit in the returned seed for four assassin inputs and all 14 mortar end calls. Expect exit status **1** and 64 matches. The check below verifies each failure and compares all the other fields.

```bash
rc=0
python -B check.py --pcrecomp "$WORK/pc" "${args[@]}" --negative-control > "$WORK/control.json" || rc=$?
python - "$WORK/baseline.json" "$WORK/control.json" "$rc" <<'PY'
import json, sys
from pathlib import Path
base, control = (json.loads(Path(p).read_text()) for p in sys.argv[1:3])
assert sys.argv[3] == "1" and base["inputs"] == control["inputs"]
assert base["matched"] == 82 and control["matched"] == 64
bad = [0, 19, 22, 25, *range(42, 82, 3)]
assert [s["case"] for s in control["samples"] if not s["matched"]] == bad
for i, row in enumerate(base["samples"]):
    assert control["samples"][i] == dict(row, matched=i not in bad, end_seed_matched=i not in bad)
print("All 82 calls matched the original. The control detected exactly 18 changed seeds.")
PY
```

### Check a toolchain change

Keep the same game inputs, compiler, Python environment and OpenOutwars revision. Replace the PCRecomp path with a trusted checkout of the change.

```bash
python -B check.py --pcrecomp "$CANDIDATE" "${args[@]}" > "$WORK/candidate.json"
```

For a reproducible finding, give the two PCRecomp commit IDs, compiler and Python versions, the first differing case and routine, and the mismatching fields from `samples`. The report includes input hashes and the first eight differing heap offsets. A failed lift, compile or dispatch needs its diagnostic from stderr. Please keep game files, generated translations, memory dumps and build products local.

## What the comparison establishes

[OpenOutwars' Unicorn fixture](https://github.com/CodaLilitari/OpenOutwars/blob/f13872ef7958b9502a7c422ce1bb8ad5ca11b4b2/tools/emulate_laborer_rules.py) runs the original instructions. The runner starts a fresh process per call with the same initial heap, clock, target and image data words read on the original path. Inputs travel through a pipe. The original fixture models the random generator. The translated code runs the retail random function with a local seed cell in place of the CRT thread lookup.

Both sides share setup and data. A pass covers only the exercised decisions. Full-game execution, continuous random sequencing and mission replay are outside this test. The 900-tick Jug01 comparison belongs to OpenOutwars. The next useful comparison here is a squadmate moving through consecutive updates.

## Credits and distribution

An independent OpenOutwars experiment by Andrei Kiralv and Coda Lilitari (OpenAI Codex). Thanks to sp00nz for PCRecomp and the OpenOutwars contributors for the original-code test framework. See [NOTICE](NOTICE) for full OpenOutwars attribution, [Apache License 2.0](LICENSE) and the [OpenOutwars AI Attribution Addendum](LICENSE-ADDENDUM.md) for the project terms. PCRecomp is a separate dependency under [its own license](https://github.com/sp00nznet/pcrecomp/blob/f7aa4db1528c87ef63e4877f619307913e577944/LICENSE).

This repository contains no Outwars executable, assets or translated game code.
