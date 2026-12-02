"""Free offline English/Arabic name suggestions using local Argos models."""
from functools import lru_cache
import json
from pathlib import Path
from threading import Lock
import unicodedata

from fastapi import HTTPException
from ..config import settings
from ..pos_catalogue import COMPANY, CUSTOMERS

_model_lock = Lock()


def has_target_letters(value: str, language: str):
    script = "ARABIC" if language == "ar" else "LATIN"
    return any(unicodedata.category(char).startswith("L") and script in unicodedata.name(char, "")
               for char in value)


@lru_cache(maxsize=1)
def approved_names():
    glossary = Path(__file__).resolve().parents[1] / "assets" / "company-name-glossary.json"
    return json.loads(glossary.read_text(encoding="utf-8")) + [COMPANY, *CUSTOMERS]


def approved_name(name: str, target_language: str):
    source_field = "name_ar" if target_language == "en" else "name_en"
    target_field = f"name_{target_language}"
    normalize = lambda value: " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    wanted = normalize(name)
    return next((row[target_field] for row in approved_names()
                 if row.get(source_field) and normalize(row[source_field]) == wanted), None)


@lru_cache(maxsize=2)
def load_model(source: str, target: str):
    import ctranslate2
    import sentencepiece

    root = settings.translation_models_dir / f"{source}_{target}"
    if not (root / "model" / "model.bin").is_file() or not (root / "sentencepiece.model").is_file():
        raise FileNotFoundError("Offline translation models have not been installed")
    translator = ctranslate2.Translator(str(root / "model"), device="cpu", compute_type="int8",
                                       inter_threads=1, intra_threads=2)
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(root / "sentencepiece.model"))
    return translator, tokenizer


@lru_cache(maxsize=512)
def translate_name(name: str, target_language: str):
    # Registered brand names use a reviewed spelling, not a literal phrase
    # translation. Names explicitly provided in both languages are untouched.
    reviewed = approved_name(name, target_language)
    if reviewed:
        return reviewed
    source = "ar" if target_language == "en" else "en"
    try:
        with _model_lock:
            translator, tokenizer = load_model(source, target_language)
        tokens = tokenizer.encode(name, out_type=str)
        result = translator.translate_batch([tokens], beam_size=8, num_hypotheses=8, max_input_length=256,
                                            max_decoding_length=256, replace_unknowns=True)[0]
        # Brand-like text can rank a verbatim source copy above a translation.
        # Choose the best usable target-language candidate instead of silently
        # filling the other language with that copy.
        for hypothesis in result.hypotheses:
            candidate = tokenizer.decode(hypothesis).strip()
            if (2 <= len(candidate) <= 200 and candidate.casefold() != name.strip().casefold()
                    and has_target_letters(candidate, target_language)):
                return candidate
        language = "Arabic" if target_language == "ar" else "English"
        raise HTTPException(422, f"Could not generate the company name in {language}. Please enter it manually.")
    except (ImportError, OSError, RuntimeError, ValueError, IndexError, TypeError) as exc:
        raise HTTPException(503, "Offline name translation is unavailable. Please enter both company names, or retry after the language models are installed.") from exc


def complete_names(body):
    from .company_catalogue import CompanyCreate
    values = body.model_dump()
    if not body.name_en:
        values["name_en"] = translate_name(body.name_ar, "en")
    if not body.name_ar:
        values["name_ar"] = translate_name(body.name_en, "ar")
    return CompanyCreate.model_validate(values)
