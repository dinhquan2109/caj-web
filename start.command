#!/bin/bash
# Nhấp đúp để chạy. Lần đầu sẽ tự cài những gì còn thiếu.
set -e
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
PORT="${PORT:-8765}"
URL="http://localhost:$PORT"

# Đã chạy sẵn (ví dụ dịch vụ nền) thì chỉ mở trình duyệt.
if [ -z "$NO_OPEN" ] && curl -s -o /dev/null "$URL"; then open "$URL"; exit 0; fi

if ! brew --prefix --installed jbig2dec >/dev/null 2>&1; then brew install jbig2dec; fi

if ! .venv/bin/python -c "import fastapi, uvicorn, multipart, PyPDF2, imagesize, PIL, pdf2docx" 2>/dev/null; then
  python3 -m venv --clear .venv
  .venv/bin/python -m pip install -q -r requirements.txt
fi

# Thư viện giải mã ảnh cho file HN/C8
LIB=vendor/caj2pdf/lib
JB="$(brew --prefix jbig2dec)"
mkdir -p native
[ -f native/libjbigdec.so ] || c++ -O2 -w -fPIC -shared -o native/libjbigdec.so "$LIB/jbigdec.cc" "$LIB/JBigDecode.cc"
[ -f native/libjbig2codec.so ] || c++ -O2 -w -fPIC -shared -I"$JB/include" -o native/libjbig2codec.so "src/decode_jbig2.cc" -L"$JB/lib" -ljbig2dec

echo "CAJ → PDF đang chạy tại $URL  (Ctrl+C để dừng)"
[ -n "$NO_OPEN" ] || (sleep 1.5; open "$URL") &
exec .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port "$PORT" --log-level warning
