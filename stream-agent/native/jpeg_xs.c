#include <SvtJpegxsEnc.h>

enum { WIDTH = 1920, HEIGHT = 1080, PIXELS = WIDTH * HEIGHT, BYTES = PIXELS * 5 / 8 };

typedef struct {
    svt_jpeg_xs_encoder_api_t api;
    uint8_t rgb[3][PIXELS];
    uint8_t compressed[BYTES];
} PortalXs;

int portal_xs_create(PortalXs **out) {
    PortalXs *ctx = calloc(1, sizeof(*ctx));
    if (!ctx) return -1;
    int rc = svt_jpeg_xs_encoder_load_default_parameters(
        SVT_JPEGXS_API_VER_MAJOR, SVT_JPEGXS_API_VER_MINOR, &ctx->api);
    if (rc) { free(ctx); return rc; }
    ctx->api.source_width = WIDTH;
    ctx->api.source_height = HEIGHT;
    ctx->api.input_bit_depth = 8;
    ctx->api.colour_format = COLOUR_FORMAT_PLANAR_RGB;
    ctx->api.enable_color_transform = 1;
    ctx->api.threads_num = 4;
    ctx->api.bpp_numerator = 5;
    ctx->api.verbose = VERBOSE_NONE;
    rc = svt_jpeg_xs_encoder_init(SVT_JPEGXS_API_VER_MAJOR, SVT_JPEGXS_API_VER_MINOR, &ctx->api);
    if (rc) { free(ctx); return rc; }
    *out = ctx;
    return 0;
}

int portal_xs_encode(PortalXs *ctx, const uint8_t *bgra, size_t size, const uint8_t **out) {
    if (!ctx || !bgra || size != PIXELS * 4 || !out) return -2;
    svt_jpeg_xs_frame_t in = {0}, packet = {0};
    for (int i = 0; i < PIXELS; ++i) {
        ctx->rgb[0][i] = bgra[i * 4 + 2];
        ctx->rgb[1][i] = bgra[i * 4 + 1];
        ctx->rgb[2][i] = bgra[i * 4];
    }
    for (int c = 0; c < 3; ++c) {
        in.image.data_yuv[c] = ctx->rgb[c];
        in.image.stride[c] = WIDTH;
        in.image.alloc_size[c] = PIXELS;
    }
    in.bitstream.buffer = ctx->compressed;
    in.bitstream.allocation_size = BYTES;
    int rc = svt_jpeg_xs_encoder_send_picture(&ctx->api, &in, 1);
    if (rc) return rc;
    rc = svt_jpeg_xs_encoder_get_packet(&ctx->api, &packet, 1);
    if (rc) return rc;
    if (packet.bitstream.used_size != BYTES || packet.bitstream.buffer != ctx->compressed) return -3;
    *out = ctx->compressed;
    return 0;
}

void portal_xs_destroy(PortalXs *ctx) {
    svt_jpeg_xs_encoder_close(&ctx->api);
    free(ctx);
}
