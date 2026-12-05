"""Collector extractors: fake-mode parsing (EN / BM / Manglish), file profiles, and OpenAI mapping."""

from __future__ import annotations

from datetime import date

import pytest

from backend.config import Settings
from susunai_agents.extraction import (
    CollectorError,
    CollectorOutput,
    FakeExtractor,
    FieldOut,
    OpenAIExtractor,
    get_extractor,
    parse_text_note,
    to_extraction,
)

TODAY = date(2026, 12, 2)


@pytest.mark.parametrize(
    ("text", "party", "amount", "direction", "category", "tx_type"),
    [
        ("Isi minyak Petronas rm86.40 semalam", "Petronas", 8_640, "out", "Fuel", "expense"),
        ("grab pi pasar borong ambil sayur rm18", "Grab", 1_800, "out", "Transport", "expense"),
        ("Tadi beli ais batu kat Kedai Ah Seng RM 24.50, bayar cash.", "Kedai Ah Seng", 2_450, "out", "Ingredients", "expense"),
        ("beli 3kg ayam dari Ayam Segar 45 ringgit", "Ayam Segar", 4_500, "out", "Ingredients", "expense"),
        ("Customer Restoran Selera transfer RM 1,200 DuitNow untuk catering order.", "Restoran Selera", 120_000, "in", "Sales", "income"),
        ("Ali minta advance gaji RM500", "Ali", 50_000, "out", "Salary advance", "claim"),
        ("Paid TNB bill RM 412.30 for November", "TNB", 41_230, "out", "Utilities", "expense"),
    ],
)
def test_parse_text_note_multilingual(text, party, amount, direction, category, tx_type) -> None:
    ex = parse_text_note(text, doc_kind="text_note", today=TODAY)
    assert ex.counterparty_name == party
    assert ex.amount_sen == amount and isinstance(ex.amount_sen, int)
    assert ex.direction == direction
    assert ex.category == category
    assert ex.tx_type == tx_type


def test_parse_dates_and_refs() -> None:
    assert parse_text_note("Shell RM 50 semalam", doc_kind="text_note", today=TODAY).date == date(2026, 12, 1)
    assert parse_text_note("Shell RM 50 on 28/11", doc_kind="text_note", today=TODAY).date == date(2026, 11, 28)
    ex = parse_text_note("bayar invoice INV-311 Syarikat Maju RM 1,250.80", doc_kind="text_note", today=TODAY)
    assert (ex.reference_no, ex.counterparty_name, ex.amount_sen) == ("INV-311", "Syarikat Maju", 125_080)


def test_missing_amount_has_low_confidence_and_missing_field() -> None:
    ex = parse_text_note("bayar Ah Seng untuk ais", doc_kind="text_note", today=TODAY)
    assert ex.amount_sen == 0 and ex.confidence < 0.5
    total = next(f for f in ex.fields if f.key == "amount_sen")
    assert total.clarity == "Missing"
    assert "couldn't find an amount" in ex.rationale


async def test_fake_file_profiles() -> None:
    fx = FakeExtractor(today=TODAY)
    mydin = await fx.extract_file(data=b"%PDF", filename="mydin-faded-receipt.pdf", media_type="application/pdf", note=None)
    assert mydin.alternatives_sen == [14_850, 19_850]
    assert mydin.confidence < 0.92
    assert [f.clarity for f in mydin.fields if f.key == "amount_sen"] == ["Ambiguous"]
    assert mydin.summary_line == "One page, 3 items. 4 of 5 fields were clear."

    inv = await fx.extract_file(data=b"%PDF", filename="Syarikat-Maju-INV-204.pdf", media_type="application/pdf", note="urgent")
    assert (inv.counterparty_name, inv.reference_no, inv.amount_sen, inv.doc_kind) == ("Syarikat Maju", "INV-204", 388_000, "invoice")
    assert "urgent" in (inv.description or "")

    a = await fx.extract_file(data=b"\x89PNG-one", filename="IMG_1.png", media_type="image/png", note=None)
    b = await fx.extract_file(data=b"\x89PNG-one", filename="IMG_1.png", media_type="image/png", note=None)
    assert a.amount_sen == b.amount_sen and 1_000 <= a.amount_sen < 16_000  # deterministic per bytes


async def test_fake_transcription_is_deterministic() -> None:
    fx = FakeExtractor(today=TODAY)
    t1 = await fx.transcribe(data=b"abc", filename="n.webm", media_type="audio/webm")
    t2 = await fx.transcribe(data=b"abc", filename="n.webm", media_type="audio/webm")
    assert t1 == t2 and "RM" in t1


def _out(**over) -> CollectorOutput:
    base = dict(
        is_financial_document=True,
        not_financial_reason=None,
        doc_kind="receipt",
        tx_type="expense",
        counterparty_name="Mydin",
        date="2026-11-28",
        currency="MYR",
        amount_sen=14_850,
        alternative_amounts_sen=[19_850],
        direction="out",
        category="Packaging",
        reference_no="0081-4471",
        description="Boxes, cups, lids",
        item_count=3,
        confidence=0.9,
        fields=[
            FieldOut(key="counterparty_name", label="Merchant", value="Mydin", clarity="Clear", note=None),
            FieldOut(key="reference_no", label="Receipt no.", value="0081-4471", clarity="Ambiguous", note="smudged"),
            FieldOut(key="other", label="SST", value="RM 0.00", clarity="Clear", note=None),
        ],
        rationale="Total is faded.",
        title_hint="faded receipt",
        document_warning="Total is faded",
        line_items=[],
        po_reference=None,
    )
    base.update(over)
    return CollectorOutput(**base)


def test_to_extraction_normalises_model_output() -> None:
    ex = to_extraction(_out(), doc_kind_hint=None, model="gpt-test")
    assert ex.alternatives_sen == [14_850, 19_850]  # best reading merged into alternatives
    assert ex.confidence == 0.75  # ambiguous totals are capped below auto-post
    assert ex.currency == "MYR"
    assert ex.date == date(2026, 11, 28)
    ref = next(f for f in ex.fields if f.key == "reference_no")
    assert (ref.clarity, ref.note) == ("Ambiguous", "smudged")
    assert any(f.label == "SST" for f in ex.fields)

    clean = to_extraction(_out(alternative_amounts_sen=[], confidence=1.7, date="bad"), doc_kind_hint="voice_note", model="m")
    assert clean.alternatives_sen == [] and clean.confidence == 1.0 and clean.date is None
    assert clean.doc_kind == "voice_note"

    none_amount = to_extraction(_out(amount_sen=None, alternative_amounts_sen=[]), doc_kind_hint=None, model="m")
    assert none_amount.amount_sen == 0 and none_amount.confidence <= 0.4


def test_collector_output_schema_is_strict_compatible() -> None:
    from agents import AgentOutputSchema

    schema = AgentOutputSchema(CollectorOutput).json_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(CollectorOutput.model_fields)


def test_get_extractor_by_provider() -> None:
    assert get_extractor(Settings(model_provider="fake")).name == "fake"
    with pytest.raises(CollectorError, match="OPENAI_API_KEY"):
        get_extractor(Settings(model_provider="openai", openai_api_key=""))
    with pytest.raises(CollectorError, match="Unknown MODEL_PROVIDER"):
        get_extractor(Settings(model_provider="llama"))


async def test_openai_extractor_builds_multimodal_input(monkeypatch) -> None:
    """OpenAI mode without network: Runner.run is stubbed, we check the SDK input we send."""
    import agents

    captured: dict = {}

    class _Result:
        def final_output_as(self, cls, raise_if_incorrect_type=False):
            return _out(alternative_amounts_sen=[], confidence=0.97)

    async def fake_run(agent, input, **kwargs):  # noqa: A002
        captured["agent"] = agent
        captured["input"] = input
        captured["kwargs"] = kwargs
        return _Result()

    monkeypatch.setattr(agents.Runner, "run", staticmethod(fake_run))
    ex_ = OpenAIExtractor(Settings(model_provider="openai", openai_api_key="sk-test", openai_model_default="gpt-test"))

    pdf = await ex_.extract_file(data=b"%PDF-1.4", filename="inv.pdf", media_type="application/pdf", note=None)
    content = captured["input"][0]["content"]
    assert content[1]["type"] == "input_file" and content[1]["file_data"].startswith("data:application/pdf;base64,")
    assert captured["agent"].output_type is CollectorOutput
    assert captured["agent"].model == "gpt-test"
    assert captured["kwargs"]["run_config"].tracing_disabled is True
    assert pdf.model == "gpt-test" and pdf.confidence == 0.97

    await ex_.extract_file(data=b"\xff\xd8\xff", filename="r.jpg", media_type="image/jpeg", note="lunch")
    content = captured["input"][0]["content"]
    assert content[1]["type"] == "input_image" and content[1]["image_url"].startswith("data:image/jpeg;base64,")
    assert "lunch" in content[0]["text"]

    txt = await ex_.extract_text(text="bayar Ah Seng RM 20", doc_kind="voice_note")
    assert txt.doc_kind == "voice_note"


async def test_openai_errors_surface_as_collector_error(monkeypatch) -> None:
    import agents

    async def boom(*a, **k):
        raise RuntimeError("401 invalid key")

    monkeypatch.setattr(agents.Runner, "run", staticmethod(boom))
    ex_ = OpenAIExtractor(Settings(model_provider="openai", openai_api_key="sk-test"))
    with pytest.raises(CollectorError, match="401"):
        await ex_.extract_text(text="x RM 1")


def test_non_financial_images_are_refused() -> None:
    from susunai_agents.extraction import NotAFinancialDocument, check_financial

    # what gpt-4.1-mini returned for a screenshot of an AI benchmark chart sent on Telegram
    chart = _out(is_financial_document=False, not_financial_reason="a chart of AI model rankings", counterparty_name=None,
                 amount_sen=None, alternative_amounts_sen=[], reference_no=None)  # fmt: skip
    with pytest.raises(NotAFinancialDocument) as exc:
        check_financial(chart)
    assert exc.value.reason == "a chart of AI model rankings"
    # even if the model forgets the flag, an upload with nothing to file is refused
    empty = _out(counterparty_name=None, amount_sen=None, alternative_amounts_sen=[], reference_no=None)
    with pytest.raises(NotAFinancialDocument, match="nothing with an amount"):
        check_financial(empty)
    check_financial(_out())  # a real (faded) receipt passes
    check_financial(_out(counterparty_name=None, reference_no=None))  # an amount alone is still worth filing


async def test_openai_extractor_refuses_a_chart(monkeypatch) -> None:
    import agents

    from susunai_agents.extraction import NotAFinancialDocument

    class _Result:
        def final_output_as(self, cls, raise_if_incorrect_type=False):
            return _out(is_financial_document=False, not_financial_reason="a selfie", amount_sen=None,
                        alternative_amounts_sen=[], counterparty_name=None, reference_no=None)  # fmt: skip

    async def fake_run(agent, input, **kwargs):  # noqa: A002
        return _Result()

    monkeypatch.setattr(agents.Runner, "run", staticmethod(fake_run))
    ex_ = OpenAIExtractor(Settings(model_provider="openai", openai_api_key="sk-test"))
    with pytest.raises(NotAFinancialDocument, match="a selfie"):
        await ex_.extract_file(data=b"\xff\xd8\xff", filename="photo.jpg", media_type="image/jpeg", note=None)


def test_foreign_currency_is_retained_without_posting_a_ringgit_amount() -> None:
    extraction = to_extraction(_out(currency="SGD"), doc_kind_hint=None, model="gpt-test")
    assert extraction.to_json()["currency"] == "SGD"
    assert extraction.amount_sen == 0
    assert extraction.alternatives_sen == []
