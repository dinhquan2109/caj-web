"""Chạy: python to_text.py vào.pdf ra.txt"""
import sys
from pathlib import Path

import pymupdf

pages = [page.get_text() for page in pymupdf.open(sys.argv[1])]
Path(sys.argv[2]).write_text("\n".join(pages), "utf-8")
