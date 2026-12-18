"""Nạp cấu hình YAML và trộn đè lên config.yaml mặc định (FR-11, NFR-09)."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Literal

import yaml

from errors import UserError

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.yaml"
_VALID_MODES = {"web", "experiment"}
_VALID_ASR_BIAS = {"hotwords", "initial_prompt", "both"}
_VALID_ASR_PIPELINES = {"batched", "standard"}
_VALID_LOUDNORM_MODES = {"2pass", "1pass", "off"}
_VALID_REASONING_EFFORTS = {None, "low", "medium", "high"}


@dataclass
class ASRConfig:
    model: str = "small"
    backend: str = "faster-whisper"
    bias: str = "hotwords"
    prompt_max_chars: int = 400
    hotwords_max_chars: int = 200
    hotwords_max_terms: int = 30
    low_prob_threshold: float = 0.5
    raw_pipeline: str = "batched"
    main_pipeline: str = "standard"
    batch_size: int = 8
    compute_type: str = "int8_float16"
    beam_size: int = 3
    word_timestamps: bool = True
    chunk_duration_s: int = 600
    chunk_overlap_s: int = 15
    enable_chapter_bias: bool = False
    chapter_trigger_min_duration_sec: float = 1200.0
    chapter_trigger_min_terms: int = 30
    chapter_target_sec: float = 420.0
    chapter_cut_search_window_sec: float = 30.0
    chapter_min_silence_sec: float = 0.4
    chapter_pad_sec: float = 0.2
    chapter_fallback_overlap_sec: float = 1.5
    chapter_same_topic_tail_chars: int = 80
    chapter_tail_min_topic_sec: float = 600.0


@dataclass
class GlossaryConfig:
    use_asr: bool = True
    use_rule: bool = True
    use_llm: bool = True
    use_wiki: bool = False
    use_transcript: bool = False
    fuzzy_threshold: float = 88.0
    auto_fix_threshold: float = 92.0
    use_two_pass: bool = True
    llm_domain_max_terms: int = 100
    enable_chunk_analysis: bool = True
    chunk_chars_target: int = 2000
    chunk_batch_size: int = 4
    chunk_max_markers: int = 10
    chunk_max_related_terms: int = 5
    slide_outline_max_chars: int = 3500


@dataclass
class LLMConfig:
    model: str = "gpt-4o-mini"
    flow1_model: str | None = None
    flow2_model: str | None = None
    summary_model: str | None = None
    fallback_models: list[str] = field(default_factory=list)
    reasoning_effort: str | None = None
    max_concurrency: int = 1
    use_summary: bool = False
    max_terms: int = 60
    max_retries: int = 2

    def model_for(self, task: Literal["flow1", "flow2", "summary"]) -> str:
        """Trả về model riêng cho tác vụ nếu có, ngược lại dùng model mặc định."""
        per_task = {
            "flow1": self.flow1_model,
            "flow2": self.flow2_model,
            "summary": self.summary_model,
        }
        if task not in per_task:
            raise ValueError(f"Unknown LLM task: {task!r}")
        val = per_task[task]
        if isinstance(val, str) and val.strip():
            return val.strip()
        return self.model


@dataclass
class SubtitleConfig:
    max_chars: int = 42
    max_lines: int = 2


@dataclass
class WikiConfig:
    max_pages: int = 2
    max_candidates: int = 150
    timeout_s: int = 15
    auto_approve: bool = False
    use_cache: bool = True
    user_agent: str = "TermwiseBot/1.0 (https://github.com/termwise; contact@termwise.local)"


@dataclass
class TranscriptConfig:
    max_candidates: int = 100
    block_chars: int = 6000
    max_examples: int = 3
    max_doc_chars: int = 30000
    max_doc_mb: float = 20


@dataclass
class Config:
    max_file_mb: float = 500
    max_duration_min: float | None = None
    loudness_lufs: float = -16
    loudnorm_mode: str = "2pass"
    asr: ASRConfig = None  # type: ignore[assignment]
    glossary: GlossaryConfig = None  # type: ignore[assignment]
    llm: LLMConfig = None  # type: ignore[assignment]
    subtitle: SubtitleConfig = None  # type: ignore[assignment]
    wiki: WikiConfig = None  # type: ignore[assignment]
    transcript: TranscriptConfig = None  # type: ignore[assignment]
    seed: int = 42
    mode: str = "experiment"

    def __post_init__(self) -> None:
        if self.asr is None:
            self.asr = ASRConfig()
        if self.glossary is None:
            self.glossary = GlossaryConfig()
        if self.llm is None:
            self.llm = LLMConfig()
        if self.subtitle is None:
            self.subtitle = SubtitleConfig()
        if self.wiki is None:
            self.wiki = WikiConfig()
        if self.transcript is None:
            self.transcript = TranscriptConfig()


_SECTION_CLASSES: dict[str, type[Any]] = {
    "asr": ASRConfig,
    "glossary": GlossaryConfig,
    "llm": LLMConfig,
    "subtitle": SubtitleConfig,
    "wiki": WikiConfig,
    "transcript": TranscriptConfig,
}
_ROOT_KEYS = {f.name for f in fields(Config)}
_SECTION_KEYS = {name: {f.name for f in fields(cls)} for name, cls in _SECTION_CLASSES.items()}


def _normalize_nfc(value: Any) -> Any:
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, dict):
        return {_normalize_nfc(k): _normalize_nfc(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize_nfc(item) for item in value]
    return value


def _read_yaml_mapping(path: Path) -> dict[str, Any]:
    if not path.exists() or not path.is_file():
        raise UserError(
            message_vi=f"Không tìm thấy tệp cấu hình '{path}'.",
            hint_vi="Kiểm tra lại đường dẫn tệp cấu hình YAML và thử lại.",
        )

    try:
        raw_text = unicodedata.normalize("NFC", path.read_text(encoding="utf-8"))
        data = yaml.safe_load(raw_text)
    except OSError:
        raise UserError(
            message_vi=f"Không thể đọc tệp cấu hình '{path.name}'.",
            hint_vi="Kiểm tra quyền đọc tệp và thử lại.",
        ) from None
    except yaml.YAMLError:
        raise UserError(
            message_vi=f"Tệp cấu hình '{path.name}' sai cú pháp YAML.",
            hint_vi="Kiểm tra lại thụt lề và định dạng YAML của tệp cấu hình.",
        ) from None

    if data is None:
        return {}
    if not isinstance(data, dict):
        raise UserError(
            message_vi=f"Nội dung tệp cấu hình '{path.name}' phải là dạng khóa-giá trị (mapping).",
            hint_vi="Kiểm tra lại cấu trúc gốc của tệp YAML.",
        )
    return _normalize_nfc(data)


def _validate_keys(data: dict[str, Any], source_name: str) -> None:
    unknown_root = sorted(set(data.keys()) - _ROOT_KEYS)
    if unknown_root:
        raise UserError(
            message_vi=(
                f"Tệp cấu hình '{source_name}' chứa khóa không hợp lệ: "
                f"{', '.join(unknown_root)}."
            ),
            hint_vi="Kiểm tra lại tên khóa so với config.yaml mặc định.",
        )

    for section_name, allowed_keys in _SECTION_KEYS.items():
        if section_name not in data:
            continue
        section_val = data[section_name]
        if not isinstance(section_val, dict):
            raise UserError(
                message_vi=f"Nhóm cấu hình '{section_name}' trong '{source_name}' phải là đối tượng khóa-giá trị.",
                hint_vi=f"Kiểm tra lại cấu trúc mục '{section_name}' trong tệp YAML.",
            )
        unknown_sub = sorted(set(section_val.keys()) - allowed_keys)
        if unknown_sub:
            full_names = [f"{section_name}.{k}" for k in unknown_sub]
            raise UserError(
                message_vi=(
                    f"Tệp cấu hình '{source_name}' chứa khóa không hợp lệ: "
                    f"{', '.join(full_names)}."
                ),
                hint_vi=f"Kiểm tra lại các khóa thuộc nhóm '{section_name}' trong config.yaml.",
            )


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for key, val in base.items():
        merged[key] = dict(val) if isinstance(val, dict) else val
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **val}
        else:
            merged[key] = val
    return merged


def _validate_config_values(cfg: Config) -> None:
    if cfg.mode not in _VALID_MODES:
        raise UserError(
            message_vi=f"Chế độ vận hành mode='{cfg.mode}' không hợp lệ.",
            hint_vi="Chỉ chấp nhận 'web' hoặc 'experiment'.",
        )
    if cfg.max_file_mb <= 0:
        raise UserError(
            message_vi="Giới hạn dung lượng tệp phải lớn hơn 0.",
            hint_vi="Đặt max_file_mb > 0 trong config.yaml.",
        )
    if cfg.max_duration_min is not None and (
        isinstance(cfg.max_duration_min, bool)
        or not isinstance(cfg.max_duration_min, (int, float))
        or cfg.max_duration_min <= 0
    ):
        raise UserError(
            message_vi="Giới hạn độ dài tệp phải lớn hơn 0 hoặc để trống (null).",
            hint_vi="Đặt max_duration_min > 0 hoặc null trong config.yaml.",
        )
    if cfg.asr.bias not in _VALID_ASR_BIAS:
        raise UserError(
            message_vi=f"Chế độ gợi ý thuật ngữ asr.bias='{cfg.asr.bias}' không hợp lệ.",
            hint_vi="Chỉ chấp nhận 'hotwords', 'initial_prompt' hoặc 'both'.",
        )
    if cfg.asr.raw_pipeline not in _VALID_ASR_PIPELINES or cfg.asr.main_pipeline not in _VALID_ASR_PIPELINES:
        raise UserError(
            message_vi=(
                f"Cấu hình pipeline ASR không hợp lệ "
                f"(raw_pipeline='{cfg.asr.raw_pipeline}', main_pipeline='{cfg.asr.main_pipeline}')."
            ),
            hint_vi="Chỉ chấp nhận 'batched' hoặc 'standard' cho asr.raw_pipeline và asr.main_pipeline.",
        )
    if cfg.asr.prompt_max_chars <= 0:
        raise UserError(
            message_vi="Giá trị asr.prompt_max_chars phải lớn hơn 0.",
            hint_vi="Đặt asr.prompt_max_chars là số nguyên dương (mặc định 400).",
        )
    if cfg.asr.hotwords_max_chars <= 0 or cfg.asr.hotwords_max_terms <= 0 or cfg.asr.batch_size <= 0 or cfg.asr.beam_size <= 0:
        raise UserError(
            message_vi="Các giá trị asr.hotwords_max_chars, asr.hotwords_max_terms, asr.batch_size và asr.beam_size phải lớn hơn 0.",
            hint_vi="Đặt hotwords_max_chars=200, hotwords_max_terms=30, batch_size=8 và beam_size=3 (hoặc số nguyên dương).",
        )
    if cfg.loudnorm_mode not in _VALID_LOUDNORM_MODES:
        raise UserError(
            message_vi=f"Chế độ chuẩn hóa âm lượng loudnorm_mode='{cfg.loudnorm_mode}' không hợp lệ.",
            hint_vi="Chỉ chấp nhận '2pass', '1pass' hoặc 'off' cho loudnorm_mode.",
        )
    if not (0.0 <= cfg.asr.low_prob_threshold <= 1.0):
        raise UserError(
            message_vi=f"Ngưỡng asr.low_prob_threshold={cfg.asr.low_prob_threshold} phải nằm trong đoạn [0.0, 1.0].",
            hint_vi="Đặt asr.low_prob_threshold trong khoảng 0.0 đến 1.0 (mặc định 0.5).",
        )
    if not (0 <= cfg.glossary.fuzzy_threshold <= 100):
        raise UserError(
            message_vi="Ngưỡng glossary.fuzzy_threshold phải nằm trong khoảng 0 đến 100.",
            hint_vi="Đặt glossary.fuzzy_threshold trong đoạn [0, 100] (vd: 88).",
        )
    if (
        isinstance(cfg.glossary.auto_fix_threshold, bool)
        or not isinstance(cfg.glossary.auto_fix_threshold, (int, float))
        or not (0 <= cfg.glossary.auto_fix_threshold <= 100)
    ):
        raise UserError(
            message_vi="Ngưỡng glossary.auto_fix_threshold phải nằm trong khoảng 0 đến 100.",
            hint_vi="Đặt glossary.auto_fix_threshold trong đoạn [0, 100] (vd: 92).",
        )
    if not isinstance(cfg.glossary.use_two_pass, bool):
        raise UserError(
            message_vi="Tham số glossary.use_two_pass phải là kiểu boolean (true/false).",
            hint_vi="Đặt glossary.use_two_pass là true hoặc false trong config.yaml.",
        )
    if (
        isinstance(cfg.glossary.llm_domain_max_terms, bool)
        or not isinstance(cfg.glossary.llm_domain_max_terms, int)
        or cfg.glossary.llm_domain_max_terms <= 0
    ):
        raise UserError(
            message_vi="Tham số glossary.llm_domain_max_terms phải là số nguyên lớn hơn 0.",
            hint_vi="Đặt glossary.llm_domain_max_terms > 0 (mặc định 100).",
        )
    for name, val in (
        ("glossary.enable_chunk_analysis", cfg.glossary.enable_chunk_analysis),
        ("asr.enable_chapter_bias", cfg.asr.enable_chapter_bias),
    ):
        if not isinstance(val, bool):
            raise UserError(
                message_vi=f"Tham số {name} phải là kiểu boolean (true/false).",
                hint_vi=f"Đặt {name} là true hoặc false trong config.yaml.",
            )
    for name, val, min_val in (
        ("glossary.chunk_chars_target", cfg.glossary.chunk_chars_target, 400),
        ("glossary.chunk_batch_size", cfg.glossary.chunk_batch_size, 1),
        ("glossary.chunk_max_markers", cfg.glossary.chunk_max_markers, 1),
        ("glossary.chunk_max_related_terms", cfg.glossary.chunk_max_related_terms, 0),
        ("glossary.slide_outline_max_chars", cfg.glossary.slide_outline_max_chars, 500),
        ("asr.chapter_trigger_min_terms", cfg.asr.chapter_trigger_min_terms, 0),
        ("asr.chapter_same_topic_tail_chars", cfg.asr.chapter_same_topic_tail_chars, 0),
    ):
        if isinstance(val, bool) or not isinstance(val, int) or val < min_val:
            raise UserError(
                message_vi=f"Tham số {name}={val!r} phải là số nguyên >= {min_val}.",
                hint_vi=f"Đặt {name} >= {min_val} trong config.yaml.",
            )
    for name, val, min_val, max_val in (
        ("asr.chapter_trigger_min_duration_sec", cfg.asr.chapter_trigger_min_duration_sec, 0.0, None),
        ("asr.chapter_target_sec", cfg.asr.chapter_target_sec, 60.0, None),
        ("asr.chapter_cut_search_window_sec", cfg.asr.chapter_cut_search_window_sec, 0.0, None),
        ("asr.chapter_min_silence_sec", cfg.asr.chapter_min_silence_sec, 0.0, None),
        ("asr.chapter_pad_sec", cfg.asr.chapter_pad_sec, 0.0, 2.0),
        ("asr.chapter_fallback_overlap_sec", cfg.asr.chapter_fallback_overlap_sec, 0.0, None),
        ("asr.chapter_tail_min_topic_sec", cfg.asr.chapter_tail_min_topic_sec, 60.0, None),
    ):
        if (
            isinstance(val, bool)
            or not isinstance(val, (int, float))
            or val < min_val
            or (max_val is not None and val > max_val)
        ):
            bounds = f"[{min_val}, {max_val}]" if max_val is not None else f">= {min_val}"
            raise UserError(
                message_vi=f"Tham số {name}={val!r} phải là số nằm trong {bounds}.",
                hint_vi=f"Đặt {name} trong {bounds} trong config.yaml.",
            )
    if cfg.llm.max_terms <= 0 or cfg.llm.max_retries < 0:
        raise UserError(
            message_vi="Tham số llm.max_terms phải > 0 và llm.max_retries phải >= 0.",
            hint_vi="Kiểm tra lại nhóm cấu hình llm trong config.yaml.",
        )
    if (
        isinstance(cfg.llm.max_concurrency, bool)
        or not isinstance(cfg.llm.max_concurrency, int)
        or cfg.llm.max_concurrency < 1
    ):
        raise UserError(
            message_vi=f"Tham số llm.max_concurrency={cfg.llm.max_concurrency!r} phải là số nguyên >= 1.",
            hint_vi="Đặt llm.max_concurrency >= 1 trong config.yaml (mặc định 1).",
        )
    if cfg.llm.reasoning_effort not in _VALID_REASONING_EFFORTS:
        raise UserError(
            message_vi=f"Giá trị llm.reasoning_effort={cfg.llm.reasoning_effort!r} không hợp lệ.",
            hint_vi="Chỉ chấp nhận null, 'low', 'medium' hoặc 'high' cho llm.reasoning_effort.",
        )
    if not isinstance(cfg.llm.fallback_models, list) or any(
        not isinstance(m, str) or not m.strip() for m in cfg.llm.fallback_models
    ):
        raise UserError(
            message_vi="Tham số llm.fallback_models phải là danh sách chuỗi tên mô hình khác rỗng.",
            hint_vi="Đặt llm.fallback_models là danh sách tên mô hình hợp lệ (hoặc [] nếu không dùng dự phòng).",
        )
    if cfg.subtitle.max_chars <= 0 or cfg.subtitle.max_lines <= 0:
        raise UserError(
            message_vi="Tham số phụ đề subtitle.max_chars và subtitle.max_lines phải lớn hơn 0.",
            hint_vi="Đặt mặc định subtitle.max_chars=42 và subtitle.max_lines=2.",
        )
    if cfg.wiki.max_pages <= 0 or cfg.wiki.max_candidates <= 0 or cfg.wiki.timeout_s <= 0:
        raise UserError(
            message_vi="Các tham số wiki.max_pages, wiki.max_candidates và wiki.timeout_s phải lớn hơn 0.",
            hint_vi="Kiểm tra lại nhóm cấu hình wiki trong config.yaml.",
        )
    if (
        cfg.transcript.max_candidates <= 0
        or cfg.transcript.block_chars <= 0
        or cfg.transcript.max_examples <= 0
        or cfg.transcript.max_doc_chars <= 0
        or cfg.transcript.max_doc_mb <= 0
    ):
        raise UserError(
            message_vi="Các tham số trong nhóm transcript phải lớn hơn 0.",
            hint_vi="Kiểm tra lại nhóm cấu hình transcript trong config.yaml.",
        )


def load_config(path: Path | None = None) -> Config:
    """Nạp tệp cấu hình và trộn đè lên config.yaml mặc định."""
    base_data = _read_yaml_mapping(DEFAULT_CONFIG_PATH)
    _validate_keys(base_data, DEFAULT_CONFIG_PATH.name)

    merged = base_data
    if path is not None:
        override_path = Path(path)
        if override_path.resolve() != DEFAULT_CONFIG_PATH.resolve():
            override_data = _read_yaml_mapping(override_path)
            _validate_keys(override_data, override_path.name)
            merged = _deep_merge(base_data, override_data)

    raw_loudnorm_mode = merged.get("loudnorm_mode", "2pass")
    if raw_loudnorm_mode is False:
        raw_loudnorm_mode = "off"

    try:
        cfg = Config(
            max_file_mb=merged["max_file_mb"],
            max_duration_min=merged["max_duration_min"],
            loudness_lufs=merged["loudness_lufs"],
            loudnorm_mode=raw_loudnorm_mode,
            asr=ASRConfig(**merged.get("asr", {})),
            glossary=GlossaryConfig(**merged.get("glossary", {})),
            llm=LLMConfig(**merged.get("llm", {})),
            subtitle=SubtitleConfig(**merged.get("subtitle", {})),
            wiki=WikiConfig(**merged.get("wiki", {})),
            transcript=TranscriptConfig(**merged.get("transcript", {})),
            seed=merged["seed"],
            mode=merged["mode"],
        )
    except (KeyError, TypeError) as exc:
        raise UserError(
            message_vi=f"Cấu hình thiếu khóa bắt buộc hoặc sai kiểu dữ liệu ({exc}).",
            hint_vi="Kiểm tra lại các mục trong config.yaml mặc định và tệp ghi đè.",
        ) from None

    _validate_config_values(cfg)
    return cfg
