"""Small dependency-free OOXML export. Text is always inline, never a formula."""
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from xml.sax.saxutils import escape
from decimal import Decimal


def workbook(sheets, *, column_widths=None):
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>' + ''.join(f'<Override PartName="/xl/worksheets/sheet{n}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for n in range(1, len(sheets)+1)) + '</Types>')
        archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>' + ''.join(f'<sheet name="{escape(name)}" sheetId="{n}" r:id="rId{n}"/>' for n, (name, _) in enumerate(sheets, 1)) + '</sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + ''.join(f'<Relationship Id="rId{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{n}.xml"/>' for n in range(1, len(sheets)+1)) + '</Relationships>')
        for n, (name, rows) in enumerate(sheets, 1):
            widths = column_widths.get(name, ()) if column_widths else ()
            columns = "".join(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>'
                              for index, width in enumerate(widths, 1))
            lines = []
            for index, row in enumerate(rows, 1):
                cells = []
                for value in row:
                    if isinstance(value, (int, Decimal)):
                        cells.append(f'<c><v>{value}</v></c>')
                    else:
                        safe = ''.join(char for char in str(value) if char in '\t\n\r' or ord(char) >= 32)
                        cells.append(f'<c t="inlineStr"><is><t xml:space="preserve">{escape(safe)}</t></is></c>')
                lines.append(f'<row r="{index}">{"".join(cells)}</row>')
            archive.writestr(f"xl/worksheets/sheet{n}.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                             + (f"<cols>{columns}</cols>" if columns else "") + '<sheetData>' + ''.join(lines) + '</sheetData></worksheet>')
    output.seek(0)
    return output
