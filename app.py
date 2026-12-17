"""Web chuyển CAJ sang PDF, Word hoặc Text, bọc quanh vendor/caj2pdf."""
import base64
import contextvars
import hashlib
import hmac
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from fastapi import Body, FastAPI, Form, HTTPException, Request, UploadFile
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
# Vercel dừng hàm sau 300 giây, kể cả lúc gửi kết quả, nên chừa lại 30 giây.
TIME_LIMIT = 270 if ON_VERCEL else 1800  # giây cho cả lần chuyển
DEADLINE = contextvars.ContextVar("deadline", default=float("inf"))
# File lớn hơn 4,5 MB không gửi thẳng lên Vercel được, nên trình duyệt tải vào
# kho Vercel Blob (chế độ riêng tư), máy chủ lấy về chuyển rồi xoá ngay.
MAX_BLOB = 60_000_000
BLOB_PATH = re.compile(r"uploads/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.caj")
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
    left = DEADLINE.get() - time.monotonic()
    if left < 5:
        raise HTTPException(504, "File quá nặng, chuyển mãi chưa xong nên đã dừng. Hãy thử PDF, hoặc dùng bản chạy trên Mac.")
    try:
        return subprocess.run(
            [str(a) for a in args],
            cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace", timeout=min(left, TIME_LIMIT),
            # Chỉ truyền biến cần thiết, không lộ khóa cấu hình cho phần đọc file lạ.
            env={
                **{k: os.environ[k] for k in ("HOME", "LANG", "TMPDIR", "LD_LIBRARY_PATH") if k in os.environ},
                "PATH": f"{cwd}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
                "PYTHONIOENCODING": "utf-8",
            },
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "File quá nặng, chuyển mãi chưa xong nên đã dừng. Hãy thử PDF, hoặc dùng bản chạy trên Mac.")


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


def convert(job: Path, source: Path, fmt: str) -> tuple[Path, dict]:
    """Trả về PDF và thông tin để hiện cho người dùng."""
    kind = detect_type(source)
    if kind is None:
        raise HTTPException(422, "Không nhận ra định dạng file này. Có thể file tải về bị lỗi.")
    if kind == "TEB":
        raise HTTPException(422, "caj2pdf chưa hỗ trợ định dạng TEB.")
    output = job / "output.pdf"
    # caj2pdf ghi file tạm tên cố định và nạp ./lib*.so theo thư mục hiện tại,
    # nên mỗi lần chuyển chạy trong một thư mục riêng có link tới thư viện.
    for lib in NATIVE.glob("*.so"):
        (job / lib.name).symlink_to(lib)
    if kind in ("HN", "C8"):  # trang có chữ, kèm hình hoặc không
        result = run([sys.executable, ROOT / "hn_text.py", source, output], job)
        if result.returncode == 0 and output.exists():
            counts = {name: int(re.search(rf"^{name} (\d+)", result.stdout, re.M)[1]) for name in ("missing", "unplaced")}
            return output, {"type": kind, "pages": len(PdfReader(str(output)).pages), **counts, "searchable": True}
        print(f"[hn_text] mã thoát {result.returncode}\n{result.stdout}", file=sys.stderr)
        output.unlink(missing_ok=True)
        if result.returncode == hn_text.SCANNED and fmt != "pdf":
            raise HTTPException(422, IMAGE_ONLY)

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
    check_format(format)
    job = Path(tempfile.mkdtemp(prefix="cajweb-"))
    try:
        source = job / "input.caj"
        with open(source, "wb") as f:
            shutil.copyfileobj(file.file, f)
    except BaseException:
        shutil.rmtree(job, ignore_errors=True)
        raise
    return respond(job, source, format)


@app.post("/api/blob-upload")
def blob_upload(request: Request, body: dict = Body(...)):
    """Ký đường dẫn tải lên cho uploadPresigned của @vercel/blob/client 2.9."""
    auth = blob_auth(request)
    payload = body.get("payload") or {}
    pathname = payload.get("pathname")
    if body.get("type") != "blob.generate-presigned-url" or not isinstance(pathname, str) or not BLOB_PATH.fullmatch(pathname):
        raise HTTPException(400, "Yêu cầu tải lên không hợp lệ.")
    token = blob_api("/signed-token", auth, {
        "pathname": pathname, "operations": ["put"], "maximumSizeInBytes": MAX_BLOB,
        "validUntil": int(time.time() * 1000) + 10 * 60 * 1000,
    })
    return {"type": body["type"], "presignedUrlPayload": presign_put(token, pathname)}


@app.post("/api/convert-blob")
def api_convert_blob(request: Request, pathname: str = Form(...), format: str = Form("pdf")):
    check_format(format)
    auth = blob_auth(request)
    if not BLOB_PATH.fullmatch(pathname):
        raise HTTPException(400, "Đường dẫn file không hợp lệ.")
    job = Path(tempfile.mkdtemp(prefix="cajweb-"))
    source = job / "input.caj"
    try:
        try:
            blob_download(pathname, source, auth)
        finally:
            try:
                blob_delete(pathname, auth)
            except OSError as error:  # vẫn tự xoá sau 1 ngày
                print(f"[blob] không xoá được {pathname}: {error!r}", file=sys.stderr)
    except BaseException:
        shutil.rmtree(job, ignore_errors=True)
        raise
    return respond(job, source, format)


def check_format(format: str) -> None:
    if format not in MEDIA_TYPES:
        raise HTTPException(400, "Định dạng xuất không hợp lệ.")


def blob_auth(request: Request) -> tuple[str, dict]:
    """Mã kho và header để gọi API Vercel Blob.

    Dùng khoá ghi BLOB_READ_WRITE_TOKEN nếu có. Không thì dùng OIDC: khi kho nối
    với dự án, Vercel đặt BLOB_STORE_ID và gửi token OIDC kèm mỗi yêu cầu.
    """
    headers = {"x-api-version": "12"}
    token = os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip()
    if token.startswith("vercel_blob_rw_"):
        store = token.split("_")[3]
    else:
        token = request.headers.get("x-vercel-oidc-token") or os.environ.get("VERCEL_OIDC_TOKEN", "")
        store = os.environ.get("BLOB_STORE_ID", "").strip().removeprefix("store_")
        if not token or not store:
            raise HTTPException(503, "Bản online chưa bật kho lưu file lớn (Vercel Blob).")
        headers["x-vercel-blob-store-id"] = store  # token OIDC không chứa mã kho
    headers["authorization"] = f"Bearer {token}"
    return store, headers


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # không gửi khoá sang địa chỉ khác


_blob_http = urllib.request.build_opener(_NoRedirect)
BLOB_API = "https://vercel.com/api/blob"
BLOB_ERROR = "Kho lưu tạm đang lỗi, hãy thử lại sau ít phút."


def blob_api(path: str, auth: tuple[str, dict], body: dict) -> dict:
    request = urllib.request.Request(f"{BLOB_API}{path}", data=json.dumps(body).encode(),
                                     headers={**auth[1], "content-type": "application/json"})
    try:
        with _blob_http.open(request, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        print(f"[blob] {path} lỗi {error.code}: {error.read()[:300]!r}", file=sys.stderr)
        raise HTTPException(502, BLOB_ERROR)
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        print(f"[blob] {path} lỗi: {error!r}", file=sys.stderr)
        raise HTTPException(502, BLOB_ERROR)


def presign_put(token: dict, pathname: str) -> dict:
    """Giống presign(token, {operation: "put", ...}) trong @vercel/blob 2.9."""
    signing, delegation = token.get("clientSigningToken"), token.get("delegationToken")
    if not isinstance(signing, str) or not isinstance(delegation, str):
        print(f"[blob] signed-token thiếu trường, có: {sorted(token)}", file=sys.stderr)
        raise HTTPException(502, BLOB_ERROR)
    params = {
        "vercel-blob-add-random-suffix": "false",
        "vercel-blob-allow-overwrite": "false",
        "vercel-blob-ttl-days": "1",  # phòng khi tải lên xong mà không gọi chuyển
    }
    lines = ["operation=put", f"pathname={pathname}", *(f"{k}={v}" for k, v in params.items())]
    canonical = "\n".join(sorted(lines, key=str.encode))
    digest = hmac.new(signing.encode(), canonical.encode(), hashlib.sha256).digest()
    signature = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return {"delegationToken": delegation, "signature": signature, "params": params}


def blob_download(pathname: str, target: Path, auth: tuple[str, dict]) -> None:
    url = f"https://{auth[0].lower()}.private.blob.vercel-storage.com/{urllib.parse.quote(pathname)}"
    try:
        with _blob_http.open(urllib.request.Request(url, headers=auth[1]), timeout=60) as response, open(target, "wb") as f:
            while chunk := response.read(1 << 20):
                f.write(chunk)
                if f.tell() > MAX_BLOB:
                    raise HTTPException(413, "File quá lớn.")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise HTTPException(404, "File tải lên đã hết hạn, hãy chọn lại file.")
        print(f"[blob] tải về lỗi {error.code}: {error.read()[:300]!r}", file=sys.stderr)
        raise HTTPException(502, "Không lấy được file từ kho lưu tạm, hãy thử lại.")
    except (urllib.error.URLError, TimeoutError) as error:
        print(f"[blob] tải về lỗi: {error!r}", file=sys.stderr)
        raise HTTPException(502, "Không lấy được file từ kho lưu tạm, hãy thử lại.")


def blob_delete(pathname: str, auth: tuple[str, dict]) -> None:
    request = urllib.request.Request(f"{BLOB_API}/delete", data=json.dumps({"urls": [pathname]}).encode(),
                                     headers={**auth[1], "content-type": "application/json"})
    with _blob_http.open(request, timeout=30):
        pass


def respond(job: Path, source: Path, format: str) -> StreamingResponse:
    DEADLINE.set(time.monotonic() + TIME_LIMIT)
    try:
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


@app.get("/api/health")
def health():
    """Dung lượng ổ tạm còn trống, để biết file lớn cỡ nào chuyển được."""
    usage = shutil.disk_usage(tempfile.gettempdir())
    return {"tmp_free_mb": usage.free // 2**20, "tmp_total_mb": usage.total // 2**20}


@app.get("/background.webp")
def background():
    return FileResponse(ROOT / "static" / "background.webp", media_type="image/webp")


@app.get("/blob-client.js")
def blob_client():
    return FileResponse(ROOT / "static" / "blob-client.js", media_type="text/javascript")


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
