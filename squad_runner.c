/* Linux i386 only. Exchange one trusted fixture with check_squads.py by pipe.
 * No reference state is supplied after startup, only OWTR player and time inputs. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include "cpu.h"

enum {
    IMAGE = 0x400000, IMAGE_END = 0x1442000, PAGE = 4096,
    STACK_TOP = 0x0f100000, HEAP = 0x10000000, PLAYER = 0x72365c,
    MARINE = 0x49eec8, FLYER = 0x432870, RAND_FN = 0x4c65d9,
    MAX_DRAWS = 256
};

uint32_t g_image_delta;
static uint32_t tick, kind, visual, calls, ndraws, draws[MAX_DRAWS][2];
static void dispatch(CPU *cpu, uint32_t va);
static void dispatch_jmp(CPU *cpu, uint32_t va) { dispatch(cpu, va); }

#include "lifted_list.h"
#include "lifted.c"

#define ENTRY(addr) ID_##addr,
enum { LIFTED_FUNCS(ENTRY) NENTRIES };
#undef ENTRY
static uint32_t counts[NENTRIES];

static void fail(const char *why)
{
    fprintf(stderr, "tick %u: %s\n", tick, why);
    exit(2);
}

static void return_value(CPU *cpu, uint32_t value, uint32_t drop)
{
    (void)pop32(cpu);
    cpu->esp += drop;
    cpu->eax = value;
}

static void dispatch(CPU *cpu, uint32_t va)
{
    if (++calls > 10000) fail("dispatch limit");
    uint32_t before = 0;
    if (va == RAND_FN) {
        if (ndraws == MAX_DRAWS) fail("draw limit");
        before = rd32(cpu->esp) - 5;  /* site of the near call */
    }
    switch (va) {
    case 0x4c65cf:  /* supply thread-local storage to the translated rand */
        return_value(cpu, HEAP, 0);
        return;
    /* See make_marine and make_squad. Each allocates the player visual,
     * ground record and ray results in order, aligned to 16 bytes. */
    case 0x437f04:
        return_value(cpu, visual + 0x400, 0);
        return;
    case 0x4c8f38:
        return_value(cpu, visual + (kind == MARINE ? 0x430 : 0x530), 8);
        return;
    case 0x4c8f64:
        if (kind != FLYER) fail("unexpected long ray");
        return_value(cpu, visual + 0x430, 12);
        return;
    case 0x49eb14:
    case 0x49e708:
        if (kind != MARINE) fail("unexpected marine service");
        return_value(cpu, 0, 0);
        return;
    case 0x4ae6b4:
        if (kind != FLYER) fail("unexpected flyer sound");
        return_value(cpu, 0, 0);
        return;
    case 0x4e32a0:
        return_value(cpu, 0, 0);
        return;
    case 0x0d000af0: {  /* same lstrcpyA stand-in as emulate_unit_load */
        uint32_t dst = rd32(cpu->esp + 4), src = rd32(cpu->esp + 8);
        size_t size = strnlen((const char *)src, 256);
        if (size == 256) fail("unterminated label");
        memmove((void *)dst, (const void *)src, size + 1);
        return_value(cpu, dst, 8);
        return;
    }
#define CASE(addr) case 0x##addr: ++counts[ID_##addr]; L_##addr(cpu); break;
    LIFTED_FUNCS(CASE)
#undef CASE
    default:
        fprintf(stderr, "tick %u: untranslated call %08x, stack %08x\n", tick, va, cpu->esp);
        exit(3);
    }
    if (va == RAND_FN) {
        draws[ndraws][0] = before;
        draws[ndraws++][1] = cpu->eax;
    }
}

static void take(void *p, size_t n)
{
    if (fread(p, 1, n, stdin) != n) fail("short input");
}

static void send_bytes(const void *p, size_t n)
{
    if (fwrite(p, 1, n, stdout) != n) fail("short output");
}

static void region(uint32_t addr, size_t len)
{
    void *p = (void *)addr;
    if (mmap(p, len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS |
             MAP_FIXED_NOREPLACE, -1, 0) != p) {
        perror("fixture mapping");
        exit(4);
    }
}

static void protect(uint32_t addr, size_t n, int flags)
{
    if (mprotect((void *)addr, n, flags)) fail("page protection");
}

static uint32_t invoke(CPU *cpu, uint32_t fn, uint32_t a, uint32_t d)
{
    cpu->eax = a;
    cpu->edx = d;
    cpu->ebx = cpu->ecx = cpu->esi = cpu->edi = cpu->ebp = 0;
    cpu->esp = STACK_TOP - 0x100;
    push32(cpu, 0x0e000000);
    dispatch(cpu, fn);
    if (cpu->esp != STACK_TOP - 0x100) fail("unbalanced guest stack");
    return cpu->eax;
}

static int image_page(uint32_t p)
{
    return p >= IMAGE && p < IMAGE_END && p % PAGE == 0;
}

int main(void)
{
    _Static_assert(sizeof(void *) == 4, "build with -m32");
    CPU cpu = {0};
    uint32_t init[10], pages[32], addr;
    take(init, sizeof init);
    uint32_t length = init[1], heap_size = init[2], first = init[4], second = init[5];
    kind = init[3];
    visual = init[6];
    uint32_t present = init[8], writable = init[9];
    if (init[0] != 0x3151574f || !length || length > 2000 ||
        heap_size < PAGE || heap_size > 0x100000 ||
        (kind != MARINE && kind != FLYER) || (second && kind != FLYER) ||
        first < HEAP + PAGE || first >= HEAP + heap_size ||
        (second && (second < HEAP + PAGE || second >= HEAP + heap_size)) ||
        visual < HEAP + PAGE || visual > HEAP + heap_size - (kind == MARINE ? 0x530 : 0x630) ||
        present > (IMAGE_END - IMAGE) / PAGE || !writable || writable > 32)
        fail("bad fixture header");
    eflags_unpack(&cpu, init[7]);
    region(IMAGE, IMAGE_END - IMAGE);
    region(HEAP, heap_size);
    region(STACK_TOP - PAGE, PAGE);
    take(pages, writable * 4);
    for (uint32_t i = 0; i < present; ++i) {
        take(&addr, 4);
        if (!image_page(addr)) fail("invalid data page");
        take((void *)addr, PAGE);
    }
    protect(IMAGE, IMAGE_END - IMAGE, PROT_READ);
    for (uint32_t i = 0; i < writable; ++i) {
        if (!image_page(pages[i])) fail("invalid writable page");
        protect(pages[i], PAGE, PROT_READ | PROT_WRITE);
    }
    take((void *)HEAP, heap_size);
    take((void *)(STACK_TOP - PAGE), PAGE);
    if (rd32(PLAYER + 4) != visual || rd32(visual + 0x404) != (uint32_t)-320000)
        fail("unexpected fixture layout");
    for (tick = 0; tick < length; ++tick) {
        uint32_t frame[7], result[6];
        take(frame, sizeof frame);
        calls = ndraws = 0;
        uint32_t dt = frame[0], us = frame[1];
        memcpy((void *)(PLAYER + 0x24), frame + 2, 18);
        if (kind == FLYER) wr8(PLAYER + 0x49, (uint8_t)(frame[6] >> 16));
        result[0] = invoke(&cpu, 0x4c5db0, PLAYER + 0x30, visual + 0xb4);
        uint32_t scale = us ? 1000000 / us : 20;
        wr32(0x52cec8, rd32(0x52cec4));
        wr32(0x52cec4, scale < 12 ? 12 : scale > 70 ? 70 : scale);
        wr16(0x52cec0, dt);
        wr32(0xf8fff0, tick);
        result[1] = invoke(&cpu, kind, first, dt);
        result[2] = second ? invoke(&cpu, kind, second, dt) : 0;
        result[3] = rd32(HEAP);
        result[4] = ndraws;
        result[5] = calls;
        send_bytes(result, sizeof result);
        send_bytes(draws, ndraws * sizeof draws[0]);
        send_bytes((const void *)HEAP, heap_size);
        send_bytes((const void *)(STACK_TOP - PAGE), PAGE);
        for (uint32_t i = 0; i < writable; ++i) send_bytes((void *)pages[i], PAGE);
        if (fflush(stdout)) fail("output flush");
    }
    send_bytes(counts, sizeof counts);
    return 0;
}
