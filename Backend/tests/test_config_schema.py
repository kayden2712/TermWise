"""Kiểm thử Task 1: Khung dự án, schema dữ liệu, UserError và cấu hình YAML.

Bao phủ: FR-11, NFR-08, NFR-09, NFR-12 và các test bắt buộc trong spec.md Task 1.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import Config, LLMConfig, _validate_config_values, load_config
from errors import UserError
from schemas import (
    DetectedTopic,
    LectureMetadata,
    Replacement,
    Segment,
    SlideEntry,
    SuspiciousItem,
    Term,
    TermCorrectionSuggestion,
    Word,
    validate_segments,
)


def test_config_default_values() -> None:
    cfg = load_config(BACKEND_DIR / "config.yaml")
    assert isinstance(cfg, Config)
    assert cfg.max_file_mb == 500
    assert cfg.max_duration_min is None
    assert cfg.loudness_lufs == -16
    assert cfg.asr.prompt_max_chars == 400
    assert cfg.llm.max_terms == 60
    assert cfg.llm.max_retries == 2
    assert cfg.subtitle.max_chars == 42
    assert cfg.subtitle.max_lines == 2
    assert cfg.wiki.max_pages == 2
    assert cfg.wiki.max_candidates == 150
    assert cfg.wiki.timeout_s == 15
    assert cfg.wiki.auto_approve is False
    assert cfg.mode in {"web", "experiment"}


def test_config_override(tmp_path: Path) -> None:
    """File con chỉ đổi glossary.use_rule thì các khóa khác giữ mặc định."""
    base_cfg = load_config(BACKEND_DIR / "config.yaml")
    override_file = tmp_path / "override.yaml"
    override_file.write_text("glossary:\n  use_rule: false\n", encoding="utf-8")

    cfg = load_config(override_file)

    assert cfg.glossary.use_rule is False
    # Các khóa khác trong cùng nhóm glossary và các nhóm khác giữ nguyên mặc định
    assert cfg.glossary.use_asr == base_cfg.glossary.use_asr
    assert cfg.glossary.use_llm == base_cfg.glossary.use_llm
    assert cfg.glossary.use_wiki == base_cfg.glossary.use_wiki
    assert cfg.glossary.fuzzy_threshold == base_cfg.glossary.fuzzy_threshold
    assert cfg.max_file_mb == base_cfg.max_file_mb
    assert cfg.max_duration_min == base_cfg.max_duration_min
    assert cfg.loudness_lufs == base_cfg.loudness_lufs
    assert cfg.asr == base_cfg.asr
    assert cfg.llm == base_cfg.llm
    assert cfg.subtitle == base_cfg.subtitle
    assert cfg.wiki == base_cfg.wiki
    assert cfg.seed == base_cfg.seed
    assert cfg.mode == base_cfg.mode


def test_config_unknown_key(tmp_path: Path) -> None:
    """Khóa gõ sai ở cấp gốc hoặc cấp con đều gây lỗi rõ ràng bằng tiếng Việt."""
    bad_root = tmp_path / "bad_root.yaml"
    bad_root.write_text("max_file_mbb: 100\n", encoding="utf-8")
    with pytest.raises(UserError) as exc_root:
        load_config(bad_root)
    assert exc_root.value.message_vi
    assert exc_root.value.hint_vi

    bad_nested = tmp_path / "bad_nested.yaml"
    bad_nested.write_text("glossary:\n  use_rulle: false\n", encoding="utf-8")
    with pytest.raises(UserError) as exc_nested:
        load_config(bad_nested)
    assert "use_rulle" in exc_nested.value.message_vi
    assert exc_nested.value.hint_vi


def test_config_invalid_mode_raises_user_error(tmp_path: Path) -> None:
    bad_mode = tmp_path / "bad_mode.yaml"
    bad_mode.write_text("mode: realtime\n", encoding="utf-8")
    with pytest.raises(UserError) as exc_info:
        load_config(bad_mode)
    assert exc_info.value.message_vi


def test_validate_segments() -> None:
    """end <= start hoặc start không tăng thì raise; danh sách hợp lệ thì pass."""
    valid = [
        Segment(
            id=0,
            start=0.0,
            end=2.5,
            text="Giới thiệu Python",
            words=[Word(start=0.0, end=1.0, text="Giới"), Word(start=1.1, end=2.5, text="Python")],
        ),
        Segment(id=1, start=2.5, end=5.0, text="Gọi API qua HTTP"),
    ]
    validate_segments(valid)

    # end == start
    with pytest.raises(ValueError):
        validate_segments([Segment(id=0, start=1.0, end=1.0, text="lỗi bằng")])

    # end < start
    with pytest.raises(ValueError):
        validate_segments([Segment(id=0, start=3.0, end=2.0, text="lỗi ngược")])

    # start không tăng (giảm so với đoạn trước)
    with pytest.raises(ValueError):
        validate_segments(
            [
                Segment(id=0, start=2.0, end=4.0, text="đoạn 1"),
                Segment(id=1, start=1.5, end=5.0, text="đoạn 2"),
            ]
        )


def test_schemas_and_user_error_contract() -> None:
    term = Term(term="API", variants=["ây pi ai"])
    assert term.keep_english is True
    assert term.source == "builtin"
    assert term.vi_equivalent is None
    assert term.source_title is None
    assert term.source_page is None
    assert term.retrieved_at is None
    assert term.score is None

    rep = Replacement(segment_id=0, original="ây pi ai", replaced="API", score=100.0)
    assert rep.replaced == "API"

    err = UserError(message_vi="Tệp không hợp lệ.", hint_vi="Chọn tệp .mp3, .wav, .m4a hoặc .mp4.")
    assert err.message_vi == "Tệp không hợp lệ."
    assert err.hint_vi == "Chọn tệp .mp3, .wav, .m4a hoặc .mp4."
    assert "Tệp không hợp lệ." in str(err)


def test_asr_new_config_defaults_and_override(tmp_path: Path) -> None:
    cfg = load_config()
    assert cfg.asr.bias == "both"
    assert cfg.asr.prompt_max_chars == 400
    assert cfg.asr.hotwords_max_chars == 200
    assert cfg.asr.hotwords_max_terms == 30
    assert cfg.asr.low_prob_threshold == 0.5
    assert cfg.asr.raw_pipeline == "batched"
    assert cfg.asr.main_pipeline == "standard"
    assert cfg.asr.batch_size == 8

    override = tmp_path / "override.yaml"
    override.write_text("asr:\n  bias: initial_prompt\n  hotwords_max_terms: 15\n  batch_size: 4\n", encoding="utf-8")
    merged = load_config(override)
    assert merged.asr.bias == "initial_prompt"
    assert merged.asr.hotwords_max_terms == 15
    assert merged.asr.batch_size == 4
    assert merged.asr.hotwords_max_chars == 200


@pytest.mark.parametrize(
    "yaml_body",
    [
        "asr:\n  bias: prefix\n",
        "asr:\n  raw_pipeline: stream\n",
        "asr:\n  main_pipeline: fast\n",
        "asr:\n  hotwords_max_chars: 0\n",
        "asr:\n  hotwords_max_terms: 0\n",
        "asr:\n  batch_size: 0\n",
        "asr:\n  low_prob_threshold: -0.1\n",
        "asr:\n  low_prob_threshold: 1.1\n",
    ],
)
def test_asr_invalid_config_values_raise_user_error(tmp_path: Path, yaml_body: str) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml_body, encoding="utf-8")
    with pytest.raises(UserError):
        load_config(bad)


def test_word_probability_default_and_validation() -> None:
    w_default = Word(start=0.0, end=0.5, text="Python")
    assert w_default.probability is None
    validate_segments([Segment(id=0, start=0.0, end=1.0, text="Python", words=[Word(0.0, 0.5, "Python", 0.85)])])

    with pytest.raises(ValueError):
        validate_segments([Segment(id=0, start=0.0, end=1.0, text="Python", words=[Word(0.0, 0.5, "Python", 1.2)])])
    with pytest.raises(ValueError):
        validate_segments([Segment(id=0, start=0.0, end=1.0, text="Python", words=[Word(0.0, 0.5, "Python", -0.05)])])


def test_model_for_falls_back_to_default() -> None:
    cfg = LLMConfig(model="m", flow1_model="", flow2_model="f2")
    assert cfg.model_for("flow1") == "m"
    assert cfg.model_for("flow2") == "f2"
    assert cfg.model_for("summary") == "m"


def test_new_defaults_keep_old_behaviour() -> None:
    cfg = LLMConfig(model="m")
    assert (cfg.max_concurrency, cfg.use_summary, cfg.fallback_models) == (1, False, [])
    assert cfg.reasoning_effort is None


def test_llm_invalid_max_concurrency_raises_user_error() -> None:
    cfg = Config(llm=LLMConfig(max_concurrency=0))
    with pytest.raises(UserError) as exc_info:
        _validate_config_values(cfg)
    assert exc_info.value.message_vi
    assert exc_info.value.hint_vi


@pytest.mark.parametrize("effort", ["max", ""])
def test_llm_invalid_reasoning_effort_raises_user_error(effort: str) -> None:
    cfg = Config(llm=LLMConfig(reasoning_effort=effort))
    with pytest.raises(UserError) as exc_info:
        _validate_config_values(cfg)
    assert exc_info.value.message_vi
    assert exc_info.value.hint_vi


def test_llm_routing_config_yaml_and_override(tmp_path: Path) -> None:
    cfg = load_config(BACKEND_DIR / "config.yaml")
    assert cfg.llm.model == "openai/gpt-oss-120b"
    assert cfg.llm.flow1_model == "openai/gpt-oss-120b"
    assert cfg.llm.flow2_model == "openai/gpt-oss-20b"
    assert cfg.llm.summary_model == "gemini-3.1-flash-lite"
    assert cfg.llm.fallback_models == ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"]
    assert cfg.llm.reasoning_effort == "low"
    assert cfg.llm.use_summary is False
    assert cfg.llm.max_concurrency == 1

    override = tmp_path / "llm_override.yaml"
    override.write_text("llm:\n  reasoning_effort: null\n  max_concurrency: 4\n", encoding="utf-8")
    merged = load_config(override)
    assert merged.llm.reasoning_effort is None
    assert merged.llm.max_concurrency == 4
    assert merged.llm.model_for("flow2") == "openai/gpt-oss-20b"


def test_model_for_strips_and_falls_back_on_whitespace() -> None:
    cfg = LLMConfig(model="m", flow1_model="   ", flow2_model="  f2  ", summary_model="\t\n")
    assert cfg.model_for("flow1") == "m"
    assert cfg.model_for("flow2") == "f2"
    assert cfg.model_for("summary") == "m"


@pytest.mark.parametrize(
    "yaml_body",
    [
        "llm:\n  fallback_models: null\n",
        "llm:\n  fallback_models: single-model\n",
        'llm:\n  fallback_models: [""]\n',
        'llm:\n  fallback_models: ["   "]\n',
    ],
)
def test_llm_invalid_fallback_models_raises_user_error(tmp_path: Path, yaml_body: str) -> None:
    bad = tmp_path / "bad_fallback.yaml"
    bad.write_text(yaml_body, encoding="utf-8")
    with pytest.raises(UserError) as exc_info:
        load_config(bad)
    assert exc_info.value.message_vi
    assert exc_info.value.hint_vi


@pytest.mark.parametrize("bad_val", ["0", "-5", "false", '"120"'])
def test_invalid_max_duration_min_raises_user_error(tmp_path: Path, bad_val: str) -> None:
    bad = tmp_path / "bad_dur.yaml"
    bad.write_text(f"max_duration_min: {bad_val}\n", encoding="utf-8")
    with pytest.raises(UserError) as exc_info:
        load_config(bad)
    assert exc_info.value.message_vi
    assert exc_info.value.hint_vi


def test_positive_max_duration_min_override_loads(tmp_path: Path) -> None:
    override = tmp_path / "dur.yaml"
    override.write_text("max_duration_min: 180\n", encoding="utf-8")
    assert load_config(override).max_duration_min == 180


def test_two_pass_schemas_defaults() -> None:
    meta = LectureMetadata()
    assert meta.topic is None
    assert meta.slide_filename is None

    topic = DetectedTopic(
        domain_slug="logistics",
        domain_label="Logistics",
        topic_summary="Kho bãi",
    )
    assert topic.subtopics == []

    sus = SuspiciousItem(
        segment_id=1,
        text="WMS",
        start=1.0,
        end=2.0,
        reason="low_asr_prob",
    )
    assert sus.confidence is None

    sug = TermCorrectionSuggestion(original="vi eo", replacement="video")
    assert sug.keep_english is True
    assert sug.occurrences == 1


def test_two_pass_and_both_bias_defaults_and_c_configs_pinned(tmp_path: Path) -> None:
    cfg = load_config(BACKEND_DIR / "config.yaml")
    assert cfg.asr.bias == "both"
    assert cfg.glossary.auto_fix_threshold == 92.0
    assert cfg.glossary.use_two_pass is True
    assert cfg.glossary.llm_domain_max_terms == 100

    for name in ("c1", "c2", "c3", "c4", "c5"):
        exp_cfg = load_config(BACKEND_DIR / "configs" / f"{name}.yaml")
        assert exp_cfg.asr.bias == "hotwords"

    bad_thresh = tmp_path / "bad_thresh.yaml"
    bad_thresh.write_text("glossary:\n  auto_fix_threshold: 105\n", encoding="utf-8")
    with pytest.raises(UserError):
        load_config(bad_thresh)

    bad_max = tmp_path / "bad_max.yaml"
    bad_max.write_text("glossary:\n  llm_domain_max_terms: 0\n", encoding="utf-8")
    with pytest.raises(UserError):
        load_config(bad_max)


def test_chunk_and_chapter_config_defaults_and_validation(tmp_path: Path) -> None:
    cfg = load_config(BACKEND_DIR / "config.yaml")
    assert cfg.glossary.enable_chunk_analysis is True
    assert cfg.glossary.chunk_chars_target == 3000
    assert cfg.glossary.chunk_batch_size == 3
    assert cfg.glossary.chunk_max_markers == 10
    assert cfg.glossary.chunk_max_related_terms == 5
    assert cfg.glossary.slide_outline_max_chars == 3500
    assert cfg.asr.enable_chapter_bias is False
    assert cfg.asr.chapter_trigger_min_duration_sec == 1200
    assert cfg.asr.chapter_trigger_min_terms == 30
    assert cfg.asr.chapter_target_sec == 420
    assert cfg.asr.chapter_cut_search_window_sec == 30
    assert cfg.asr.chapter_min_silence_sec == 0.4
    assert cfg.asr.chapter_pad_sec == 0.2
    assert cfg.asr.chapter_fallback_overlap_sec == 1.5
    assert cfg.asr.chapter_same_topic_tail_chars == 80
    assert cfg.asr.chapter_tail_min_topic_sec == 600

    for bad_yaml in [
        "glossary:\n  enable_chunk_analysis: 'yes'\n",
        "glossary:\n  chunk_chars_target: 100\n",
        "glossary:\n  chunk_batch_size: 0\n",
        "glossary:\n  slide_outline_max_chars: 100\n",
        "asr:\n  enable_chapter_bias: 1\n",
        "asr:\n  chapter_target_sec: 10\n",
        "asr:\n  chapter_pad_sec: 5.0\n",
        "asr:\n  chapter_tail_min_topic_sec: 10\n",
    ]:
        bad_path = tmp_path / "bad.yaml"
        bad_path.write_text(bad_yaml, encoding="utf-8")
        with pytest.raises(UserError):
            load_config(bad_path)


def test_slide_entry_and_lecture_metadata_defaults() -> None:
    meta = LectureMetadata()
    assert meta.slides == []
    assert meta.slide_source_kind is None
    entry = SlideEntry(index=1, title_words=["WMS"], ranked_terms=["WMS"])
    assert entry.index == 1
