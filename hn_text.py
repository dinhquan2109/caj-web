"""Dựng PDF từ file HN/C8 lưu trang dưới dạng chữ (không phải ảnh quét).

caj2pdf chỉ ghép ảnh trang nên bỏ qua loại này. Định dạng dưới đây được suy ra
từ file thật. Mỗi trang là dãy số 16 bit:
  8001 y            tọa độ dọc (mép trên) của các chữ tiếp theo
  8002 f            kiểu chữ: 5 bit phông, 5 bit cỡ cao, 5 bit cỡ rộng
  801d s            kiểu chữ Latin: 3 nghiêng, 4 đậm
  8006 k x1 y1 x2 y2  đường kẻ
  x mã              một chữ GBK tại tọa độ ngang x (x < 8000, mã >= 8140)

Chạy: python hn_text.py vào.caj ra.pdf
In ra "images N" là số hình trong file không đưa vào PDF được.
"""
import os
import struct
import sys
import zlib
from pathlib import Path

import pymupdf

UNITS = 10.3  # đơn vị tọa độ trên mỗi point
PAGE_W, PAGE_H = 595, 842  # A4
SIZES = {1: 6, 2: 7, 3: 8, 4: 9, 5: 10.5, 6: 12, 7: 14, 8: 16, 9: 18, 10: 21, 11: 24, 12: 28}
MAX_TEXT = 20_000_000
OPENING, CLOSING = "“‘（《〈「『［｛〔【", "”’）》〉」』］｝〕】"
SPECIAL = {0xA3AE: ".", 0xAAB2: "-"}

# Phông chữ in có sẵn trên macOS; máy khác dùng phông kèm theo PyMuPDF.
SONGTI = Path("/System/Library/Fonts/Supplemental/Songti.ttc")
FONT_CACHE = Path(__file__).resolve().parent / "native"


def load_font(style: str) -> pymupdf.Font:
    """style: Regular hoặc Bold."""
    cached = FONT_CACHE / f"Songti-{style}.ttf"
    if not cached.exists() and SONGTI.exists():
        from fontTools.ttLib import TTCollection

        for face in TTCollection(str(SONGTI)).fonts:
            if face["name"].getDebugName(6) == f"STSongti-SC-{style}":
                temp = cached.with_suffix(f".{os.getpid()}.tmp")
                face.save(str(temp))
                temp.replace(cached)
    return pymupdf.Font(fontfile=str(cached)) if cached.exists() else pymupdf.Font("cjk")


def read_pages(data: bytes):
    """Trả về (nội dung chữ, số ảnh) của từng trang."""
    if data[:1] == b"\xc8":
        count_at, table = 0x08, 0x50
    elif data[4:6] == b"\xc8\x00":
        count_at, table = 0x90, 0xD8
    else:
        count_at, table = 0x90, 0x158 + 4 + 0x134 * struct.unpack_from("<i", data, 0x158)[0]
    for i in range(struct.unpack_from("<i", data, count_at)[0]):
        offset, size, images = struct.unpack_from("<iih", data, table + 20 * i)
        text = data[offset:offset + size]
        for skip in (0, 8):
            if text[skip:skip + 12] == b"COMPRESSTEXT":
                text = zlib.decompressobj().decompress(text[skip + 16:], MAX_TEXT)
                break
        yield text, images


def decode(code: int) -> str:
    if code in SPECIAL:
        return SPECIAL[code]
    high, low = code >> 8, code & 0xFF
    if high == 0xA0 and chr(low & 0x7F).isalpha():  # chữ Latin nghiêng của Founder
        return chr(low & 0x7F)
    if high == 0xA3 and 0xA1 <= low <= 0xFE:
        ascii_char = chr(low & 0x7F)
        if ascii_char.isalnum():  # chữ số, chữ cái rộng đôi
            return ascii_char
    try:
        return struct.pack(">H", code).decode("gb18030")
    except UnicodeDecodeError:
        return "�"


def parse(text: bytes):
    words = struct.unpack(f"<{len(text) // 2}H", text[:len(text) // 2 * 2])
    chars, lines = [], []
    y, font, size, style = 0, 4, 5, 0
    i = 0
    while i < len(words) - 1:
        word, arg = words[i], words[i + 1]
        if word == 0x8001:
            y = arg
        elif word == 0x8002:
            font, size = arg >> 10 & 31, arg >> 5 & 31
        elif word == 0x801D:
            style = arg
        elif word == 0x8006 and i + 5 < len(words):
            lines.append(words[i + 2:i + 6])
            i += 4
        elif word == 0x81FF:
            i += 2
        elif word == 0x80CC and arg == 0x0204:
            i += 2
        elif word < 0x8000 and arg >= 0x8140 and 0x40 <= arg & 0xFF < 0xFF:
            chars.append((word, y, font, size, style, decode(arg)))
        elif word < 0x8000:
            i += 1  # tham số lẻ của một lệnh chưa biết
            continue
        i += 2
    return chars, lines


def main(source: str, output: str) -> None:
    pages = [(parse(text), images) for text, images in read_pages(Path(source).read_bytes())]
    chars = [c for (page_chars, _), _ in pages for c in page_chars]
    if not any(c[5].strip() for c in chars):
        sys.exit("no text")

    # Căn khối chữ của cả tài liệu vào giữa trang A4.
    points = lambda size: SIZES.get(size, 2.5 * size)
    left, top = min(c[0] for c in chars), min(c[1] for c in chars)
    right = max(c[0] / UNITS + points(c[3]) for c in chars)
    bottom = max(c[1] / UNITS + points(c[3]) for c in chars)
    width, height = right - left / UNITS, bottom - top / UNITS
    page_w, page_h = max(PAGE_W, width + 60), max(PAGE_H, height + 60)
    dx, dy = (page_w - width) / 2 - left / UNITS, (page_h - height) / 2 - top / UNITS

    doc = pymupdf.open()
    regular, bold = load_font("Regular"), load_font("Bold")
    latin = {3: pymupdf.Font("tiit"), 4: pymupdf.Font("tibo")}
    latin_regular = pymupdf.Font("tiro")
    for (page_chars, lines), _ in pages:
        page = doc.new_page(width=page_w, height=page_h)
        writer = pymupdf.TextWriter(page.rect)
        end, last_y, last = 0, None, ""  # mép phải, dòng và chữ vừa viết
        for x, y, font, size, style, char in page_chars:
            pt = points(size)
            if char.isascii():
                face = latin.get(style, latin_regular)
            else:
                face = bold if font in (1, 2) else regular  # 1, 2: phông tiêu đề
            advance = face.text_length(char, pt)
            # Chữ hẹp được căn giữa ô vuông có mép trái x; ngoặc mở/đóng chỉ
            # chiếm nửa phải/trái của hình chữ nên dịch thêm 1/4 ô.
            shift = 0
            if char == ".":
                shift = pt * 0.08
            elif advance < 0.8 * pt:
                shift = (pt - advance) / 2
            elif char in OPENING:
                shift = -pt / 4
            elif char in CLOSING:
                shift = pt / 4
            at, baseline = x / UNITS + dx + shift, y / UNITS + dy + 0.86 * pt
            # File không lưu dấu cách giữa các từ Latin, chỉ để khoảng trống.
            if char.isascii() and last.isascii() and last and y == last_y and 0.15 * pt < at - end < 3 * pt:
                writer.append((end, baseline), " ", font=face, fontsize=pt)
            writer.append((at, baseline), char, font=face, fontsize=pt)
            end, last_y, last = at + advance, y, char
        writer.write_text(page)
        for x1, y1, x2, y2 in lines:
            page.draw_line((x1 / UNITS + dx, y1 / UNITS + dy), (x2 / UNITS + dx, y2 / UNITS + dy), width=0.5)
    doc.subset_fonts()
    doc.save(output, garbage=4, deflate=True)
    print("images", sum(images for _, images in pages))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
