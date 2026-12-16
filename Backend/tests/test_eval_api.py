"""Kiểm thử API đánh giá L2–L5 và thực nghiệm C0–C5 (Task 3)."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from main import create_app
from schemas import Segment


def _create_sample_wav(out_path: Path, duration_s: float = 2.0) -> Path:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=16000:duration={duration_s}",
            "-filter:a",
            "volume=-14dB",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"FFmpeg tạo mẫu thất bại: {proc.stderr}"
    return out_path


class _FakeASR:
    def __init__(self, segments: list[Segment]) -> None:
        self._segments = segments

    def transcribe(
        self,
        wav: Path,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        *,
        pipeline: str | None = None,
    ) -> list[Segment]:
        return [
            Segment(id=s.id, start=s.start, end=s.end, text=s.text, words=s.words)
            for s in self._segments
        ]


class _FakeLLM:
    def complete(self, system: str, prompt: str) -> str:
        if "trích xuất thuật ngữ chuyên ngành" in system:
            return "[]"
        if "Luồng 2" in system:
            marker = "Các đoạn cần biên tập"
            idx = prompt.find(marker)
            json_start = prompt.find("\n[", idx) + 1
            items = json.loads(prompt[json_start:])
            return json.dumps(
                [
                    {
                        "start_id": items[0]["id"],
                        "end_id": items[-1]["id"],
                        "text": " ".join(it["text"].replace("pai thon", "Python") for it in items),
                    }
                ],
                ensure_ascii=False,
            )
        marker = "Các đoạn cần hiệu đính"
        idx = prompt.find(marker)
        json_start = prompt.find("\n[", idx) + 1
        items = json.loads(prompt[json_start:])
        return json.dumps(
            [{"id": it["id"], "text": it["text"].replace("pai thon", "Python")} for it in items],
            ensure_ascii=False,
        )


def _poll_until_done(client: TestClient, session_id: str, timeout_s: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/api/sessions/{session_id}/status")
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if last.get("state") in ("done", "error") or last.get("progress") == 1.0 or last.get("error") is not None:
            return last
        time.sleep(0.02)
    raise AssertionError(f"Hết thời gian chờ tác vụ hoàn tất. Trạng thái cuối: {last}")


def test_eval_score_with_manual_srt_csv_and_summary(tmp_path: Path) -> None:
    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        results_dir=tmp_path / "results",
    )
    hyp_srt = (
        "1\n"
        "00:00:00,100 --> 00:00:02,000\n"
        "Hôm nay học Docker và Kubernetes\n\n"
        "2\n"
        "00:00:02,200 --> 00:00:04,500\n"
        "Chúng ta triển khai API bằng Python\n"
    )
    ref_srt = (
        "1\n"
        "00:00:00,000 --> 00:00:02,000\n"
        "Hôm nay học Docker và Kubernetes\n\n"
        "2\n"
        "00:00:02,000 --> 00:00:04,500\n"
        "Chúng ta triển khai API bằng Python\n"
    )
    ref_csv = (
        "term,variants,domain,split\n"
        "Docker,đóc cơ,devops,system\n"
        "Kubernetes,k8s,devops,hidden\n"
        "Python,pai thon,programming,system\n"
    )
    payload = {
        "hyp_subtitle": hyp_srt,
        "ref_subtitle": ref_srt,
        "ref_terms_csv": ref_csv,
        "hyp_summary": "Bài giảng giới thiệu cách dùng Docker, Kubernetes và API Python.",
        "ref_summary": "Bài giảng giới thiệu cách dùng Docker, Kubernetes và API Python.",
        "hyp_toc": [
            {"start": 0.5, "title": "Giới thiệu Docker"},
            {"start": 2.1, "title": "Triển khai API Python"},
        ],
        "ref_toc": [
            {"start": 0.0, "title": "Giới thiệu Docker"},
            {"start": 2.0, "title": "Triển khai API Python"},
        ],
    }

    with TestClient(app) as client:
        resp = client.post("/api/eval/score", json=payload)

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["wer"] == pytest.approx(0.0)
    assert data["terms"]["overall"]["f1"] == pytest.approx(1.0)
    assert data["terms"]["system"]["f1"] == pytest.approx(1.0)
    assert data["terms"]["hidden"]["f1"] == pytest.approx(1.0)
    assert data["timing"]["num_segments"] == 2
    assert data["timing"]["avg_error_s"] == pytest.approx(0.075)
    assert data["summary"]["overall_rouge"]["rougeL"] == pytest.approx(1.0)
    assert data["summary"]["toc"]["title_rougeL"] == pytest.approx(1.0)
    assert isinstance(data["label_warnings"], list)
    assert data["meta"]["source"] == "manual"
    assert data["meta"]["session_id"] is None
    assert data["meta"]["evaluated_at"]


def test_eval_score_from_session_uses_processed_and_handles_empty_summary(tmp_path: Path) -> None:
    wav_path = _create_sample_wav(tmp_path / "lecture.wav", duration_s=2.0)
    cfg = load_config()
    cfg.llm.use_summary = False

    fake_asr = _FakeASR(
        [
            Segment(id=0, start=0.0, end=1.0, text="Hôm nay học pai thon cơ bản."),
            Segment(id=1, start=1.0, end=2.0, text="Thực hành viết hàm."),
        ]
    )
    app = create_app(
        cfg=cfg,
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        results_dir=tmp_path / "results",
        asr_backend=fake_asr,
        llm_client=_FakeLLM(),
    )

    with TestClient(app) as client:
        sid = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            up_resp = client.post(
                f"/api/sessions/{sid}/file",
                files={"file": ("lecture.wav", fh, "audio/wav")},
            )
            assert up_resp.status_code == 200

        run_resp = client.post(
            f"/api/sessions/{sid}/run",
            json={"topic": None, "read_mode": "verbatim"},
        )
        assert run_resp.status_code == 202
        final_status = _poll_until_done(client, sid)
        assert final_status["error"] is None

        eval_resp = client.post(
            "/api/eval/score",
            json={
                "session_id": sid,
                "ref_text": "Hôm nay học Python cơ bản. Thực hành viết hàm.",
                "ref_summary": "Bài giảng trình bày kiến thức Python căn bản.",
            },
        )

    assert eval_resp.status_code == 200, eval_resp.text
    data = eval_resp.json()
    assert data["wer"] == pytest.approx(0.0)
    assert data["summary"] is not None
    assert data["summary"]["overall_rouge"] is None
    assert any("use_summary=false" in w or "tóm tắt" in w.lower() for w in data["label_warnings"])
    assert data["meta"]["source"] == "session"
    assert data["meta"]["session_id"] == sid


def test_eval_score_rejects_missing_hyp_or_unknown_session(tmp_path: Path) -> None:
    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        results_dir=tmp_path / "results",
    )
    with TestClient(app) as client:
        empty_resp = client.post("/api/eval/score", json={})
        assert empty_resp.status_code == 400
        empty_body = empty_resp.json()
        assert empty_body["message_vi"]
        assert empty_body["hint_vi"]

        unknown_sid = str(uuid.uuid4())
        unknown_resp = client.post(
            "/api/eval/score",
            json={"session_id": unknown_sid, "ref_text": "Nội dung chuẩn"},
        )
        assert unknown_resp.status_code == 404
        unknown_body = unknown_resp.json()
        assert unknown_body["message_vi"]


def test_eval_experiments_list_detail_and_traversal_blocked(tmp_path: Path) -> None:
    results_dir = tmp_path / "results"
    run1_dir = results_dir / "run1"
    run1_dir.mkdir(parents=True)
    run1_payload = {
        "metadata": {
            "created_at": "2026-12-16T12:00:00+00:00",
            "split": "test",
            "num_items": 3,
            "configs": ["C0", "C1", "C5"],
        },
        "summary_rows": [
            {"config": "C0", "wer": 0.24},
            {"config": "C1", "wer": 0.18},
            {"config": "C5", "wer": 0.11},
        ],
        "items": {},
    }
    (run1_dir / "results.json").write_text(json.dumps(run1_payload), encoding="utf-8")

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        results_dir=results_dir,
    )
    with TestClient(app) as client:
        list_resp = client.get("/api/eval/experiments")
        assert list_resp.status_code == 200, list_resp.text
        runs = list_resp.json()["runs"]
        assert len(runs) == 1
        assert runs[0]["run_id"] == "run1"
        assert runs[0]["split"] == "test"
        assert runs[0]["num_items"] == 3
        assert runs[0]["configs"] == ["C0", "C1", "C5"]

        detail_resp = client.get("/api/eval/experiments/run1")
        assert detail_resp.status_code == 200, detail_resp.text
        detail = detail_resp.json()
        assert detail["metadata"]["split"] == "test"
        assert len(detail["summary_rows"]) == 3

        trav_resp = client.get("/api/eval/experiments/..%2Fsecret")
        assert trav_resp.status_code in (400, 404)

        bad_resp = client.get("/api/eval/experiments/bad..id")
        assert bad_resp.status_code in (400, 404)


def test_eval_score_rejects_non_finite_and_unbounded_toc_inputs(tmp_path: Path) -> None:
    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        results_dir=tmp_path / "results",
    )
    with TestClient(app) as client:
        inf_resp = client.post(
            "/api/eval/score",
            content='{"hyp_text":"a","ref_text":"a","hyp_toc":[{"start":1e500,"title":"A"}],"ref_toc":[{"start":0,"title":"A"}]}',
            headers={"Content-Type": "application/json"},
        )
        assert inf_resp.status_code in (400, 422)

        neg_resp = client.post(
            "/api/eval/score",
            json={
                "hyp_text": "a",
                "ref_text": "a",
                "hyp_toc": [{"start": -1.0, "title": "A"}],
                "ref_toc": [{"start": 0.0, "title": "A"}],
            },
        )
        assert neg_resp.status_code in (400, 422)

        long_title_resp = client.post(
            "/api/eval/score",
            json={
                "hyp_text": "a",
                "ref_text": "a",
                "ref_toc": [{"start": 0.0, "title": "A" * 501}],
            },
        )
        assert long_title_resp.status_code in (400, 422)

        oversized_toc = [{"start": float(i), "title": f"Mục {i}"} for i in range(201)]
        too_many_resp = client.post(
            "/api/eval/score",
            json={
                "hyp_text": "a",
                "ref_text": "a",
                "ref_toc": oversized_toc,
            },
        )
        assert too_many_resp.status_code in (400, 422)
