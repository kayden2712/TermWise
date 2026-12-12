"""Kiểm thử ngoại tuyến cho script hiệu chỉnh FLEURS vi_vn (Task 5)."""

from __future__ import annotations

import io
import json
import sys
import tarfile
import unicodedata
import wave
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import Config
from errors import UserError
from eval.fleurs_calibrate import (
    DEFAULT_CACHE_DIR,
    DEFAULT_DISTRACTORS,
    FleursSample,
    align_hyp_words,
    count_distractor_insertions,
    evaluate_distractor_hotwords,
    evaluate_low_prob_thresholds,
    filter_absent_distractors,
    load_fleurs_split,
    main,
    run_calibration,
    safe_extract_tar_gz,
)
from schemas import Segment, Word


def _write_wav(path: Path, duration_s: float = 0.5, sample_rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = max(1, int(round(duration_s * sample_rate)))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)


def _wav_bytes(duration_s: float = 0.5, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    n_frames = max(1, int(round(duration_s * sample_rate)))
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


def _make_tar_gz(archive_path: Path, entries: list[tuple[str, bytes]]) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "w:gz") as tf:
        for name, data in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


class FakeASR:
    """ASR giả lập ngoại tuyến cho kiểm thử hiệu chỉnh FLEURS."""

    def __init__(self, *, inject_distractor_at: int = 30, distractor_to_inject: str = "Kubernetes") -> None:
        self.inject_distractor_at = inject_distractor_at
        self.distractor_to_inject = distractor_to_inject
        self.calls: list[dict[str, object]] = []

    def transcribe(
        self,
        wav: Path,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        *,
        pipeline: str | None = None,
    ) -> list[Segment]:
        terms = [t.strip() for t in hotwords.split(",") if t.strip()] if hotwords else []
        self.calls.append(
            {
                "wav": Path(wav),
                "initial_prompt": initial_prompt,
                "hotwords": hotwords,
                "hotwords_count": len(terms),
                "pipeline": pipeline,
            }
        )

        words = [
            Word(0.0, 0.25, "Học", 0.95),
            Word(0.25, 0.50, "máy", 0.90),
            Word(0.50, 0.75, "rất", 0.85),
            Word(0.75, 1.00, "sai", 0.25),
        ]
        if len(terms) >= self.inject_distractor_at:
            words.append(Word(1.00, 1.25, self.distractor_to_inject, 0.65))
        text = " ".join(w.text for w in words)
        return [Segment(id=0, start=0.0, end=1.25, text=text, words=words)]


def test_safe_tar_extract_rejects_traversal(tmp_path: Path) -> None:
    dest_dir = tmp_path / "extract_target"
    dest_dir.mkdir()
    outside_marker = tmp_path / "evil.wav"

    traversal_tar = tmp_path / "traversal.tar.gz"
    _make_tar_gz(
        traversal_tar,
        [
            ("good.wav", b"ok"),
            ("../evil.wav", b"bad"),
        ],
    )
    with pytest.raises(UserError):
        safe_extract_tar_gz(traversal_tar, dest_dir)
    assert not outside_marker.exists()
    assert not (dest_dir / "good.wav").exists()

    abs_tar = tmp_path / "absolute.tar.gz"
    _make_tar_gz(abs_tar, [("/abs/evil.wav", b"bad")])
    with pytest.raises(UserError):
        safe_extract_tar_gz(abs_tar, dest_dir)

    symlink_tar = tmp_path / "symlink.tar.gz"
    with tarfile.open(symlink_tar, "w:gz") as tf:
        sym = tarfile.TarInfo(name="link.wav")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "/etc/passwd"
        tf.addfile(sym)
    with pytest.raises(UserError):
        safe_extract_tar_gz(symlink_tar, dest_dir)


def test_load_fleurs_split_parses_tsv_and_maps_audio(tmp_path: Path) -> None:
    src_dir = tmp_path / "hf_files"
    src_dir.mkdir()

    ref1_nfd = unicodedata.normalize("NFD", "Học máy rất hay.")
    ref2_nfd = unicodedata.normalize("NFD", "Tiếng Việt chuẩn hóa.")
    tsv_path = src_dir / "dev.tsv"
    tsv_content = (
        f"101\tutt_001.wav\t{ref1_nfd}\thọc máy rất hay\t14\t16000\tfemale\n"
        f"102\tutt_002.wav\t{ref2_nfd}\ttiếng việt chuẩn hóa\t20\t16000\tmale\n"
    )
    tsv_path.write_text(tsv_content, encoding="utf-8")

    tar_path = src_dir / "dev.tar.gz"
    _make_tar_gz(
        tar_path,
        [
            ("dev/utt_001.wav", _wav_bytes(0.4)),
            ("utt_002.wav", _wav_bytes(0.6)),
        ],
    )

    def fake_dl(repo_id: str, filename: str, *, repo_type: str = "dataset", **_: object) -> str:
        assert repo_id == "google/fleurs"
        assert repo_type == "dataset"
        if filename == "data/vi_vn/dev.tsv":
            return str(tsv_path)
        if filename == "data/vi_vn/audio/dev.tar.gz":
            return str(tar_path)
        raise AssertionError(f"Unexpected filename: {filename}")

    cache_dir = tmp_path / "cache"
    samples = load_fleurs_split("validation", cache_dir, downloader=fake_dl)

    assert len(samples) == 2
    assert samples[0].id == "101"
    assert samples[0].ref_text == unicodedata.normalize("NFC", "Học máy rất hay.")
    assert samples[0].audio_path.exists()
    assert samples[0].audio_path.name == "utt_001.wav"

    assert samples[1].id == "102"
    assert samples[1].ref_text == unicodedata.normalize("NFC", "Tiếng Việt chuẩn hóa.")
    assert samples[1].audio_path.exists()
    assert samples[1].audio_path.name == "utt_002.wav"


def test_align_hyp_words_and_threshold_metrics() -> None:
    ref = "Học máy rất hay"
    hyp_words = [
        Word(0.0, 0.3, "Học,", 0.95),
        Word(0.3, 0.6, "máy", 0.90),
        Word(0.6, 0.9, "rất", 0.80),
        Word(0.9, 1.2, "sai.", 0.25),
    ]
    segments = [Segment(id=0, start=0.0, end=1.2, text="Học, máy rất sai.", words=hyp_words)]

    aligned = align_hyp_words(ref, segments)
    assert [item[2] for item in aligned] == [False, False, False, True]
    assert [item[0] for item in aligned] == ["học", "máy", "rất", "sai"]
    assert [item[1] for item in aligned] == pytest.approx([0.95, 0.90, 0.80, 0.25])

    sample = FleursSample(id="1", audio_path=Path("dummy.wav"), ref_text=ref)
    result = evaluate_low_prob_thresholds([sample], [segments], thresholds=[0.2, 0.5, 0.85])

    assert result["total_words"] == 4
    assert result["wer"] == pytest.approx(0.25)
    assert result["recommended_threshold"] == pytest.approx(0.5)

    row_05 = next(r for r in result["rows"] if r["threshold"] == pytest.approx(0.5))
    assert row_05["error_precision"] == pytest.approx(1.0)
    assert row_05["error_recall"] == pytest.approx(1.0)
    assert row_05["error_f1"] == pytest.approx(1.0)
    assert row_05["flagged_ratio"] == pytest.approx(0.25)


def test_fleurs_alignment_edge_cases() -> None:
    assert align_hyp_words("Học máy", []) == []

    none_prob_seg = [
        Segment(
            id=0,
            start=0.0,
            end=0.6,
            text="học sai",
            words=[Word(0.0, 0.3, "học", None), Word(0.3, 0.6, "sai", None)],
        )
    ]
    aligned_none = align_hyp_words("học máy", none_prob_seg)
    assert aligned_none == [("học", None, False), ("sai", None, True)]

    multi_word_seg = [
        Segment(
            id=0,
            start=0.0,
            end=0.6,
            text="học máy",
            words=[Word(0.0, 0.6, "học máy", 0.4)],
        )
    ]
    aligned_multi = align_hyp_words("học máy", multi_word_seg)
    assert aligned_multi == [("học", 0.4, False), ("máy", 0.4, False)]

    empty_sample = FleursSample(id="0", audio_path=Path("empty.wav"), ref_text="học máy")
    eval_empty = evaluate_low_prob_thresholds([empty_sample], [[]], thresholds=[0.3, 0.5])
    assert eval_empty["total_words"] == 0
    assert eval_empty["wer"] == pytest.approx(1.0)
    for row in eval_empty["rows"]:
        assert row["flagged_ratio"] == pytest.approx(0.0)
        assert row["error_precision"] == pytest.approx(0.0)
        assert row["error_recall"] == pytest.approx(0.0)
        assert row["error_f1"] == pytest.approx(0.0)


def test_distractor_filtering_and_insertion_experiment(tmp_path: Path) -> None:
    assert len(DEFAULT_DISTRACTORS) >= 60

    kept = filter_absent_distractors(
        ["Python", "Kubernetes", unicodedata.normalize("NFD", "học máy")],
        ["Học máy rất hay"],
    )
    assert kept == ["Python", "Kubernetes"]

    assert count_distractor_insertions("Dùng Kubernetes và Sharpe ratio hôm nay", ["Kubernetes", "Sharpe", "Sharpe ratio"]) == 2

    wav_path = tmp_path / "sample.wav"
    _write_wav(wav_path, duration_s=1.0)
    sample = FleursSample(id="1", audio_path=wav_path, ref_text="Học máy rất hay")

    cfg = Config()
    cfg.asr.hotwords_max_terms = 5
    cfg.asr.hotwords_max_chars = 30

    absent = filter_absent_distractors(DEFAULT_DISTRACTORS, [sample.ref_text])
    assert len(absent) >= 60
    fake_asr = FakeASR(inject_distractor_at=30, distractor_to_inject=absent[0])

    rows = evaluate_distractor_hotwords(
        [sample],
        fake_asr,
        cfg,
        absent,
        counts=(0, 10, 30, 60),
    )

    assert [r["count"] for r in rows] == [0, 10, 30, 60]
    counts_seen = [call["hotwords_count"] for call in fake_asr.calls]
    assert counts_seen == [0, 10, 30, 60]

    by_count = {r["count"]: r for r in rows}
    assert by_count[0]["false_insertions"] == 0
    assert by_count[0]["delta_insertions"] == 0
    assert by_count[0]["affected_utterances"] == 0
    assert by_count[0]["delta_wer"] == pytest.approx(0.0)
    assert by_count[0]["rtf"] >= 0.0

    assert by_count[10]["false_insertions"] == 0
    assert by_count[30]["false_insertions"] == 1
    assert by_count[30]["delta_insertions"] == 1
    assert by_count[30]["affected_utterances"] == 1
    assert by_count[30]["wer"] > by_count[0]["wer"]
    assert by_count[30]["delta_wer"] > 0.0
    assert by_count[60]["false_insertions"] == 1
    assert by_count[60]["hotwords_chars"] > cfg.asr.hotwords_max_chars


def test_run_calibration_writes_json_and_md_with_long_lecture_note(tmp_path: Path) -> None:
    src_dir = tmp_path / "hf_files"
    src_dir.mkdir()

    for split_key, ref_text in (("dev", "Học máy rất hay"), ("test", "Học máy rất hay")):
        tsv_file = src_dir / f"{split_key}.tsv"
        tsv_file.write_text(
            f"{split_key}_1\t{split_key}_01.wav\t{ref_text}\t{ref_text.lower()}\t15\t16000\tfemale\n",
            encoding="utf-8",
        )
        _make_tar_gz(
            src_dir / f"{split_key}.tar.gz",
            [(f"{split_key}/{split_key}_01.wav", _wav_bytes(0.8))],
        )

    def fake_dl(repo_id: str, filename: str, *, repo_type: str = "dataset", **_: object) -> str:
        name = Path(filename).name
        return str(src_dir / name)

    out_dir = tmp_path / "out"
    cache_dir = tmp_path / "cache"
    fake_asr = FakeASR(inject_distractor_at=30, distractor_to_inject=DEFAULT_DISTRACTORS[0])

    report = run_calibration(
        out_dir=out_dir,
        cfg=Config(),
        cache_dir=cache_dir,
        thresholds=[0.2, 0.5, 0.85],
        distractor_counts=(0, 10, 30, 60),
        backend=fake_asr,
        downloader=fake_dl,
    )

    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    assert json_path.exists()
    assert md_path.exists()

    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    rec_t = parsed["validation"]["low_prob"]["recommended_threshold"]
    assert rec_t == pytest.approx(0.5)
    assert len(parsed["test"]["low_prob"]["rows"]) == 1
    assert parsed["test"]["low_prob"]["rows"][0]["threshold"] == pytest.approx(rec_t)
    assert report["test"]["low_prob"]["recommended_threshold"] == pytest.approx(rec_t)

    md_text = md_path.read_text(encoding="utf-8")
    assert "30" in md_text
    assert "previous_tokens" in md_text
    assert "dev" in md_text.lower()


def test_cli_main_skip_test_and_nfr08_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    src_dir = tmp_path / "hf_files"
    src_dir.mkdir()
    tsv_file = src_dir / "dev.tsv"
    tsv_file.write_text(
        "dev_1\tdev_01.wav\tHọc máy rất hay\thọc máy rất hay\t15\t16000\tfemale\n",
        encoding="utf-8",
    )
    _make_tar_gz(src_dir / "dev.tar.gz", [("dev/dev_01.wav", _wav_bytes(0.5))])

    distractors_file = tmp_path / "distractors.txt"
    distractors_file.write_text("# comment\nKubernetes\nTerraform\n", encoding="utf-8")

    def fake_hf_dl(repo_id: str, filename: str, *, repo_type: str = "dataset", **_: object) -> str:
        return str(src_dir / Path(filename).name)

    fake_asr = FakeASR(inject_distractor_at=1, distractor_to_inject="Kubernetes")
    monkeypatch.setattr("eval.fleurs_calibrate.hf_hub_download", fake_hf_dl)
    monkeypatch.setattr("eval.fleurs_calibrate.get_backend", lambda _cfg: fake_asr)

    out_dir = tmp_path / "cli_out"
    cache_dir = tmp_path / "cli_cache"
    with caplog.at_level("INFO", logger="eval.fleurs_calibrate"):
        rc = main(
            [
                "--out",
                str(out_dir),
                "--cache-dir",
                str(cache_dir),
                "--thresholds",
                "0.2,0.5,0.85",
                "--distractor-counts",
                "0,2",
                "--distractors",
                str(distractors_file),
                "--skip-test",
            ]
        )

    assert rc == 0
    parsed = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert parsed["test"] is None
    assert [r["count"] for r in parsed["validation"]["distractors"]] == [0, 2]

    # NFR-08: logs must never contain hotwords text or transcript text.
    joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "Kubernetes" not in joined_logs
    assert "Terraform" not in joined_logs
    assert "Học máy" not in joined_logs


def test_default_cache_dir_and_windows_tsv_paths(tmp_path: Path) -> None:
    assert DEFAULT_CACHE_DIR == BACKEND_DIR / "cache" / "fleurs"

    src_dir = tmp_path / "hf_files"
    src_dir.mkdir()
    tsv_path = src_dir / "dev.tsv"
    tsv_path.write_text(
        "201\tnested\\dir\\win_001.wav\tHọc máy cơ bản\thọc máy cơ bản\t15\t16000\tfemale\n",
        encoding="utf-8",
    )
    tar_path = src_dir / "dev.tar.gz"
    _make_tar_gz(tar_path, [("dev/win_001.wav", _wav_bytes(0.4))])

    def fake_dl(repo_id: str, filename: str, *, repo_type: str = "dataset", **_: object) -> str:
        return str(src_dir / Path(filename).name)

    samples = load_fleurs_split("validation", tmp_path / "cache", downloader=fake_dl)
    assert len(samples) == 1
    assert samples[0].audio_path.name == "win_001.wav"


def test_run_calibration_forces_word_timestamps_without_mutating_cfg_and_test_distractors_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import types

    src_dir = tmp_path / "hf_files"
    src_dir.mkdir()
    for split_key in ("dev", "test"):
        (src_dir / f"{split_key}.tsv").write_text(
            f"{split_key}_1\t{split_key}_01.wav\tHọc máy rất hay\thọc máy rất hay\t15\t16000\tfemale\n",
            encoding="utf-8",
        )
        _make_tar_gz(src_dir / f"{split_key}.tar.gz", [(f"{split_key}/{split_key}_01.wav", _wav_bytes(0.5))])

    distractors_file = tmp_path / "distractors.txt"
    distractors_file.write_text("Kubernetes\nTerraform\n", encoding="utf-8")

    def fake_hf_dl(repo_id: str, filename: str, *, repo_type: str = "dataset", **_: object) -> str:
        return str(src_dir / Path(filename).name)

    class FakeTokenizer:
        def encode(self, text: str) -> object:
            return types.SimpleNamespace(ids=[10] * len(text.split()))

    fake_asr = FakeASR(inject_distractor_at=1, distractor_to_inject="Kubernetes")
    fake_asr.hf_tokenizer = FakeTokenizer()  # type: ignore[attr-defined]

    seen_word_timestamps: list[bool] = []

    def fake_get_backend(passed_cfg: Config) -> FakeASR:
        seen_word_timestamps.append(passed_cfg.asr.word_timestamps)
        return fake_asr

    monkeypatch.setattr("eval.fleurs_calibrate.hf_hub_download", fake_hf_dl)
    monkeypatch.setattr("eval.fleurs_calibrate.get_backend", fake_get_backend)

    caller_cfg = Config()
    caller_cfg.asr.word_timestamps = False

    # 1) Kiểm tra run_calibration ép word_timestamps=True trên bản sao, không sửa caller_cfg
    out_direct = tmp_path / "direct_out"
    run_calibration(
        out_dir=out_direct,
        cfg=caller_cfg,
        cache_dir=tmp_path / "cache_direct",
        thresholds=[0.2, 0.5],
        distractor_counts=(0, 2),
        distractors=["Kubernetes", "Terraform"],
        skip_test=True,
    )
    assert seen_word_timestamps == [True]
    assert caller_cfg.asr.word_timestamps is False

    # 2) Kiểm tra CLI --run-test-distractors, hotwords_tokens và Markdown rendering
    cfg_file = tmp_path / "custom.yaml"
    cfg_file.write_text("asr:\n  word_timestamps: false\n", encoding="utf-8")
    out_cli = tmp_path / "cli_test_dist_out"
    with caplog.at_level("INFO", logger="eval.fleurs_calibrate"):
        rc = main(
            [
                "--out",
                str(out_cli),
                "--config",
                str(cfg_file),
                "--cache-dir",
                str(tmp_path / "cache_cli"),
                "--thresholds",
                "0.2,0.5",
                "--distractor-counts",
                "0,2",
                "--distractors",
                str(distractors_file),
                "--run-test-distractors",
            ]
        )

    assert rc == 0
    assert seen_word_timestamps == [True, True]

    report = json.loads((out_cli / "report.json").read_text(encoding="utf-8"))
    val_rows = {r["count"]: r for r in report["validation"]["distractors"]}
    assert val_rows[0]["hotwords_tokens"] == 0
    assert isinstance(val_rows[2]["hotwords_tokens"], int) and val_rows[2]["hotwords_tokens"] > 0

    assert "distractors" in report["test"]
    test_rows = {r["count"]: r for r in report["test"]["distractors"]}
    assert [r["count"] for r in report["test"]["distractors"]] == [0, 2]
    assert test_rows[2]["false_insertions"] == 1
    assert isinstance(test_rows[2]["hotwords_tokens"], int) and test_rows[2]["hotwords_tokens"] > 0

    md_text = (out_cli / "report.md").read_text(encoding="utf-8")
    assert "Distractor `hotwords` False Insertion Sweep" in md_text
    assert "`test`" in md_text
    assert "Hotwords Tokens" in md_text

    joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "Kubernetes" not in joined_logs
    assert "Terraform" not in joined_logs

