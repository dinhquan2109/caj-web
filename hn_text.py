"""Dựng PDF từ file HN/C8 lưu trang dưới dạng chữ (không phải ảnh quét).

caj2pdf chỉ ghép ảnh trang nên bỏ qua loại này. Định dạng dưới đây được suy ra
từ file thật. Mỗi trang là dãy số 16 bit:
  8001 y            tọa độ dọc (mép trên) của các chữ tiếp theo
  8002 f            kiểu chữ: 5 bit phông, 5 bit cỡ cao, 5 bit cỡ rộng
  801d s            kiểu chữ Latin: 3 nghiêng, 4 đậm
  8006 k x1 y1 x2 y2  đường kẻ
  800a _ x y w h …  vị trí và cỡ một hình, cùng hệ tọa độ với chữ
  x mã              một chữ GBK tại tọa độ ngang x (x < 8000, mã >= 8140)
Dữ liệu hình nằm ngay sau phần chữ của trang, theo đúng thứ tự các lệnh 800a.

Chạy: python hn_text.py vào.caj ra.pdf (thư mục hiện tại có libjbig*.so)
In ra "missing N" là số hình không giải mã được, "unplaced N" là số hình không
rõ vị trí nên đặt ở trang riêng ngay sau. Mã thoát 3: mọi trang là ảnh quét.
"""
import io
import os
import struct
import sys
import zlib
from pathlib import Path

import pymupdf
from PIL import Image

UNITS = 10.3  # đơn vị tọa độ trên mỗi point
PAGE_W, PAGE_H = 595, 842  # A4
SIZES = {1: 6, 2: 7, 3: 8, 4: 9, 5: 10.5, 6: 12, 7: 14, 8: 16, 9: 18, 10: 21, 11: 24, 12: 28}
MAX_TEXT = 20_000_000
MAX_PIXELS = 150_000_000
DPI = 300  # độ phân giải ảnh trong file, theo caj2pdf
SCANNED = 3
OPENING, CLOSING = "“‘（《〈「『［｛〔【", "”’）》〉」』］｝〕】"
SPECIAL = {0xA3AE: ".", 0xAAB2: "-"}

# Phông chữ in có sẵn trên macOS; máy khác dùng phông kèm theo PyMuPDF.
SONGTI = Path("/System/Library/Fonts/Supplemental/Songti.ttc")
FONT_CACHE = Path(__file__).resolve().parent / "native"
sys.path.append(str(Path(__file__).resolve().parent / "vendor" / "caj2pdf"))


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
    """Trả về (nội dung chữ, danh sách (loại, dữ liệu) của hình) từng trang."""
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
        yield text, read_images(data, offset + size, images)


def read_images(data: bytes, at: int, count: int):
    images = []
    for _ in range(count):
        if at < 0 or at + 12 > len(data):
            images.append((None, b""))
            continue
        kind, start, size = struct.unpack_from("<iii", data, at)
        if start < at or size <= 0 or start + size > len(data):
            images.append((None, b""))
            at = len(data)
            continue
        images.append((kind, data[start:start + size]))
        at = start + size
    # Một số file lặp lại cả dãy N hình đúng N lần (xem find_redundant_images).
    n = round(count ** 0.5) if count > 0 else 0
    if n > 1 and n * n == count and images == images[:n] * n:
        images = images[:n]
    return images


def image_size(kind, data: bytes) -> tuple[int, int] | None:
    """Cỡ hình theo pixel, None nếu không đọc được."""
    try:
        if kind in (1, 2):
            size = Image.open(io.BytesIO(data)).size
        elif kind in (0, 3) and len(data) > 48:
            width, height, _, bits = struct.unpack_from("<IIHH", data, 4)
            size = (width, height) if bits == 1 else (0, 0)
        else:
            return None
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    return size if 0 < size[0] * size[1] <= MAX_PIXELS else None


def decode_image(kind: int, data: bytes) -> bytes:
    """Ảnh JPEG hoặc PNG đúng chiều."""
    out = io.BytesIO()
    if kind == 1:
        Image.open(io.BytesIO(data)).load()  # báo lỗi nếu hỏng
        return data
    if kind == 2:  # JPEG lưu lộn ngược
        Image.open(io.BytesIO(data)).transpose(Image.Transpose.FLIP_TOP_BOTTOM).save(out, "PNG")
        return out.getvalue()
    if kind == 0:
        from jbigdec import CImage
        image = CImage(data)
        raw = image.DecodeJbig()
    else:
        from ctypes import create_string_buffer
        from jbig2dec import CImage, decode_jbig2data_c
        image = CImage(data)
        raw = create_string_buffer(image.height * image.bytes_per_line)
        if decode_jbig2data_c(data[48:], len(data) - 48, raw, image.width, image.height,
                              image.bytes_per_line, (image.width + 7) >> 3):
            raise ValueError("JBIG2")
    # Bit 1 là đen, hàng dưới cùng lưu trước.
    Image.frombytes("1", (image.width, image.height), raw.raw, "raw", "1;I", image.bytes_per_line, -1).save(out, "PNG")
    return out.getvalue()


def place(figure, size) -> tuple:
    """Khung hình (x1, y1, x2, y2) theo đơn vị của file."""
    x, y, w, h = figure
    per_pixel = 72 / DPI * UNITS
    # Cỡ ghi trong file chỉ đáng tin khi cùng tỉ lệ với hình.
    if not (w and h and abs(w * size[1] / (h * size[0]) - 1) < 0.1):
        w, h = size[0] * per_pixel, size[1] * per_pixel
    return x, y, x + w, y + h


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
    chars, lines, figures = [], [], []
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
        elif word == 0x800A and i + 5 < len(words):
            figures.append(words[i + 2:i + 6])
            i += 12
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
    return chars, lines, figures


def points(size: int) -> float:
    return SIZES.get(size, 2.5 * size)


def is_scan(chars, figures, images) -> bool:
    """Trang là ảnh quét: hình phủ cả trang, chữ nếu có là lớp OCR."""
    if not images:
        return False
    if not any(c[5].strip() for c in chars):
        return True
    if figures and tuple(figures[0][:2]) != (0, 0):
        return False
    size = image_size(*images[0])  # hình nhỏ là hình minh họa, không phải trang quét
    return bool(size) and size[0] >= PAGE_W / 2 * DPI / 72 and size[1] >= PAGE_H / 2 * DPI / 72


class Writer:
    def __init__(self):
        self.regular, self.bold = load_font("Regular"), load_font("Bold")
        self.latin = {3: pymupdf.Font("tiit"), 4: pymupdf.Font("tibo")}
        self.latin_regular = pymupdf.Font("tiro")

    def write(self, page, chars, dx=0.0, dy=0.0, hidden=False) -> None:
        writer = pymupdf.TextWriter(page.rect)
        end, last_y, last = 0, None, ""  # mép phải, dòng và chữ vừa viết
        for x, y, font, size, style, char in chars:
            pt = points(size)
            if char.isascii():
                face = self.latin.get(style, self.latin_regular)
            else:
                face = self.bold if font in (1, 2) else self.regular  # 1, 2: phông tiêu đề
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
        writer.write_text(page, render_mode=3 if hidden else 0)


def main(source: str, output: str) -> None:
    pages = []
    for text, images in read_pages(Path(source).read_bytes()):
        chars, lines, figures = parse(text)
        pages.append((chars, lines, figures, images, is_scan(chars, figures, images)))
    visible = [c for chars, _, _, _, scan in pages if not scan for c in chars]
    if not any(c[5].strip() for c in visible):
        sys.exit(SCANNED if any(images for _, _, _, images, _ in pages) else "no text")

    left, top = min(c[0] for c in visible), min(c[1] for c in visible)
    right = max(c[0] + points(c[3]) * UNITS for c in visible)
    bottom = max(c[1] + points(c[3]) * UNITS for c in visible)
    slack = 72 * UNITS  # hình có thể lấn ra lề

    def inside(box) -> bool:
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        return left - slack < x < right + slack and top - slack < y < bottom + slack

    # Ghép từng hình với vị trí của nó. None: không rõ vị trí.
    layout = []
    for _, _, figures, images, scan in pages:
        placed = []
        for n, (kind, data) in enumerate(images):
            size = image_size(kind, data)
            box = place(figures[n], size) if size and n < len(figures) else None
            if not scan and box and not inside(box):
                box = None
            placed.append((kind, data, size, box))
        layout.append(placed)
    boxes = [box for (*_, scan), placed in zip(pages, layout) if not scan for *_, box in placed if box]

    # Căn khối chữ và hình của cả tài liệu vào giữa trang A4.
    left, top = min([left, *(b[0] for b in boxes)]), min([top, *(b[1] for b in boxes)])
    right, bottom = max([right, *(b[2] for b in boxes)]), max([bottom, *(b[3] for b in boxes)])
    width, height = (right - left) / UNITS, (bottom - top) / UNITS
    page_w, page_h = max(PAGE_W, width + 60), max(PAGE_H, height + 60)
    dx, dy = (page_w - width) / 2 - left / UNITS, (page_h - height) / 2 - top / UNITS

    doc, writer = pymupdf.open(), Writer()
    missing = unplaced = 0

    def image_page(size, stream):
        page = doc.new_page(width=size[0] * 72 / DPI, height=size[1] * 72 / DPI)
        page.insert_image(page.rect, stream=stream)
        return page

    for (chars, lines, _, _, scan), placed in zip(pages, layout):
        page = None if scan else doc.new_page(width=page_w, height=page_h)
        loose = []
        for kind, data, size, box in placed:
            try:
                if not size:
                    raise ValueError("size")
                stream = decode_image(kind, data)
            except (OSError, ValueError, SyntaxError, struct.error) as error:
                print("image", kind, repr(error), file=sys.stderr)
                missing += 1
                continue
            if scan and page is None:
                page = image_page(size, stream)
            elif box is None:
                loose.append((size, stream))
            else:
                ox, oy = (0, 0) if scan else (dx, dy)
                rect = pymupdf.Rect(*(v / UNITS for v in box)) + (ox, oy, ox, oy)
                page.insert_image(rect, stream=stream, keep_proportion=False)
        if page is None:  # ảnh quét hỏng: giữ chỗ để không lệch số trang
            page = doc.new_page(width=page_w, height=page_h)
        # Chữ viết sau hình để nền trắng của hình không che mất.
        if scan:
            writer.write(page, chars, hidden=True)
        else:
            writer.write(page, chars, dx, dy)
            for x1, y1, x2, y2 in lines:
                page.draw_line((x1 / UNITS + dx, y1 / UNITS + dy), (x2 / UNITS + dx, y2 / UNITS + dy), width=0.5)
        for size, stream in loose:
            image_page(size, stream)
            unplaced += not scan
    doc.subset_fonts()
    doc.save(output, garbage=4, deflate=True)
    print("missing", missing)
    print("unplaced", unplaced)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
