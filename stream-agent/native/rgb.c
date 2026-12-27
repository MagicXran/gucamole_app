// Experimental 1080p RGB predictor shared by the native test and WASM.
// Every pixel occurs once: anchors, then
// horizontal and vertical residuals relative to reconstructed neighbours.
#include <stdint.h>
#include <string.h>
#include <emmintrin.h>
#ifdef __EMSCRIPTEN__
#include <emscripten/emscripten.h>
#ifdef PDE_LZ4
#include "lz4.h"
#endif
#endif

enum { W = 1920, H = 1080, N = W * H, BASE = N / 64, LIMIT = N * 17 / 4 };
typedef uint32_t Pixel;
typedef __m128i V;
typedef struct {
    uint8_t *p, *end, *run;
    int zeros;
} Stream;

static inline V load4(const void *src) { return _mm_loadu_si128((const V *)src); }
static inline void store4(void *dst, V v) { _mm_storeu_si128((V *)dst, v); }

// Tags 0..127: zero residual groups minus one. 128: literal. 129: byte mask.
// 130: two sign masks for groups that contain only -1, 0 and 1.
static inline void put(Stream *s, V q) {
    const V z = _mm_setzero_si128();
    unsigned mask = (unsigned)_mm_movemask_epi8(_mm_cmpeq_epi8(q, z)) ^ 65535u;
    if (!mask) {
        if (s->run && *s->run < 127) ++*s->run;
        else { s->run = s->p; *s->p++ = 0; }
        return;
    }
    s->run = NULL;
    unsigned neg = (unsigned)_mm_movemask_epi8(_mm_cmpeq_epi8(q, _mm_set1_epi8(-1)));
    unsigned pos = (unsigned)_mm_movemask_epi8(_mm_cmpeq_epi8(q, _mm_set1_epi8(1)));
    if ((neg | pos) == mask) {
        *s->p++ = 130;
        uint32_t bits = neg | (pos << 16);
        memcpy(s->p, &bits, 4);
        s->p += 4;
    } else if (mask == 0x7777u) {
        *s->p++ = 128;
        store4(s->p, q);
        s->p += 16;
    } else {
        uint8_t values[16];
        store4(values, q);
        *s->p++ = 129;
        *s->p++ = (uint8_t)mask;
        *s->p++ = (uint8_t)(mask >> 8);
        for (int i = 0; i < 16; ++i) if ((mask >> i) & 1) *s->p++ = values[i];
    }
}

static inline int get(Stream *s, V *q) {
    if (s->zeros) { --s->zeros; *q = _mm_setzero_si128(); return 1; }
    if (s->p == s->end) return 0;
    unsigned tag = *s->p++;
    if (tag < 128) {
        s->zeros = (int)tag;
        *q = _mm_setzero_si128();
    } else if (tag == 128) {
        if (s->end - s->p < 16) return 0;
        *q = load4(s->p);
        s->p += 16;
    } else if (tag == 129) {
        if (s->end - s->p < 2) return 0;
        unsigned mask = s->p[0] | (s->p[1] << 8);
        s->p += 2;
        if (!mask || (mask & 0x8888u)) return 0;
        uint8_t values[16] = {0};
        for (int i = 0; i < 16; ++i) if ((mask >> i) & 1) {
            if (s->p == s->end) return 0;
            values[i] = *s->p++;
        }
        *q = load4(values);
    } else if (tag == 130) {
        if (s->end - s->p < 4) return 0;
        uint32_t bits;
        memcpy(&bits, s->p, 4);
        s->p += 4;
        if (bits & 0x88888888u || (bits & (bits >> 16))) return 0;
        uint8_t values[16];
        for (int i = 0; i < 16; ++i)
            values[i] = (uint8_t)((int)((bits >> (16 + i)) & 1) - (int)((bits >> i) & 1));
        *q = load4(values);
    } else return 0;
    return 1;
}

// For d in [-255,255], floor((d+257)/5)-51 rounds d/5.
static inline V quant(V src, V pred) {
    V n = _mm_add_epi16(_mm_sub_epi16(src, pred), _mm_set1_epi16(257));
    V div = _mm_srli_epi16(_mm_mulhi_epu16(n, _mm_set1_epi16(-13107)), 2);
    return _mm_sub_epi16(div, _mm_set1_epi16(51));
}

// Rounded interpolation at the midpoint: (-a + 9*b + 9*c - d) / 16.
static inline V mid16(V a, V b, V c, V d) {
    V inner = _mm_add_epi16(b, c);
    V outside = _mm_add_epi16(a, d);
    V correction = _mm_sub_epi16(inner, outside);
    return _mm_srai_epi16(_mm_add_epi16(_mm_slli_epi16(inner, 3),
        _mm_add_epi16(correction, _mm_set1_epi16(8))), 4);
}

static inline V midpoint(V a, V b, V c, V d) {
    const V z = _mm_setzero_si128();
    return _mm_packus_epi16(
        mid16(_mm_unpacklo_epi8(a,z), _mm_unpacklo_epi8(b,z), _mm_unpacklo_epi8(c,z), _mm_unpacklo_epi8(d,z)),
        mid16(_mm_unpackhi_epi8(a,z), _mm_unpackhi_epi8(b,z), _mm_unpackhi_epi8(c,z), _mm_unpackhi_epi8(d,z)));
}

// Six-tap interpolation on the coarsest scale. Split out the integer half
// so the correction and rounding bias both fit in signed 16-bit lanes.
static inline V wide16(V a, V b, V c, V d, V e, V f) {
    V center = _mm_add_epi16(c,d), outer = _mm_add_epi16(b,e);
    V correction = _mm_add_epi16(
        _mm_mullo_epi16(_mm_sub_epi16(center,outer), _mm_set1_epi16(22)),
        _mm_mullo_epi16(_mm_sub_epi16(_mm_add_epi16(a,f),outer), _mm_set1_epi16(3)));
    V bias = _mm_add_epi16(_mm_set1_epi16(128),
        _mm_slli_epi16(_mm_and_si128(center,_mm_set1_epi16(1)),7));
    return _mm_add_epi16(_mm_srli_epi16(center,1),
        _mm_srai_epi16(_mm_add_epi16(correction,bias),8));
}

static inline V wide(V a, V b, V c, V d, V e, V f) {
    const V z = _mm_setzero_si128();
    return _mm_packus_epi16(
        wide16(_mm_unpacklo_epi8(a,z), _mm_unpacklo_epi8(b,z), _mm_unpacklo_epi8(c,z),
               _mm_unpacklo_epi8(d,z), _mm_unpacklo_epi8(e,z), _mm_unpacklo_epi8(f,z)),
        wide16(_mm_unpackhi_epi8(a,z), _mm_unpackhi_epi8(b,z), _mm_unpackhi_epi8(c,z),
               _mm_unpackhi_epi8(d,z), _mm_unpackhi_epi8(e,z), _mm_unpackhi_epi8(f,z)));
}

// The decision is made for the whole frame. Compare the number of
// nonzero residuals on a sparse grid, including all three colour channels.
enum { LINEAR = 0, CUBIC = 131, RUNS = 132, WIDE = 133 };

static int choose_mode(const Pixel *src) {
    int linear = 0, cubic = 0, same = 0, total = 0;
    for (int y = 4; y < H; y += 32) {
        const uint8_t *row = (const uint8_t *)(src + y * W);
        for (int x = 12; x + 12 < W; x += 32) {
            ++total;
            same += ((src[y*W+x] ^ src[y*W+x-1]) & 0xffffffu) == 0;
            for (int ch = 0; ch < 3; ++ch) {
                const uint8_t *p = row + x*4 + ch;
                int inner = p[-16] + p[16];
                int l = (inner+1)/2;
                int c = (9*inner - p[-48] - p[48] + 8) / 16;
                int dl = (int)*p - l, dc = (int)*p - c;
                linear += dl < -2 || dl > 2;
                cubic += dc < -1 || dc > 1;
            }
        }
    }
    if (same * 5 > total * 4) return RUNS;
    return cubic * 4 < linear * 3 ? WIDE : LINEAR;
}

static inline unsigned slot(Pixel p) {
    return (p * 2654435761u) >> 25;
}

// A run frame is lossless RGB. The dictionary is reset for each picture.
// The old anchor area stays zero, so LZ4 removes it and old readers reject
// the unknown first opcode instead of silently displaying corrupted pixels.
static inline int write_runs(const Pixel *src, const Pixel *base, uint8_t *bytes) {
    Pixel table[128] = {0};
    uint8_t *p = bytes + BASE*4;
    memset(bytes, 0, BASE*4);
    *p++ = RUNS;
    for (int i = 0; i < N;) {
        // A poor sample must not force a large or unbounded literal stream.
        if (p - bytes > BASE*4 + 512*1024) return 0;
        Pixel color = (src[i] ^ (base ? base[i] : 0)) | 0xff000000u;
        ++i;
        unsigned index = slot(color);
        if (table[index] == color) *p++ = (uint8_t)index;
        else {
            *p++ = 254;
            *p++ = (uint8_t)color;
            *p++ = (uint8_t)(color >> 8);
            *p++ = (uint8_t)(color >> 16);
            table[index] = color;
        }
        int start = i;
        const V c = _mm_set1_epi32((int)color);
        // Only check a cache line after a short match; most edge pixels
        // have no run. A mismatch falls through at the same i.
        if (i <= N-4) {
            V v = load4(src+i);
            if (base) v = _mm_xor_si128(v, load4(base+i));
            if ((_mm_movemask_epi8(_mm_cmpeq_epi8(c, v)) & 0x7777) == 0x7777) i += 4;
        }
        while (i != start && i <= N-16) {
            V a = load4(src+i), b = load4(src+i+4);
            V d = load4(src+i+8), e = load4(src+i+12);
            if (base) {
                a = _mm_xor_si128(a, load4(base+i));
                b = _mm_xor_si128(b, load4(base+i+4));
                d = _mm_xor_si128(d, load4(base+i+8));
                e = _mm_xor_si128(e, load4(base+i+12));
            }
            V diff = _mm_or_si128(_mm_or_si128(_mm_xor_si128(a,c), _mm_xor_si128(b,c)),
                                  _mm_or_si128(_mm_xor_si128(d,c), _mm_xor_si128(e,c)));
            if ((_mm_movemask_epi8(_mm_cmpeq_epi8(diff, _mm_setzero_si128())) & 0x7777) != 0x7777) break;
            i += 16;
        }
        while (i != start && i <= N-4) {
            V v = load4(src+i);
            if (base) v = _mm_xor_si128(v, load4(base+i));
            v = _mm_or_si128(v, _mm_set1_epi32(-16777216));
            if (_mm_movemask_epi8(_mm_cmpeq_epi8(c, v)) != 65535) break;
            i += 4;
        }
        while (i < N && ((src[i] ^ (base ? base[i] : 0)) | 0xff000000u) == color) ++i;
        int remaining = i - start;
        while (remaining >= 126) {
            int extra = remaining - 126;
            if (extra > 65535) extra = 65535;
            *p++ = 253;
            *p++ = (uint8_t)extra;
            *p++ = (uint8_t)(extra >> 8);
            remaining -= 126 + extra;
        }
        if (remaining) *p++ = (uint8_t)(127 + remaining);
    }
    return (int)(p - bytes);
}

// Store RGBA in the dictionary, but keep the wire hash in BGRA order.
// The optional base is an opaque RGBA picture from this decoder only.
static inline int read_runs(Pixel *out, const uint8_t *bytes, int size, const Pixel *base) {
    Pixel table[128] = {0}, color = 0;
    const uint8_t *p = bytes + BASE*4 + 1, *end = bytes + size;
    int i = 0;
    while (i < N && p < end) {
        unsigned tag = *p++;
        if (tag < 128) {
            color = table[tag];
            if (!color) return -2;
        } else if (tag == 254) {
            if (end-p < 3) return -2;
            Pixel bgra = 0xff000000u | p[0] | ((Pixel)p[1] << 8) | ((Pixel)p[2] << 16);
            color = 0xff000000u | p[2] | ((Pixel)p[1] << 8) | ((Pixel)p[0] << 16);
            p += 3;
            table[slot(bgra)] = color;
        } else {
            if (!color || tag == 255) return -2;
            int count = (int)tag - 127;
            if (tag == 253) {
                if (end-p < 2) return -2;
                count += p[0] + ((int)p[1] << 8);
                p += 2;
            }
            if (count > N-i) return -2;
            V c = _mm_set1_epi32((int)(base ? color & 0xffffffu : color));
            while (count >= 4) {
                store4(out+i, base ? _mm_xor_si128(c, load4(base+i)) : c);
                i += 4;
                count -= 4;
            }
            while (count--) {
                out[i] = base ? base[i] ^ (color & 0xffffffu) : color;
                ++i;
            }
            continue;
        }
        out[i] = base ? base[i] ^ (color & 0xffffffu) : color;
        ++i;
    }
    return i == N && p == end ? size : -3;
}

static inline V quant3(V src, V pred) {
    V n = _mm_add_epi16(_mm_sub_epi16(src, pred), _mm_set1_epi16(256));
    V div = _mm_srli_epi16(_mm_mulhi_epu16(n, _mm_set1_epi16(-21845)), 1);
    return _mm_sub_epi16(div, _mm_set1_epi16(85));
}

static inline int predict(Stream *s, V pred, const Pixel *src, int stride, int fine, V *result) {
    const V z = _mm_setzero_si128();
    V lo = _mm_unpacklo_epi8(pred, z), hi = _mm_unpackhi_epi8(pred, z);
    V q;
    if (src) {
        V v = stride == 1 ? load4(src) : _mm_set_epi32((int)src[3*stride],
            (int)src[2*stride], (int)src[stride], (int)src[0]);
        v = _mm_or_si128(v, _mm_set1_epi32(-16777216));
        V a = _mm_unpacklo_epi8(v, z), b = _mm_unpackhi_epi8(v, z);
        q = fine ? _mm_packs_epi16(quant3(a, lo), quant3(b, hi))
                 : _mm_packs_epi16(quant(a, lo), quant(b, hi));
        put(s, q);
        // Final odd rows are never used to predict another sample.
        if (stride == 1) return 1;
    } else if (!get(s, &q)) return 0;
    V sign = _mm_cmpgt_epi8(z, q), step = _mm_set1_epi16(fine ? 3 : 5);
    lo = _mm_add_epi16(lo, _mm_mullo_epi16(_mm_unpacklo_epi8(q, sign), step));
    hi = _mm_add_epi16(hi, _mm_mullo_epi16(_mm_unpackhi_epi8(q, sign), step));
    *result = _mm_packus_epi16(lo, hi);
    return 1;
}

static int transform(const Pixel *src, Pixel *scratch, uint8_t *bytes, int size) {
    if (size < BASE*4 || size > LIMIT || (src && size != LIMIT)) return -1;
    int mode = src ? choose_mode(src) : (size > BASE*4 ? bytes[BASE*4] : LINEAR);
    if (mode == RUNS) {
        if (!src) return -1; // Lossless runs bypass the residual transform.
        int written = write_runs(src, NULL, bytes);
        if (written) return written;
        mode = LINEAR;
    }
    Pixel *prev = scratch + N, *next = scratch;
    if (src) {
        for (int y = 0; y < H/8; ++y)
            for (int x = 0; x < W/8; ++x)
                prev[y*(W/8)+x] = src[8*(y*W+x)] | 0xff000000u;
        if (mode == WIDE) {
            for (int i = 0; i < BASE; ++i) memcpy(bytes + 3*i, prev + i, 3);
            memset(bytes + BASE*3, 0, BASE);
        } else memcpy(bytes, prev, BASE*4);
    } else if (mode == WIDE) {
        for (int i = 0; i < BASE; ++i) {
            const uint8_t *p = bytes + 3*i;
            prev[i] = 0xff000000u | p[0] | ((Pixel)p[1] << 8) | ((Pixel)p[2] << 16);
        }
    } else memcpy(prev, bytes, BASE*4);
    Stream s = {bytes + BASE*4, bytes + size, NULL, 0};
    // New modes use a reserved first residual so legacy decoders reject them.
    int cubic = mode == CUBIC || mode == WIDE;
    if (cubic) {
        if (src) *s.p = (uint8_t)mode;
        ++s.p;
    }
    for (int d = 4; d; d /= 2) {
        int w = W/d, h = H/d;
        int fine = cubic && d == 4;
        for (int y = 0; y < h; y += 2) {
            const Pixel *row = prev + y/2 * (w/2);
            for (int x = 0; x < w/2; x += 4) {
                V left = load4(row+x);
                V right = x+4 < w/2 ? load4(row+x+1) : _mm_shuffle_epi32(left, _MM_SHUFFLE(3,3,2,1));
                V v;
                V pred = mode == WIDE && fine && x >= 2 && x + 6 < w/2
                    ? wide(load4(row+x-2), load4(row+x-1), left, right, load4(row+x+2), load4(row+x+3))
                    : cubic && x >= 1 && x + 5 < w/2
                    ? midpoint(load4(row+x-1), left, right, load4(row+x+2))
                    : _mm_avg_epu8(left, right);
                if (!predict(&s, pred, src ? src + d*(y*W+2*x+1) : NULL, 2*d, fine, &v)) return -2;
                store4(next + y*w + 2*x, _mm_unpacklo_epi32(left, v));
                store4(next + y*w + 2*x + 4, _mm_unpackhi_epi32(left, v));
            }
        }
        for (int y = 1; y < h; y += 2) {
            const Pixel *above = next + (y-1)*w;
            const Pixel *below = y+1 < h ? above + 2*w : above;
            for (int x = 0; x < w; x += 4) {
                V v;
                V a = load4(above+x), b = load4(below+x);
                V pred = mode == WIDE && fine && y >= 5 && y+5 < h
                    ? wide(load4(above-4*w+x), load4(above-2*w+x), a, b, load4(below+2*w+x), load4(below+4*w+x))
                    : cubic && y >= 3 && y+3 < h
                    ? midpoint(load4(above-2*w+x), a, b, load4(below+2*w+x))
                    : _mm_avg_epu8(a, b);
                if (!predict(&s, pred, src ? src + d*(y*W+x) : NULL, d, fine, &v)) return -2;
                if (!src || d != 1) store4(next + y*w + x, v);
            }
        }
        Pixel *swap = next; next = prev; prev = swap;
    }
    if (!src && (s.p != s.end || s.zeros)) return -3;
    return (int)(s.p - bytes);
}

int rgb_encode(const Pixel *bgra, Pixel *scratch, uint8_t *out, int size) {
    if (!bgra || !scratch || !out) return -1;
    return transform(bgra, scratch, out, size);
}

#ifndef __EMSCRIPTEN__
// A fixed lossless reference permits arbitrary gaps in subsequent frame IDs.
// Return zero when runs expand; the caller then sends a normal independent image.
int rgb_reference(const Pixel *bgra, const Pixel *base, uint8_t *out, int size) {
    if (!bgra || !base || !out || size != LIMIT) return -1;
    int n = write_runs(bgra, base, out);
    if (n > 0) {
        // The caller writes the acknowledged reference ID into out[0..4).
        out[BASE*4] = 134;
    }
    return n;
}
#endif

int rgb_decode(Pixel *scratch, uint8_t *in, int size) {
    if (!scratch || !in) return -1;
    if (size > BASE*4 && size <= LIMIT && in[BASE*4] == RUNS)
        return read_runs(scratch, in, size, NULL) == size ? 0 : -2;
    int rc = transform(NULL, scratch, in, size);
    if (rc < 0) return rc;
    for (int i = 0; i < N; i += 4) {
        V v = load4(scratch+i);
        V swap = _mm_and_si128(_mm_xor_si128(v, _mm_srli_epi32(v,16)), _mm_set1_epi32(255));
        V rgba = _mm_xor_si128(v, _mm_or_si128(swap, _mm_slli_epi32(swap,16)));
        store4(scratch+i, _mm_or_si128(rgba, _mm_set1_epi32(-16777216)));
    }
    return 0;
}

#ifdef __EMSCRIPTEN__
static Pixel pixels[N + N/4];
static uint8_t packet[LIMIT];
#ifdef PDE_LZ4
#ifdef PDE_PORTAL
// The portal never accepts the much larger offline benchmark packets.
static uint8_t compressed[1458333];
static Pixel key[N];
static uint32_t key_id;
// Never replace the decoder's reference until the entire image is valid.
EMSCRIPTEN_KEEPALIVE int rgb_refresh_reference(int size, uint32_t sequence) {
    if (size <= BASE*4 || size > LIMIT || packet[BASE*4] != 136 ||
        sequence <= 1 || sequence <= key_id) return -1;
    uint32_t id;
    memcpy(&id, packet, sizeof(id));
    if (id != sequence) return -1;
    if (read_runs(pixels, packet, size, NULL) != size) return -2;
    memcpy(key, pixels, sizeof(key));
    key_id = sequence;
    return 0;
}
EMSCRIPTEN_KEEPALIVE int rgb_read_reference(int size) {
    if (size <= BASE*4 || size > LIMIT) return -1;
    if (packet[BASE*4] == 135 && !key_id) {
        if (read_runs(pixels, packet, size, NULL) != size) return -2;
        memcpy(key, pixels, sizeof(key));
        key_id = 1;
        return 0;
    }
    if (packet[BASE*4] != 134 || !key_id) return -1;
    uint32_t id;
    memcpy(&id, packet, sizeof(id));
    if (id != key_id) return -1;
    return read_runs(pixels, packet, size, key) == size ? 0 : -2;
}
#else
static uint8_t compressed[LIMIT];
#endif
EMSCRIPTEN_KEEPALIVE uint8_t *packed_input(void) { return compressed; }
EMSCRIPTEN_KEEPALIVE int unpack(int size) {
    if (size <= 4 || size > (int)sizeof(compressed)) return -1;
    uint32_t expected;
    memcpy(&expected, compressed, 4);
    if (expected < BASE*4 || expected > LIMIT) return -1;
    int n = LZ4_decompress_safe((const char *)compressed + 4, (char *)packet, size-4, (int)expected);
    return n == (int)expected ? n : -1;
}
#endif
EMSCRIPTEN_KEEPALIVE uint8_t *rgb_input(void) { return packet; }
EMSCRIPTEN_KEEPALIVE Pixel *rgb_output(void) { return pixels; }
EMSCRIPTEN_KEEPALIVE int rgb_read(int size) { return rgb_decode(pixels, packet, size); }
#endif
