"""Downloadable, paginated statements with bundled English/Arabic fonts."""
from io import BytesIO
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
GREEN = (23, 61, 50)


def amount(value):
    value = int(value)
    absolute = abs(value)
    return f'{"-" if value < 0 else ""}{absolute // 1000:,}.{absolute % 1000:03d}'


class StatementPDF(FPDF):
    def __init__(self, data, language):
        super().__init__(orientation="L", format="A4")
        self.data, self.language = data, language
        self.set_margins(12, 12, 12)
        self.set_auto_page_break(True, margin=17)
        self.add_font("Amiri", "", str(FONTS / "Amiri-Regular.ttf"))
        self.add_font("Amiri", "B", str(FONTS / "Amiri-Bold.ttf"))
        self.set_text_shaping(True)
        self.alias_nb_pages()
        self.set_title(f'ANNCY FLOWERS - Statement - {data["customer"]["name_en"]}')
        self.set_author("ANNCY FLOWERS")

    def text_for(self, english, arabic):
        return arabic if self.language == "ar" else english

    def header(self):
        self.set_text_color(*GREEN)
        self.set_font("Amiri", "B", 19)
        self.cell(0, 10, "ANNCY FLOWERS", new_x="LMARGIN", new_y="NEXT")
        self.set_font("Amiri", "", 12)
        title = self.text_for("Statement of account", "كشف الحساب")
        self.cell(0, 8, f'{title} | {self.data["start"]} - {self.data["end"]}', new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(*GREEN)
        self.line(self.l_margin, self.get_y() + 1, self.w - self.r_margin, self.get_y() + 1)
        self.ln(5)

    def footer(self):
        self.set_y(-12)
        self.set_font("Amiri", "", 9)
        self.set_text_color(95, 110, 101)
        self.cell(0, 6, f'ANNCY FLOWERS | KWD | {self.page_no()} / {{nb}}', align="C")


def statement_pdf(data, language="en"):
    pdf = StatementPDF(data, language)
    pdf.add_page()
    customer = data["customer"]
    name = customer.get("name_ar") if language == "ar" else customer.get("name_en")
    name = name or customer["name_en"]
    pdf.set_font("Amiri", "B", 12)
    pdf.multi_cell(0, 8, f'{pdf.text_for("Company", "الشركة")}: {name}', new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Amiri", "", 10)
    pdf.cell(0, 7, f'{pdf.text_for("Account", "الحساب")}: {customer.get("prefix") or "-"} | KWD', new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    labels = [("Date / entry", "التاريخ / الحركة"), ("P.O. number", "أمر الشراء"),
              ("Invoice", "الفاتورة"), ("Goods return", "مرتجع البضاعة"),
              ("Payment reference", "مرجع الدفعة"), ("Debit", "مدين"),
              ("Credit", "دائن"), ("Balance", "الرصيد")]
    kinds = {"invoice": ("Invoice", "فاتورة"), "settlement": ("Payment at checkout", "دفعة عند البيع"),
             "receipt": ("Payment received", "دفعة مستلمة"), "refund": ("Refund paid", "مبلغ مسترد"),
             "return": ("Goods return credit", "رصيد مرتجع"), "return_refund": ("Return refund", "رد قيمة مرتجع"),
             "cancellation": ("Invoice cancelled", "إلغاء فاتورة"),
             "cancellation_refund": ("Cancellation refund", "رد قيمة إلغاء"),
             "payment_correction": ("Payment reversed / unpaid", "عكس الدفعة / غير مدفوع")}
    pdf.set_font("Amiri", "", 10)
    pdf.set_text_color(38, 59, 47)
    with pdf.table(col_widths=(31, 24, 37, 36, 44, 32, 32, 37),
                   text_align=("LEFT", "LEFT", "LEFT", "LEFT", "LEFT", "RIGHT", "RIGHT", "RIGHT"),
                   line_height=5.5, padding=2, borders_layout="HORIZONTAL_LINES",
                   headings_style=FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=GREEN),
                   cell_fill_color=(247, 250, 247), cell_fill_mode="ROWS") as table:
        heading = table.row()
        for english, arabic in labels:
            heading.cell(pdf.text_for(english, arabic))
        opening = table.row()
        opening.cell(pdf.text_for("Opening balance", "الرصيد الافتتاحي"), colspan=7)
        opening.cell(amount(data["opening_balance_fils"]))
        for entry in data["rows"]:
            row = table.row()
            kind = pdf.text_for(*kinds.get(entry["kind"], (entry["kind"], entry["kind"])))
            if entry["kind"] == "settlement" and entry.get("payment_reversed"):
                kind = pdf.text_for("Checkout payment (reversed)", "دفعة عند البيع (معكوسة)")
            description = entry.get("description", "")
            row.cell("\n".join(part for part in (entry["date"], kind, description) if part))
            for field in ("po_number", "invoice_number", "return_number", "payment_number"):
                row.cell(entry.get(field) or "-")
            row.cell(amount(entry["debit_fils"]) if entry["debit_fils"] else "-")
            row.cell(amount(entry["credit_fils"]) if entry["credit_fils"] else "-")
            row.cell(amount(entry["balance_fils"]))
        if not data["rows"]:
            table.row().cell(pdf.text_for("No account movements in this period.", "لا توجد حركات حساب في هذه الفترة."), colspan=8)
        total = table.row(style=FontFace(emphasis="BOLD", fill_color=(232, 241, 234)))
        total.cell(pdf.text_for("Period totals / closing balance", "إجمالي الفترة / الرصيد الختامي"), colspan=5)
        for field in ("total_debit_fils", "total_credit_fils", "closing_balance_fils"):
            total.cell(amount(data[field]))
    pdf.ln(5)
    pdf.set_font("Amiri", "", 10)
    pdf.multi_cell(0, 6, pdf.text_for(
        "All amounts in KWD. Closing balance = opening balance + debits - credits. A positive balance is due to Anncy Flowers; a negative balance is company credit.",
        "جميع المبالغ بالدينار الكويتي. الرصيد الختامي = الرصيد الافتتاحي + المدين - الدائن. الرصيد الموجب مستحق لأنسي للزهور، والسالب رصيد دائن للشركة."))
    return BytesIO(bytes(pdf.output()))
