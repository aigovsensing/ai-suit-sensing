import pytest

from src import courtlistener as cl
from src.email_sender import _markdown_to_html
from src.new_lawsuits import _is_ai_case, _unconfirmed_list
from src.relevance import ai_related
from src.run import _merge_hits


def _lookup(monkeypatch, context, results):
    monkeypatch.setattr(cl, "_get", lambda *a, **k: {"results": results})
    monkeypatch.setattr(cl, "build_case_summary_from_docket_id", lambda did: did)
    return cl.build_case_summaries_from_docket_numbers({"1:23-cv-11195": context})


def test_korean_article_keeps_copyright_case(monkeypatch):
    results = [
        {"id": 1, "case_name": "The New York Times Company v. Microsoft Corporation", "nature_of_suit": "820 Copyright"},
        {"id": 2, "case_name": "Smith v. Acme Tools", "nature_of_suit": "365 Personal Injury"},
    ]
    assert _lookup(monkeypatch, "미확인 뉴욕타임스, 오픈AI·MS 상대 저작권 소송", results) == [1]
    assert _lookup(monkeypatch, "Smith sues Acme", results) == [2]


@pytest.mark.parametrize("description, expected", [
    ("COMPLAINT and Summons", True),
    ("COMPLAINT for Declaration of Non-Infringement", True),
    ("Petition for Order Compelling Arbitration", True),
    ("First Amended Complaint", True),
    ("DEFENDANT'S ANSWER to Complaint", False),
    ("Defendant OpenAI's Motion to Dismiss Complaint", False),
    ("ORDER on Complaint", False),
    ("Summons Issued as to Complaint", False),
])
def test_complaint_documents(description, expected):
    assert cl._is_complaint(description) is expected


def test_same_case_from_several_queries_keeps_every_document():
    complaint = {"id": 1, "description": "COMPLAINT", "snippet": "copied to train its AI models"}
    summons = {"id": 2, "description": "Summons", "snippet": ""}
    merged = _merge_hits([
        {"docket_id": 7, "caseName": "Doe v. Foo", "suitNature": "820 Copyright", "recap_documents": [complaint]},
        {"docket_id": 7, "caseName": "Doe v. Foo", "suitNature": "", "recap_documents": [summons, complaint]},
        {"docket_id": 8, "caseName": "Doe v. Foo", "recap_documents": None},
    ])
    assert [h["docket_id"] for h in merged] == [7, 8]
    assert merged[0]["recap_documents"] == [complaint, summons]
    assert merged[0]["suitNature"] == "820 Copyright"
    assert _is_ai_case(merged[0])


def test_folded_list_is_readable_in_email():
    lines = _unconfirmed_list([{"caseName": "A <b> & B v. C", "docketNumber": "1:26-cv-1",
                                "docket_absolute_url": "/docket/1/a/", "_date_filed": "2026-12-30"}])
    body = _markdown_to_html("\n".join(["## 3. 신규 소송", *lines, "", "**다음 문단**"]))
    assert "](https://" not in body
    assert "/docket/1/a/" in body and "A &lt;b&gt; &amp; B v. C (1:26-cv-1)" in body
    assert "**다음 문단**" not in body


@pytest.mark.parametrize("name", [
    "Philanthropic Trust v. Smith", "Regenerative Medicine LLC", "Slovo v. Doe", "Clearview School District"])
def test_names_that_only_look_like_ai(name):
    assert not ai_related(name)
