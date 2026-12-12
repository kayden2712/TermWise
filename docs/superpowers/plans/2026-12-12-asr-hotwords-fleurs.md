# ASR Hotwords, Dual Pipeline & FLEURS Calibration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade Termwise's ASR core to support bounded `hotwords` biasing, `Word.probability` tracking, shared-model dual pipelines (`raw_pipeline: batched`, `main_pipeline: standard`) with cross-pipeline reuse guards, and an offline-testable FLEURS `vi_vn` calibration script (`eval/fleurs_calibrate.py`).

**Architecture:** `FasterWhisperBackend` (and `PhoWhisperBackend`) loads a single `WhisperModel` and lazily wraps `BatchedInferencePipeline(model=self._model)` so two-pass ASR never duplicates model weights in RAM/VRAM. Shared helpers in `glossary.py` build prioritized `hotwords` and decide cross-pipeline reuse uniformly across `runner.py`, `jobs.py`, and `eval/run_experiments.py`, while `eval/fleurs_calibrate.py` downloads raw FLEURS `vi_vn` splits via the already-installed `huggingface-hub` package without adding dependencies to `requirements.txt`.

**Tech Stack:** Python 3.10+, `faster-whisper==1.2.1` (`WhisperModel`, `BatchedInferencePipeline`), `huggingface-hub==2.6.0`, `jiwer==4.0.0`, `PyYAML==6.0.4`, `pytest==9.2.0`.

**Spec:** [docs/superpowers/specs/2026-12-12-asr-hotwords-fleurs-design.md](file:///home/kayden/Projects/Termwise/docs/superpowers/specs/2026-12-12-asr-hotwords-fleurs-design.md)

---

## Global Constraints

- Pin `faster-whisper==1.2.1` in `Backend/requirements.txt`; do **not** add `datasets` or any new packages to `Backend/requirements.txt`.
- Never pass `prefix` to `faster-whisper` (`prefix` disables `hotwords` in `WhisperModel.get_prompt`).
- `BatchedInferencePipeline.transcribe` must always explicitly pass `without_timestamps=False`, `vad_filter=True`, `word_timestamps=self.word_timestamps`, and `batch_size=self.batch_size`.
- **NFR-08:** Application logs may only record integer counts/metrics (e.g., `token_count`, `pipeline`); never log `hotwords` text or lecture transcript text.
- **No breaking Web API / Frontend changes in Gói A:** Keep all `/api/*` endpoints, DTOs, and `Frontend/` unchanged.
- All `pytest` tests must run offline with no GPU, no network access, and no FLEURS downloads (run commands from `Backend/` using `.venv/bin/pytest`).
- Cross-platform Windows & Linux: use `pathlib`, UTF-8, and Unicode NFC normalization on text inputs.

## Review Focus

1. **Legacy disk cache JSON without `"probability"` on words:** `_deserialize_segments` must load older cache files with `Word.probability=None` instead of failing or discarding cache → tested in Task 3 (`test_deserialize_legacy_cache_without_probability`).
2. **Oversized single term & NFC/NFD cross-source duplicates in `build_hotwords`:** A term exceeding remaining `hotwords_max_chars` must be skipped without mid-term truncation or blocking shorter subsequent terms, and NFD/case duplicates must keep the highest-priority source → tested in Task 2 (`test_hotwords_skips_oversized_and_dedupes_nfc`).
3. **Floating-point probability drift & empty/multi-word alignment edge cases:** Backend must clamp raw probabilities to `[0.0, 1.0]` before creating `Word`, while `validate_segments` rejects out-of-range values; FLEURS alignment must handle empty ASR output, `probability=None`, and multi-word `Word.text` tokens without crashing or dividing by zero → tested in Task 3 (`test_word_probability_clamped`) & Task 5 (`test_fleurs_alignment_edge_cases`).
4. **Unsafe paths in FLEURS `.tar.gz` archives:** Tar extraction in `eval/fleurs_calibrate.py` must reject `..` or absolute paths with `UserError` → tested in Task 5 (`test_safe_tar_extract_rejects_traversal`).
5. **Forcing `word_timestamps=True` in `run_raw_pass` without mutating caller `cfg`:** Even when `cfg.asr.word_timestamps=False`, `run_raw_pass` must produce `Word.probability` on the raw pass while leaving the caller's `cfg.asr.word_timestamps` unchanged → tested in Task 4 (`test_run_raw_pass_forces_word_timestamps_without_mutating_cfg`).

---

## File Structure

- **Modify:** `Backend/schemas.py` — add `Word.probability: float | None = None` and `[0.0, 1.0]` check in `validate_segments`.
- **Modify:** `Backend/config.yaml`, `Backend/config.py` — add `asr.bias`, `asr.hotwords_max_chars`, `asr.hotwords_max_terms`, `asr.low_prob_threshold`, `asr.raw_pipeline`, `asr.main_pipeline`, `asr.batch_size` and validation.
- **Modify:** `Backend/glossary.py` — add `build_hotwords`, `build_asr_bias_inputs`, `can_reuse_raw_pass`.
- **Modify:** `Backend/asr.py` — dual-pipeline shared-model `FasterWhisperBackend`/`PhoWhisperBackend`, `hotwords` + `pipeline` params, backward-compatible backend invocation helper, `Word.probability` preservation, `hotwords` token-count logging, expanded cache key.
- **Modify:** `Backend/runner.py`, `Backend/jobs.py`, `Backend/eval/run_experiments.py` — wire `raw_pipeline`/`main_pipeline`, `build_asr_bias_inputs`, `can_reuse_raw_pass`, and C0 pipeline/cache isolation.
- **Create:** `Backend/eval/fleurs_calibrate.py` — standalone FLEURS `vi_vn` downloader (via `huggingface-hub`) and calibration CLI for experiments `(a)` and `(b)`.
- **Modify tests:** `Backend/tests/test_config_schema.py`, `Backend/tests/test_glossary_load.py`, `Backend/tests/test_asr.py`, `Backend/tests/test_runner.py`, `Backend/tests/test_transcript_terms.py`, `Backend/tests/test_api.py`, `Backend/tests/test_experiments.py`.
- **Create test:** `Backend/tests/test_fleurs_calibrate.py`.

---

### Task 1: Data Contract & ASR Configuration

**Files:**
- Modify: `Backend/schemas.py:8-13`, `Backend/schemas.py:85-92`
- Modify: `Backend/config.yaml:6-13`
- Modify: `Backend/config.py:18-26`, `Backend/config.py:196-215`
- Test: `Backend/tests/test_config_schema.py`

**Interfaces:**
- Consumes: existing `Config`, `ASRConfig`, `Word`, `validate_segments`, `UserError`.
- Produces:
  - `Word(start: float, end: float, text: str, probability: float | None = None)` in `Backend/schemas.py`
  - `ASRConfig` fields in `Backend/config.py`: `bias: str = "hotwords"`, `prompt_max_chars: int = 400`, `hotwords_max_chars: int = 200`, `hotwords_max_terms: int = 30`, `low_prob_threshold: float = 0.5`, `raw_pipeline: str = "batched"`, `main_pipeline: str = "standard"`, `batch_size: int = 8`

- [ ] **Step 1: Write failing tests in `Backend/tests/test_config_schema.py`**

Add tests checking defaults, overrides, invalid ASR config values, and `Word.probability` bounds:

```python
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
```

- [ ] **Step 2: Run targeted tests to verify they fail**

Run from `Backend/`: `.venv/bin/pytest tests/test_config_schema.py -v`
Expected: FAIL on missing `ASRConfig` attributes and unexpected keyword `probability` on `Word`.

- [ ] **Step 3: Implement schema and config changes**

- In `Backend/schemas.py`: add `probability: float | None = None` to `Word`. In `validate_segments`, verify `if word.probability is not None and not (0.0 <= word.probability <= 1.0): raise ValueError(...)`.
- In `Backend/config.yaml`: add under `asr:`: `bias: hotwords`, `hotwords_max_chars: 200`, `hotwords_max_terms: 30`, `low_prob_threshold: 0.5`, `raw_pipeline: batched`, `main_pipeline: standard`, `batch_size: 8`.
- In `Backend/config.py`: add the 7 fields with matching defaults to `ASRConfig`, and validate in `_validate_config_values`:
  - `cfg.asr.bias in {"hotwords", "initial_prompt"}`
  - `cfg.asr.raw_pipeline in {"batched", "standard"}` and `cfg.asr.main_pipeline in {"batched", "standard"}`
  - `cfg.asr.hotwords_max_chars > 0`, `cfg.asr.hotwords_max_terms > 0`, `cfg.asr.batch_size > 0`
  - `0.0 <= cfg.asr.low_prob_threshold <= 1.0`
  (Each raises `UserError` with Vietnamese `message_vi` and `hint_vi`.)

- [ ] **Step 4: Run tests to verify they pass**

Run from `Backend/`: `.venv/bin/pytest tests/test_config_schema.py -v`
Expected: PASS (all tests in `test_config_schema.py`).

- [ ] **Step 5: Commit**

```bash
git add Backend/schemas.py Backend/config.yaml Backend/config.py Backend/tests/test_config_schema.py
git commit -m "feat(asr): add Word.probability schema and hotwords/pipeline config fields"
```

---

### Task 2: Priority Hotwords Builder & Bias Routing Helpers

**Files:**
- Modify: `Backend/glossary.py:345-372`
- Test: `Backend/tests/test_glossary_load.py`

**Interfaces:**
- Consumes: `Term` (`Backend/schemas.py`), `Config` (`Backend/config.py`), `build_asr_prompt` (`Backend/glossary.py`).
- Produces (in `Backend/glossary.py`):
  - `build_hotwords(terms: list[Term], cfg: Config) -> str`
  - `build_asr_bias_inputs(terms: list[Term], cfg: Config) -> tuple[str | None, str | None]` — returns `(initial_prompt, hotwords)`
  - `can_reuse_raw_pass(cfg: Config, active_terms: list[Term]) -> bool`

- [ ] **Step 1: Write failing tests in `Backend/tests/test_glossary_load.py`**

```python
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
    # Priority order: user > asr_raw/doc > builtin > wiki; respects char cap without cutting mid-term
    result = build_hotwords(terms, cfg)
    assert result == "UserTerm, RawTerm"
    assert len(result) <= cfg.asr.hotwords_max_chars

    cfg.asr.hotwords_max_chars = 200
    cfg.asr.hotwords_max_terms = 2
    result_term_cap = build_hotwords(terms, cfg)
    assert result_term_cap == "UserTerm, RawTerm"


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
```

- [ ] **Step 2: Run targeted tests to verify they fail**

Run from `Backend/`: `.venv/bin/pytest tests/test_glossary_load.py -v`
Expected: FAIL with `ImportError` for `build_hotwords`, `build_asr_bias_inputs`, `can_reuse_raw_pass`.

- [ ] **Step 3: Implement `build_hotwords`, `build_asr_bias_inputs`, and `can_reuse_raw_pass` in `Backend/glossary.py`**

- Source priority rank helper `_source_priority(source: str) -> int`: `"user" -> 0`, `"asr_raw" | "doc" -> 1`, `"builtin" -> 2`, all others (`"wiki"`, etc.) `-> 3`.
- `build_hotwords(terms: list[Term], cfg: Config) -> str`:
  - Stable-sort `terms` by `_source_priority(item.source)` (Python `sorted` preserves caller order within each group).
  - Dedupe on `_nfc(item.term).strip().lower()`, skip empty strings.
  - Stop when `len(selected) >= cfg.asr.hotwords_max_terms`.
  - If `current_len + sep_len + len(canonical) <= cfg.asr.hotwords_max_chars`, append and advance `current_len`; otherwise skip the oversized term and continue scanning (matching `build_asr_prompt`).
  - Return `", ".join(selected)`.
- `build_asr_bias_inputs(terms: list[Term], cfg: Config) -> tuple[str | None, str | None]`: returns `(None, None)` when `not cfg.glossary.use_asr or not terms`; routes to `(None, build_hotwords(terms, cfg) or None)` when `cfg.asr.bias == "hotwords"` and `(build_asr_prompt(terms, max_chars=cfg.asr.prompt_max_chars) or None, None)` when `cfg.asr.bias == "initial_prompt"`.
- `can_reuse_raw_pass(cfg: Config, active_terms: list[Term]) -> bool`: returns `False` if `cfg.asr.raw_pipeline != cfg.asr.main_pipeline`, else `(not cfg.glossary.use_asr) or (not active_terms)`.

- [ ] **Step 4: Run tests to verify they pass**

Run from `Backend/`: `.venv/bin/pytest tests/test_glossary_load.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add Backend/glossary.py Backend/tests/test_glossary_load.py
git commit -m "feat(glossary): add prioritized build_hotwords, bias routing, and reuse guard helpers"
```

---

### Task 3: Dual-Pipeline Shared-Model ASR Core & Cache

**Files:**
- Modify: `Backend/asr.py:1-499`
- Test: `Backend/tests/test_asr.py`

**Interfaces:**
- Consumes: `Word.probability` (`Backend/schemas.py`), `ASRConfig` fields (`Backend/config.py`).
- Produces (in `Backend/asr.py`):
  - `ASRBackend.transcribe(self, wav: Path, initial_prompt: str | None = None, hotwords: str | None = None, *, pipeline: str | None = None) -> list[Segment]`
  - `FasterWhisperBackend(model_name, word_timestamps=True, vad_filter=True, language="vi", batch_size=8, default_pipeline="standard")` (and subclass `PhoWhisperBackend` forwarding `batch_size` and `default_pipeline`)
  - `get_backend(cfg: Config) -> ASRBackend`
  - `run_asr(wav: Path, cfg: Config, initial_prompt: str | None = None, hotwords: str | None = None, *, pipeline: str | None = None, backend: ASRBackend | None = None, cache_dir: Path | None = None) -> list[Segment]`

- [ ] **Step 1: Write failing tests in `Backend/tests/test_asr.py`**

Add offline unit tests using mocked `WhisperModel` / `BatchedInferencePipeline` (via `monkeypatch` on `faster_whisper` module) and a new `FakeHotwordsASR`:

- `test_hotwords_passed_and_word_probability_kept_both_pipelines(tmp_path, monkeypatch)`:
  - Fake `WhisperModel` records every `.transcribe(...)` kwargs and tracks instantiation count; fake `BatchedInferencePipeline` wraps `model` and records `.transcribe(...)` kwargs. Both return a fake segment with `Word(start=0.0, end=0.4, word="Python", probability=0.92)` and `Word(start=0.5, end=0.9, word="API", probability=0.35)`.
  - Call `backend.transcribe(wav, hotwords="Python, API", pipeline="standard")` and `backend.transcribe(wav, hotwords="Python, API", pipeline="batched")` on the **same** `FasterWhisperBackend` instance.
  - Assert:
    - `WhisperModel` was instantiated **once** (shared model between pipelines).
    - Both calls received `hotwords="Python, API"`, `word_timestamps=True`, and `"prefix"` not in kwargs (or `None`).
    - The `batched` call received `without_timestamps=False`, `vad_filter=True`, and `batch_size=8`.
    - Both outputs preserve `words[0].probability == 0.92` and `words[1].probability == 0.35`.
- `test_word_probability_clamped_and_preserved_across_merge_and_cache(tmp_path, monkeypatch)`:
  - Backend receives raw probabilities `1.0002` and `-0.0005` → clamped to `1.0` and `0.0`.
  - `merge_chunks` and `run_asr` disk cache round-trip preserve exact `Word.probability`.
- `test_deserialize_legacy_cache_without_probability(tmp_path)`:
  - Write a cache JSON whose `words` entries only have `{"start": 0.0, "end": 0.5, "text": "Python"}` (no `"probability"` key); verify `_deserialize_segments` returns `Word(..., probability=None)` without error.
- `test_cache_key_hotwords_and_pipeline(tmp_path)`:
  - Changing `hotwords`, changing `pipeline` (`"standard"` vs `"batched"`), or changing `batch_size` (on `"batched"`) causes a cache miss and calls the fake backend again; repeating identical args hits cache.
- `test_hotwords_token_log_no_leak(tmp_path, monkeypatch, caplog)`:
  - Fake `WhisperModel` exposes `hf_tokenizer.encode(text)` returning an object with `.ids = [1, 2, 3, 4]`.
  - Pass `hotwords="SECRET_TERM_XYZ"` at `INFO` log level.
  - Assert `"4"` (token count) appears in logs and `"SECRET_TERM_XYZ"` does **not** appear anywhere in `caplog.text` (NFR-08).

- [ ] **Step 2: Run targeted tests to verify they fail**

Run from `Backend/`: `.venv/bin/pytest tests/test_asr.py -v`
Expected: FAIL on new tests (missing `hotwords`/`pipeline` args, missing `probability`, missing `BatchedInferencePipeline` branch).

- [ ] **Step 3: Implement dual-pipeline shared-model ASR core in `Backend/asr.py`**

- Update `ASRBackend.transcribe` protocol signature to `(self, wav: Path, initial_prompt: str | None = None, hotwords: str | None = None, *, pipeline: str | None = None) -> list[Segment]`.
- Add helper `_invoke_backend_transcribe(backend, wav, initial_prompt, hotwords, pipeline)` inspecting `inspect.signature(backend.transcribe)`: pass `hotwords` only if accepted (or `VAR_KEYWORD`), pass `pipeline` only if accepted (or `VAR_KEYWORD`). Keep positional/keyword compat with legacy 2-arg `FakeASR`.
- Update `FasterWhisperBackend`:
  - Accept `batch_size: int = 8` and `default_pipeline: str = "standard"`; store `self._batched_model: Any = None` and `self._device: str = "cpu"`.
  - `_load_model()` sets `self._device = "cuda"` on CUDA success, `"cpu"` on fallback.
  - `_load_batched_model()` calls `model = self._load_model()` and lazily creates `BatchedInferencePipeline(model=model)` once.
  - In `transcribe(wav, initial_prompt=None, hotwords=None, *, pipeline=None)`:
    - Validate `active_pipeline = pipeline or self.default_pipeline` is in `{"standard", "batched"}` (else `UserError`).
    - Normalize `prompt = _nfc(initial_prompt) if initial_prompt else None` and `hw = _nfc(hotwords) if hotwords else None`.
    - Never pass `prefix`.
    - Log `hotwords` token count (integer only, never text) via `model.hf_tokenizer.encode(" " + hw.strip()).ids` if available.
    - If `active_pipeline == "batched"`:
      - If `self._device == "cpu"` and `self.batch_size > 1`, log `INFO` note mentioning CPU + `batch_size` (without mutating `batch_size`).
      - Call `batched_model.transcribe(str(Path(wav)), language=self.language, initial_prompt=prompt, hotwords=hw, vad_filter=True, without_timestamps=False, word_timestamps=self.word_timestamps, batch_size=self.batch_size)`.
    - Else (`"standard"`):
      - Call `model.transcribe(str(Path(wav)), language=self.language, initial_prompt=prompt, hotwords=hw, vad_filter=self.vad_filter, word_timestamps=self.word_timestamps)`.
    - Extract `raw_prob = getattr(rw, "probability", None)`; if numeric (`raw_prob is not None` and finite), clamp `max(0.0, min(1.0, float(raw_prob)))`, else `None`; store on `Word`.
- Update `PhoWhisperBackend` and `get_backend(cfg)` to pass `batch_size=cfg.asr.batch_size` and `default_pipeline=cfg.asr.main_pipeline`.
- Preserve `w.probability` in `_shift_segment`, `merge_chunks`, `_serialize_segments` (include `"probability": w.probability`), and `_deserialize_segments` (read `w.get("probability")`, defaulting to `None` for legacy cache files).
- Update `_build_cache_key` and `_transcribe_with_chunking` and `run_asr` to accept `hotwords: str | None = None` and `pipeline: str | None = None` (defaulting to `cfg.asr.main_pipeline`), adding `"pipeline"`, `"batch_size"` (`cfg.asr.batch_size if active_pipeline == "batched" else None`), `"hotwords"`, and `"faster_whisper_version"` (`importlib.metadata.version("faster-whisper")` with `"unknown"` fallback) to the cache payload and saved JSON metadata.

- [ ] **Step 4: Run tests to verify they pass**

Run from `Backend/`: `.venv/bin/pytest tests/test_asr.py -v`
Expected: PASS (all existing and new tests in `test_asr.py`).

- [ ] **Step 5: Commit**

```bash
git add Backend/asr.py Backend/tests/test_asr.py
git commit -m "feat(asr): add hotwords, Word.probability, and shared-model batched/standard pipeline"
```

---

### Task 4: Call-Site Wiring & Cross-Pipeline Reuse Guard

**Files:**
- Modify: `Backend/runner.py:76-205`
- Modify: `Backend/jobs.py:480-525`
- Modify: `Backend/eval/run_experiments.py:505-635`
- Test: `Backend/tests/test_runner.py`, `Backend/tests/test_transcript_terms.py`, `Backend/tests/test_api.py`, `Backend/tests/test_experiments.py`

**Interfaces:**
- Consumes: `build_asr_bias_inputs`, `can_reuse_raw_pass` (`Backend/glossary.py`), `run_asr(..., hotwords=..., pipeline=...)` (`Backend/asr.py`).
- Produces:
  - `run_raw_pass` always runs with `pipeline=cfg.asr.raw_pipeline`, `initial_prompt=None`, `hotwords=None`, `word_timestamps=True` (via shallow copy of `cfg`), and includes `raw_pipeline`, `batch_size` (if batched), `faster_whisper_version` in session cache key.
  - `run_pipeline`, `JobWorker._execute_run`, and `run_experiments` all route bias via `build_asr_bias_inputs`, run main ASR with `pipeline=cfg.asr.main_pipeline`, and forbid cross-pipeline raw-pass reuse via `can_reuse_raw_pass`.
  - In `run_experiments`, `C0` runs on `main_pipeline` and never shares cache with `C5`'s `raw_pipeline` when `raw_pipeline != main_pipeline`.

- [ ] **Step 1: Write failing tests across `test_runner.py`, `test_transcript_terms.py`, `test_api.py`, and `test_experiments.py`**

Update `FakeASR` in those 4 test files to accept `(self, wav, initial_prompt=None, hotwords=None, *, pipeline=None)` and record `(initial_prompt, hotwords, pipeline)`. Add/update assertions:
- `Backend/tests/test_runner.py`:
  - `test_run_pipeline_routes_bias_hotwords_and_initial_prompt`: with `cfg.asr.bias="hotwords"` (default), asserts `hotwords=="Python, API"` and `initial_prompt is None`; with `cfg.asr.bias="initial_prompt"`, asserts `initial_prompt=="Python, API"` and `hotwords is None`; with `use_asr=False`, asserts both `None`.
  - `test_pipeline_selection_and_no_raw_reuse_across_pipelines`:
    - `run_raw_pass` invokes backend with `pipeline="batched"` (`cfg.asr.raw_pipeline`), `hotwords=None`, `initial_prompt=None`.
    - `run_pipeline` invokes backend with `pipeline="standard"` (`cfg.asr.main_pipeline`) and does **not** reuse `precomputed_raw` even when `terms=None` or `use_asr=False` if `raw_pipeline != main_pipeline`.
    - When `raw_pipeline == main_pipeline`, `run_pipeline` **does** reuse `precomputed_raw` when `terms=None` or `use_asr=False`.
  - `test_run_raw_pass_forces_word_timestamps_without_mutating_cfg`: pass `cfg` with `cfg.asr.word_timestamps = False` and a `FakeASR` returning words with `probability=0.42`; assert `run_raw_pass` returns segments with `words` intact (including `probability=0.42`) AND `cfg.asr.word_timestamps` remains `False`.
- `Backend/tests/test_transcript_terms.py`:
  - Update `test_raw_pass_cache_and_session_cleanup` to test both cross-pipeline no-reuse (default `batched != standard`) and same-pipeline reuse (`standard == standard`), and verify `hotwords == "Python"` when `bias == "hotwords"`.
- `Backend/tests/test_api.py`:
  - Update `test_run_reuses_precomputed_raw_pass_...` to verify:
    - With default config (`raw_pipeline="batched"`, `main_pipeline="standard"`): `/prepare` calls `pipeline="batched"`, `/run` with `skip=True` calls `pipeline="standard"` (no cross-pipeline reuse), `/run` with `approved_terms` passes `hotwords="Docker"` on `pipeline="standard"`.
    - With `cfg` where `raw_pipeline == main_pipeline == "standard"`: `/run` with `skip=True` reuses `raw_segments` (does not invoke ASR a second time).
- `Backend/tests/test_experiments.py`:
  - Update `FakeASR` to inspect `bias_text = hotwords or initial_prompt or ""` and record `(name, initial_prompt, hotwords, pipeline)`.
  - Add `test_c0_uses_main_pipeline_not_raw_cache`: run `c0` and `c5` with default `raw_pipeline="batched"`, `main_pipeline="standard"`; assert `c0` calls `pipeline="standard"`, `c5` raw pass calls `pipeline="batched"`, and `c0` does **not** reuse `c5`'s raw cache.

- [ ] **Step 2: Run targeted tests to verify they fail**

Run from `Backend/`: `.venv/bin/pytest tests/test_runner.py tests/test_transcript_terms.py tests/test_api.py tests/test_experiments.py -v`
Expected: FAIL on pipeline routing, `hotwords` assertions, and cross-pipeline no-reuse checks.

- [ ] **Step 3: Implement call-site updates in `runner.py`, `jobs.py`, and `eval/run_experiments.py`**

- **`Backend/runner.py`:**
  - In `_build_raw_pass_cache_key(src, cfg)`: add `"pipeline": cfg.asr.raw_pipeline`, `"batch_size": cfg.asr.batch_size if cfg.asr.raw_pipeline == "batched" else None`, `"word_timestamps": True`, `"faster_whisper_version": _pkg_version("faster-whisper")`.
  - In `run_raw_pass`: create `raw_cfg = copy.deepcopy(cfg); raw_cfg.asr.word_timestamps = True`; call `run_asr(wav_path, raw_cfg, initial_prompt=None, hotwords=None, pipeline=raw_cfg.asr.raw_pipeline, backend=asr_backend, cache_dir=cache_dir)`.
  - In `run_pipeline`: replace reuse check with `precomputed_raw is not None and can_reuse_raw_pass(cfg, active_terms)`; compute `initial_prompt, hotwords = build_asr_bias_inputs(active_terms, cfg)`; call `run_asr(wav_path, cfg, initial_prompt=initial_prompt, hotwords=hotwords, pipeline=cfg.asr.main_pipeline, backend=asr_backend, cache_dir=cache_dir)`.
- **`Backend/jobs.py`:**
  - In `_execute_run`: replace reuse check with `precomputed_raw is not None and can_reuse_raw_pass(web_cfg, active_terms)`; compute `initial_prompt, hotwords = build_asr_bias_inputs(active_terms, web_cfg)`; call `run_asr(wav_path, web_cfg, initial_prompt=initial_prompt, hotwords=hotwords, pipeline=web_cfg.asr.main_pipeline, backend=self.asr_backend)`.
- **`Backend/eval/run_experiments.py`:**
  - Update `_get_cached_asr(item, wav_path, cfg, initial_prompt, hotwords, pipeline)`: include `pipeline`, `cfg.asr.batch_size if pipeline == "batched" else None`, `norm_hotwords`, and `_pkg_version("faster-whisper")` in `cache_key`; pass `hotwords=norm_hotwords or None, pipeline=pipeline` to `run_asr`.
  - For C5 raw pass (`if cfg.glossary.use_transcript`): use a copy `raw_cfg` with `word_timestamps=True` and call `_get_cached_asr(..., initial_prompt=None, hotwords=None, pipeline=cfg.asr.raw_pipeline)`.
  - For main ASR (all configs `C0–C5`, including `C0`): compute `initial_prompt, hotwords = build_asr_bias_inputs(active_terms, cfg)` and call `_get_cached_asr(..., initial_prompt=initial_prompt, hotwords=hotwords, pipeline=cfg.asr.main_pipeline)`.

- [ ] **Step 4: Run full Backend test suite to verify zero regressions**

Run from `Backend/`: `.venv/bin/pytest -v`
Expected: PASS (100% of Backend tests green).

- [ ] **Step 5: Commit**

```bash
git add Backend/runner.py Backend/jobs.py Backend/eval/run_experiments.py Backend/tests/test_runner.py Backend/tests/test_transcript_terms.py Backend/tests/test_api.py Backend/tests/test_experiments.py
git commit -m "feat(asr): wire hotwords bias, dual pipelines, and cross-pipeline reuse guard across runner, jobs, and experiments"
```

---

### Task 5: FLEURS `vi_vn` Calibration Script (`eval/fleurs_calibrate.py`)

**Files:**
- Create: `Backend/eval/fleurs_calibrate.py`
- Create: `Backend/tests/test_fleurs_calibrate.py`

**Interfaces:**
- Consumes: `Config`, `load_config` (`Backend/config.py`), `ASRBackend`, `get_backend`, `run_asr` (`Backend/asr.py`), `Segment`, `Word` (`Backend/schemas.py`), `UserError` (`Backend/errors.py`), `_normalize_text`, `compute_wer` (`Backend/eval/wer.py`), `huggingface_hub.hf_hub_download` (already installed), `jiwer.process_words` (already installed).
- Produces (in `Backend/eval/fleurs_calibrate.py`):
  - `@dataclass class FleursSample(id: str, audio_path: Path, ref_text: str)`
  - `safe_extract_tar_gz(archive_path: Path, dest_dir: Path) -> None`
  - `load_fleurs_split(split: Literal["validation", "test"], cache_dir: Path, *, max_samples: int | None = None, downloader=None) -> list[FleursSample]`
  - `align_hyp_words(ref_text: str, segments: list[Segment]) -> list[tuple[str, float | None, bool]]` — returns `(norm_word, probability, is_wrong)`
  - `evaluate_low_prob_thresholds(samples: list[FleursSample], predictions: list[list[Segment]], thresholds: list[float]) -> dict[str, Any]` — returns `{"wer": float, "total_words": int, "rows": [...], "recommended_threshold": float}`
  - `filter_absent_distractors(distractors: list[str], refs: list[str]) -> list[str]`
  - `count_distractor_insertions(hyp_text: str, distractors: list[str]) -> int`
  - `evaluate_distractor_hotwords(samples: list[FleursSample], backend: ASRBackend, cfg: Config, distractors: list[str], counts: tuple[int, ...] = (0, 10, 30, 60), *, pipeline: str | None = None) -> list[dict[str, Any]]`
  - `run_calibration(...) -> dict[str, Any]` and CLI `main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: Write failing offline unit tests in `Backend/tests/test_fleurs_calibrate.py`**

Create tests covering every function with fake data (zero network calls):
- `test_safe_tar_extract_rejects_traversal(tmp_path)`: create a `.tar.gz` containing member `../evil.wav` and another containing `/abs/evil.wav`; assert `safe_extract_tar_gz` raises `UserError` and writes nothing outside `dest_dir`.
- `test_load_fleurs_split_parses_tsv_and_maps_audio(tmp_path)`: create a tiny valid `dev.tsv` + `dev.tar.gz` with 2 WAV files and inject a fake `downloader` returning those local paths; assert `load_fleurs_split("validation", tmp_path, downloader=fake_dl)` returns 2 NFC-normalized `FleursSample`s with existing `audio_path`s.
- `test_align_hyp_words_and_threshold_metrics()`:
  - Reference `"Học máy rất hay"`, hypothesis words `[Word(0, 0.3, "Học,", 0.95), Word(0.3, 0.6, "máy", 0.90), Word(0.6, 0.9, "rất", 0.80), Word(0.9, 1.2, "sai.", 0.25)]` (only `"sai"` is wrong, with prob `0.25`).
  - Assert `align_hyp_words` marks `[False, False, False, True]`.
  - Assert at `t=0.5`: `error_precision == 1.0`, `error_recall == 1.0`, `error_f1 == 1.0`, `flagged_ratio == 0.25`, and `recommended_threshold == 0.5`.
- `test_fleurs_alignment_edge_cases()`:
  - Empty `segments=[]`, `Word` with `probability=None`, and a multi-word `Word(0.0, 0.6, "học máy", 0.4)` split into two aligned words both inheriting `0.4` → no crash, no ZeroDivisionError.
- `test_distractor_filtering_and_insertion_experiment(tmp_path)`:
  - `filter_absent_distractors(["Python", "Kubernetes", "học máy"], ["Học máy rất hay"])` drops `"học máy"` (case-insensitive NFC) and keeps `["Python", "Kubernetes"]`.
  - With a `FakeASR` that injects a distractor word into output when `hotwords` contains ≥ 30 terms, assert `evaluate_distractor_hotwords` runs levels `(0, 10, 30, 60)` bypassing `cfg.asr.hotwords_max_terms`/`hotwords_max_chars`, reports `false_insertions`, `delta_insertions` vs level 0, `affected_utterances`, `wer`, `delta_wer`, and `rtf`.
- `test_run_calibration_writes_json_and_md_with_long_lecture_note(tmp_path)`:
  - Run `run_calibration` with fake splits and `FakeASR`; assert `report.json` and `report.md` exist, `report.md` notes that FLEURS sentences are short (< 30s, no `previous_tokens`) and recommends re-running (b) on a long dev lecture, and `test` split evaluates the threshold selected on `validation`.

- [ ] **Step 2: Run targeted tests to verify they fail**

Run from `Backend/`: `.venv/bin/pytest tests/test_fleurs_calibrate.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'eval.fleurs_calibrate'`.

- [ ] **Step 3: Implement `Backend/eval/fleurs_calibrate.py`**

- **Download & extraction:** Map `"validation" -> ("dev.tsv", "dev.tar.gz")` and `"test" -> ("test.tsv", "test.tar.gz")` under `data/vi_vn/` on `google/fleurs` via `huggingface_hub.hf_hub_download(..., repo_type="dataset")`. Extract into `cache_dir / "vi_vn" / "audio" / split_key` using `safe_extract_tar_gz` (validate every tar member resolves inside `dest_dir.resolve()`, reject symlinks/hardlinks/`..`/absolute paths with `UserError`). Parse headerless TSV lines (`col 0=id`, `col 1=file_name`, `col 2=raw_transcription`, `col 3=transcription`) with UTF-8 + NFC, mapping `file_name` against extracted WAVs by basename (handles both flat archives and `dev/`/`test/` subdirectories).
- **Experiment (a) — `low_prob_threshold`:**
  - `align_hyp_words`: for each `Word` in `segments`, normalize `word.text` with `eval.wer._normalize_text`; if normalized string splits into multiple tokens, emit each token with the parent `word.probability` (skip tokens that normalize to empty). Run `jiwer.process_words(norm_ref, " ".join(hyp_tokens))` and iterate `output.alignments[0]`: mark `equal` hyp indices `is_wrong=False`, `substitute`/`insert` indices `is_wrong=True`.
  - `evaluate_low_prob_thresholds`: for each threshold `t`, treat words with `prob is not None and prob < t` as predicted-wrong (`TP`/`FP`/`FN`), compute `error_precision`, `error_recall`, `error_f1`, `flagged_ratio`, and aggregate `wer`. Recommend the threshold maximizing `error_f1` among rows with `flagged_ratio <= 0.25` (fallback to highest `error_f1` if none qualify).
- **Experiment (b) — distractor `hotwords`:**
  - Include a built-in curated list `DEFAULT_DISTRACTORS` of ≥ 60 terms across CNTT, finance, medicine, and marketing (plus optional `--distractors` text file override).
  - `filter_absent_distractors` checks whole-word case-insensitive NFC absence across all reference sentences in the split.
  - `count_distractor_insertions` uses non-overlapping longest-first word-boundary matching (same regex rule as `eval/term_accuracy.py`).
  - `evaluate_distractor_hotwords` invokes `backend.transcribe(sample.audio_path, initial_prompt=None, hotwords=hw_str, pipeline=active_pipeline)` directly (explicitly bypassing `cfg.asr.hotwords_max_chars` / `hotwords_max_terms` for the sweep) for each count in `(0, 10, 30, 60)` and records `false_insertions`, `delta_insertions`, `affected_utterances`, `wer`, `delta_wer`, `rtf`, and `hotwords_chars`.
- **Reporting & CLI:**
  - `run_calibration` runs `(a)` on `validation` to pick `recommended_threshold`, evaluates that fixed threshold on `test`, runs `(b)` on `validation` (and optionally `test`), writes `report.json` and `report.md` (with explicit note about FLEURS < 30s sentences lacking `previous_tokens` and needing confirmation on a long dev lecture).
  - Expose CLI `python -m eval.fleurs_calibrate --out results/fleurs_calibration` with `--config`, `--cache-dir`, `--max-samples`, `--pipeline`, `--thresholds`, `--distractor-counts`, `--distractors`, `--skip-test`.

- [ ] **Step 4: Run full Backend test suite and verify**

Run from `Backend/`: `.venv/bin/pytest -v`
Expected: PASS (all existing + new tests pass offline).

- [ ] **Step 5: Commit**

```bash
git add Backend/eval/fleurs_calibrate.py Backend/tests/test_fleurs_calibrate.py
git commit -m "feat(eval): add FLEURS vi_vn low_prob and distractor hotwords calibration script"
```
