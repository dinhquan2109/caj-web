# caj-web

Web chuyển file CAJ / NH / KDH (CNKI) sang PDF, Word hoặc Text.

- `app.py`: API và trang web (FastAPI)
- `hn_text.py`: dựng PDF từ file HN/C8 có trang lưu dưới dạng chữ, kèm hình đặt đúng vị trí, loại caj2pdf không hỗ trợ
- `vendor/caj2pdf`: [caj2pdf](https://github.com/caj2pdf/caj2pdf) bản `6c4bc32`, giữ nguyên mã gốc
- `prebuilt/`: thư viện giải mã ảnh JBIG/JBIG2 cho Linux, tạo bằng `build_linux.sh` với [jbig2dec](https://github.com/ArtifexSoftware/jbig2dec) 0.20

## Chạy trên Mac

Nhấp đúp `start.command`, web mở tại http://localhost:8765. Cần Homebrew và Python 3.

## Deploy lên Vercel

Import repo này vào Vercel. File tới 4 MB gửi thẳng lên máy chủ.

File từ 4 đến 60 MB đi qua Vercel Blob: tạo một kho Blob chế độ Private trong tab Storage và kết nối với dự án. Máy chủ dùng token OIDC Vercel gửi kèm mỗi yêu cầu cùng `BLOB_STORE_ID` (hoặc `BLOB_READ_WRITE_TOKEN` nếu có) để xin khoá ký ngắn hạn, rồi ký đường dẫn tải lên cho đúng một file (`/api/blob-upload`). Trình duyệt tải file thẳng vào kho. `/api/convert-blob` lấy file về, xoá khỏi kho ngay rồi mới chuyển; file nào sót lại tự xoá sau 1 ngày. Mỗi lần chuyển trên Vercel có tối đa khoảng 4,5 phút.

`static/blob-client.js` là bản đóng gói của `@vercel/blob/client` 2.9.0 (Apache-2.0), tạo bằng esbuild:

    npx esbuild entry.js --bundle --format=esm --platform=browser --minify --legal-comments=eof --target=es2020 --outfile=static/blob-client.js

với `entry.js` chứa `export { uploadPresigned } from '@vercel/blob/client';`.

## Kiểm thử

    pip install -r requirements.txt pytest httpx
    python -m pytest

## Giấy phép thành phần

PyMuPDF và jbig2dec dùng giấy phép AGPL. caj2pdf dùng GLWTPL, riêng `pdfwutils.py` là LGPL.
