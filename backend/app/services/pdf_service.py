"""ReportLab PDF report generator built strictly from actual backend analysis, evidence, and management data."""

from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.core.config import settings
from app.services.management_service import SAFETY_NOTICE

TEAL = colors.HexColor("#0f766e")
SLATE_DARK = colors.HexColor("#18181b")
STONE_BORDER = colors.HexColor("#d6d3d1")
STONE_BG = colors.HexColor("#f5f5f4")
AMBER_BG = colors.HexColor("#fffbeb")
AMBER_BORDER = colors.HexColor("#f59e0b")
AMBER_TEXT = colors.HexColor("#78350f")
ROSE_BG = colors.HexColor("#fff1f2")
ROSE_TEXT = colors.HexColor("#9f1239")
SKY_BG = colors.HexColor("#f0f9ff")
MUTED = colors.HexColor("#57534e")

RESEARCH_LIMITATIONS_TEXT = (
    "Computational research dataset categories (Class 0: Negative, Class 1: Positive, "
    "Class 2: Non-Significant) are derived from the DrugBank/FooDB study and are NOT clinical severity "
    "ratings or medical safety verdicts. 'Positive' (Class 1) does NOT mean clinically safe, and "
    "'Non-Significant' (Class 2) does NOT prove absence of interaction. SHAP values are mathematical "
    "explanations of XGBoost outputs, not proof of biological mechanisms. Benchmark evaluation metrics "
    "do not guarantee prediction accuracy for arbitrary or unseen compounds."
)


class _NumberedCanvas(canvas.Canvas):
    """Canvas subclass that stamps 'Page X of Y' footers on every page."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_footer(total_pages)
            super().showPage()
        super().save()

    def _draw_footer(self, page_count: int):
        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(MUTED)
        self.drawString(
            0.6 * inch,
            0.4 * inch,
            f"{settings.PROJECT_NAME} · Educational Research Report (Not Clinical Advice)",
        )
        self.drawRightString(
            letter[0] - 0.6 * inch,
            0.4 * inch,
            f"Page {self._pageNumber} of {page_count}",
        )
        self.restoreState()


def _safe(text: Any) -> str:
    if text is None:
        return "—"
    s = str(text).strip()
    return escape(s) if s else "—"


def _safe_url_link(url: Optional[str], label: Optional[str] = None) -> str:
    if not url or not str(url).strip():
        return _safe(label or "—")
    u = str(url).strip()
    lbl = _safe(label or u)
    escaped_u = escape(u, {'"': '&quot;'})
    return f'<link href="{escaped_u}" color="#0f766e"><u>{lbl}</u></link>'


def _make_styles() -> Dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "ReportTitle",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=16,
            leading=20,
            textColor=colors.white,
            spaceAfter=2,
        ),
        "subtitle": ParagraphStyle(
            "ReportSubtitle",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=12,
            textColor=colors.HexColor("#ccfbf1"),
        ),
        "h2": ParagraphStyle(
            "SectionHeading",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=11.5,
            leading=15,
            textColor=SLATE_DARK,
            spaceBefore=10,
            spaceAfter=5,
        ),
        "body": ParagraphStyle(
            "BodyTextClean",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.8,
            leading=12.5,
            textColor=SLATE_DARK,
            spaceAfter=4,
        ),
        "small": ParagraphStyle(
            "SmallClean",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=7.8,
            leading=10.5,
            textColor=MUTED,
        ),
        "mono": ParagraphStyle(
            "MonoClean",
            parent=base["Normal"],
            fontName="Courier",
            fontSize=7.5,
            leading=10,
            textColor=SLATE_DARK,
            wordWrap="CJK",
        ),
        "cell": ParagraphStyle(
            "CellClean",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8,
            leading=10.5,
            textColor=SLATE_DARK,
        ),
        "cell_bold": ParagraphStyle(
            "CellBold",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10.5,
            textColor=SLATE_DARK,
        ),
    }


def _standard_table(data: List[List[Any]], col_widths: List[float], header_bg=STONE_BG) -> Table:
    tbl = Table(data, colWidths=col_widths, repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), header_bg),
                ("TEXTCOLOR", (0, 0), (-1, 0), SLATE_DARK),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.4, STONE_BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return tbl


class PDFReportService:
    """Renders structured PDF analysis reports strictly from actual backend payloads."""

    def build_pdf_bytes(
        self,
        analysis_result: Dict[str, Any],
        evidence_result: Optional[Dict[str, Any]] = None,
        management_result: Optional[Dict[str, Any]] = None,
    ) -> bytes:
        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf,
            pagesize=letter,
            leftMargin=0.6 * inch,
            rightMargin=0.6 * inch,
            topMargin=0.55 * inch,
            bottomMargin=0.65 * inch,
            title=f"{settings.PROJECT_NAME} Report",
            author=settings.PROJECT_NAME,
        )
        usable_w = letter[0] - 1.2 * inch
        styles = _make_styles()
        story: List[Any] = []

        drug_name = str(analysis_result.get("drug") or "Unknown Drug")
        food_name = str(analysis_result.get("food") or "Unknown Food")
        is_whole_food = bool(
            analysis_result.get("is_whole_food")
            or analysis_result.get("analysis_mode") == "whole_food_constituents"
        )
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

        # ── 1. Header Banner ───────────────────────────────────────────────────
        header_tbl = Table(
            [
                [
                    Paragraph(_safe(settings.PROJECT_NAME), styles["title"]),
                ],
                [
                    Paragraph(
                        f"Pairwise Interaction Analysis Report · Generated {escape(generated_at)} · Model {escape(settings.VERSION)}",
                        styles["subtitle"],
                    )
                ],
            ],
            colWidths=[usable_w],
        )
        header_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), TEAL),
                    ("LEFTPADDING", (0, 0), (-1, -1), 12),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                    ("TOPPADDING", (0, 0), (0, 0), 10),
                    ("BOTTOMPADDING", (0, 1), (0, 1), 10),
                    ("TOPPADDING", (0, 1), (0, 1), 2),
                ]
            )
        )
        story.append(header_tbl)
        story.append(Spacer(1, 10))

        # ── 2–3. Compound Details, SMILES & Provenance ─────────────────────────
        story.append(Paragraph("1. Compound &amp; Food Provenance", styles["h2"]))
        drug_prov = analysis_result.get("drug_provenance") or {}
        food_prov = analysis_result.get("food_provenance") or {}

        prov_rows: List[List[Any]] = [
            [
                Paragraph("Role", styles["cell_bold"]),
                Paragraph("Name &amp; Provenance", styles["cell_bold"]),
                Paragraph("Canonical SMILES / Scope", styles["cell_bold"]),
            ],
            [
                Paragraph("Drug", styles["cell_bold"]),
                Paragraph(
                    f"<b>{_safe(drug_name)}</b><br/>"
                    f"Source: {_safe(drug_prov.get('data_source'))} ({_safe(drug_prov.get('source_id'))})<br/>"
                    f"InChIKey: {_safe(drug_prov.get('inchikey'))}",
                    styles["cell"],
                ),
                Paragraph(_safe(analysis_result.get("drug_smiles")), styles["mono"]),
            ],
        ]

        if is_whole_food:
            prov_rows.append(
                [
                    Paragraph("Whole Food", styles["cell_bold"]),
                    Paragraph(
                        f"<b>{_safe(food_name)}</b><br/>"
                        f"Source: {_safe(food_prov.get('data_source') or 'Phenol-Explorer 3.6')} "
                        f"({_safe(food_prov.get('source_id'))})<br/>"
                        f"Scientific name: {_safe(food_prov.get('scientific_name'))}",
                        styles["cell"],
                    ),
                    Paragraph(
                        f"Whole-food matrix ({food_prov.get('constituent_count', analysis_result.get('constituent_count', 0))} "
                        f"unique SMILES analyzed of {food_prov.get('total_reported_constituents', '—')} reported; "
                        f"{food_prov.get('excluded_missing_smiles_count', 0)} excluded missing SMILES; "
                        f"{food_prov.get('duplicate_smiles_removed_count', 0)} duplicate structures skipped).",
                        styles["cell"],
                    ),
                ]
            )
        else:
            prov_rows.append(
                [
                    Paragraph("Food / Compound", styles["cell_bold"]),
                    Paragraph(
                        f"<b>{_safe(food_name)}</b><br/>"
                        f"Source: {_safe(food_prov.get('data_source'))} ({_safe(food_prov.get('source_id'))})<br/>"
                        f"InChIKey: {_safe(food_prov.get('inchikey'))}",
                        styles["cell"],
                    ),
                    Paragraph(_safe(analysis_result.get("food_smiles")), styles["mono"]),
                ]
            )

        story.append(_standard_table(prov_rows, [usable_w * 0.14, usable_w * 0.36, usable_w * 0.50]))
        story.append(Spacer(1, 8))

        # ── 4–6. XGBoost Prediction, Probabilities & Model Applicability ───────
        story.append(Paragraph("2. XGBoost Research Prediction &amp; Model Applicability", styles["h2"]))
        applicability = analysis_result.get("applicability") or {}
        app_status = applicability.get("status") or "Coverage unknown"
        app_msg = applicability.get("message") or ""

        if is_whole_food:
            summary_rows = [
                [Paragraph("Metric", styles["cell_bold"]), Paragraph("Actual Backend Output", styles["cell_bold"])],
                [
                    Paragraph("Research Class", styles["cell"]),
                    Paragraph(
                        "Whole Food — Individual Constituent Predictions Only (No overall food-level class or averaged probability generated).",
                        styles["cell_bold"],
                    ),
                ],
                [
                    Paragraph("Scope Note", styles["cell"]),
                    Paragraph(_safe(food_prov.get("source_limitations")), styles["cell"]),
                ],
                [
                    Paragraph("Model Applicability", styles["cell"]),
                    Paragraph(f"<b>{_safe(app_status)}</b> — {_safe(app_msg)}", styles["cell"]),
                ],
            ]
        else:
            probs = analysis_result.get("research_probabilities") or {}
            p0 = float(probs.get("class_0_negative", 0.0)) * 100.0
            p1 = float(probs.get("class_1_positive", 0.0)) * 100.0
            p2 = float(probs.get("class_2_non_significant", 0.0)) * 100.0
            conf = float(analysis_result.get("confidence") or 0.0) * 100.0
            summary_rows = [
                [Paragraph("Metric", styles["cell_bold"]), Paragraph("Actual Backend Output", styles["cell_bold"])],
                [
                    Paragraph("Predicted Research Class", styles["cell"]),
                    Paragraph(
                        f"<b>{_safe(analysis_result.get('class_name'))}</b> ({_safe(analysis_result.get('predicted_class'))}) · Confidence: {conf:.2f}%",
                        styles["cell"],
                    ),
                ],
                [
                    Paragraph("All 3 Research-Class Probabilities", styles["cell"]),
                    Paragraph(
                        f"Class 0 (Negative): <b>{p0:.2f}%</b> &nbsp;|&nbsp; "
                        f"Class 1 (Positive): <b>{p1:.2f}%</b> &nbsp;|&nbsp; "
                        f"Class 2 (Non-Significant): <b>{p2:.2f}%</b>",
                        styles["cell"],
                    ),
                ],
                [
                    Paragraph("Class Explanation", styles["cell"]),
                    Paragraph(_safe(analysis_result.get("class_explanation")), styles["cell"]),
                ],
                [
                    Paragraph("Model Applicability Status", styles["cell"]),
                    Paragraph(
                        f"<b>{_safe(app_status)}</b><br/>"
                        f"Drug 13-feature profile in 00_training.csv: {'Yes' if applicability.get('drug_profile_in_training') else 'No'} &nbsp;|&nbsp; "
                        f"Exact 18-feature pair hash match: {'Yes' if applicability.get('exact_18_feature_pair_match') else 'No'}<br/>"
                        f"{_safe(app_msg)}",
                        styles["cell"],
                    ),
                ],
            ]

            oor = applicability.get("out_of_minmax_features") or []
            tail = applicability.get("out_of_p99_features") or []
            if oor:
                oor_txt = ", ".join(
                    f"{item.get('feature')}={item.get('value')} (train [{item.get('train_min')}, {item.get('train_max')}])"
                    for item in oor
                )
                summary_rows.append(
                    [
                        Paragraph("Out-of-[Min, Max] Features", styles["cell_bold"]),
                        Paragraph(_safe(oor_txt), styles["cell"]),
                    ]
                )
            elif tail:
                tail_txt = ", ".join(
                    f"{item.get('feature')}={item.get('value')} (p01-p99 [{item.get('train_p01')}, {item.get('train_p99')}])"
                    for item in tail
                )
                summary_rows.append(
                    [
                        Paragraph("Extreme Tail (&lt;p01 or &gt;p99)", styles["cell"]),
                        Paragraph(_safe(tail_txt), styles["cell"]),
                    ]
                )

        story.append(_standard_table(summary_rows, [usable_w * 0.28, usable_w * 0.72]))
        story.append(Spacer(1, 8))

        # ── 7–9. Single-Compound 18 MOE Features & SHAP OR Whole-Food Table ────
        if is_whole_food:
            story.append(Paragraph("3. Individual Whole-Food Constituent Predictions", styles["h2"]))
            missing_names = food_prov.get("excluded_missing_smiles_names") or []
            if missing_names:
                story.append(
                    Paragraph(
                        f"<b>Excluded Constituents Missing SMILES ({len(missing_names)}):</b> "
                        + _safe(", ".join(missing_names[:30]))
                        + ("..." if len(missing_names) > 30 else ""),
                        styles["small"],
                    )
                )
                story.append(Spacer(1, 4))

            wf_rows: List[List[Any]] = [
                [
                    Paragraph("Constituent &amp; Source", styles["cell_bold"]),
                    Paragraph("SMILES", styles["cell_bold"]),
                    Paragraph("Predicted Class &amp; 3-Class Probabilities", styles["cell_bold"]),
                    Paragraph("Applicability &amp; Top SHAP", styles["cell_bold"]),
                ]
            ]
            for cp in analysis_result.get("constituent_predictions") or []:
                cprobs = cp.get("research_probabilities") or {}
                cp0 = float(cprobs.get("class_0_negative", 0.0)) * 100.0
                cp1 = float(cprobs.get("class_1_positive", 0.0)) * 100.0
                cp2 = float(cprobs.get("class_2_non_significant", 0.0)) * 100.0
                top_sh = ", ".join(
                    f"{s.get('feature')} ({s.get('impact'):+.3f})"
                    for s in (cp.get("top_contributing_features") or [])[:3]
                )
                capp = (cp.get("applicability") or {}).get("status") or "Coverage unknown"
                wf_rows.append(
                    [
                        Paragraph(
                            f"<b>{_safe(cp.get('constituent_name'))}</b><br/>"
                            f"{_safe(cp.get('data_source'))} ({_safe(cp.get('source_id'))})",
                            styles["small"],
                        ),
                        Paragraph(_safe(cp.get("smiles")), styles["mono"]),
                        Paragraph(
                            f"<b>{_safe(cp.get('class_name'))}</b><br/>"
                            f"Neg {cp0:.1f}% | Pos {cp1:.1f}% | Non-Sig {cp2:.1f}%",
                            styles["small"],
                        ),
                        Paragraph(
                            f"{_safe(capp)}<br/>Top SHAP: {_safe(top_sh)}",
                            styles["small"],
                        ),
                    ]
                )
            story.append(
                _standard_table(
                    wf_rows,
                    [usable_w * 0.22, usable_w * 0.25, usable_w * 0.25, usable_w * 0.28],
                )
            )
            story.append(Spacer(1, 8))
        else:
            # 7. All 18 Extracted MOE Features
            story.append(Paragraph("3. All 18 Extracted RDKit MOE Interaction Features", styles["h2"]))
            feats = analysis_result.get("extracted_features") or {}
            feat_items = list(feats.items())
            feat_rows: List[List[Any]] = [
                [
                    Paragraph("Feature", styles["cell_bold"]),
                    Paragraph("Value", styles["cell_bold"]),
                    Paragraph("Feature", styles["cell_bold"]),
                    Paragraph("Value", styles["cell_bold"]),
                ]
            ]
            half = (len(feat_items) + 1) // 2
            for i in range(half):
                left_name, left_val = feat_items[i]
                if i + half < len(feat_items):
                    right_name, right_val = feat_items[i + half]
                    r_n = Paragraph(_safe(right_name), styles["mono"])
                    r_v = Paragraph(f"{float(right_val):.3f}", styles["mono"])
                else:
                    r_n = Paragraph("", styles["mono"])
                    r_v = Paragraph("", styles["mono"])
                feat_rows.append(
                    [
                        Paragraph(_safe(left_name), styles["mono"]),
                        Paragraph(f"{float(left_val):.3f}", styles["mono"]),
                        r_n,
                        r_v,
                    ]
                )
            story.append(
                _standard_table(
                    feat_rows,
                    [usable_w * 0.34, usable_w * 0.16, usable_w * 0.34, usable_w * 0.16],
                )
            )
            story.append(Spacer(1, 8))

            # 8–9. Top Contributing Features & All 18 Real SHAP Values
            story.append(Paragraph("4. Real SHAP TreeExplainer Feature Contributions", styles["h2"]))
            story.append(
                Paragraph(
                    f"Explained predicted class: <b>{_safe(analysis_result.get('class_name'))}</b>. "
                    "SHAP values show mathematical model feature attributions and are NOT biological mechanisms.",
                    styles["small"],
                )
            )
            story.append(Spacer(1, 3))

            top_list = analysis_result.get("top_contributing_features") or []
            if top_list:
                top_line = " &nbsp;|&nbsp; ".join(
                    f"<b>{escape(str(item.get('feature')))}</b>: {float(item.get('impact', 0.0)):+.4f}"
                    for item in top_list
                )
                story.append(Paragraph(f"Top 5 Contributing Features: {top_line}", styles["body"]))

            shap_rows: List[List[Any]] = [
                [
                    Paragraph("Feature", styles["cell_bold"]),
                    Paragraph("Extracted Value", styles["cell_bold"]),
                    Paragraph("SHAP Impact", styles["cell_bold"]),
                    Paragraph("Direction", styles["cell_bold"]),
                ]
            ]
            for attr in analysis_result.get("shap_attributions") or []:
                imp = float(attr.get("impact") or 0.0)
                fval = attr.get("feature_value")
                shap_rows.append(
                    [
                        Paragraph(_safe(attr.get("feature")), styles["mono"]),
                        Paragraph(f"{float(fval):.3f}" if fval is not None else "—", styles["mono"]),
                        Paragraph(f"{imp:+.4f}", styles["mono"]),
                        Paragraph(
                            "Towards predicted class" if imp >= 0 else "Away from predicted class",
                            styles["small"],
                        ),
                    ]
                )
            story.append(
                _standard_table(
                    shap_rows,
                    [usable_w * 0.36, usable_w * 0.18, usable_w * 0.18, usable_w * 0.28],
                )
            )
            story.append(Spacer(1, 8))

        # ── 10. Retrieved Clinical & Research Evidence ─────────────────────────
        ev_sec_num = "4" if is_whole_food else "5"
        story.append(Paragraph(f"{ev_sec_num}. Retrieved Clinical &amp; Research Evidence", styles["h2"]))
        if evidence_result:
            story.append(
                Paragraph(
                    f"<b>Strongest Evidence Level:</b> {_safe(evidence_result.get('strongest_evidence_type'))} &nbsp;|&nbsp; "
                    f"<b>Direct Pair Records:</b> {int(evidence_result.get('direct_pair_count') or 0)} &nbsp;|&nbsp; "
                    f"<b>Human Clinical Evidence Exists:</b> {'Yes' if evidence_result.get('human_clinical_evidence_exists') else 'No'}",
                    styles["body"],
                )
            )
            story.append(Paragraph(_safe(evidence_result.get("evidence_summary")), styles["body"]))

            if evidence_result.get("source_disagreement"):
                story.append(
                    Paragraph(
                        f"<b>Source Disagreement Noted:</b> {_safe(evidence_result.get('source_disagreement'))}",
                        styles["body"],
                    )
                )

            ev_items = evidence_result.get("items") or []
            if ev_items:
                ev_rows: List[List[Any]] = [
                    [
                        Paragraph("Classification &amp; Pair Match", styles["cell_bold"]),
                        Paragraph("Source Details, Summary &amp; Link", styles["cell_bold"]),
                    ]
                ]
                for it in ev_items[:10]:
                    ids_line = []
                    if it.get("pmid"):
                        ids_line.append(f"PMID: {it['pmid']}")
                    if it.get("doi"):
                        ids_line.append(f"DOI: {it['doi']}")
                    id_str = " · ".join(ids_line) if ids_line else "Regulatory / Health Record"
                    link_str = _safe_url_link(it.get("url"), it.get("url"))
                    ev_rows.append(
                        [
                            Paragraph(
                                f"<b>{_safe(it.get('evidence_type'))}</b><br/>"
                                f"{_safe(it.get('source_type'))}<br/>"
                                f"Directly discusses pair: {'Yes' if it.get('directly_discusses_pair') else 'No'}",
                                styles["small"],
                            ),
                            Paragraph(
                                f"<b>{_safe(it.get('title'))}</b><br/>"
                                f"{_safe(it.get('authors_or_organization'))} ({_safe(it.get('year'))}) · {_safe(id_str)}<br/>"
                                f"{_safe(it.get('summary'))}<br/>"
                                f"Reference URL: {link_str}",
                                styles["small"],
                            ),
                        ]
                    )
                story.append(_standard_table(ev_rows, [usable_w * 0.28, usable_w * 0.72]))
            else:
                story.append(Paragraph("No external research citations were retrieved for this pair.", styles["small"]))
        else:
            story.append(Paragraph("Evidence retrieval data was not supplied for this export.", styles["small"]))
        story.append(Spacer(1, 8))

        # ── 11. Interaction Management Assistant ───────────────────────────────
        mgmt_sec_num = "5" if is_whole_food else "6"
        story.append(Paragraph(f"{mgmt_sec_num}. Interaction Management Assistant (Educational)", styles["h2"]))
        if management_result:
            und = management_result.get("understanding") or {}
            story.append(Paragraph(f"<b>Understanding:</b> {_safe(und.get('simple_explanation'))}", styles["body"]))
            story.append(Paragraph(f"<b>Human Clinical Evidence:</b> {_safe(und.get('human_clinical_evidence'))}", styles["body"]))

            mechs = und.get("known_mechanisms") or []
            if mechs:
                for m in mechs:
                    src_link = _safe_url_link(m.get("source_url"), m.get("source_title"))
                    story.append(
                        Paragraph(
                            f"• <b>Evidence-Supported Mechanism:</b> {_safe(m.get('statement'))} ({src_link})",
                            styles["small"],
                        )
                    )

            for un in und.get("uncertainty_notes") or []:
                story.append(Paragraph(f"• <b>Uncertainty Note:</b> {_safe(un)}", styles["small"]))

            sugg_list = management_result.get("management_suggestions") or []
            if sugg_list:
                story.append(Spacer(1, 3))
                story.append(Paragraph("<b>Evidence-Backed Management Guidance:</b>", styles["body"]))
                for sg in sugg_list:
                    src = _safe_url_link(sg.get("source_url"), sg.get("source_title")) if sg.get("source_url") else _safe(sg.get("source_title"))
                    story.append(
                        Paragraph(
                            f"• <b>{_safe(sg.get('title'))}:</b> {_safe(sg.get('detail'))} [Source: {src}]",
                            styles["small"],
                        )
                    )

            alts = management_result.get("alternative_foods") or []
            if alts:
                story.append(Spacer(1, 3))
                story.append(Paragraph("<b>Evidence-Supported Food Alternatives:</b>", styles["body"]))
                for alt in alts:
                    src = _safe_url_link(alt.get("source_url"), alt.get("source_title"))
                    story.append(
                        Paragraph(
                            f"• <b>{_safe(alt.get('alternative_food'))}:</b> {_safe(alt.get('reason'))} [Source: {src}]",
                            styles["small"],
                        )
                    )
            else:
                story.append(
                    Paragraph(
                        f"<b>Food Alternatives:</b> {_safe(management_result.get('alternative_foods_note'))}",
                        styles["small"],
                    )
                )

            qs = management_result.get("questions_for_clinician") or []
            if qs:
                story.append(Spacer(1, 3))
                story.append(Paragraph("<b>Questions for a Healthcare Professional:</b>", styles["body"]))
                for idx, q in enumerate(qs, start=1):
                    story.append(Paragraph(f"{idx}. {_safe(q)}", styles["small"]))
        else:
            story.append(Paragraph("Management assistant details were not supplied for this export.", styles["small"]))
        story.append(Spacer(1, 8))

        # ── 12. Limitations & Safety Notice ────────────────────────────────────
        lim_sec_num = "6" if is_whole_food else "7"
        story.append(Paragraph(f"{lim_sec_num}. Scientific Limitations &amp; Safety Notice", styles["h2"]))
        disclaimer_tbl = Table(
            [
                [
                    Paragraph(
                        f"<b>Safety Notice:</b> {escape(SAFETY_NOTICE)}<br/><br/>"
                        f"<b>Model &amp; Scientific Limitations:</b> {escape(RESEARCH_LIMITATIONS_TEXT)}",
                        styles["small"],
                    )
                ]
            ],
            colWidths=[usable_w],
        )
        disclaimer_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), AMBER_BG),
                    ("BOX", (0, 0), (-1, -1), 0.75, AMBER_BORDER),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )
        story.append(disclaimer_tbl)

        doc.build(story, canvasmaker=_NumberedCanvas)
        return buf.getvalue()


pdf_service = PDFReportService()
