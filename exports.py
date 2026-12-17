"""Render a verified draft, then inspect the actual exported files."""
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

import psutil
import win32process


def export_report(binary, markdown, target, expected):
    html = target.suffix == ".html"
    fmt = "html5" if html else "docx"
    formats = subprocess.run([binary, "--list-output-formats"], timeout=5, check=True,
                             capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if fmt not in formats.stdout.decode().split():
        raise ValueError("Unsupported export format")
    subprocess.run([binary, "--sandbox", "-f", "markdown+pipe_tables-smart", "-t", fmt, "--standalone",
                    "--metadata", "pagetitle="+expected[0], "-o", target], input=markdown.encode("utf8"),
                   capture_output=True, check=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    check_document(target, expected)


def check_document(target, expected):
    if target.suffix == ".html":
        body = target.read_text("utf8").split("<body>")[1].split("</body>")[0]
        root = ET.fromstring("<body>" + body + "</body>")
        fields = ["".join(e.itertext()) for e in root.iter() if e.tag in ("h1", "th", "td", "p")]
    else:
        with ZipFile(target) as doc:
            root = ET.fromstring(doc.read("word/document.xml"))
        fields = ["".join(t.text or "" for t in p.iterfind(".//{*}t")) for p in root.iterfind(".//{*}p")]
    if [s for s in fields if s] != expected:
        raise ValueError("Exported document differs from checked records")


def format_document(document):
    if document.Tables.Count != 1:
        raise ValueError("Expected one editable table")
    table = document.Tables.Item(1)
    table.AutoFitBehavior(2)
    table.TopPadding = table.BottomPadding = 5
    table.LeftPadding = table.RightPadding = 5
    table.Range.Font.Size = 10
    table.Range.ParagraphFormat.SpaceAfter = 0
    table.Range.ParagraphFormat.SpaceBefore = 0
    header = table.Rows.Item(1)
    header.Cells.Shading.BackgroundPatternColor = 0xEBDAC8
    header.Range.Font.Color = 0x644022
    header.Range.Font.Bold = True
    header.HeadingFormat = True
    for i in range(2, table.Rows.Count+1, 2):
        table.Rows.Item(i).Cells.Shading.BackgroundPatternColor = 0xFAF5ED
    title = document.Paragraphs.Item(1).Range
    title.Font.Size = 21
    title.Font.Bold = True
    title.Font.Color = 0x644022
    total = document.Paragraphs.Last.Range
    total.Font.Bold = True
    total.Font.Color = 0x655500
    total.Font.Size = 14
    document.Save()


def export_pdf(doc_path, expected):
    import fitz
    import win32com.client

    before = set(psutil.pids())
    app = win32com.client.DispatchEx("KWPS.Application")
    # Only a fresh invisible automation instance, never a user's open editor.
    workers = set()
    for process in psutil.process_iter(["pid", "name"]):
        if process.pid not in before and (process.info["name"] or "").casefold() == "wps.exe":
            try:
                if "/automation" in [a.casefold() for a in process.cmdline()]:
                    workers.add(process.pid)
            except psutil.Error:
                continue
    if not workers or app.Visible or app.Documents.Count:
        raise ValueError("No fresh empty WPS automation instance")
    pdf = doc_path.with_suffix(".pdf")
    try:
        document = app.Documents.Open(str(doc_path), False, False, False)
        try:
            pid = win32process.GetWindowThreadProcessId(int(document.ActiveWindow.Hwnd))[1]
            if (pid not in workers or document.ReadOnly or app.Documents.Count != 1
                    or not Path(document.FullName).samefile(doc_path)):
                raise ValueError("Unexpected WPS document or owner")
            info = document._oleobj_.GetTypeInfo()
            names = [info.GetNames(info.GetFuncDesc(i).memid)[0] for i in range(info.GetTypeAttr().cFuncs)]
            if "ExportAsFixedFormat" not in names:
                raise ValueError("No PDF export capability")
            format_document(document)
            document.ExportAsFixedFormat(str(pdf), 17)
        finally:
            document.Close(False)
    finally:
        if not app.Documents.Count and not app.Visible:
            app.Quit()
    check_document(doc_path, expected)
    with fitz.open(pdf) as output:
        pages = [page.get_text() for page in output]
    if not pages or not all(t.strip() for t in pages) or (
            "".join("".join(pages).split()) != "".join("".join(expected).split())):
        raise ValueError("PDF content differs from checked records")
