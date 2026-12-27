// One instance per dedicated worker. Never share a reference between sessions.
#include <brotli/decode.h>
#include <emscripten/emscripten.h>
#include "temporal_mask.c"

static uint8_t compressed[1458333];
static uint8_t raw[CAP];
static uint32_t pixels[PIXELS];
static uint32_t previous;

// 32 adjacent mask bits describe 32 pixels in little-endian WebAssembly.
// Reject malformed deltas before touching the reference, including a reset.
static int apply_bgr_mask(int size, uint32_t base) {
    if (size < MASK || (size - MASK) % 3) return -4;
    _Static_assert(MASK % 4 == 0, "mask size must be word aligned");
    unsigned expected = MASK;
    for (int i = 0; i < MASK; i += 4) {
        uint32_t bits;
        memcpy(&bits, raw + i, sizeof(bits));
        expected += 3u * (unsigned)__builtin_popcount(bits);
    }
    if ((unsigned)size != expected) return -5;
    if (!base) {
        for (int i = 0; i < PIXELS; ++i) pixels[i] = 0xff000000u;
    }
    const uint8_t *color = raw + MASK;
    for (int i = 0; i < MASK; i += 4) {
        uint32_t bits;
        memcpy(&bits, raw + i, sizeof(bits));
        while (bits) {
            const int j = i * 8 + __builtin_ctz(bits);
            pixels[j] = 0xff000000u | color[2] | (color[1] << 8) | (color[0] << 16);
            color += 3;
            bits &= bits - 1;
        }
    }
    return 0;
}

EMSCRIPTEN_KEEPALIVE uint8_t *mask_input(void) { return compressed; }
EMSCRIPTEN_KEEPALIVE uint32_t *mask_output(void) { return pixels; }

EMSCRIPTEN_KEEPALIVE int decode_mask(uint32_t id, uint32_t base, int len) {
    if (!id || id == UINT32_MAX || id <= previous || (base && base != previous)
        || len <= 0 || (size_t)len > sizeof(compressed) - 8) return -1;
    BrotliDecoderState *state = BrotliDecoderCreateInstance(NULL, NULL, NULL);
    if (!state) return -2;
    const uint8_t *in = compressed;
    uint8_t *out = raw;
    size_t available = (size_t)len, capacity = sizeof(raw);
    BrotliDecoderResult rc = BrotliDecoderDecompressStream(state, &available, &in, &capacity, &out, NULL);
    BrotliDecoderDestroyInstance(state);
    if (rc != BROTLI_DECODER_RESULT_SUCCESS || available != 0) return -3;

    int status = apply_bgr_mask((int)(sizeof(raw) - capacity), base);
    if (status != 0) return status;
    previous = id;
    return 0;
}
