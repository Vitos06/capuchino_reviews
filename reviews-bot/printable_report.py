"""Printable customer report from stored reviews (no network calls, no writes)."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
import re
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

import analytics

MAX_REVIEWS = 2000  # Hard cap, never silently truncate a report.

SOURCE_NAMES = {"yandex": "Яндекс Карты", "2gis": "2ГИС", "tripadvisor": "Tripadvisor"}
STATUS_NAMES = {
    "new": "Новый", "attention": "Требует внимания", "in_progress": "В работе",
    "answered": "Обработан", "skipped": "Не требует ответа", "spam": "Реклама",
}

# Intentionally matches the rules used by analytics.collect().
_COUNTED = (
    "NOT ('УЧЕБНЫЙ ОТЗЫВ' = ANY(COALESCE(r.warnings, '{}'))) "
    "AND NOT r.possible_duplicate AND r.status <> 'spam'"
)


def fetch_reviews(conn, period: analytics.Period) -> list[dict]:
    """Fetch eligible reviews by *received* date in Moscow TZ, oldest first."""
    start, end = period.bounds()
    with conn.cursor() as cur:
        cur.execute(
            f"""SELECT r.id, r.source, r.received_at, r.published_at,
                       r.rating, r.text, r.text_full, r.text_truncated,
                       r.author, r.status, r.reply_text, r.is_negative,
                       r.branch_address_raw, b.name AS branch_name, b.address AS branch_address
                FROM reviews r
                LEFT JOIN branches b ON b.id = r.branch_id
                WHERE r.received_at >= %s AND r.received_at < %s AND {_COUNTED}
                ORDER BY r.received_at ASC, r.id ASC
                LIMIT %s""",
            (start, end, MAX_REVIEWS + 1),
        )
        rows = [dict(row) for row in cur.fetchall()]
    if len(rows) > MAX_REVIEWS:
        raise ValueError(
            f"За период найдено больше {MAX_REVIEWS} отзывов. "
            "Пожалуйста, выберите более короткий период."
        )
    return rows


def _register_fonts():
    """Matplotlib already ships DejaVu fonts in this project; avoids OS font assumptions."""
    from matplotlib import get_data_path

    font_root = Path(get_data_path()) / "fonts" / "ttf"
    for key, filename in (("CapDejaVu", "DejaVuSans.ttf"),
                          ("CapDejaVu-Bold", "DejaVuSans-Bold.ttf")):
        if key not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(key, str(font_root / filename)))
    pdfmetrics.registerFontFamily(
        "CapDejaVu", normal="CapDejaVu", bold="CapDejaVu-Bold",
        italic="CapDejaVu", boldItalic="CapDejaVu-Bold",
    )


def _clean(value) -> str:
    if value is None:
        return ""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value)).replace("\r\n", "\n").replace("\r", "\n")


def _safe(value) -> str:
    return escape(_clean(value)).replace("\n", "<br/>")


def _branch(row: dict) -> str:
    name = _clean(row.get("branch_name"))
    address = _clean(row.get("branch_address") or row.get("branch_address_raw"))
    if name and address:
        return name if address.casefold() in name.casefold() else f"{name} · {address}"
    return name or address or "Филиал не определён"


def _date(value) -> str:
    if not value:
        return "—"
    if isinstance(value, datetime):
        return value.astimezone(analytics.TZ).strftime("%d.%m.%Y %H:%M")
    return value.strftime("%d.%m.%Y")


def _footer(canvas, doc):
    canvas.saveState()
    w, _ = A4
    canvas.setStrokeColor(colors.HexColor("#DCE3EA"))
    canvas.line(18 * mm, 16 * mm, w - 18 * mm, 16 * mm)
    canvas.setFont("CapDejaVu", 8)
    canvas.setFillColor(colors.HexColor("#677587"))
    canvas.drawString(18 * mm, 11 * mm, "Капучино · внутренний отчёт по отзывам")
    canvas.drawRightString(w - 18 * mm, 11 * mm, f"Стр. {doc.page}")
    canvas.restoreState()


def make_pdf(rows: list[dict], period: analytics.Period) -> bytes:
    """Return A4 PDF bytes, suitable for Telegram forwarding, email attachment and printing."""
    _register_fonts()
    main = colors.HexColor("#203348")
    muted = colors.HexColor("#657586")
    accent = colors.HexColor("#236595")
    pale = colors.HexColor("#F2F6F9")

    styles = {
        "eyebrow": ParagraphStyle("eyebrow", fontName="CapDejaVu-Bold", fontSize=9,
                                  leading=14, textColor=accent, spaceAfter=7),
        "title": ParagraphStyle("title", fontName="CapDejaVu-Bold", fontSize=18,
                                leading=24, textColor=main, spaceAfter=9),
        "subtitle": ParagraphStyle("subtitle", fontName="CapDejaVu", fontSize=9,
                                   leading=14, textColor=muted, spaceAfter=12),
        "section": ParagraphStyle("section", fontName="CapDejaVu-Bold", fontSize=12,
                                  leading=17, textColor=main, spaceBefore=14, spaceAfter=6),
        "heading": ParagraphStyle("heading", fontName="CapDejaVu-Bold", fontSize=10.4,
                                  leading=15, textColor=main, spaceBefore=9, spaceAfter=4,
                                  keepWithNext=True),
        "meta": ParagraphStyle("meta", fontName="CapDejaVu", fontSize=8.5,
                               leading=13, textColor=muted, spaceAfter=5, keepWithNext=True),
        "body": ParagraphStyle("body", fontName="CapDejaVu", fontSize=9.4,
                               leading=15, textColor=main, spaceAfter=7, splitLongWords=1),
        "small": ParagraphStyle("small", fontName="CapDejaVu", fontSize=8.5,
                                leading=13, textColor=muted, spaceAfter=5),
        "table": ParagraphStyle("table", fontName="CapDejaVu", fontSize=9,
                                leading=13, textColor=main),
    }

    canvas_buffer = BytesIO()
    doc = SimpleDocTemplate(
        canvas_buffer, pagesize=A4,
        rightMargin=18 * mm, leftMargin=18 * mm,
        topMargin=18 * mm, bottomMargin=21 * mm,
        title=f"Капучино — отзывы за {period.label()}",
        author="Система обработки отзывов «Капучино»",
    )
    story = [
        Paragraph("КАПУЧИНО / ОБРАТНАЯ СВЯЗЬ", styles["eyebrow"]),
        Paragraph("Отчёт по отзывам гостей", styles["title"]),
        Paragraph(f"Период: {_safe(period.label())} · по дате получения уведомления", styles["subtitle"]),
    ]

    total = len(rows)
    ratings = [int(r["rating"]) for r in rows if isinstance(r.get("rating"), int) and 1 <= r["rating"] <= 5]
    avg = f"{sum(ratings) / len(ratings):.2f}" if ratings else "—"
    negative = sum(bool(r.get("is_negative")) for r in rows)
    open_count = sum(r.get("status") in ("new", "attention", "in_progress") for r in rows)
    source_counts = Counter(SOURCE_NAMES.get(r.get("source"), r.get("source") or "Неизвестно") for r in rows)
    stats_table = Table([
        [Paragraph("Всего отзывов", styles["small"]), Paragraph("Средняя оценка", styles["small"]),
         Paragraph("Проблемных", styles["small"]), Paragraph("Без завершения", styles["small"])],
        [Paragraph(f"<b>{total}</b>", styles["table"]), Paragraph(f"<b>{avg}</b>", styles["table"]),
         Paragraph(f"<b>{negative}</b>", styles["table"]), Paragraph(f"<b>{open_count}</b>", styles["table"])],
    ], colWidths=[43.5 * mm] * 4, hAlign="LEFT")
    stats_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), pale),
        ("TOPPADDING", (0, 0), (-1, 0), 10), ("BOTTOMPADDING", (0, 0), (-1, 0), 0),
        ("TOPPADDING", (0, 1), (-1, 1), 3), ("BOTTOMPADDING", (0, 1), (-1, 1), 12),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
    ]))
    story.append(stats_table)

    by_source = ", ".join(f"{_safe(label)} — {count}" for label, count in sorted(source_counts.items())) or "нет отзывов"
    stars = Counter(ratings)
    distribution = " · ".join(f"{rating}★: {stars[rating]}" for rating in range(5, 0, -1))
    story += [Spacer(1, 5 * mm),
              Paragraph(f"<b>Площадки:</b> {by_source}", styles["body"]),
              Paragraph(f"<b>Распределение оценок:</b> {distribution}", styles["body"]),
              Paragraph("Отзывы", styles["section"])]

    if not rows:
        story.append(Paragraph("За указанный период отзывы не найдены.", styles["body"]))

    for number, row in enumerate(rows, start=1):
        rating = f"{row['rating']}★" if row.get("rating") is not None else "без оценки"
        title = f"{number}. {_safe(_branch(row))} · {rating}"
        date_str = _date(row.get("received_at"))
        source = SOURCE_NAMES.get(row.get("source"), row.get("source") or "Неизвестно")
        status = STATUS_NAMES.get(row.get("status"), row.get("status") or "—")
        author = _clean(row.get("author")) or "не указан"
        story.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#DCE3EA"), spaceBefore=3, spaceAfter=4))
        story.append(Paragraph(title, styles["heading"]))
        story.append(Paragraph(
            f"{_safe(source)} · Получено: {_safe(date_str)} · Автор: {_safe(author)} · Статус: {_safe(status)}",
            styles["meta"],
        ))
        body = _clean(row.get("text_full") or row.get("text"))
        story.append(Paragraph(_safe(body) if body.strip() else "<i>Текст отзыва отсутствует.</i>", styles["body"]))
        if row.get("text_truncated") and not row.get("text_full"):
            story.append(Paragraph(
                "Примечание: текст сокращён площадкой или почтовым уведомлением; полный текст не получен.",
                styles["small"],
            ))
        if row.get("reply_text"):
            story.append(Paragraph("<b>Сохранённый ответ:</b> " + _safe(row["reply_text"]), styles["body"]))

    story.append(Spacer(1, 6 * mm))
    story.append(Paragraph(
        "В отчёт не включены учебные, скрытые как реклама и возможные дубли отзывов. "
        "Даты относятся ко времени получения уведомлений, а не обязательно к дате публикации.",
        styles["small"],
    ))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return canvas_buffer.getvalue()


def report_filename(period: analytics.Period) -> str:
    last = period.end - timedelta(days=1)
    return f"capuchino_reviews_{period.start:%Y%m%d}_{last:%Y%m%d}.pdf"


def generate(conn, period: analytics.Period) -> tuple[bytes, int]:
    rows = fetch_reviews(conn, period)
    return make_pdf(rows, period), len(rows)
