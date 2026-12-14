/*
  Dựa trên vendor/caj2pdf/lib/decode_jbig2data_x.cc
  Copyright 2021 (c) Hin-Tak Leung <htl10@users.sourceforge.net>
  See The FreeType Project LICENSE for license terms.

  Khác bản gốc: kiểm tra ảnh giải mã được và kích thước trước khi chép,
  để file hỏng không đọc/ghi ra ngoài vùng nhớ.
*/
#include <algorithm>
#include <cstdint>
#include <cstring>
#include "jbig2.h"

extern "C" int decode_jbig2data_c(char *in, int in_size, char *out, int width, int height,
                                  int out_stride, int row_bytes) {
  if (in_size <= 0 || width <= 0 || height <= 0 || out_stride <= 0 || row_bytes <= 0) return -1;
  Jbig2Ctx *ctx = jbig2_ctx_new(NULL, JBIG2_OPTIONS_EMBEDDED, NULL, NULL, NULL);
  if (!ctx) return -1;
  jbig2_data_in(ctx, (const unsigned char *)in, in_size);
  jbig2_complete_page(ctx);
  Jbig2Image *image = jbig2_page_out(ctx);
  int status = -1;
  if (image && image->data) {
    int rows = (int)std::min<uint32_t>(height, image->height);
    int bytes = std::min({row_bytes, out_stride, (int)image->stride});
    for (int y = 0; y < rows; y++)
      memcpy(out + (size_t)(height - 1 - y) * out_stride, image->data + (size_t)y * image->stride, bytes);
    jbig2_release_page(ctx, image);
    status = 0;
  }
  jbig2_ctx_free(ctx);
  return status;
}
