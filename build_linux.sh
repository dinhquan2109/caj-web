#!/bin/bash
# Biên dịch chéo thư viện giải mã ảnh cho Linux (Vercel) vào prebuilt/.
# Dùng: ZIG="python -m ziglang" ./build_linux.sh /đường/dẫn/jbig2dec-0.20
set -e
JB="$(cd "$1" && pwd)"
cd "$(dirname "$0")"
ZIG="${ZIG:-zig}"
LIB=vendor/caj2pdf/lib
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
for arch in x86_64 aarch64; do
  target="$arch-linux-gnu.2.28"; out="prebuilt/linux-$arch"; mkdir -p "$out"
  $ZIG c++ -target $target -O2 -w -s -fno-sanitize=all -fPIC -shared -o "$out/libjbigdec.so" "$LIB/jbigdec.cc" "$LIB/JBigDecode.cc"
  objs=()
  for f in jbig2 jbig2_arith jbig2_arith_int jbig2_arith_iaid jbig2_huffman jbig2_hufftab jbig2_segment jbig2_page \
           jbig2_symbol_dict jbig2_text jbig2_generic jbig2_refinement jbig2_mmr jbig2_halftone jbig2_image; do
    $ZIG cc -target $target -O2 -w -fno-sanitize=all -fPIC -DHAVE_STDINT_H -c "$JB/$f.c" -o "$TMP/$arch-$f.o"; objs+=("$TMP/$arch-$f.o")
  done
  $ZIG c++ -target $target -O2 -w -s -fno-sanitize=all -fPIC -shared -I"$JB" -o "$out/libjbig2codec.so" src/decode_jbig2.cc "${objs[@]}"
done
file prebuilt/*/*.so
