"""Web chuyển CAJ sang PDF, Word hoặc Text, bọc quanh vendor/caj2pdf."""
import json
import os
import platform
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from PyPDF2 import PdfReader
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

import hn_text

ROOT = Path(__file__).resolve().parent
CAJ2PDF = ROOT / "vendor" / "caj2pdf" / "caj2pdf"
ON_VERCEL = "VERCEL" in os.environ
# Thư viện giải mã ảnh: Linux dùng bản biên dịch sẵn, macOS do start.command tạo.
NATIVE = ROOT / "prebuilt" / f"linux-{platform.machine()}" if sys.platform == "linux" else ROOT / "native"
TIMEOUT = 130 if ON_VERCEL else 600  # giây, cho mỗi bước; Vercel giới hạn tổng 300
MEDIA_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain; charset=utf-8",
}
IMAGE_ONLY = "File này chỉ có ảnh trang, không có chữ để xuất Word hay Text. Bạn vẫn có thể chuyển sang PDF."

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
if not ON_VERCEL:  # bản local chỉ nhận truy cập từ chính máy này
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


def detect_type(path: Path) -> str | None:
    """Cùng quy tắc nhận diện như CAJParser.__init__."""
    with open(path, "rb") as f:
        head = f.read(4)
    if head[:1] == b"\xc8":
        return "C8"
    if head[:2] == b"HN":
        return "HN"
    return {b"CAJ": "CAJ", b"%PDF": "PDF", b"KDH ": "KDH", b"TEB": "TEB"}.get(
        head.replace(b"\x00", b"")
    )


def explain(log: str) -> str:
    if "pure-text HN" in log:
        return "File HN này lưu trang dưới dạng chữ theo kiểu chưa đọc được."
    if "Unknown file type" in log:
        return "Không nhận ra định dạng file này."
    lines = [line for line in log.strip().splitlines() if line.strip()]
    return "caj2pdf không chuyển được file này." + (f" Chi tiết: {lines[-1][:300]}" if lines else "")


def run(args: list, cwd: Path) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [str(a) for a in args],
            cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace", timeout=TIMEOUT,
            # Chỉ truyền biến cần thiết, không lộ khóa cấu hình cho phần đọc file lạ.
            env={
                **{k: os.environ[k] for k in ("HOME", "LANG", "TMPDIR", "LD_LIBRARY_PATH") if k in os.environ},
                "PATH": f"{cwd}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
                "PYTHONIOENCODING": "utf-8",
            },
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(504, f"File quá nặng, chuyển {TIMEOUT} giây chưa xong nên đã dừng.")


def export(job: Path, pdf: Path, fmt: str) -> tuple[Path, int]:
    """Xuất PDF sang Word/Text. Trả về file kết quả và số trang bị bỏ qua."""
    txt = job / "output.txt"
    result = run([sys.executable, ROOT / "to_text.py", pdf, txt], job)
    if result.returncode != 0 or not txt.exists():
        print(f"[to_text] mã thoát {result.returncode}\n{result.stdout}", file=sys.stderr)
        raise HTTPException(422, "Không đọc được chữ trong file này.")
    if not txt.read_text("utf-8", errors="replace").strip():
        raise HTTPException(422, IMAGE_ONLY)
    if fmt == "txt":
        return txt, 0

    docx = job / "output.docx"
    result = run([sys.executable, ROOT / "to_docx.py", pdf, docx], job)
    if result.returncode != 0 or not docx.exists():
        print(f"[pdf2docx] mã thoát {result.returncode}\n{result.stdout}", file=sys.stderr)
        raise HTTPException(422, "Không xuất được Word từ file này. Hãy thử Text hoặc PDF.")
    # pdf2docx bỏ qua trang lỗi mà không dừng, nên đếm để báo lại.
    skipped = set(re.findall(r"Ignore page (\d+)", result.stdout))
    return docx, len(skipped)


def has_text_pages(source: Path) -> bool:
    """File HN/C8 có trang lưu dưới dạng chữ, loại caj2pdf bỏ qua."""
    try:
        return any(not images for _, images in hn_text.read_pages(source.read_bytes()))
    except (struct.error, zlib.error):
        return False


def convert(job: Path, source: Path, fmt: str) -> tuple[Path, dict]:
    """Trả về PDF và thông tin để hiện cho người dùng."""
    kind = detect_type(source)
    if kind is None:
        raise HTTPException(422, "Không nhận ra định dạng file này. Có thể file tải về bị lỗi.")
    if kind == "TEB":
        raise HTTPException(422, "caj2pdf chưa hỗ trợ định dạng TEB.")
    output = job / "output.pdf"
    if kind in ("HN", "C8"):
        if has_text_pages(source):
            result = run([sys.executable, ROOT / "hn_text.py", source, output], job)
            if result.returncode == 0 and output.exists():
                missing = int(re.search(r"^images (\d+)", result.stdout, re.M)[1])
                return output, {"type": kind, "pages": len(PdfReader(str(output)).pages),
                                "missing": missing, "searchable": True}
            print(f"[hn_text] mã thoát {result.returncode}\n{result.stdout}", file=sys.stderr)
        elif fmt != "pdf":  # trang là ảnh quét
            raise HTTPException(422, IMAGE_ONLY)

    # caj2pdf ghi file tạm tên cố định và nạp ./lib*.so theo thư mục hiện tại,
    # nên mỗi lần chuyển chạy trong một thư mục riêng có link tới thư viện.
    for lib in NATIVE.glob("*.so"):
        (job / lib.name).symlink_to(lib)
    mutool = job / "mutool"  # caj2pdf gọi lệnh này để sửa PDF
    mutool.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(ROOT / "mutool_clean.py"))} "$@"\n')
    mutool.chmod(0o755)

    result = run([sys.executable, CAJ2PDF, "convert", source, "-o", output], job)
    if result.returncode != 0 or not output.exists():
        print(f"[caj2pdf] mã thoát {result.returncode}\n{result.stdout}", file=sys.stderr)
        raise HTTPException(422, explain(result.stdout))
    try:
        pages = len(PdfReader(str(output)).pages)
    except Exception:
        pages = 0
    if pages == 0:
        raise HTTPException(422, "PDF tạo ra bị hỏng hoặc không có trang nào.")
    return output, {"type": kind, "pages": pages, "searchable": kind not in ("HN", "C8")}


@app.post("/api/convert")
def api_convert(file: UploadFile, format: str = Form("pdf")):
    if format not in MEDIA_TYPES:
        raise HTTPException(400, "Định dạng xuất không hợp lệ.")
    job = Path(tempfile.mkdtemp(prefix="cajweb-"))
    try:
        source = job / "input.caj"
        with open(source, "wb") as f:
            shutil.copyfileobj(file.file, f)
        if source.stat().st_size == 0:
            raise HTTPException(422, "File rỗng.")
        output, info = convert(job, source, format)
        if format != "pdf":
            output, info["skipped"] = export(job, output, format)
            info["searchable"] = True
    except BaseException:
        shutil.rmtree(job, ignore_errors=True)
        raise
    # Không gửi Content-Length: Vercel chỉ cho kết quả lớn hơn 4,5 MB khi truyền dần.
    return StreamingResponse(
        stream(output), media_type=MEDIA_TYPES[format],
        headers={"X-Caj-Info": json.dumps(info), "Cache-Control": "no-store"},
        background=BackgroundTask(shutil.rmtree, job, ignore_errors=True),
    )


def stream(path: Path):
    with open(path, "rb") as f:
        while chunk := f.read(256 * 1024):
            yield chunk


@app.get("/background.webp")
def background():
    return FileResponse(ROOT / "static" / "background.webp", media_type="image/webp")


@app.get("/favicon.png")
@app.get("/favicon.ico")
def favicon():
    return FileResponse(ROOT / "static" / "favicon.png", media_type="image/png")


@app.get("/apple-touch-icon.png")
def touch_icon():
    return FileResponse(ROOT / "static" / "apple-touch-icon.png", media_type="image/png")


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")
