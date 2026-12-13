"""Kiểm thử Task 1: Khung dự án, schema dữ liệu, UserError và cấu hình YAML.

Bao phủ: FR-11, NFR-08, NFR-09, NFR-12 và các test bắt buộc trong spec.md Task 1.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import ASRConfig, Config, LLMConfig, load_config
from errors import UserError
from schemas import Replacement, Segment, Term, Word, validate_segments


def test_config_default_values() -> None:
    cfg = load_config(BACKEND_DIR / "config.yaml")
    assert isinstance(cfg, Config)
    assert cfg.max_file_mb == 500
    assert cfg.max_duration_min == 120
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
    assert cfg.asr.bias == "hotwords"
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


def test_asr_and_llm_reduction_defaults_and_both_bias(tmp_path: Path) -> None:
    asr_default = ASRConfig()
    llm_default = LLMConfig()
    assert asr_default.low_logprob_threshold == -0.7
    assert asr_default.high_no_speech_threshold == 0.6
    assert llm_default.enable_flow1 is True
    assert llm_default.filter_low_confidence is True
    assert llm_default.enable_flow2 is False
    assert llm_default.fast_model == ""
    assert llm_default.request_interval_s == 1.0

    cfg = load_config()
    assert cfg.asr.bias == "hotwords"
    assert cfg.asr.low_logprob_threshold == -0.7
    assert cfg.asr.low_prob_min_ratio == 0.10
    assert cfg.asr.high_no_speech_threshold == 0.6
    assert cfg.llm.enable_flow1 is True
    assert cfg.llm.filter_low_confidence is True
    assert cfg.llm.enable_flow2 is False
    assert cfg.llm.fast_model == ""
    assert cfg.llm.request_interval_s == 1.0

    override = tmp_path / "override_both.yaml"
    override.write_text(
        "asr:\n"
        "  bias: both\n"
        "  low_logprob_threshold: 0.0\n"
        "  high_no_speech_threshold: 1.0\n"
        "llm:\n"
        "  enable_flow1: false\n"
        "  filter_low_confidence: false\n"
        "  enable_flow2: true\n"
        "  fast_model: openai/gpt-oss-20b\n"
        "  request_interval_s: 0.0\n",
        encoding="utf-8",
    )
    merged = load_config(override)
    assert merged.asr.bias == "both"
    assert merged.asr.low_logprob_threshold == 0.0
    assert merged.asr.high_no_speech_threshold == 1.0
    assert merged.llm.enable_flow1 is False
    assert merged.llm.filter_low_confidence is False
    assert merged.llm.enable_flow2 is True
    assert merged.llm.fast_model == "openai/gpt-oss-20b"
    assert merged.llm.request_interval_s == 0.0


@pytest.mark.parametrize(
    ("yaml_body", "expected_key"),
    [
        ("asr:\n  low_logprob_threshold: 0.1\n", "low_logprob_threshold"),
        ("asr:\n  low_logprob_threshold: .nan\n", "low_logprob_threshold"),
        ("asr:\n  low_logprob_threshold: -.inf\n", "low_logprob_threshold"),
        ("asr:\n  high_no_speech_threshold: -0.1\n", "high_no_speech_threshold"),
        ("asr:\n  high_no_speech_threshold: 1.1\n", "high_no_speech_threshold"),
        ("asr:\n  high_no_speech_threshold: .nan\n", "high_no_speech_threshold"),
        ("llm:\n  request_interval_s: -0.1\n", "request_interval_s"),
        ("llm:\n  request_interval_s: .nan\n", "request_interval_s"),
        ("llm:\n  request_interval_s: .inf\n", "request_interval_s"),
    ],
)
def test_asr_and_llm_invalid_thresholds_raise_user_error(
    tmp_path: Path, yaml_body: str, expected_key: str
) -> None:
    bad = tmp_path / "bad_thresholds.yaml"
    bad.write_text(yaml_body, encoding="utf-8")
    with pytest.raises(UserError) as exc_info:
        load_config(bad)
    assert expected_key in exc_info.value.message_vi
    assert exc_info.value.hint_vi


def test_asr_invalid_bias_hint_mentions_both(tmp_path: Path) -> None:
    bad = tmp_path / "bad_bias.yaml"
    bad.write_text("asr:\n  bias: invalid\n", encoding="utf-8")
    with pytest.raises(UserError) as exc_info:
        load_config(bad)
    assert "both" in exc_info.value.hint_vi


def test_segment_confidence_fields_default_and_validation() -> None:
    seg_default = Segment(id=0, start=0.0, end=1.0, text="Python")
    assert seg_default.avg_logprob is None
    assert seg_default.no_speech_prob is None
    validate_segments([seg_default])

    seg_valid = Segment(
        id=0,
        start=0.0,
        end=1.0,
        text="Python",
        avg_logprob=-0.45,
        no_speech_prob=0.15,
    )
    validate_segments([seg_valid])
    validate_segments(
        [Segment(id=0, start=0.0, end=1.0, text="Edge", avg_logprob=0.0, no_speech_prob=0.0)]
    )
    validate_segments(
        [Segment(id=0, start=0.0, end=1.0, text="Edge", avg_logprob=-2.5, no_speech_prob=1.0)]
    )

    for bad_no_speech in (-0.01, 1.01, math.nan):
        with pytest.raises(ValueError):
            validate_segments(
                [Segment(id=0, start=0.0, end=1.0, text="Bad", no_speech_prob=bad_no_speech)]
            )

    for bad_logprob in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError):
            validate_segments(
                [Segment(id=0, start=0.0, end=1.0, text="Bad", avg_logprob=bad_logprob)]
            )
