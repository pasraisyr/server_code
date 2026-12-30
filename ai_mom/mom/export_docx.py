"""Minutes record → .docx in Malaysian government minit layout."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .meeting import Meeting

LABELS = {
    "ms": {
        "heading": "MINIT MESYUARAT",
        "date": "Tarikh",
        "time": "Masa",
        "place": "Tempat",
        "attendance": "KEHADIRAN",
        "chair": "Pengerusi",
        "present": "Hadir",
        "guests": "Turut Hadir",
        "absent": "Tidak Hadir (Dengan Maaf)",
        "summary": "RINGKASAN",
        "decision": "Keputusan",
        "action": "Tindakan",
        "other": "HAL-HAL LAIN",
        "adjourn": "PENANGGUHAN",
        "adjourn_text": "Mesyuarat ditangguhkan.",
        "actions_table": "RINGKASAN TINDAKAN",
        "no": "Bil.",
        "item": "Perkara",
        "by": "Tindakan Oleh",
        "due": "Tarikh",
        "prepared": "Disediakan oleh",
        "draft": "Draf dijana secara automatik — perlu disemak sebelum diedarkan.",
    },
    "en": {
        "heading": "MINUTES OF MEETING",
        "date": "Date",
        "time": "Time",
        "place": "Venue",
        "attendance": "ATTENDANCE",
        "chair": "Chairperson",
        "present": "Present",
        "guests": "In Attendance",
        "absent": "Absent with Apologies",
        "summary": "SUMMARY",
        "decision": "Decision",
        "action": "Action",
        "other": "OTHER MATTERS",
        "adjourn": "ADJOURNMENT",
        "adjourn_text": "The meeting was adjourned.",
        "actions_table": "ACTION SUMMARY",
        "no": "No.",
        "item": "Item",
        "by": "Action By",
        "due": "Due",
        "prepared": "Prepared by",
        "draft": "Automatically generated draft — must be reviewed before circulation.",
    },
}


def render_docx(record: dict[str, Any], path: str | Path, logo: str | Path | None = None) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    meeting = Meeting.from_dict(record["meeting"])
    minutes = record["minutes"]
    L = LABELS[record.get("lang", "ms")]

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(11)

    def centered(text: str, bold: bool = False) -> None:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run(text).bold = bold

    def heading(text: str) -> None:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(12)
        p.add_run(text).bold = True

    def labelled(label: str, value: str) -> None:
        p = doc.add_paragraph()
        p.add_run(f"{label}: ").bold = True
        p.add_run(value)

    if logo:
        doc.add_picture(str(logo), width=Cm(3))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    centered(L["heading"], bold=True)
    centered(meeting.title.upper(), bold=True)
    if meeting.number:
        centered(meeting.number)

    rows = [(L["date"], meeting.date), (L["time"], meeting.time), (L["place"], meeting.place)]
    rows = [r for r in rows if r[1]]
    if rows:
        table = doc.add_table(rows=0, cols=3)
        for label, value in rows:
            cells = table.add_row().cells
            cells[0].text, cells[1].text, cells[2].text = label, ":", value
            cells[0].width, cells[1].width, cells[2].width = Cm(3), Cm(0.5), Cm(12)

    if meeting.chair or meeting.present or meeting.guests or meeting.absent:
        heading(L["attendance"])
        if meeting.chair:
            labelled(L["chair"], meeting.chair)
        for label, names in ((L["present"], meeting.present), (L["guests"], meeting.guests),
                             (L["absent"], meeting.absent)):
            if names:
                doc.add_paragraph().add_run(f"{label}:").bold = True
                for i, name in enumerate(names, 1):
                    doc.add_paragraph(f"{i}. {name}")

    if minutes.get("ringkasan"):
        heading(L["summary"])
        doc.add_paragraph(minutes["ringkasan"])

    n = 0
    actions: list[dict[str, str]] = []
    for item in minutes.get("agenda", []):
        n += 1
        heading(f"{n}. {item['tajuk'].upper()}")
        for j, text in enumerate(item.get("perbincangan", []), 1):
            doc.add_paragraph(f"{n}.{j}  {text}")
        if item.get("keputusan"):
            doc.add_paragraph().add_run(f"{L['decision']}:").bold = True
            for decision in item["keputusan"]:
                doc.add_paragraph(decision, style="List Bullet")
        for action in item.get("tindakan", []):
            # Owner flush right under the item: the usual minit convention.
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            p.add_run(f"{L['action']}: {action['oleh']}").bold = True
            actions.append(action)

    if minutes.get("hal_lain"):
        n += 1
        heading(f"{n}. {L['other']}")
        for j, text in enumerate(minutes["hal_lain"], 1):
            doc.add_paragraph(f"{n}.{j}  {text}")

    n += 1
    heading(f"{n}. {L['adjourn']}")
    doc.add_paragraph(L["adjourn_text"])

    if actions:
        heading(L["actions_table"])
        table = doc.add_table(rows=1, cols=4)
        table.style = "Table Grid"
        for cell, text in zip(table.rows[0].cells, (L["no"], L["item"], L["by"], L["due"])):
            cell.text = ""
            cell.paragraphs[0].add_run(text).bold = True
        for i, action in enumerate(actions, 1):
            cells = table.add_row().cells
            cells[0].text = str(i)
            cells[1].text = action["perkara"]
            cells[2].text = action["oleh"]
            cells[3].text = action["tarikh"]

    doc.add_paragraph()
    if meeting.secretary:
        labelled(L["prepared"], meeting.secretary)
    note = doc.add_paragraph().add_run(L["draft"])
    note.italic = True
    note.font.size = Pt(9)

    doc.save(str(path))
