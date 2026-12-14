# caj-web

Web chuyển file CAJ / NH / KDH (CNKI) sang PDF, Word hoặc Text.

- `app.py`: API và trang web (FastAPI)
- `hn_text.py`: dựng PDF từ file HN/C8 có trang lưu dưới dạng chữ, kèm hình đặt đúng vị trí, loại caj2pdf không hỗ trợ
- `vendor/caj2pdf`: [caj2pdf](https://github.com/caj2pdf/caj2pdf) bản `6c4bc32`, giữ nguyên mã gốc
- `prebuilt/`: thư viện giải mã ảnh JBIG/JBIG2 cho Linux, tạo bằng `build_linux.sh` với [jbig2dec](https://github.com/ArtifexSoftware/jbig2dec) 0.20

## Chạy trên Mac

Nhấp đúp `start.command`, web mở tại http://localhost:8765. Cần Homebrew và Python 3.

## Deploy lên Vercel

Import repo này vào Vercel, không cần cấu hình thêm. Bản online chỉ nhận file tới 4 MB.

## Kiểm thử

    pip install -r requirements.txt pytest httpx
    python -m pytest

## Giấy phép thành phần

PyMuPDF và jbig2dec dùng giấy phép AGPL. caj2pdf dùng GLWTPL, riêng `pdfwutils.py` là LGPL.
