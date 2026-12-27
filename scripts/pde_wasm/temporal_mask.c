// Whole 1080p surface, RGBA or BGRA. Both peers must agree on channel order.
// Both ends start from opaque black and advance in strict frame order.
#include <stdint.h>
#include <string.h>
#include <emmintrin.h>

enum { PIXELS = 1920 * 1080, MASK = PIXELS / 8, CAP = MASK + 3 * PIXELS };

// Generate the exact nearest-five mapping at compile time. Channel inputs
// are bytes; all three lookups are independent of the reference update.
#define Q(v) (((v) + 2) / 5 * 5)
#define Q4(v) Q(v), Q((v)+1), Q((v)+2), Q((v)+3)
#define Q16(v) Q4(v), Q4((v)+4), Q4((v)+8), Q4((v)+12)
static const uint8_t lattice[256] = {
    Q16(0), Q16(16), Q16(32), Q16(48), Q16(64), Q16(80), Q16(96), Q16(112),
    Q16(128), Q16(144), Q16(160), Q16(176), Q16(192), Q16(208), Q16(224), Q16(240)
};
#undef Q16
#undef Q4
#undef Q

// Each channel has a unique nearest multiple of 5. If the previous decoded
// value is within 2, its lattice point is already correct. Ignore alpha.
static inline int unchanged(const uint32_t *src, const uint32_t *ref) {
    const __m128i a = _mm_loadu_si128((const __m128i *)src);
    const __m128i b = _mm_loadu_si128((const __m128i *)ref);
    const __m128i d = _mm_or_si128(_mm_subs_epu8(a,b), _mm_subs_epu8(b,a));
    const __m128i limit = _mm_set1_epi32((int)0xff020202u);
    const __m128i ok = _mm_cmpeq_epi32(_mm_subs_epu8(d,limit), _mm_setzero_si128());
    return _mm_movemask_ps(_mm_castsi128_ps(ok));
}

// floor((v + 2) / 5) * 5 for byte values in unsigned 16-bit lanes.
// The unsigned high multiply uses 0xcccd, followed by two more shifts.
static inline __m128i round5(__m128i v) {
    __m128i n = _mm_add_epi16(v, _mm_set1_epi16(2));
    __m128i q = _mm_srli_epi16(_mm_mulhi_epu16(n, _mm_set1_epi16(-13107)), 2);
    return _mm_add_epi16(q, _mm_slli_epi16(q, 2));
}

static inline void emit4(const uint32_t *src, uint32_t *ref, uint8_t *out) {
    const __m128i v = _mm_loadu_si128((const __m128i *)src);
    const __m128i z = _mm_setzero_si128();
    const __m128i pixels = _mm_packus_epi16(round5(_mm_unpacklo_epi8(v, z)),
                                            round5(_mm_unpackhi_epi8(v, z)));
    _mm_storeu_si128((__m128i *)ref, _mm_or_si128(pixels, _mm_set1_epi32((int)0xff000000u)));
    // Compact four little-endian pixels to exactly 12 bytes, even at the packet tail.
    uint32_t p[4], rgb[3];
    _mm_storeu_si128((__m128i *)p, pixels);
    rgb[0] = (p[0] & 0xffffffu) | (p[1] << 24);
    rgb[1] = ((p[1] >> 8) & 0xffffu) | (p[2] << 16);
    rgb[2] = ((p[2] >> 16) & 255u) | (p[3] << 8);
    memcpy(out, rgb, sizeof(rgb));
}

// Index of the first changed pixel for each nonzero eight-bit mask.
#define FIRST8(n) n,0,1,0,2,0,1,0
#define FIRST32(n) FIRST8(n),FIRST8(3),FIRST8(4),FIRST8(3)
#define FIRST128(n) FIRST32(n),FIRST32(5),FIRST32(6),FIRST32(5)
static const uint8_t first[256] = { FIRST128(0), FIRST128(7) };
#undef FIRST128
#undef FIRST32
#undef FIRST8

// Caller owns distinct, aligned PIXELS-word surfaces and a CAP-byte packet.
// Keep the BGR-triples contract in the native symbol. A stale experimental
// encoder with another wire layout must fail to link, not write to this CAP.
int portal_mask_bgr3_pack(const uint32_t *src, uint32_t *ref, uint8_t *packet) {
    int pos = MASK;
    for (int i = 0; i < PIXELS; i += 8) {
        unsigned bits = 255u ^ (unchanged(src+i,ref+i) |
                               (unchanged(src+i+4,ref+i+4) << 4));
        packet[i/8] = (uint8_t)bits;
        if (bits == 255u) {
            emit4(src+i, ref+i, packet+pos);
            emit4(src+i+4, ref+i+4, packet+pos+12);
            pos += 24;
            continue;
        }
        for (; bits; bits &= bits - 1) {
            const int j = i + first[bits];
            const uint32_t value = src[j];
            const uint32_t b = lattice[value & 255u];
            const uint32_t g = lattice[(value >> 8) & 255u];
            const uint32_t r = lattice[(value >> 16) & 255u];
            packet[pos++] = (uint8_t)b;
            packet[pos++] = (uint8_t)g;
            packet[pos++] = (uint8_t)r;
            ref[j] = 0xff000000u | b | (g << 8) | (r << 16);
        }
    }
    return pos;
}

// Preserve the standalone benchmark entry point.
int mask_pack(const uint32_t *src, uint32_t *ref, uint8_t *packet) {
    return portal_mask_bgr3_pack(src, ref, packet);
}

int mask_unpack(const uint8_t *packet, int size, uint32_t *ref) {
    if (size < MASK || size > CAP) return -1;
    // Reject incomplete or overlong data before advancing the reference.
    int expected = MASK;
    for (int i = 0; i < MASK; ++i) {
        unsigned b = packet[i];
        b -= (b >> 1) & 0x55;
        b = (b & 0x33) + ((b >> 2) & 0x33);
        expected += 3 * ((b + (b >> 4)) & 15);
    }
    if (size != expected) return -1;
    int pos = MASK;
    for (int i = 0; i < MASK; ++i) {
        unsigned bits = packet[i];
        for (int j = i*8; bits; ++j, bits >>= 1) {
            if (!(bits & 1)) continue;
            ref[j] = 0xff000000u | packet[pos] | (packet[pos+1] << 8) | (packet[pos+2] << 16);
            pos += 3;
        }
    }
    return 0;
}
