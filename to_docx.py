"""Chạy riêng trong tiến trình con: python to_docx.py vào.pdf ra.docx"""
import sys

from pdf2docx import Converter

converter = Converter(sys.argv[1])
converter.convert(sys.argv[2])
converter.close()
