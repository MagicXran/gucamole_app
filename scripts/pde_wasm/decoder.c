// Isolated 1080p RGB8 benchmark. One decoder per worker; only local fixtures.
#include <emscripten/emscripten.h>
#include <wasm_simd128.h>
#include <SvtJpegxsDec.h>

enum { WIDTH = 1920, HEIGHT = 1080, PIXELS = WIDTH * HEIGHT, BYTES = PIXELS * 5 / 8 };
static uint8_t stream[BYTES];
static uint8_t planes[3][PIXELS];
static uint8_t rgba[PIXELS * 4];
static svt_jpeg_xs_decoder_api_t decoder;
static int initialized;

EMSCRIPTEN_KEEPALIVE uint8_t *input_buffer(void) { return stream; }

EMSCRIPTEN_KEEPALIVE int open_decoder(unsigned threads) {
    if (initialized || threads < 3 || threads > 10) return -1;
    svt_jpeg_xs_image_config_t cfg = {0};
    decoder.threads_num = threads;
    decoder.proxy_mode = proxy_mode_full;
    decoder.use_cpu_flags = CPU_FLAGS_C;
    int rc = svt_jpeg_xs_decoder_init(SVT_JPEGXS_API_VER_MAJOR, SVT_JPEGXS_API_VER_MINOR,
                                     &decoder, stream, BYTES, &cfg);
    if (rc) return rc;
    if (cfg.bit_depth != 8 || cfg.components_num != 3) rc = -2;
    for (unsigned c = 0; !rc && c < 3; ++c) {
        if (cfg.components[c].width != WIDTH || cfg.components[c].height != HEIGHT ||
            cfg.components[c].byte_size != PIXELS) rc = -3;
    }
    if (rc) svt_jpeg_xs_decoder_close(&decoder);
    initialized = !rc;
    return rc;
}

EMSCRIPTEN_KEEPALIVE int decode_frame(unsigned size) {
    if (!initialized || size != BYTES) return -4;
    svt_jpeg_xs_frame_t in = {0}, out = {0};
    in.bitstream.buffer = stream;
    in.bitstream.allocation_size = BYTES;
    in.bitstream.used_size = size;
    for (unsigned c = 0; c < 3; ++c) {
        in.image.data_yuv[c] = planes[c];
        in.image.stride[c] = WIDTH;
        in.image.alloc_size[c] = PIXELS;
    }
    int rc = svt_jpeg_xs_decoder_send_frame(&decoder, &in, 1);
    if (rc) return rc;
    return svt_jpeg_xs_decoder_get_frame(&decoder, &out, 1);
}

EMSCRIPTEN_KEEPALIVE uint8_t *pack_rgba(void) {
    _Static_assert(PIXELS % 16 == 0, "full SIMD blocks required");
    const v128_t a = wasm_i8x16_splat(-1);
    for (unsigned i = 0; i < PIXELS; i += 16) {
        const v128_t r = wasm_v128_load(planes[0] + i);
        const v128_t g = wasm_v128_load(planes[1] + i);
        const v128_t b = wasm_v128_load(planes[2] + i);
        const v128_t rg0 = wasm_i8x16_shuffle(r,g,0,16,1,17,2,18,3,19,4,20,5,21,6,22,7,23);
        const v128_t rg1 = wasm_i8x16_shuffle(r,g,8,24,9,25,10,26,11,27,12,28,13,29,14,30,15,31);
        const v128_t ba0 = wasm_i8x16_shuffle(b,a,0,16,1,17,2,18,3,19,4,20,5,21,6,22,7,23);
        const v128_t ba1 = wasm_i8x16_shuffle(b,a,8,24,9,25,10,26,11,27,12,28,13,29,14,30,15,31);
        uint8_t *dst = rgba + 4 * i;
        wasm_v128_store(dst, wasm_i16x8_shuffle(rg0,ba0,0,8,1,9,2,10,3,11));
        wasm_v128_store(dst + 16, wasm_i16x8_shuffle(rg0,ba0,4,12,5,13,6,14,7,15));
        wasm_v128_store(dst + 32, wasm_i16x8_shuffle(rg1,ba1,0,8,1,9,2,10,3,11));
        wasm_v128_store(dst + 48, wasm_i16x8_shuffle(rg1,ba1,4,12,5,13,6,14,7,15));
    }
    return rgba;
}

EMSCRIPTEN_KEEPALIVE void close_decoder(void) {
    if (initialized) svt_jpeg_xs_decoder_close(&decoder);
    initialized = 0;
}
