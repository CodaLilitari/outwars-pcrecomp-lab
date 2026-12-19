/* Linux i386 harness for the GOG 1.0 assassin and mortar hunt callbacks.
 * Input is one trusted, in-memory test fixture produced by check.py. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include "cpu.h"

uint32_t g_image_delta;
static uint32_t seed, draws, calls;
static void dispatch(CPU *cpu, uint32_t va);
static void dispatch_jmp(CPU *cpu, uint32_t va) { dispatch(cpu, va); }

#include "lifted_list.h"
#include "lifted.c"

static void dispatch(CPU *cpu, uint32_t va)
{
    if (++calls > 5000) abort();
    if (va == 0x4c65d9) ++draws;
    switch (va) {
    /* Supply one local seed cell in place of the CRT thread lookup.
     * rand itself runs as translated code. */
    case 0x4c65cf:
        cpu->eax = (uint32_t)(uintptr_t)&seed;
        (void)pop32(cpu);
        return;
#define CASE(addr) case 0x##addr: L_##addr(cpu); return;
    LIFTED_FUNCS(CASE)
#undef CASE
    default:
        fprintf(stderr, "untranslated call %08x\n", va);
        exit(3);
    }
}

static void region(uint32_t addr, size_t len)
{
    void *p = (void *)(uintptr_t)addr;
    if (mmap(p, len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS |
             MAP_FIXED_NOREPLACE, -1, 0) != p) {
        perror("fixture mapping");
        exit(4);
    }
}

static void take(void *dst, size_t n)
{
    if (fread(dst, 1, n, stdin) != n) exit(5);
}

int main(void)
{
    _Static_assert(sizeof(void *) == 4, "build with -m32");
    CPU c = {0};
    const uint32_t base = 0x400000, end = 0x1400000;
    const uint32_t heap = 0x10001000, stack_top = 0x0f100000;
    uint32_t head[6], pair[2];
    take(head, sizeof head);
    if ((head[0] != 0x41b2a4 && head[0] != 0x41b59c && head[0] != 0x41c58c &&
         head[0] != 0x4243e0 && head[0] != 0x424690 && head[0] != 0x424ec8) ||
        head[4] > 4096 || head[5] > 512) return 6;
    region(base, end - base);
    region(heap, 4096);
    region(stack_top - 65536, 65536);
    take((void *)heap, head[4]);
    for (uint32_t i = 0; i < head[5]; ++i) {
        take(pair, sizeof pair);
        if (pair[1] > 16 || pair[0] < base || pair[0] > end - pair[1]) return 7;
        take((void *)pair[0], pair[1]);
    }
    if (mprotect((void *)base, end - base, PROT_READ) != 0) return 8;
    /* input_state caches the polled action in the FA2000 page. */
    if (mprotect((void *)0xfa2000, 4096, PROT_READ | PROT_WRITE) != 0) return 8;
    c.esp = stack_top - 0x100;
    c.eax = head[1];
    c.edx = head[2];
    seed = head[3];
    push32(&c, 0x0e000000);
    dispatch(&c, head[0]);
    if (c.esp != stack_top - 0x100) return 9;
#ifdef NEGATIVE_CONTROL
    /* Exercise the verifier after the translated function has returned. */
    if (head[3] == 1576125677u || head[0] == 0x424ec8) seed ^= 1;
#endif
    uint32_t result[] = {c.eax, seed, draws, calls, rd8(0xfa273c + 8 * 0x2e)};
    if (fwrite(result, sizeof result, 1, stdout) != 1 ||
        fwrite((void *)heap, 1, head[4], stdout) != head[4]) return 10;
    return 0;
}
