"""XLSX export: summary, leads with a site, leads without a site."""

import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.audit.detectors import CATEGORY_LABELS
from app.models import Lead, Run
from app.niches import NICHES
from app.outreach.sms import sms_segments

HEADER_FILL = PatternFill("solid", fgColor="1F2A44")
HEADER_FONT = Font(bold=True, color="FFFFFF")
PRIORITY_LABEL = {"hot": "Гарячий", "warm": "Теплий", "cold": "Холодний"}
PRIORITY_FILL = {
    "hot": PatternFill("solid", fgColor="FDE2E1"),
    "warm": PatternFill("solid", fgColor="FEF3C7"),
    "cold": PatternFill("solid", fgColor="E5E7EB"),
}
PHONE_TYPE = {"mobile": "Мобільний", "landline": "Стаціонарний (SMS не дійде)", "unknown": "Не розпізнано", "none": "Немає"}
WRAP = Alignment(wrap_text=True, vertical="top")
TOP = Alignment(vertical="top")


def _score_fill(score: int | None) -> PatternFill | None:
    if score is None:
        return None
    color = "FCA5A5" if score < 45 else "FDE68A" if score < 70 else "BBF7D0"
    return PatternFill("solid", fgColor=color)


def _yes_no(value: bool | None) -> str:
    return "—" if value is None else ("Так" if value else "Ні")


def _tools(lead: Lead, *categories: str) -> str:
    if not lead.audit:
        return ""
    names = [n for c in categories for n in lead.audit.tools.get(c, [])]
    return ", ".join(names)


def _feedback(lead: Lead) -> str:
    if not lead.audit:
        return ""
    parts = []
    if lead.audit.has_contact_form:
        parts.append("Форма")
    parts += lead.audit.tools.get("chat", []) + lead.audit.tools.get("messenger", []) + lead.audit.tools.get("callback", [])
    return ", ".join(parts) or "Немає"


def _sorted(leads: list[Lead]) -> list[Lead]:
    order = {"hot": 0, "warm": 1, "cold": 2}
    return sorted(leads, key=lambda l: (order[l.evaluation.priority] if l.evaluation else 3,
                                         l.evaluation.score if l.evaluation else 999))


def _write_table(ws: Worksheet, columns: list[tuple[str, int, bool]], rows: list[list], links: set[int]) -> None:
    """columns: (header, width, wrap). links: 1-based indexes of columns holding URLs."""
    ws.append([c[0] for c in columns])
    for cell in ws[1]:
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for row in rows:
        ws.append(row)
    for idx, (_, width, _wrap) in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    for row in ws.iter_rows(min_row=2):
        for idx, cell in enumerate(row, start=1):
            cell.alignment = WRAP if columns[idx - 1][2] else TOP
            if idx in links and isinstance(cell.value, str) and cell.value.startswith("http"):
                cell.hyperlink = cell.value
                cell.font = Font(color="1D4ED8", underline="single")
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions
    ws.row_dimensions[1].height = 32


def _style_priority_and_score(ws: Worksheet, leads: list[Lead], score_col: int) -> None:
    for row_idx, lead in enumerate(leads, start=2):
        if lead.evaluation:
            ws.cell(row_idx, 1).fill = PRIORITY_FILL[lead.evaluation.priority]
            fill = _score_fill(lead.evaluation.score)
            if fill:
                ws.cell(row_idx, score_col).fill = fill


def export_run(run: Run) -> bytes:
    wb = Workbook()
    summary = wb.active
    summary.title = "Підсумок"
    with_site = _sorted([l for l in run.leads if l.segment == "with_site"])
    no_site = _sorted([l for l in run.leads if l.segment == "no_site"])
    evaluated = [l for l in run.leads if l.evaluation]
    scores = [l.evaluation.score for l in with_site if l.evaluation and l.audit and l.audit.ok]
    niche_label = NICHES[run.params.niche].label if run.params.niche in NICHES else run.params.custom_query
    rows = [
        ("Ніша", niche_label),
        ("Місто", run.params.city),
        ("Джерело", "Google Places" if run.params.source == "google" else "OpenStreetMap"),
        ("Дата запуску", run.created_at),
        ("Експортовано", datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("Знайдено бізнесів", len(run.leads)),
        ("З сайтом", len(with_site)),
        ("Без сайту", len(no_site)),
        ("Гарячі ліди", sum(1 for l in evaluated if l.evaluation.priority == "hot")),
        ("Середня оцінка сайтів (що відкриваються)", round(sum(scores) / len(scores)) if scores else "—"),
        ("Оцінено ШІ (Cerebras)", sum(1 for l in evaluated if l.evaluation.generated_by == "llm")),
        ("Модель", run.model or "— (оцінка за правилами)"),
        ("SMS", "Демо-режим: повідомлення не надсилались"),
    ]
    summary.append(["Показник", "Значення"])
    for cell in summary[1]:
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
    for row in rows:
        summary.append(list(row))
    summary.column_dimensions["A"].width = 28
    summary.column_dimensions["B"].width = 48

    ws = wb.create_sheet("З сайтом")
    columns = [
        ("Пріоритет", 11, False), ("Назва", 28, True), ("Оцінка ШІ", 10, False), ("Тех. оцінка", 10, False),
        ("Сайт", 30, False), ("Телефон", 16, False), ("Тип номера", 16, True), ("Email", 26, False),
        ("Адреса", 28, True), ("Рейтинг", 8, False), ("Відгуків", 9, False),
        (CATEGORY_LABELS["crm"], 16, True), ("Зв'язок (форма/чат/месенджери)", 24, True),
        (CATEGORY_LABELS["booking"], 16, True), (CATEGORY_LABELS["analytics"], 20, True),
        (CATEGORY_LABELS["payments"], 14, True), (CATEGORY_LABELS["platform"], 14, True),
        ("HTTPS", 7, False), ("Мобільна версія", 10, False), ("Завантаження, с", 10, False),
        ("Слабкі місця", 45, True), ("Пропозиції", 38, True), ("Резюме", 45, True),
        ("SMS", 45, True), ("Частин SMS", 9, False), ("Тема листа", 30, True), ("Лист", 60, True),
        ("Оцінив", 10, False), ("Карта", 30, False), ("Примітка", 30, True),
    ]
    data = []
    for l in with_site:
        b, a, e = l.business, l.audit, l.evaluation
        data.append([
            PRIORITY_LABEL.get(e.priority, "") if e else "", b.name, e.score if e else None,
            a.tech_score if a else None, (a.final_url or a.url) if a else b.website,
            l.phone_e164 or b.phone, PHONE_TYPE[l.phone_type], b.email, b.address, b.rating, b.reviews_count,
            _tools(l, "crm"), _feedback(l), _tools(l, "booking"), _tools(l, "analytics"),
            _tools(l, "payments"), _tools(l, "platform"),
            _yes_no(a.https if a and a.ok else None), _yes_no(a.has_viewport if a and a.ok else None),
            round(a.load_time_ms / 1000, 1) if a and a.load_time_ms else None,
            "\n".join(e.weaknesses) if e else "", "\n".join(e.offers) if e else "", e.summary if e else l.error,
            e.sms if e else "", sms_segments(e.sms)[0] if e else None, e.email_subject if e else "",
            e.email_body if e else "", ("ШІ" if e.generated_by == "llm" else "Правила") if e else "",
            b.maps_url, "; ".join(x for x in [l.segment_note, e.note if e else "", a.error if a else ""] if x),
        ])
    _write_table(ws, columns, data, links={5, 29})
    _style_priority_and_score(ws, with_site, score_col=3)

    ws2 = wb.create_sheet("Без сайту")
    columns2 = [
        ("Пріоритет", 11, False), ("Назва", 28, True), ("Телефон", 16, False), ("Тип номера", 16, True),
        ("Email", 26, False), ("Соцмережі", 34, True), ("Адреса", 28, True), ("Рейтинг", 8, False),
        ("Відгуків", 9, False), ("Резюме", 45, True), ("Пропозиції", 38, True), ("SMS", 45, True),
        ("Частин SMS", 9, False), ("Тема листа", 30, True), ("Лист", 60, True), ("Оцінив", 10, False),
        ("Карта", 30, False), ("Примітка", 30, True),
    ]
    data2 = []
    for l in no_site:
        b, e = l.business, l.evaluation
        data2.append([
            PRIORITY_LABEL.get(e.priority, "") if e else "", b.name, l.phone_e164 or b.phone, PHONE_TYPE[l.phone_type],
            b.email, "\n".join(f"{k}: {v}" for k, v in b.socials.items()), b.address, b.rating, b.reviews_count,
            e.summary if e else l.error, "\n".join(e.offers) if e else "", e.sms if e else "",
            sms_segments(e.sms)[0] if e else None, e.email_subject if e else "", e.email_body if e else "",
            ("ШІ" if e.generated_by == "llm" else "Правила") if e else "", b.maps_url,
            "; ".join(x for x in [l.segment_note, e.note if e else ""] if x),
        ])
    _write_table(ws2, columns2, data2, links={17})
    for row_idx, lead in enumerate(no_site, start=2):
        if lead.evaluation:
            ws2.cell(row_idx, 1).fill = PRIORITY_FILL[lead.evaluation.priority]

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
