"""Chuyển thử các file mẫu tự tạo qua API."""
import io
import json
import struct
import sys
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import app  # noqa: E402

client = TestClient(app, base_url="http://localhost")
W, H = 320, 200


def toc():
    entries = [("第一章 绪论", 1, 1), ("1.1 背景", 2, 2), ("第二章", 2, 1)]
    return struct.pack("<i", len(entries)) + b"".join(
        struct.pack("<256s24s12s12si", title.encode("gb18030"), b"", str(page).encode(), b"", level)
        for title, page, level in entries
    )


def caj_file():
    """CAJ nhúng PDF thiếu node Pages gốc, như file thật."""
    objs = {3: b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
            8: b"<</Type /Pages\r/Parent 2 0 R\r/Kids [5 0 R 7 0 R]\r/Count 2\r>>"}
    for i in (1, 2):
        content = b"BT /F1 24 Tf 72 700 Td (CAJ page %d) Tj ET" % i + b" " * 5000
        objs[2 + 2 * i] = b"<</Length %d>>\rstream\r\n" % len(content) + content + b"\r\nendstream"
        objs[3 + 2 * i] = (b"<</Type /Page\r/Parent 8 0 R\r/MediaBox[0 0 595 842]"
                           b"/Resources<</Font<</F1 3 0 R>>>>/Contents %d 0 R>>" % (2 + 2 * i))
    body = b"\r" + b"".join(b"%d 0 obj\r%s\rendobj\r" % item for item in objs.items())
    head = bytearray(0x110) + toc()
    head[:4] = b"CAJ\0"
    struct.pack_into("<ii", head, 0x10, 2, len(head))
    return bytes(head) + struct.pack("<i", len(head) + 4) + body


def kdh_file(text):
    doc = pymupdf.open()
    page = doc.new_page()
    if text:
        page.insert_text((72, 72), text, fontname="china-s")
    else:
        image = io.BytesIO()
        Image.new("RGB", (W, H), "navy").save(image, "PNG")
        page.insert_image(page.rect, stream=image.getvalue())
    key = b"FZHMEI"
    return b"KDH " + bytes(250) + bytes(c ^ key[i % 6] for i, c in enumerate(doc.tobytes()))


def hn_image_file():
    """HN hai trang quét: một JPEG, một JBIG2 có ô đen ở góc trên trái."""
    jpeg = io.BytesIO()
    Image.new("RGB", (W, H), "orange").save(jpeg, "JPEG", quality=90)

    page = Image.new("1", (W, H), 0)
    page.paste(1, (20, 10, 120, 60))
    tiff = io.BytesIO()
    page.save(tiff, "TIFF", compression="group4")
    tags = Image.open(tiff).tag_v2
    (offset,), (size,) = tags[273], tags[279]
    g4 = tiff.getvalue()[offset:offset + size]

    def segment(number, kind, data):
        return struct.pack(">IBBBI", number, kind, 0, 1, len(data)) + data

    jbig2 = (struct.pack("<IIIHH", 40, W, H, 1, 1) + bytes(32)
             + segment(0, 48, struct.pack(">IIIIBH", W, H, 0, 0, 0, 0))
             + segment(1, 38, struct.pack(">IIIIB", W, H, 0, 0, 0) + b"\x01" + g4))

    images = [(1, jpeg.getvalue()), (3, jbig2)]
    head = bytearray(0x158)
    head[:6] = b"HN\0\0\x90\x01"
    struct.pack_into("<i", head, 0x90, len(images))
    head = bytes(head) + toc()
    text = struct.pack("<HHHHHHIIII", 0x800A, 0, 0, 0, W, H, 0, 0, 0, 0) + bytes(8)
    position, table, data = len(head) + 20 * len(images), b"", b""
    for number, (kind, image) in enumerate(images, 1):
        table += struct.pack("<iihhii", position, len(text), 1, number, 0, 0)
        block = text + struct.pack("<iii", kind, position + len(text) + 12, len(image)) + image
        data += block
        position += len(block)
    return head + table + data


def c8_text_file(text="教育学中国化"):
    """C8 lưu trang dưới dạng chữ kèm tọa độ."""
    words = [0x8001, 4918, 0x8002, 0x10A5]
    for i, char in enumerate(text):
        words += [4756 + 108 * i, int.from_bytes(char.encode("gb18030"), "big"), 0x80CC, 0x0204, 1, i]
    body = struct.pack(f"<{len(words)}H", *words)
    head = bytearray(0x50)
    head[0] = 0xC8
    struct.pack_into("<i", head, 0x08, 1)
    return bytes(head) + struct.pack("<iihhii", 0x50 + 20, len(body), 0, 1, 0, 0) + body


def convert(data, fmt="pdf"):
    return client.post("/api/convert", files={"file": ("mẫu.caj", data)}, data={"format": fmt})


def ok(data, fmt="pdf"):
    response = convert(data, fmt)
    assert response.status_code == 200, response.text
    return response.content, json.loads(response.headers["x-caj-info"])


def test_caj_keeps_text_and_outline():
    content, info = ok(caj_file())
    pdf = pymupdf.open(stream=content)
    assert info["type"] == "CAJ" and info["pages"] == len(pdf) == 2
    assert "CAJ page 2" in pdf[1].get_text()
    assert [entry[:2] for entry in pdf.get_toc()] == [[1, "第一章 绪论"], [2, "1.1 背景"], [1, "第二章"]]


@pytest.mark.parametrize("fmt", ["docx", "txt"])
def test_text_exports(fmt):
    content, _ = ok(kdh_file("中国学术期刊"), fmt)
    if fmt == "txt":
        assert "中国学术期刊" in content.decode()
    else:
        import docx
        assert "中国学术期刊" in "".join(p.text for p in docx.Document(io.BytesIO(content)).paragraphs)


def test_scanned_hn_decodes_images():
    content, info = ok(hn_image_file())
    pdf = pymupdf.open(stream=content)
    assert info["pages"] == 2 and info["searchable"] is False
    pixmap = pdf[1].get_pixmap()
    at = lambda x, y: pixmap.pixel(int(x / W * pixmap.width), int(y / H * pixmap.height))
    assert at(70, 35) == (0, 0, 0)
    assert at(70, 150) == (255, 255, 255)


@pytest.mark.parametrize("fmt", ["pdf", "docx", "txt"])
def test_text_only_c8(fmt):
    content, info = ok(c8_text_file(), fmt)
    assert info["searchable"] is True
    if fmt == "pdf":
        assert "教育学中国化" in pymupdf.open(stream=content)[0].get_text()


@pytest.mark.parametrize("data, fmt, message", [
    (b"", "pdf", "File rỗng"),
    (b"<html>login</html>", "pdf", "Không nhận ra"),
    (b"TEB\0" + bytes(99), "pdf", "TEB"),
    (kdh_file(""), "docx", "chỉ có ảnh trang"),
    (hn_image_file(), "txt", "chỉ có ảnh trang"),
    (c8_text_file()[:60], "pdf", ""),
    (b"\xc8" + bytes(200), "pdf", ""),
    (b"HN\0\0\x90\x01" + b"\xff" * 600, "pdf", ""),
])
def test_bad_files_are_rejected(data, fmt, message):
    response = convert(data, fmt)
    assert response.status_code == 422, response.text
    assert message in response.json()["detail"]


def test_jbig_library_loads(tmp_path):
    import ctypes
    from app import NATIVE
    assert ctypes.CDLL(str(NATIVE / "libjbigdec.so")).jbigDecode


def test_pages():
    assert "Chuyển file CAJ" in client.get("/").text
    assert client.get("/background.webp").headers["content-type"] == "image/webp"
    for icon in ("/favicon.png", "/favicon.ico", "/apple-touch-icon.png"):
        assert client.get(icon).headers["content-type"] == "image/png"
