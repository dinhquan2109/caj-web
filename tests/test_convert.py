"""Chuyển thử các file mẫu tự tạo qua API."""
import base64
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


def jpeg_image(color, size=(W, H), top=None):
    image, out = Image.new("RGB", size, color), io.BytesIO()
    if top:
        image.paste(top, (0, 0, size[0], size[1] // 2))
    image.save(out, "JPEG", quality=95)
    return out.getvalue()


def jbig2_image():
    """Ô đen ở góc trên trái."""
    page = Image.new("1", (W, H), 0)
    page.paste(1, (20, 10, 120, 60))
    tiff = io.BytesIO()
    page.save(tiff, "TIFF", compression="group4")
    tags = Image.open(tiff).tag_v2
    (offset,), (size,) = tags[273], tags[279]
    g4 = tiff.getvalue()[offset:offset + size]

    def segment(number, kind, data):
        return struct.pack(">IBBBI", number, kind, 0, 1, len(data)) + data

    return (struct.pack("<IIIHH", 40, W, H, 1, 1) + bytes(32)
             + segment(0, 48, struct.pack(">IIIIBH", W, H, 0, 0, 0, 0))
             + segment(1, 38, struct.pack(">IIIIB", W, H, 0, 0, 0) + b"\x01" + g4))


def hn_image_file():
    """HN hai trang quét: một JPEG, một JBIG2."""
    images = [(1, jpeg_image("orange")), (3, jbig2_image())]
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


def text_words(text, x, y):
    words = [0x8001, y, 0x8002, 0x10A5]
    for i, char in enumerate(text):
        words += [x + 108 * i, int.from_bytes(char.encode("gb18030"), "big")]
    return words


def figure_words(x, y, size=(W, H)):
    return [0x800A, 0, x, y, *(round(n * 2.473) for n in size)] + [0] * 8


def c8_mixed_file(pages):
    """C8 vừa chữ vừa hình. pages: danh sách (các số 16 bit, [(loại, dữ liệu hình)])."""
    head = bytearray(0x50)
    head[0] = 0xC8
    struct.pack_into("<i", head, 0x08, len(pages))
    position, table, data = 0x50 + 20 * len(pages), b"", b""
    for number, (words, images) in enumerate(pages, 1):
        block = struct.pack(f"<{len(words)}H", *words)
        table += struct.pack("<iihhii", position, len(block), len(images), number, 0, 0)
        for kind, image in images:
            block += struct.pack("<iii", kind, position + len(block) + 12, len(image)) + image
        data += block
        position += len(block)
    return bytes(head) + table + data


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


def test_figures_are_placed_between_text():
    above, below = text_words("图片上方", 4756, 5000), text_words("图片下方", 4756, 9000)
    content, info = ok(c8_mixed_file([
        (above + figure_words(5000, 5400) + figure_words(5000, 6200) + figure_words(5000, 7000) + below,
         [(1, jpeg_image("blue", top="red")), (2, jpeg_image("red", top="blue")), (3, jbig2_image())]),
        (text_words("第二页", 4756, 5000), []),
    ]))
    page = pymupdf.open(stream=content)[0]
    assert (info["pages"], info["missing"], info["unplaced"]) == (2, 0, 0)
    boxes = [pymupdf.Rect(i["bbox"]) for i in sorted(page.get_image_info(), key=lambda i: i["bbox"][1])]
    first, last = page.search_for("图片上方")[0], page.search_for("图片下方")[0]
    assert len(boxes) == 3
    assert first.y1 < boxes[0].y0 and boxes[2].y1 < last.y0
    # Khoảng cách trong PDF đúng bằng khoảng cách trong file.
    assert boxes[1].y0 - boxes[0].y0 == pytest.approx(800 / 10.3, abs=0.1)
    assert boxes[0].width == pytest.approx(W * 72 / 300, abs=0.5)
    pixmap = page.get_pixmap(dpi=300)
    at = lambda box, x, y: pixmap.pixel(int((box.x0 + x * box.width) * 300 / 72), int((box.y0 + y * box.height) * 300 / 72))
    for box in boxes[:2]:  # hình loại 2 lưu lộn ngược phải được lật lại
        assert at(box, 0.5, 0.2)[0] > 200 and at(box, 0.5, 0.8)[2] > 200
    assert at(boxes[2], 0.2, 0.17) == (0, 0, 0) and at(boxes[2], 0.2, 0.75) == (255, 255, 255)


def test_every_page_with_figure_keeps_text():
    """Trước đây file mà trang nào cũng có hình bị coi là file quét."""
    page = (text_words("有图有字", 4756, 5000) + figure_words(5000, 5400), [(1, jpeg_image("red"))])
    data = c8_mixed_file([page, page])
    assert "有图有字" in pymupdf.open(stream=ok(data)[0])[1].get_text()
    import docx
    document = docx.Document(io.BytesIO(ok(data, "docx")[0]))
    assert "有图有字" in "".join(p.text for p in document.paragraphs) and len(document.inline_shapes) == 2


def test_scanned_page_inside_text_file():
    scan = jpeg_image("navy", (1300, 1800))
    content, info = ok(c8_mixed_file([
        (text_words("正文", 4756, 5000), []),
        (figure_words(0, 0, (1300, 1800)) + text_words("扫描文字", 900, 900), [(1, scan)]),
    ]))
    page = pymupdf.open(stream=content)[1]
    assert info["pages"] == 2 and page.rect.width == pytest.approx(1300 * 72 / 300)
    assert "扫描文字" in page.get_text()
    assert len(page.get_pixmap().color_topusage()) == 2 and page.get_pixmap().color_topusage()[0] > 0.99


def test_wide_figure_beside_short_text():
    page = (text_words("短", 4756, 5000) + figure_words(4800, 5400, (1500, 600)), [(1, jpeg_image("red", (1500, 600)))])
    content, info = ok(c8_mixed_file([page]))
    page = pymupdf.open(stream=content)[0]
    assert (info["pages"], info["unplaced"]) == (1, 0)
    assert pymupdf.Rect(page.get_image_info()[0]["bbox"]) in page.rect


def test_unknown_position_and_broken_figures_are_reported():
    text = text_words("正文", 4756, 5000)
    content, info = ok(c8_mixed_file([(text + figure_words(5000, 5400), [(1, b"broken"), (1, jpeg_image("red"))])]))
    assert (info["pages"], info["missing"], info["unplaced"]) == (2, 1, 1)
    assert "正文" in pymupdf.open(stream=content)[0].get_text()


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


STORE = "abcStore123"
OIDC = {"x-vercel-oidc-token": "oidc-abc"}
UPLOAD = "uploads/0b6f2a0e-5c1d-4e2a-9f3b-1234567890ab.caj"
PRESIGN = {"type": "blob.generate-presigned-url", "payload": {"pathname": UPLOAD, "multipart": False}}


@pytest.fixture
def fake_blob(monkeypatch):
    """Kho Blob giả nối kiểu OIDC: lưu file trong bộ nhớ, ghi lại các lệnh."""
    import urllib.error
    import app as app_module

    store, deleted, signed = {}, [], []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    def open_(request, timeout):
        assert request.get_header("Authorization") == "Bearer oidc-abc"
        assert request.get_header("X-vercel-blob-store-id") == STORE
        url = request.full_url
        if url == "https://vercel.com/api/blob/signed-token":
            body = json.loads(request.data)
            signed.append(body)
            return Response(json.dumps({"clientSigningToken": "secret", "delegationToken": "payload.sig"}).encode())
        if url == "https://vercel.com/api/blob/delete":
            for pathname in json.loads(request.data)["urls"]:
                deleted.append(pathname)
                store.pop(pathname, None)
            return Response(b"{}")
        prefix = f"https://{STORE.lower()}.private.blob.vercel-storage.com/"
        assert url.startswith(prefix) and request.data is None
        if url[len(prefix):] not in store:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO())
        return Response(store[url[len(prefix):]])

    monkeypatch.delenv("BLOB_READ_WRITE_TOKEN", raising=False)
    monkeypatch.setenv("BLOB_STORE_ID", "store_" + STORE)
    monkeypatch.setattr(app_module._blob_http, "open", open_)
    return store, deleted, signed


def test_presigned_upload_url(fake_blob):
    import hashlib
    import hmac
    import time
    _, _, signed = fake_blob
    response = client.post("/api/blob-upload", json=PRESIGN, headers=OIDC)
    assert response.status_code == 200, response.text
    payload = response.json()["presignedUrlPayload"]
    assert signed[0]["pathname"] == UPLOAD and signed[0]["operations"] == ["put"]
    assert signed[0]["maximumSizeInBytes"] == 60_000_000 and time.time() * 1000 < signed[0]["validUntil"]
    assert payload["delegationToken"] == "payload.sig" and payload["params"]["vercel-blob-ttl-days"] == "1"
    canonical = "\n".join(sorted(["operation=put", f"pathname={UPLOAD}", "vercel-blob-add-random-suffix=false",
                                   "vercel-blob-allow-overwrite=false", "vercel-blob-ttl-days=1"]))
    expected = base64.urlsafe_b64encode(hmac.new(b"secret", canonical.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    assert payload["signature"] == expected


@pytest.mark.parametrize("body", [
    {"type": "blob.generate-presigned-url", "payload": {"pathname": "uploads/../secret.caj"}},
    {"type": "blob.generate-presigned-url", "payload": {"pathname": "other/" + UPLOAD[8:]}},
    {"type": "blob.generate-client-token", "payload": {"pathname": UPLOAD}},
])
def test_presign_rejects_other_requests(fake_blob, body):
    assert client.post("/api/blob-upload", json=body, headers=OIDC).status_code == 400
    assert not fake_blob[2]


@pytest.mark.parametrize("env, headers", [({}, OIDC), ({"BLOB_STORE_ID": "store_x"}, {})])
def test_blob_disabled_without_credentials(monkeypatch, env, headers):
    for name in ("BLOB_READ_WRITE_TOKEN", "BLOB_STORE_ID", "VERCEL_OIDC_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    response = client.post("/api/blob-upload", json=PRESIGN, headers=headers)
    assert response.status_code == 503 and "Vercel Blob" in response.json()["detail"]


def test_read_write_token_is_used_when_present(monkeypatch):
    import app as app_module
    from starlette.requests import Request
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_rwStore9_secret")
    store, headers = app_module.blob_auth(Request({"type": "http", "headers": []}))
    assert store == "rwStore9" and headers["authorization"] == "Bearer vercel_blob_rw_rwStore9_secret"
    assert "x-vercel-blob-store-id" not in headers


def test_convert_from_blob_deletes_upload(fake_blob):
    store, deleted, _ = fake_blob
    store[UPLOAD] = c8_text_file()
    response = client.post("/api/convert-blob", data={"pathname": UPLOAD, "format": "pdf"}, headers=OIDC)
    assert response.status_code == 200, response.text
    assert "教育学中国化" in pymupdf.open(stream=response.content)[0].get_text()
    assert deleted == [UPLOAD] and not store


def test_convert_from_blob_errors(fake_blob, monkeypatch):
    store, deleted, _ = fake_blob
    assert client.post("/api/convert-blob", data={"pathname": UPLOAD}, headers=OIDC).status_code == 404
    assert client.post("/api/convert-blob", data={"pathname": "uploads/x.caj"}, headers=OIDC).status_code == 400
    import app as app_module
    monkeypatch.setattr(app_module, "MAX_BLOB", 100)
    store[UPLOAD] = c8_text_file()
    assert client.post("/api/convert-blob", data={"pathname": UPLOAD}, headers=OIDC).status_code == 413
    assert deleted[-1] == UPLOAD and not store  # file quá lớn vẫn bị xoá khỏi kho


def test_overall_time_limit(monkeypatch):
    import app as app_module
    monkeypatch.setattr(app_module, "TIME_LIMIT", 3)
    response = convert(c8_text_file())
    assert response.status_code == 504 and "Mac" in response.json()["detail"]


def test_blob_client_script():
    response = client.get("/blob-client.js")
    assert response.headers["content-type"].startswith("text/javascript") and "as uploadPresigned}" in response.text
