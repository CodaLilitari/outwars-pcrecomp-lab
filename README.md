# Outwars PCRecomp lab

Test [sp00nz's PCRecomp](https://github.com/sp00nznet/pcrecomp) against the machine code in your own **GOG 1.0 retail copy of Outwars**. These Linux i386 checks cover individual hunt decisions and [consecutive squad updates](#consecutive-squad-updates). They build temporary translations on your machine and delete them after the run.

**Try [OpenOutwars](https://github.com/CodaLilitari/OpenOutwars).** The [standalone preview](https://github.com/CodaLilitari/OpenOutwars/releases/latest) loads levels from your own copy of *Outwars*. For the original GOG 1.0 executable on Windows, the project also offers [optional graphics and audio upgrades](https://github.com/CodaLilitari/OpenOutwars/blob/main/docs/phase3.md), including an enhanced visual mode.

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

## What the individual calls establish

[OpenOutwars' Unicorn fixture](https://github.com/CodaLilitari/OpenOutwars/blob/f13872ef7958b9502a7c422ce1bb8ad5ca11b4b2/tools/emulate_laborer_rules.py) runs the original instructions. The runner starts a fresh process per call with the same initial heap, clock, target and image data words read on the original path. Inputs travel through a pipe. The original fixture models the random generator. The translated code runs the retail random function with a local seed cell in place of the CRT thread lookup.

Both sides share setup and data. A pass covers only the exercised decisions. Full-game execution and mission replay are outside this lab. The 900-tick Jug01 comparison belongs to OpenOutwars.

## Verify [PCRecomp PR #426](https://github.com/sp00nznet/pcrecomp/pull/426) without the game

The patched 32-bit disassembler and CPU-struct lifter recognize a CS jump whose index has already been multiplied by four. Both tools also use the preceding bounds check to avoid reading into a neighboring table.

Start in this lab's root. With the Python environment from the baseline above, run the following in Bash on Linux. Keep `WORK` outside Git. The last command also requires a multilib compiler and i386 execution support.

```bash
WORK="${WORK:-$(mktemp -d)}"
CANDIDATE="$WORK/pc-fixed"
FIX=cacd3601fd8d3669e89d86ca80619132088e7013
git init -q "$CANDIDATE"
git -C "$CANDIDATE" fetch --depth=1 --no-tags https://github.com/CodaLilitari/pcrecomp.git "$FIX"
git -C "$CANDIDATE" checkout --detach "$FIX"
python -B "$CANDIDATE/tools/disasm/disasm32.py" --selftest
python -B "$CANDIDATE/tools/lift/lift32_cpu.py" --selftest
TMPDIR="$WORK" python -B test_generated_switch.py "$CANDIDATE" gcc
```

The optional [compiled check](test_generated_switch.py) runs two local arms, an external destination and a target that changes after translation. It checks the return value and guest stack at two image bases. On Linux use `gcc` or `clang` with multilib. On Windows run `py -3 -B test_generated_switch.py PATH_TO_PCRECOMP cl` from a Visual Studio x86 tools prompt. All three compilers exercised the same missed local arm on the stock toolchain and passed on the pinned revision.

## Consecutive squad updates

[check_squads.py](check_squads.py) runs the original 32-bit code under Unicorn alongside a [compiled runner](squad_runner.c). The runner uses [138 entry points](squads.tsv) with explicit bounds. This exercises PCRecomp's CPU-struct lifter independently of automatic function discovery.

On unmodified PCRecomp [a21419f](https://github.com/sp00nznet/pcrecomp/commit/a21419f672449b719a658c2edcc6c2bac198eaab), the first ANUB03 marine update reached `0x004A00B5` through a computed jump. That address is a local arm inside the lifted routine at `0x0049F644`. At `0x0049F687`, the program uses a byte offset computed before the jump. The lifter missed all 13 local destinations and sent the address to the runner's dispatcher, which rejects unknown calls.

With the companion CS switch patch, **5,313/5,313 squad frames** agreed between Unicorn and the translation. All 138 entries ran. The two-member Mik01 squad brings the total to 7,187 actor updates. GCC 15.2 and Clang 21.1.8 gave identical results. Clang warned about extra parentheses in generated comparisons.

| Recording | Squad | Actors | Frames checked against Unicorn | Random draws | Initial positions matching recording |
| --- | ---: | ---: | ---: | ---: | ---: |
| ANUB03_death | 0 | 1 | 346 | 0 | 346 |
| ANUB03_glider | 0 | 1 | 500 | 0 | 500 |
| ANUB03_death | 1 | 1 | 346 | 20 | 29 |
| ANUB03_glider | 1 | 1 | 500 | 403 | 19 |
| ANUB03_death | 14 | 1 | 346 | 229 | 346 |
| ANUB03_glider | 14 | 1 | 500 | 745 | 17 |
| rag02_idle | 3 | 1 | 901 | 631 | 5 |
| Mik01_route | 15 | 2 | 1,874 | 3,100 | 12 |
| **Total** | | | **5,313** | **5,128** | |

The last column is a separate check of the lead actor's position against the original full-game recording. Three sequences match the recording throughout. Five diverge. The fixture isolates one squad, uses open air and simplified ray and sound services, and omits the rest of the world. The cause of each divergence remains unverified. Every frame still has to match the original code running in the same isolated environment.

### Reproduce the switch failure and test a fix

Use the Linux environment, `GOG` and external `WORK` directory from the baseline above, with GNU `timeout` available. The commands below keep the original baseline checkouts intact. The squad test also needs the installation's `misn` directory and the ANUB03, Mik01 and rag02 missions. It checks hashes for the executable, sine table, missions and four recordings. Use trusted source checkouts. The harness executes their Python code and the translated C locally.

```bash
git clone https://github.com/sp00nznet/pcrecomp.git "$WORK/pc-squad"
git -C "$WORK/pc-squad" checkout --detach a21419f672449b719a658c2edcc6c2bac198eaab
git clone https://github.com/CodaLilitari/OpenOutwars.git "$WORK/ow-squad"
git -C "$WORK/ow-squad" checkout --detach 8e5f7f8b2b4fa8f893ca3d3eeca92b9fefbc5084
squad=(--openoutwars "$WORK/ow-squad" --exe "$GOG/outwars.exe" --work "$WORK")
rc=0
python -B check_squads.py --pcrecomp "$WORK/pc-squad" "${squad[@]}" \
    --case ANUB03_death/0 2>"$WORK/stock.log" || rc=$?
test "$rc" = 2 && grep 'tick 0: untranslated call 004a00b5' "$WORK/stock.log"
```

Use the separate `CANDIDATE` checkout from the game-free check above, or point it at your own revision. The candidate used here has SHA-256 `46c88b2fa8948bc5b0b1ba62a9f0534e12c83387ef77dc1ce5b1d0e8bf607d48` for `tools/lift/lift32_cpu.py` with LF line endings.

```bash
test -f "$CANDIDATE/tools/lift/lift32_cpu.py"
python -B check_squads.py --pcrecomp "$CANDIDATE" "${squad[@]}" >"$WORK/squads.json"
rc=0
python -B check_squads.py --pcrecomp "$CANDIDATE" "${squad[@]}" \
    --negative-control >"$WORK/squads-control.json" || rc=$?
python - "$WORK/squads.json" "$WORK/squads-control.json" "$rc" <<'PY'
import json, sys
from pathlib import Path
good, bad = [json.loads(Path(p).read_text()) for p in sys.argv[1:3]]
assert good["scope"] == "all" and not good["negative_control"]
assert good["matched"] == good["ticks"] == 5313 and good["actor_updates"] == 7187
assert good["translated"] == good["executed"] == 138 and good["draws"] == 5128
assert sys.argv[3] == "1" and bad["matched"] == 5267
for row in bad["cases"]:
    expected = {1: "seed", 2: "heap", 3: "stack", 4: "0x52c000", row["ticks"] - 1: "returns"}
    if row["squad"]:
        expected[0] = "draws"
    assert len(row["failures"]) == len(expected)
    for fault in row["failures"]:
        assert list(fault["differences"]) == [expected.pop(fault["tick"])]
    row["failures"] = []
assert bad == dict(good, matched=5267, negative_control=True)
print("All frames matched and the checker found exactly the 46 injected differences.")
PY
```

For Clang, add `--cc clang` to the positive run. Use `--case Mik01_route/15` for just the two-actor sequence. The full run requires every translated entry to execute. The controls flip bits in the observations received by the checker. Both simulations and the game files stay untouched.

### What runs on each frame

One child process receives a starting snapshot per sequence through a pipe. The [marine fixture](https://github.com/CodaLilitari/OpenOutwars/blob/8e5f7f8b2b4fa8f893ca3d3eeca92b9fefbc5084/tools/emulate_marine_escort.py) loads with seed 1. The [flyer fixture](https://github.com/CodaLilitari/OpenOutwars/blob/8e5f7f8b2b4fa8f893ca3d3eeca92b9fefbc5084/tools/emulate_flying_assassin.py) checks the load seed against the recording. For rag02 and Mik01, the initial projectile pool gets one damage record per slot so the launcher can run. A complete projectile simulation is outside this test.

After setup, the runner receives only player pose, the flyer test's glider flag and timing. Both sides advance their own squad state and execute the retail random routine with a local seed cell. A third check computes each expected draw and seed in Python. Every frame compares return values, random call sites and values in order, final seed, the allocated heap, the 4 KiB stack page and twelve writable image pages. Both sides check stack balance. Unmonitored image writes and unknown dispatches fail the test.

### Separate catalogue check

The squad comparisons supply explicit function bounds. To inspect automatic discovery separately, run [verify_catalog.py](verify_catalog.py) against catalogues from the same retail executable. This optional test uses the pinned revisions above and checks 15 known CS switch sites. It reads numeric metadata and the local executable. Keep the JSON catalogues outside Git.

```bash
catalog_check() {
    tree="$1"
    mode="$2"
    shift 2
    python -B "$tree/tools/disasm/disasm32.py" "$GOG/outwars.exe" \
        --output "$WORK/catalog-$mode.json" "$@" || return 1
    python -B verify_catalog.py --pcrecomp "$tree" --exe "$GOG/outwars.exe" \
        --catalog "$WORK/catalog-$mode.json" --mode "$mode"
}
catalog_check "$WORK/pc-squad" stock
catalog_check "$CANDIDATE" patched
printf '%s\n' '["0x4A20F4"]' > "$WORK/entry.json"
catalog_check "$CANDIDATE" seeded --seed-functions "$WORK/entry.json"
```

Direct probes at the 15 addresses recovered 196 table slots on the patched revision. Both default catalogues contain code spans for 13 of those sites. The final command supplies a candidate function start to exercise the two remaining sites in the same routine. The entry affects only static analysis. Whether the game calls the routine is a separate question.

## Credits and distribution

An independent OpenOutwars experiment by Andrei Kiralv and Coda Lilitari (OpenAI Codex). Thanks to sp00nz for PCRecomp and the OpenOutwars contributors for the original-code test framework. See [NOTICE](NOTICE) for full OpenOutwars attribution, [Apache License 2.0](LICENSE) and the [OpenOutwars AI Attribution Addendum](LICENSE-ADDENDUM.md) for the project terms. PCRecomp is a separate dependency under [its own license](https://github.com/sp00nznet/pcrecomp/blob/f7aa4db1528c87ef63e4877f619307913e577944/LICENSE).

This repository contains no Outwars executable, assets or translated game code.
