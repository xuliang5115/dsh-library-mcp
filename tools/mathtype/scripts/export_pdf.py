# -*- coding: utf-8 -*-
"""Export a docx to PDF through Word (needed for a faithful MathType preview)."""
import sys

import pythoncom
import win32com.client as W

docx, pdf = sys.argv[1], sys.argv[2]
pythoncom.CoInitialize()
app = W.DispatchEx("Word.Application")
app.Visible = False
app.DisplayAlerts = 0
try:
    doc = app.Documents.Open(docx)
    doc.ExportAsFixedFormat(pdf, 17)  # 17 = wdExportFormatPDF
    print("pages:", doc.ComputeStatistics(2))
    doc.Close(0)
finally:
    app.Quit()
    pythoncom.CoUninitialize()
print("pdf:", pdf)
