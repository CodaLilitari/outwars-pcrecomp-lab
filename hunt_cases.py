"""Walking assassin cases adapted from OpenOutwars' emulate_laborer_rules.py.

The lab supplies the calls here so the public OpenOutwars Rules class is
sufficient. The callback captures both sides of each decision independently.
See NOTICE, LICENSE and LICENSE-ADDENDUM.md for the original attribution.
"""


def assassin_rules(rules, exe):
    """Use the walking assassin's vtable, turning rate, close range and probe."""
    r = rules.Rules(exe)
    vtable = next(row["vtable"] for row in rules.eul.class_rows(exe) if row["type"] == 1070)
    r.w(r.actor + 0x3C, "<I", vtable)
    r.w(r.actor + 0x1CC, "<i", 568)
    r.w(r.actor + 0x1A8, "<i", 0x5780)
    r.emu.call(0x418230, r.steer, 0xA0)
    r.emu.call(0x418228, r.steer, 0x780)
    return r


def assassin_hunt(rules, exe, invoke):
    """The assassin's hunt condition, both turns and the wait boundary."""
    r = assassin_rules(rules, exe)
    r.w(r.actor + 0x20, "<2h", 70, 70)
    r.w(r.actor + 0x1BC, "<i", 78)
    r.w(r.steer + 0x12, "<3h", 0, 0, -838)
    r.apply(dict(tgt=1, kind_da=2, sight=1, thr=1, dt=2, sst=0, seed=1576125677,
                 px=-20790, py=16592, pz=-10713, a2=-1902,
                 tx=-15360, ty=3072, tz=-10937))
    records = []

    def check(va: int) -> None:
        before = len(r.emu.draws)
        ret = invoke(r.emu, va, r.A, r.B)
        records.append(r.record(ret, len(r.emu.draws) - before))

    condition, run, end = 0x41B2A4, 0x41B59C, 0x41C58C
    check(condition)
    check(run)
    check(end)
    # Isolate a smaller turn without completing the previous stop-turn.
    r.apply(dict(brain_reset=1))
    r.w(r.steer + 0x12, "<3h", 0, 0, -2021)
    check(run)
    check(end)
    for frames in (77, 78):
        r.apply(dict(hf=frames))
        check(end)

    # Fresh actor for each branch. Isolate the decision, one run and its
    # end check from the body and the next steering probe.
    # dy, target kind, HP, sight, seed, yaw, probe yaw, already at flank
    for dy, kind, hp, sight, seed, yaw, heading, arrived in (
        (36000, 2, 70, 1, 1, 0, 0, False),
        (25000, 2, 70, 1, 1, 0, 0, False),
        (12000, 2, 70, 0, 1, 0, 171, False),
        (12000, 2, 70, 1, 0, 0, -170, False),
        (12000, 2, 70, 1, 1576125677, 0, 170, False),
        (12000, 2, 70, 1, 1576125677, 0, 200, True),
        (12000, 2, 70, 1, 1576125677, 500, 0, True),
        (12000, 2, 23, 1, 1, 0, 0, False),
        (12000, 1, 70, 1, 1, 0, -171, False),
        (1000, 1, 70, 1, 1, 0, 0, False),
        (1000, 1, 70, 1, 1, 260, 0, False),
    ):
        r = assassin_rules(rules, exe)
        r.w(r.actor + 0x20, "<2h", hp, 70)
        r.w(r.actor + 0x1BC, "<i", 78)
        r.w(r.steer + 0x12, "<3h", 0, 0, heading)
        r.apply(dict(tgt=1, kind_da=kind, sight=sight, thr=1, dt=2, sst=0, seed=seed,
                     px=5000, py=5000, pz=0, a2=yaw, tx=5000, ty=5000 + dy, tz=0))
        check(condition)
        if arrived:
            r.apply(dict(hpx=5000, hpy=5000, hpz=0))
        check(run)
        check(end)
    return records
