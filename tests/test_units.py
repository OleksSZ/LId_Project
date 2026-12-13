import datetime
import io

import pytest
from openpyxl import load_workbook

from app.ai.evaluator import rule_based_evaluation
from app.ai.llm import LLMError, parse_json_reply
from app.audit.analyzer import is_own_site, parse_page, score_audit
from app.audit.fetcher import FetchResult
from app.export.xlsx import export_run
from app.models import Business, Run, RunParams
from app.niches import resolve_niche
from app.outreach.sms import normalize_ua_phone, sms_segments
from app.pipeline import build_leads
from app.sources.osm import build_query, parse_element

GOOD_HTML = """<!DOCTYPE html><html lang="uk"><head>
<title>Стоматологія Посмішка</title>
<meta name="description" content="Лікування зубів у Києві">
<meta name="viewport" content="width=device-width">
<script async src="https://www.googletagmanager.com/gtag/js?id=G-ABC123"></script>
<script src="//code.jivosite.com/widget/xyz"></script>
<link rel="stylesheet" href="/wp-content/themes/x/style.css">
<script type="application/ld+json">{"@type":"Dentist"}</script>
</head><body>
<h1>Посмішка</h1>
<a href="tel:+380671234567">+38 (067) 123-45-67</a>
<a href="https://instagram.com/smile">Instagram</a>
<form class="wpcf7-form"><input name="your-phone" type="tel"><textarea></textarea></form>
<a href="https://altegio.com/book">Онлайн-запис</a>
<footer>© 2018–2026 Посмішка, info@smile.ua</footer>
</body></html>"""

BAD_HTML = """<html><head><title>СТО</title></head><body><p>Ремонт авто. Тел 044 123 45 67</p>
<form role="search"><input name="s"></form><footer>© 2015</footer></body></html>"""


def fetched(html: str, url: str = "https://smile.ua/") -> FetchResult:
    return FetchResult(url=url, final_url=url, status_code=200, html=html, elapsed_ms=800,
                       size_bytes=len(html.encode()), ssl_valid=url.startswith("https"))


def test_detects_tools_and_features():
    audit = parse_page(fetched(GOOD_HTML))
    assert audit.ok
    assert audit.tools["platform"] == ["WordPress"]
    assert "JivoChat" in audit.tools["chat"]
    assert "Google Analytics 4" in audit.tools["analytics"]
    assert "Altegio" in audit.tools["booking"]
    assert audit.has_contact_form and audit.has_viewport and audit.has_schema and audit.has_click_to_call
    assert audit.copyright_year == 2026
    assert audit.emails_found == ["info@smile.ua"]
    assert "instagram" in audit.socials_found


def test_search_form_is_not_a_contact_form():
    audit = parse_page(fetched(BAD_HTML, "http://sto.example/"))
    assert not audit.has_contact_form
    assert not audit.https
    assert audit.copyright_year == 2015


def test_rule_score_rewards_good_site_and_penalizes_bad():
    good = parse_page(fetched(GOOD_HTML))
    good.has_sitemap = True
    bad = parse_page(fetched(BAD_HTML, "http://sto.example/"))
    today = datetime.date(2026, 12, 1)
    score_audit(good, booking_relevant=True, today=today)
    score_audit(bad, booking_relevant=True, today=today)
    assert good.tech_score >= 85
    assert bad.tech_score <= 30
    assert any("HTTPS" in i for i in bad.issues)
    assert any("2015" in i for i in bad.issues)


def test_unreachable_site_scores_zero():
    audit = parse_page(FetchResult(url="https://dead.example", error="Тайм-аут"))
    score_audit(audit, booking_relevant=False)
    assert audit.tech_score == 0 and not audit.ok


@pytest.mark.parametrize("raw,expected", [
    ("+380 67 123 45 67", ("+380671234567", "mobile")),
    ("067-123-45-67", ("+380671234567", "mobile")),
    ("(044) 123-45-67", ("+380441234567", "landline")),
    ("8 050 111 22 33", ("+380501112233", "mobile")),
    ("", ("", "none")),
    ("12345", ("12345", "unknown")),
])
def test_phone_normalization(raw, expected):
    assert normalize_ua_phone(raw) == expected


def test_sms_segments_cyrillic_vs_latin():
    assert sms_segments("Hello") == (1, "GSM-7")
    assert sms_segments("а" * 70) == (1, "UCS-2")
    assert sms_segments("а" * 71) == (2, "UCS-2")
    assert sms_segments("a" * 161) == (2, "GSM-7")


def test_parse_json_reply_handles_fences_and_noise():
    assert parse_json_reply('```json\n{"score": 5}\n```') == {"score": 5}
    assert parse_json_reply('Ось результат: {"score": 7} дякую') == {"score": 7}
    with pytest.raises(LLMError):
        parse_json_reply("not json")


def test_osm_parsing_and_query():
    element = {"type": "node", "id": 1, "lat": 50.4, "lon": 30.5,
               "tags": {"name": "Зуб", "contact:phone": "+380671112233;+380441112233", "website": "zub.ua",
                        "addr:street": "Хрещатик", "addr:housenumber": "1", "contact:instagram": "https://instagram.com/zub"}}
    b = parse_element(element, "Стоматології")
    assert b.website == "https://zub.ua" and b.phone == "+380671112233"
    assert b.address == "Хрещатик 1" and b.socials["instagram"].endswith("zub")
    assert parse_element({"type": "node", "id": 2, "tags": {}}, "x") is None
    query = build_query((("amenity", "dentist"),), 3600421866, None, 50)
    assert 'area(id:3600421866)' in query and '["amenity"="dentist"]["name"](area.a)' in query


def test_social_page_instead_of_site_goes_to_no_site_segment():
    assert not is_own_site("https://www.instagram.com/zub")
    assert is_own_site("https://zub.ua")
    leads = build_leads([
        Business(id="1", source="osm", name="A", website="https://instagram.com/a", phone="0671112233"),
        Business(id="2", source="osm", name="B", website="https://b.ua"),
        Business(id="3", source="osm", name="C"),
    ])
    assert [l.segment for l in leads] == ["no_site", "with_site", "no_site"]
    assert leads[0].business.website == "" and "instagram" in leads[0].business.socials
    assert leads[0].phone_type == "mobile"


def test_custom_niche():
    assert resolve_niche("custom", "shop=bakery").osm_tags == (("shop", "bakery"),)
    assert resolve_niche("custom", "пекарня").osm_tags == ()
    with pytest.raises(ValueError):
        resolve_niche("nope")


def test_rule_evaluation_and_xlsx_export():
    leads = build_leads([
        Business(id="1", source="osm", name="Зуб", website="http://sto.example/", phone="0671112233"),
        Business(id="2", source="osm", name="Без сайту", phone="0501112233"),
    ])
    leads[0].audit = parse_page(fetched(BAD_HTML, "http://sto.example/"))
    score_audit(leads[0].audit, booking_relevant=True)
    for lead in leads:
        lead.evaluation = rule_based_evaluation(lead, "Тест")
        lead.status = "done"
        assert lead.evaluation.sms and lead.evaluation.email_body
    assert leads[0].evaluation.priority == "hot"
    assert leads[1].evaluation.priority == "hot"

    run = Run(id="r1", params=RunParams(niche="dentist", city="Київ"), status="done", leads=leads)
    wb = load_workbook(io.BytesIO(export_run(run)))
    assert wb.sheetnames == ["Підсумок", "З сайтом", "Без сайту"]
    assert wb["З сайтом"]["B2"].value == "Зуб"
    assert wb["Без сайту"]["B2"].value == "Без сайту"
    assert wb["З сайтом"].max_row == 2
