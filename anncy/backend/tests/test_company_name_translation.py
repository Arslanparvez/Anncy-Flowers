from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import core
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.services import company_names as names, ledger
from app.services.company_catalogue import CompanyCreate

ACTOR = {"id": "translation-test", "role": "employee", "active": True, "access_mode": "mvp"}


@pytest.fixture
def db(monkeypatch):
    database = MemoryDB()
    monkeypatch.setattr(core, "get_db", lambda: database)
    monkeypatch.setattr(ledger, "get_db", lambda: database)
    monkeypatch.setattr(ledger, "atomic", atomic)
    original_translate = names.translate_name
    original_translate.cache_clear()
    yield database
    original_translate.cache_clear()


@pytest.mark.parametrize("supplied,expected", [({"name_en": "Green Flowers"}, "ar"), ({"name_ar": "الزهور الخضراء"}, "en")])
def test_either_language_is_generated_and_original_retry_survives_provider_outage(db, monkeypatch, supplied, expected):
    translation = Mock(return_value="الزهور الخضراء" if expected == "ar" else "Green Flowers")
    monkeypatch.setattr(names, "translate_name", translation)
    payload = {**supplied, "products": [{"name_en": "Rose", "sale_price_fils": 1000}]}
    headers = {"Idempotency-Key": "automatic-company-name"}
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            response = client.post("/pos/companies", json=payload, headers=headers)
            assert response.status_code == 201, response.text
            assert response.json()["name_en"] == "Green Flowers"
            assert response.json()["name_ar"] == "الزهور الخضراء"
            assert translation.call_args.args[1] == expected
            before = deepcopy(db.data)
            translation.side_effect = HTTPException(503, "Unavailable")
            assert client.post("/pos/companies", json=payload, headers=headers).json() == response.json()
            assert translation.call_count == 1
            assert db.data == before
            assert client.post("/pos/companies", json={**payload, "prefix": "OTHER"}, headers=headers).status_code == 409
    finally:
        app.dependency_overrides.pop(core.current_user, None)


def test_entered_bilingual_names_are_preserved_without_translation(db, monkeypatch):
    translator = Mock(side_effect=AssertionError("Do not overwrite entered names"))
    monkeypatch.setattr(names, "translate_name", translator)
    body = CompanyCreate(name_en="Anncy Flowers", name_ar="أنسي للزهور", products=[{"name_en": "Rose", "sale_price_fils": 1000}])
    assert names.complete_names(body).model_dump() == body.model_dump()
    translator.assert_not_called()


def test_translation_failure_does_not_create_partial_company_records(db, monkeypatch):
    monkeypatch.setattr(names, "translate_name", Mock(side_effect=HTTPException(503, "Automatic translation unavailable")))
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            response = client.post("/pos/companies", json={"name_en": "Green Flowers", "products": [{"name_en": "Rose", "sale_price_fils": 1000}]},
                headers={"Idempotency-Key": "translation-unavailable"})
            assert response.status_code == 503
            assert not db.data
    finally:
        app.dependency_overrides.pop(core.current_user, None)


@pytest.mark.parametrize("values", [{}, {"name_en": " "}, {"name_ar": " "}, {"name_en": "A"}, {"name_ar": "أ"}])
def test_company_needs_a_nonempty_name_in_at_least_one_language(values):
    with pytest.raises(ValidationError):
        CompanyCreate(**values, products=[{"name_en": "Rose", "sale_price_fils": 1000}])


def test_local_translation_is_cached_without_external_service_calls(db, monkeypatch):
    monkeypatch.setattr(core, "initialize_firebase", Mock(side_effect=AssertionError("Translation must stay offline")))
    translator, tokenizer = Mock(), Mock()
    tokenizer.encode.return_value = ["source-token"]
    tokenizer.decode.return_value = "شركة الورود & الزهور"
    translator.translate_batch.return_value = [SimpleNamespace(hypotheses=[["translated-token"]])]
    loader = Mock(return_value=(translator, tokenizer))
    monkeypatch.setattr(names, "load_model", loader)
    assert names.translate_name("Roses & Flowers", "ar") == "شركة الورود & الزهور"
    assert names.translate_name("Roses & Flowers", "ar") == "شركة الورود & الزهور"
    assert translator.translate_batch.call_count == 1
    assert loader.call_args.args == ("en", "ar")


def test_missing_local_models_have_a_readable_fallback(db, monkeypatch):
    monkeypatch.setattr(names, "load_model", Mock(side_effect=FileNotFoundError("Models missing")))
    with pytest.raises(HTTPException) as error:
        names.translate_name("Green Flowers", "ar")
    assert error.value.status_code == 503
    assert "enter both company names" in error.value.detail


@pytest.mark.parametrize("source,target,candidates,expected", [
    ("Example Digital", "ar", ["Example Digital", "مثال رقمي"], "مثال رقمي"),
    ("EXAMPLE DIGITAL", "ar", ["example digital", "123", "٠١٢", "مثال رقمي"], "مثال رقمي"),
    ("شركة الورود", "en", ["شركة الورود", "Rose Company"], "Rose Company"),
])
def test_copied_source_is_skipped_in_favor_of_a_target_language_suggestion(db, monkeypatch, source, target, candidates, expected):
    translator, tokenizer = Mock(), Mock()
    tokenizer.encode.return_value = ["source-token"]
    translator.translate_batch.return_value = [SimpleNamespace(hypotheses=[[str(index)] for index in range(len(candidates))])]
    tokenizer.decode.side_effect = lambda tokens: candidates[int(tokens[0])]
    monkeypatch.setattr(names, "load_model", Mock(return_value=(translator, tokenizer)))
    assert names.translate_name(source, target) == expected


@pytest.mark.parametrize("target,candidates", [("ar", ["Example Digital", "EXAMPLE DIGITAL", "123", "٠١٢"]),
                                              ("en", ["شركة الورود", "١٢٣", "123"])])
def test_wrong_script_results_require_manual_entry_instead_of_false_success(db, monkeypatch, target, candidates):
    translator, tokenizer = Mock(), Mock()
    translator.translate_batch.return_value = [SimpleNamespace(hypotheses=[[str(index)] for index in range(len(candidates))])]
    tokenizer.decode.side_effect = lambda tokens: candidates[int(tokens[0])]
    monkeypatch.setattr(names, "load_model", Mock(return_value=(translator, tokenizer)))
    with pytest.raises(HTTPException) as error:
        names.translate_name("Example Digital" if target == "ar" else "شركة الورود", target)
    assert error.value.status_code == 422
    assert "enter it manually" in error.value.detail


@pytest.mark.parametrize("text,target,expected", [("Green Flowers", "ar", "الخضراء"), ("شركة الورود", "en", "Company")])
def test_installed_models_translate_real_names_without_firebase_or_api_access(db, monkeypatch, text, target, expected):
    source = "ar" if target == "en" else "en"
    if not (names.settings.translation_models_dir / f"{source}_{target}" / "model" / "model.bin").is_file():
        pytest.skip("Install the free translation models to run the offline model check")
    monkeypatch.setattr(core, "initialize_firebase", Mock(side_effect=AssertionError("Translation must stay offline")))
    assert expected in names.translate_name(text, target)


@pytest.mark.parametrize("text,target,expected", [("Go Digital", "ar", "جو ديجيتال"),
    ("  GO   DIGITAL  ", "ar", "جو ديجيتال"), ("جو ديجيتال", "en", "Go Digital"),
    ("Anncy Flowers", "ar", "أنسي للزهور")])
def test_reviewed_brand_names_keep_the_confirmed_spelling_without_running_models(db, monkeypatch, text, target, expected):
    monkeypatch.setattr(names, "load_model", Mock(side_effect=AssertionError("Reviewed names must not be guessed")))
    assert names.translate_name(text, target) == expected


@pytest.mark.parametrize("supplied", [{"name_en": "Go Digital"}, {"name_ar": "جو ديجيتال"}])
def test_save_fills_missing_name_in_both_database_records_and_returns_saved_names(db, monkeypatch, supplied):
    monkeypatch.setattr(names, "load_model", Mock(side_effect=AssertionError("Use the approved spelling")))
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            response = client.post("/pos/companies", json={**supplied, "products": [{"name_en": "Rose", "sale_price_fils": 1000}]},
                headers={"Idempotency-Key": "backend-only-company-names"})
            assert response.status_code == 201, response.text
            company = response.json()
            assert company["name_en"] == "Go Digital" and company["name_ar"] == "جو ديجيتال"
            for collection in ("customers", "pos_company_catalogues"):
                record = db.data[f'{collection}/{company["id"]}']
                assert record["name_en"] == "Go Digital" and record["name_ar"] == "جو ديجيتال"
            saved = next(row for row in client.get("/pos/configuration").json()["customers"] if row["id"] == company["id"])
            assert saved["name_en"] == "Go Digital" and saved["name_ar"] == "جو ديجيتال"
    finally:
        app.dependency_overrides.pop(core.current_user, None)
