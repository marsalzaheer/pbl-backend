"""Receipt creation + PDF rendering (ReportLab)."""
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core import timeutil as tu
from app.models.receipt import Receipt
from app.repositories.payment_repo import ReceiptRepository
from app.services.qr_service import QRService

BLUE = colors.HexColor("#1e3a8a")
LIGHT = colors.HexColor("#e0ecff")


class ReceiptService:
    @staticmethod
    async def create(booking, breakdown: dict, payment_id=None) -> Receipt:
        existing = await ReceiptRepository.for_booking(booking.id)
        if existing:
            return existing
        year = tu.to_local(tu.utcnow()).year
        r = Receipt(booking_id=booking.id, payment_id=payment_id, receipt_no=await ReceiptRepository.next_number(year), breakdown=breakdown)
        await r.insert()
        return r

    @staticmethod
    def pdf(receipt: Receipt, booking, driver_name: str, lot_name: str, slot_number: str) -> bytes:
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
                                title=f"SmartPak Receipt {receipt.receipt_no}")
        ss = getSampleStyleSheet()
        h = ParagraphStyle("h", parent=ss["Title"], textColor=BLUE, fontSize=24, alignment=0)
        small = ParagraphStyle("s", parent=ss["Normal"], textColor=colors.HexColor("#475569"), fontSize=9)
        b = receipt.breakdown
        el = [Paragraph("SmartPak", h), Paragraph("Smart City Online Parking &amp; Management System", small), Spacer(1, 8 * mm)]
        qr = Image(io.BytesIO(QRService.png(receipt.receipt_no, 6)), 28 * mm, 28 * mm)
        head = Table([[Paragraph(f"<b>RECEIPT</b><br/>{receipt.receipt_no}<br/><font size=9>Issued {tu.fmt_local(receipt.issued_at)}</font>", ss["Normal"]), qr]],
                     colWidths=[120 * mm, 40 * mm])
        head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        el += [head, Spacer(1, 6 * mm)]
        info = [["Driver", driver_name or "Walk-in customer"], ["Vehicle", booking.plate_number or "-"], ["Parking lot", lot_name],
                ["Slot", slot_number], ["Booked window", f"{tu.fmt_local(booking.start_time)} - {tu.fmt_local(booking.end_time, '%I:%M %p')}"],
                ["Entry / Exit", f"{tu.fmt_local(booking.entry_time)} / {tu.fmt_local(booking.exit_time)}"]]
        t = Table(info, colWidths=[40 * mm, 120 * mm])
        t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 10), ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#475569")),
                               ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        el += [t, Spacer(1, 8 * mm)]
        rows = [["Description", "Amount (PKR)"],
                [f"Parking ({b.get('minutes_billed', 0)} min @ Rs {b.get('rate_per_hour', 0):.0f}/h)", f"{b.get('base', 0):,.2f}"],
                [f"Peak-hour surcharge ({b.get('peak_minutes', 0):.0f} peak min)", f"{b.get('peak_surcharge', 0):,.2f}"],
                [f"Overstay penalty ({b.get('overstay_minutes', 0)} min)", f"{b.get('overstay_penalty', 0):,.2f}"],
                ["EV charging surcharge", f"{b.get('ev_surcharge', 0):,.2f}"], ["Discount", f"-{b.get('discount', 0):,.2f}"],
                ["TOTAL", f"{b.get('total', 0):,.2f}"]]
        if "prepaid" in b:
            rows += [["Pre-paid at booking", f"{b['prepaid']:,.2f}"], ["Settled at exit", f"{b.get('settlement', 0):+,.2f}"]]
        t2 = Table(rows, colWidths=[120 * mm, 40 * mm])
        t2.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), BLUE), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                                ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("FONTSIZE", (0, 0), (-1, -1), 10),
                                ("BACKGROUND", (0, 6), (-1, 6), LIGHT), ("FONTNAME", (0, 6), (-1, 6), "Helvetica-Bold"),
                                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        el += [t2, Spacer(1, 10 * mm), Paragraph("Thank you for parking with SmartPak. This is a computer-generated receipt.", small)]
        doc.build(el)
        return buf.getvalue()
