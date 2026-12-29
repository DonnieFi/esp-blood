// HOST ONLY. Compile with digitake/esp8266-emulator's test entry point.
// No peripheral model, SDK, ROM, bootloader or target source from that tree.
#include <assert.h>
#include <stdlib.h>
#include "cpu.c"
#ifdef NDEBUG
#error "Assertions required"
#endif

static unsigned feeds, samples, rx, tx, latch, state;
static uint64_t fed_at;
static bool stuck, blocked;
static char output[128];
static const char input[] = "PINXPING";

uint32_t mem_ld32(uint32_t a) {
    switch (a) {
    case 0x60000330: assert(state == 2); return 0x787;
    case 0x60000838: assert(state == 3); return 0x1b0;
    case 0x60000318:
        assert(state == 5 && samples + 1 == feeds);
        samples++;
        return stuck ? 0 : latch;
    case 0x6000001c: {
        // PINX must not reply. Split PI | NG across a heartbeat.
        unsigned available = E.cycles < 8000000 ? 0 : (E.cycles < 34000000 ? 6 : 8);
        assert(rx <= available);
        return (blocked ? 64u << 16 : 0) | (available - rx);
    }
    case 0x60000000: assert(rx < sizeof(input) - 1); return input[rx++];
    default: abort();
    }
}

void mem_st32(uint32_t a, uint32_t v) {
    static const uint32_t setup[] = {0x60000314, 0x60000304, 0x60000330, 0x60000838, 0x60000310};
    static const uint32_t values[] = {4, 4, 2, 0x80, 4};
    assert((C.ps & 15) == 15);
    if (a == 0x60000914) {
        assert(v == 0x73 && feeds == samples);
        if (feeds) assert(E.cycles - fed_at >= 25900000 && E.cycles - fed_at < 26200000);
        fed_at = E.cycles;
        feeds++;
    } else if (state < 5) {
        assert(feeds == 1 && a == setup[state] && v == values[state]);
        if (state == 1) latch = v;
        state++;
    } else if (a == 0x60000000) {
        assert(!blocked && tx + 1 < sizeof(output) && v && v < 128);
        output[tx++] = v;
    } else {
        assert(samples == feeds && v == 4);
        assert(a == (latch ? 0x60000308 : 0x60000304));
        latch ^= 4;
    }
}

// No other guest access is expected in this test.
const uint8_t *fetch_ptr(uint32_t pc) { abort(); }
uint32_t mem_ld16(uint32_t a) { abort(); }
uint32_t mem_ld8(uint32_t a) { abort(); }
void mem_st16(uint32_t a, uint32_t v) { abort(); }
void mem_st8(uint32_t a, uint32_t v) { abort(); }
void ev_log(const char *fmt, ...) { abort(); }
void ev_stage(int stage) { abort(); }
void soc_schedule(void) { abort(); }
void ctrace_log(uint32_t from, uint32_t to) { abort(); }
int watch_test(uint32_t pc) { abort(); }
void watch_hit(uint32_t pc) { abort(); }

static void replay(bool low, bool full, const char *expected) {
    stuck = low;
    blocked = full;
    feeds = samples = tx = rx = latch = state = 0;
    memset(output, 0, sizeof output);
    memset(&E, 0, sizeof E);
    E.next_event = UINT64_MAX;
    E.tpc = 1;
    cpu_reset();
    C.ps = 0;
    C.pc = IRAM_BASE + 64;
    C.ccount_adj = low ? -17000000u : -1000000u; // force a 32-bit wrap
    while (E.cycles < 110000000) {
        assert(C.pc >= IRAM_BASE + 64 && C.pc < IRAM_BASE + 338);
        step();
        E.tick = E.cycles += 1000; // accelerate time, NOT cycle accurate
    }
    assert(state == 5 && rx == 8 && feeds == 5 && samples == 4 && latch == 4);
    assert(!strcmp(output, expected));
    printf("PASS low=%d full=%d: %u TX bytes, %u pad samples, %u feeds\n",
           low, full, tx, samples, feeds);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    FILE *f = fopen(argv[1], "rb");
    uint8_t image[369];
    assert(f && fread(image, 1, sizeof image, f) == 368 && !ferror(f));
    fclose(f);
    assert(image[0] == 0xe9 && image[1] == 1 && rd32le(image + 4) == IRAM_BASE + 64);
    assert(rd32le(image + 8) == IRAM_BASE && rd32le(image + 12) == 340);
    memcpy(mem_iram, image + 16, 340);
    replay(false, false, "BLOOD\nH1\nPONG\nH0\nH1\nH0\n");
    replay(true, false, "BLOOD\nH0\nPONG\nH0\nH0\nH0\n");
    replay(false, true, "");
    return 0;
}
