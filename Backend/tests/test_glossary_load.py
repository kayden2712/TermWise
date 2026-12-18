from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from errors import UserError
from glossary import (
    build_asr_bias_inputs,
    build_asr_prompt,
    build_hotwords,
    can_reuse_raw_pass,
    load_domain_terms,
    load_glossary,
    load_user_terms,
    merge_terms,
)
from schemas import Term


def test_load_glossary_json_and_missing_domain_warning(tmp_path: Path) -> None:
    cntt_file = tmp_path / "cntt.json"
    cntt_file.write_text(
        json.dumps(
            {
                "domain": "cntt",
                "terms": [
                    {
                        "term": "Python",
                        "variants": ["pai thon"],
                        "keep_english": True,
                        "vi_equivalent": None,
                        "source": "builtin",
                    },
                    {
                        "term": "API",
                        "variants": ["ây pi ai"],
                        "keep_english": True,
                        "vi_equivalent": "giao diện lập trình ứng dụng",
                        "source": "builtin",
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    terms = load_glossary(cntt_file)
    assert [t.term for t in terms] == ["Python", "API"]
    assert terms[0].keep_english is True

    # AT-04 / Review Focus #4: missing domain returns empty terms + Vietnamese warning
    missing_terms, warnings = load_domain_terms("thien_van", tmp_path)
    assert missing_terms == []
    assert len(warnings) == 1
    assert "thien_van" in warnings[0]

    # Review Focus #4: corrupt JSON raises UserError in Vietnamese
    broken = tmp_path / "broken.json"
    broken.write_text("{invalid json", encoding="utf-8")
    with pytest.raises(UserError) as exc_info:
        load_glossary(broken)
    assert exc_info.value.message_vi
    assert exc_info.value.hint_vi


def test_load_user_terms_csv_with_bom_and_txt(tmp_path: Path) -> None:
    csv_path = tmp_path / "excel_export.csv"
    nfd_vi = unicodedata.normalize("NFD", "học máy")
    csv_content = (
        "term,variants,keep_english,vi_equivalent\n"
        "Python,pai thon|py thon,,\n"
        "overfitting,ô vơ phít tinh,true,quá khớp\n"
        f"{nfd_vi},hoc may,false,\n"
    )
    csv_path.write_text(csv_content, encoding="utf-8-sig")

    terms = load_user_terms(csv_path)
    assert len(terms) == 3
    assert terms[0].term == "Python"
    assert terms[0].variants == ["pai thon", "py thon"]
    assert terms[0].keep_english is True  # blank keep_english -> True
    assert terms[0].source == "user"
    assert terms[1].keep_english is True
    assert terms[1].vi_equivalent == "quá khớp"
    assert terms[2].term == unicodedata.normalize("NFC", "học máy")
    assert terms[2].keep_english is False

    txt_path = tmp_path / "terms.txt"
    txt_path.write_text("# comment\n\nFastAPI\nhọc sâu\n", encoding="utf-8")
    txt_terms = load_user_terms(txt_path)
    assert [t.term for t in txt_terms] == ["FastAPI", "học sâu"]
    assert txt_terms[0].keep_english is True
    assert txt_terms[1].keep_english is False
    assert all(t.source == "user" for t in txt_terms)


def test_load_user_terms_invalid_csv_reports_missing_columns(tmp_path: Path) -> None:
    bad_csv = tmp_path / "missing_cols.csv"
    bad_csv.write_text("term,vi_equivalent\nPython,\n", encoding="utf-8")

    with pytest.raises(UserError) as exc_info:
        load_user_terms(bad_csv)
    assert "variants" in exc_info.value.message_vi
    assert "keep_english" in exc_info.value.message_vi
    assert exc_info.value.hint_vi

    bad_bool = tmp_path / "bad_bool.csv"
    bad_bool.write_text(
        "term,variants,keep_english,vi_equivalent\nPython,pai thon,maybe,\n",
        encoding="utf-8",
    )
    with pytest.raises(UserError) as bool_exc:
        load_user_terms(bad_bool)
    assert "keep_english" in bool_exc.value.message_vi


def test_merge_terms_priority_user_builtin_wiki() -> None:
    user = [Term(term="API", variants=["api riêng"], keep_english=True, source="user")]
    builtin = [
        Term(term="api", variants=["ây pi ai"], keep_english=True, source="builtin"),
        Term(term="Python", variants=["pai thon"], keep_english=True, source="builtin"),
    ]
    wiki = [
        Term(term="API", variants=["a pi ai"], keep_english=False, source="wiki"),
        Term(term="python", variants=["py thon"], keep_english=False, source="wiki"),
        Term(term="Transformer", variants=[], keep_english=True, source="wiki"),
    ]

    merged = merge_terms(user=user, builtin=builtin, wiki=wiki)
    by_lower = {t.term.lower(): t for t in merged}

    assert by_lower["api"].source == "user"
    assert by_lower["api"].keep_english is True
    assert {"api riêng", "ây pi ai", "a pi ai"}.issubset(set(by_lower["api"].variants))
    assert by_lower["python"].source == "builtin"
    assert by_lower["python"].keep_english is True
    assert by_lower["transformer"].source == "wiki"


def test_build_asr_prompt_respects_limit_and_no_mid_term_cut() -> None:
    terms = [
        Term(term="Python", variants=["pai thon"], keep_english=True),
        Term(term="API", variants=["ây pi ai"], keep_english=True),
        Term(term="overfitting", variants=["ô vơ phít tinh"], keep_english=True),
        *[Term(term=f"TermNumber{i:03d}", variants=[], keep_english=True) for i in range(60)],
    ]
    prompt = build_asr_prompt(terms, max_chars=400)

    assert len(prompt) <= 400
    assert "Python" in prompt
    assert "API" in prompt
    assert "overfitting" in prompt
    # Every comma-separated token must be a full term (no partial cut)
    valid_names = {t.term for t in terms}
    for piece in [p.strip() for p in prompt.split(",") if p.strip()]:
        assert piece in valid_names

    # Review Focus #5: oversized single term is skipped cleanly rather than truncated
    oversized = [Term(term="A" * 50, variants=[]), Term(term="SQL", variants=[])]
    short = build_asr_prompt(oversized, max_chars=20)
    assert short == "SQL"
    assert len(short) <= 20


def test_glossary_and_user_error_paths_and_nfc(tmp_path: Path) -> None:
    with pytest.raises(UserError) as missing_exc:
        load_glossary(tmp_path / "missing.json")
    assert missing_exc.value.message_vi and missing_exc.value.hint_vi

    no_terms = tmp_path / "no_terms.json"
    no_terms.write_text(json.dumps({"domain": "cntt"}), encoding="utf-8")
    with pytest.raises(UserError):
        load_glossary(no_terms)

    bad_item = tmp_path / "bad_item.json"
    bad_item.write_text(json.dumps({"terms": [{"variants": ["x"]}]}), encoding="utf-8")
    with pytest.raises(UserError):
        load_glossary(bad_item)

    nfd_json = tmp_path / "nfd.json"
    nfd_json.write_text(
        json.dumps(
            {
                "terms": [
                    {
                        "term": unicodedata.normalize("NFD", "học máy"),
                        "variants": [unicodedata.normalize("NFD", "học sâu")],
                        "keep_english": False,
                        "source": "wiki",
                        "score": 0.9,
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    loaded = load_glossary(nfd_json)
    assert loaded[0].term == unicodedata.normalize("NFC", "học máy")
    assert loaded[0].variants == [unicodedata.normalize("NFC", "học sâu")]
    assert loaded[0].source == "wiki"
    assert loaded[0].score == 0.9

    bad_ext = tmp_path / "terms.json"
    bad_ext.write_text("{}", encoding="utf-8")
    with pytest.raises(UserError):
        load_user_terms(bad_ext)

    with pytest.raises(UserError):
        load_user_terms(tmp_path / "not_found.csv")


def test_merge_immutability_and_prompt_edge_cases() -> None:
    user_term = Term(term="API", variants=["api riêng"], keep_english=True, source="user")
    wiki_term = Term(term="api", variants=["a pi ai"], keep_english=False, source="wiki")

    merged = merge_terms(user=[user_term], builtin=[], wiki=[wiki_term])
    assert len(merged) == 1
    assert merged[0].variants == ["api riêng", "a pi ai"]
    assert user_term.variants == ["api riêng"]
    assert wiki_term.variants == ["a pi ai"]

    dedup_prompt = build_asr_prompt(
        [
            Term(term="Python", variants=[]),
            Term(term="python", variants=[]),
            Term(term="  ", variants=[]),
            Term(term="FastAPI", variants=[]),
        ],
        max_chars=100,
    )
    assert dedup_prompt == "Python, FastAPI"
    assert build_asr_prompt([], max_chars=400) == ""
    assert build_asr_prompt([Term(term="SQL", variants=[])], max_chars=0) == ""


def test_hotwords_limits() -> None:
    cfg = load_config()
    cfg.asr.hotwords_max_terms = 3
    cfg.asr.hotwords_max_chars = 25
    terms = [
        Term(term="WikiTerm", variants=[], source="wiki"),
        Term(term="BuiltinTerm", variants=[], source="builtin"),
        Term(term="RawTerm", variants=[], source="asr_raw"),
        Term(term="UserTerm", variants=[], source="user"),
    ]
    # Priority order: user > metadata/asr_raw/doc > user_correction > builtin > asr_raw_high > llm_domain > wiki
    result = build_hotwords(terms, cfg)
    assert result == "UserTerm, RawTerm"
    assert len(result) <= cfg.asr.hotwords_max_chars

    cfg.asr.hotwords_max_chars = 200
    cfg.asr.hotwords_max_terms = 2
    result_term_cap = build_hotwords(terms, cfg)
    assert result_term_cap == "UserTerm, RawTerm"

    # Two-pass priority order: user_correction > builtin > asr_raw_high > llm_domain
    cfg.asr.hotwords_max_terms = 10
    two_pass_terms = [
        Term(term="LLMDomain", variants=[], source="llm_domain"),
        Term(term="RawHigh", variants=[], source="asr_raw_high"),
        Term(term="Builtin", variants=[], source="builtin"),
        Term(term="UserCorr", variants=[], source="user_correction"),
    ]
    assert build_hotwords(two_pass_terms, cfg) == "UserCorr, Builtin, RawHigh, LLMDomain"


def test_hotwords_skips_oversized_and_dedupes_nfc() -> None:
    cfg = load_config()
    cfg.asr.hotwords_max_chars = 20
    cfg.asr.hotwords_max_terms = 10
    terms = [
        Term(term="Thuật ngữ cực kỳ dài vượt quá hai mươi ký tự", variants=[], source="user"),
        Term(term=unicodedata.normalize("NFD", "Học máy"), variants=[], source="wiki"),
        Term(term=unicodedata.normalize("NFC", "học máy"), variants=[], source="user"),
        Term(term="API", variants=[], source="doc"),
    ]
    result = build_hotwords(terms, cfg)
    assert result == "học máy, API"


def test_build_asr_bias_inputs_and_can_reuse_raw_pass() -> None:
    cfg = load_config()
    terms = [Term(term="Python", variants=[], source="builtin")]

    cfg.asr.bias = "hotwords"
    assert build_asr_bias_inputs(terms, cfg) == (None, "Python")

    cfg.asr.bias = "initial_prompt"
    assert build_asr_bias_inputs(terms, cfg) == ("Python", None)

    cfg.glossary.use_asr = False
    assert build_asr_bias_inputs(terms, cfg) == (None, None)

    # Cross-pipeline never reuses raw pass even if use_asr=False or terms empty
    cfg.asr.raw_pipeline = "batched"
    cfg.asr.main_pipeline = "standard"
    assert can_reuse_raw_pass(cfg, []) is False
    assert can_reuse_raw_pass(cfg, terms) is False

    # Same pipeline allows reuse when use_asr=False or no active terms
    cfg.asr.raw_pipeline = "standard"
    assert can_reuse_raw_pass(cfg, terms) is True
    cfg.glossary.use_asr = True
    assert can_reuse_raw_pass(cfg, []) is True
    assert can_reuse_raw_pass(cfg, terms) is False


def test_build_asr_bias_inputs_both_priority_and_topic_label() -> None:
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.asr.bias = "both"
    cfg.asr.prompt_max_chars = 80
    cfg.asr.hotwords_max_chars = 40
    cfg.asr.hotwords_max_terms = 2
    terms = [
        Term(term="LLMOnlyTerm", variants=[], source="llm_domain"),
        Term(term="MemoryTerm", variants=[], source="user_correction"),
        Term(term="MetaTerm", variants=[], source="metadata"),
        Term(term="UserTerm", variants=[], source="user"),
    ]
    prompt, hotwords = build_asr_bias_inputs(terms, cfg, topic_label="Logistics")
    assert prompt is not None and "Logistics" in prompt
    assert "UserTerm" in prompt and "MetaTerm" in prompt
    assert hotwords == "UserTerm, MetaTerm"


def test_build_asr_bias_inputs_evidenced_hotwords_and_related_terms_tail() -> None:
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.asr.bias = "both"
    cfg.asr.prompt_max_chars = 200
    cfg.asr.hotwords_max_chars = 200
    cfg.asr.hotwords_max_terms = 20
    terms = [
        Term(term="RelatedOnly", variants=[], source="related_terms"),
        Term(term="LLMDomainOnly", variants=[], source="llm_domain"),
        Term(term="RawHighTerm", variants=[], source="asr_raw_high"),
        Term(term="MetaTerm", variants=[], source="metadata"),
    ]
    prompt, hotwords = build_asr_bias_inputs(terms, cfg, evidenced_hotwords_only=True)
    assert hotwords == "MetaTerm, RawHighTerm"
    assert prompt == "MetaTerm, RawHighTerm, LLMDomainOnly, RelatedOnly"
    assert build_hotwords(terms, cfg, evidenced_only=True) == "MetaTerm, RawHighTerm"

    # Even when evidenced_hotwords_only=False (Mode A), related_terms NEVER enters hotwords
    _, hw_legacy = build_asr_bias_inputs(terms, cfg, evidenced_hotwords_only=False)
    assert "RelatedOnly" not in (hw_legacy or "")
    assert build_hotwords(terms, cfg, evidenced_only=False) == "MetaTerm, RawHighTerm, LLMDomainOnly"
