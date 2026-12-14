"""Thay cho lệnh `mutool clean vào.pdf ra.pdf` mà caj2pdf gọi, dùng PyMuPDF."""
import sys

import pymupdf

_, _command, source, output = sys.argv
doc = pymupdf.open(source, filetype="pdf")
if not len(doc):
    sys.exit("no pages")
doc.save(output)
