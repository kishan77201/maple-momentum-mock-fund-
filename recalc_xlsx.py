"""Fill in formula results in a workbook with LibreOffice (headless), so phone previewers show numbers.

openpyxl writes formulas without their results; Excel computes them on open, but
quick-look previews (and GitHub) show blanks. Used by the daily workflow for new
month-end statements. Usage: python recalc_xlsx.py file.xlsx [more.xlsx ...]
"""
import os
import shutil
import subprocess
import sys
import tempfile

for path in sys.argv[1:]:
    out = tempfile.mkdtemp()
    subprocess.run(["soffice", "--headless", "--calc", "--convert-to", "xlsx", "--outdir", out, path],
                   check=True, capture_output=True, timeout=180)
    shutil.move(os.path.join(out, os.path.basename(path)), path)
    print("recalculated", path)
