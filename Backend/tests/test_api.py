"""Kiểm thử Task 15a: API backend FastAPI (FR-02, FR-05, FR-42–44, NFR-07, NFR-08, AT-13)."""

from __future__ import annotations

import io
import json
import logging
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from docx import Document
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from glossary import load_glossary
from main import create_app
from schemas import Segment


def _create_sample_wav(out_path: Path, duration_s: float = 2.5) -> Path:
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


class FakeASR:
    def __init__(self, segments: list[Segment]) -> None:
        self._segments = segments
        self.calls: list[tuple[str | None, str | None, str | None]] = []

    def transcribe(
        self,
        wav: Path,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        *,
        pipeline: str | None = None,
    ) -> list[Segment]:
        self.calls.append((initial_prompt, hotwords, pipeline))
        return [
            Segment(id=s.id, start=s.start, end=s.end, text=s.text, words=s.words)
            for s in self._segments
        ]


class FakeLLM:
    """FakeLLM phục vụ cả trích xuất ứng viên (Task 13b), Luồng 1, Luồng 2 và Tóm tắt."""

    def __init__(
        self,
        *,
        extract_payload: list[dict[str, Any]] | None = None,
        fail: bool = False,
    ) -> None:
        self.extract_payload = extract_payload or []
        self.fail = fail
        self.calls: int = 0

    def complete(self, system: str, prompt: str) -> str:
        self.calls += 1
        if self.fail:
            raise RuntimeError("Simulated LLM outage")

        # 1. Trích xuất ứng viên từ bản thô (Task 13b)
        if "trích xuất thuật ngữ chuyên ngành" in system:
            return json.dumps(self.extract_payload, ensure_ascii=False)

        # 2. Tóm tắt & mục lục (Task 12)
        if "tóm tắt bài giảng tiếng Việt" in system:
            return json.dumps(
                {
                    "overall": "Bài giảng giới thiệu các khái niệm cốt lõi.",
                    "sections": [
                        {
                            "start": 0.0,
                            "title": "Mở đầu",
                            "note": "Giới thiệu tổng quan",
                            "detail": "Giới thiệu chủ đề chính của bài giảng.",
                        }
                    ],
                    "keywords": ["Python", "API"],
                    "questions": [
                        "Khái niệm chính được trình bày là gì?",
                        "Thuật ngữ nào được sử dụng trong bài?",
                        "Ứng dụng thực tế của nội dung bài học là gì?",
                    ],
                },
                ensure_ascii=False,
            )

        # 3. Luồng 2 (bản đọc)
        if "Luồng 2" in system:
            marker = "Các đoạn cần biên tập"
            idx = prompt.find(marker)
            json_start = prompt.find("[", idx)
            items = json.loads(prompt[json_start:])
            joined = " ".join(it["text"] for it in items)
            return json.dumps(
                [
                    {
                        "start_id": items[0]["id"],
                        "end_id": items[-1]["id"],
                        "text": joined,
                    }
                ],
                ensure_ascii=False,
            )

        # 4. Luồng 1 (phụ đề)
        marker = "Các đoạn cần hiệu đính"
        idx = prompt.find(marker)
        json_start = prompt.find("[", idx)
        items = json.loads(prompt[json_start:])
        return json.dumps(
            [{"id": it["id"], "text": it["text"]} for it in items],
            ensure_ascii=False,
        )


class _FakeHTTPResponse:
    def __init__(self, payload: dict[str, Any], status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self) -> dict[str, Any]:
        return self._payload


class FakeWikiSession:
    """HTTP giả lập MediaWiki API tiếng Việt cho bước /prepare."""

    def __init__(self) -> None:
        self.requests_count = 0

    def get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> _FakeHTTPResponse:
        self.requests_count += 1
        p = params or {}
        if p.get("list") == "search":
            return _FakeHTTPResponse(
                {"query": {"search": [{"title": "Sinh học phân tử"}]}}
            )
        if p.get("prop") == "links|extracts":
            return _FakeHTTPResponse(
                {
                    "query": {
                        "pages": {
                            "1": {
                                "title": "Sinh học phân tử",
                                "extract": "CRISPR và Polymerase là công cụ quan trọng trong Sinh học phân tử. CRISPR được dùng nhiều.",
                                "links": [
                                    {"ns": 0, "title": "CRISPR"},
                                    {"ns": 0, "title": "Polymerase"},
                                ],
                            }
                        }
                    }
                }
            )
        if p.get("prop") == "langlinks":
            return _FakeHTTPResponse(
                {
                    "query": {
                        "pages": {
                            "10": {
                                "title": "CRISPR",
                                "langlinks": [{"lang": "en", "*": "CRISPR"}],
                            },
                            "11": {
                                "title": "Polymerase",
                                "langlinks": [{"lang": "en", "*": "Polymerase"}],
                            },
                        }
                    }
                }
            )
        return _FakeHTTPResponse({"query": {}})

    def close(self) -> None:
        pass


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


def _write_sample_glossary(glossaries_dir: Path, domain: str = "cntt") -> None:
    glossaries_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "domain": domain,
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
                "vi_equivalent": None,
                "source": "builtin",
            },
        ],
    }
    (glossaries_dir / f"{domain}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def test_domains_endpoint_lists_glossaries(tmp_path: Path) -> None:
    glossaries_dir = tmp_path / "glossaries"
    _write_sample_glossary(glossaries_dir, "cntt")
    _write_sample_glossary(glossaries_dir, "y_khoa")

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=glossaries_dir,
    )
    with TestClient(app) as client:
        resp = client.get("/api/domains")
        assert resp.status_code == 200
        data = resp.json()
        assert "domains" in data
        ids = [d["id"] for d in data["domains"]]
        assert ids == ["cntt", "y_khoa"]
        assert all(d["term_count"] == 2 for d in data["domains"])


def test_full_flow_to_downloads_srt_vtt_txt_docx(tmp_path: Path) -> None:
    """Đi trọn luồng POST /sessions -> /file -> /terms -> /run -> /status -> /result -> tải .srt/.vtt/.txt/.docx."""
    wav_path = _create_sample_wav(tmp_path / "lecture.wav", duration_s=2.5)
    glossaries_dir = tmp_path / "glossaries"
    _write_sample_glossary(glossaries_dir, "cntt")

    fake_asr = FakeASR(
        [
            Segment(id=0, start=0.0, end=1.2, text="Hôm nay học lập trình pai thon cơ bản."),
            Segment(id=1, start=1.3, end=2.4, text="Chúng ta sẽ gọi ây pi ai trong bài tập."),
        ]
    )
    fake_llm = FakeLLM()

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=glossaries_dir,
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )

    with TestClient(app) as client:
        # 1. Tạo phiên
        res_sess = client.post("/api/sessions")
        assert res_sess.status_code == 200
        session_id = res_sess.json()["session_id"]
        parsed_uuid = uuid.UUID(session_id)
        assert parsed_uuid.version == 4

        # 2. Tải tệp âm thanh
        with wav_path.open("rb") as fh:
            res_file = client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("lecture.wav", fh, "audio/wav")},
            )
        assert res_file.status_code == 200
        assert res_file.json()["duration"] > 2.0

        # 3. Tải thuật ngữ riêng (.csv)
        csv_content = "term,variants,keep_english,vi_equivalent\nDocker,đóc cơ,true,\n"
        res_terms = client.post(
            f"/api/sessions/{session_id}/terms",
            files={"file": ("my_terms.csv", csv_content.encode("utf-8"), "text/csv")},
        )
        assert res_terms.status_code == 200
        assert res_terms.json()["count"] == 1

        # 4. Chạy pipeline
        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={
                "domain": "cntt",
                "skip": False,
                "keep_original": True,
                "approved_terms": [],
                "read_mode": "smooth",
            },
        )
        assert res_run.status_code in (200, 202)

        # 5. Chờ hoàn tất
        final_status = _poll_until_done(client, session_id)
        assert final_status["error"] is None
        assert final_status["progress"] == 1.0

        # 6. Lấy kết quả
        res_result = client.get(f"/api/sessions/{session_id}/result")
        assert res_result.status_code == 200
        body = res_result.json()
        assert len(body["raw"]) == 2
        assert len(body["processed"]) == 2
        assert "Python" in body["processed"][0]["text"]
        assert "API" in body["processed"][1]["text"]
        assert len(body["replacements"]) == 2
        assert len(body["paragraphs"]) >= 1
        assert body["summary"]["overall"] != ""

        # 7. Tải đủ 4 định dạng tệp
        srt_resp = client.get(f"/api/sessions/{session_id}/files/srt")
        assert srt_resp.status_code == 200
        assert "00:00:00,000 --> 00:00:01,200" in srt_resp.text
        assert "Python" in srt_resp.text

        vtt_resp = client.get(f"/api/sessions/{session_id}/files/vtt")
        assert vtt_resp.status_code == 200
        assert vtt_resp.text.startswith("WEBVTT")
        assert "00:00:00.000 --> 00:00:01.200" in vtt_resp.text

        txt_resp = client.get(f"/api/sessions/{session_id}/files/txt")
        assert txt_resp.status_code == 200
        assert "Python" in txt_resp.text

        docx_resp = client.get(f"/api/sessions/{session_id}/files/docx")
        assert docx_resp.status_code == 200
        doc = Document(io.BytesIO(docx_resp.content))
        joined_docx = "\n".join(p.text for p in doc.paragraphs)
        assert "Python" in joined_docx


def test_full_new_domain_flow_file_doc_prepare_candidates_glossary_run(tmp_path: Path) -> None:
    """Đi trọn luồng lĩnh vực mới: file -> doc -> prepare (wiki+transcript) -> candidates -> glossary -> run."""
    wav_path = _create_sample_wav(tmp_path / "bio.wav", duration_s=2.0)
    sessions_dir = tmp_path / "sessions"
    glossaries_dir = tmp_path / "glossaries"
    glossaries_dir.mkdir(parents=True, exist_ok=True)

    fake_asr = FakeASR(
        [
            Segment(id=0, start=0.0, end=1.0, text="Công nghệ cơ rít pơ giúp chỉnh sửa gen chính xác."),
            Segment(id=1, start=1.1, end=1.9, text="Enzyme pô li me ra dơ tổng hợp chuỗi ADN."),
        ]
    )
    fake_llm = FakeLLM(
        extract_payload=[
            {
                "term": "CRISPR",
                "keep_english": True,
                "variants": [{"text": "cơ rít pơ", "segment_id": 0}],
            },
            {
                "term": "Polymerase",
                "keep_english": True,
                "variants": [{"text": "pô li me ra dơ", "segment_id": 1}],
            },
        ]
    )
    fake_wiki = FakeWikiSession()

    app = create_app(
        sessions_dir=sessions_dir,
        glossaries_dir=glossaries_dir,
        asr_backend=fake_asr,
        llm_client=fake_llm,
        wiki_session=fake_wiki,
    )

    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]

        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("bio.wav", fh, "audio/wav")},
            ).status_code == 200

        doc_bytes = "Tài liệu tham khảo về CRISPR và Polymerase trong chỉnh sửa gen.".encode("utf-8")
        res_doc = client.post(
            f"/api/sessions/{session_id}/doc",
            files={"file": ("slides.txt", doc_bytes, "text/plain")},
        )
        assert res_doc.status_code == 200
        assert res_doc.json()["chars"] == len(doc_bytes.decode("utf-8"))

        # Chuẩn bị thống nhất (cả Wikipedia và trích bản thô)
        res_prep = client.post(
            f"/api/sessions/{session_id}/prepare",
            json={"topic": "Sinh học phân tử", "use_wiki": True, "use_transcript": True},
        )
        assert res_prep.status_code in (200, 202)
        prep_status = _poll_until_done(client, session_id)
        assert prep_status["error"] is None
        assert prep_status["progress"] == 1.0

        # Kiểm tra tệp raw_pass lưu trong thư mục phiên
        session_dir = sessions_dir / session_id
        raw_pass_files = list(session_dir.glob("raw_pass_*.json"))
        assert len(raw_pass_files) == 1

        # Lấy danh sách ứng viên (có sentence và replaced)
        res_cands = client.get(f"/api/sessions/{session_id}/candidates")
        assert res_cands.status_code == 200
        cands_data = res_cands.json()
        assert "candidates" in cands_data and "warnings" in cands_data
        by_term = {c["term"]["term"]: c for c in cands_data["candidates"]}
        assert "CRISPR" in by_term
        assert by_term["CRISPR"]["status"] == "unverified"
        assert by_term["CRISPR"]["term"]["source_page"] is not None
        assert len(by_term["CRISPR"]["evidence"]) == 1
        ev = by_term["CRISPR"]["evidence"][0]
        assert "cơ rít pơ" in ev["sentence"]
        assert "CRISPR" in ev["replaced"]

        # Lưu gói lĩnh vực mới vào glossaries_dir
        approved_terms = [c["term"] for c in cands_data["candidates"]]
        res_save = client.post(
            f"/api/sessions/{session_id}/glossary",
            json={"domain": "sinh_hoc", "approved_terms": approved_terms},
        )
        assert res_save.status_code == 200
        saved_file = glossaries_dir / "sinh_hoc.json"
        assert saved_file.exists()
        saved_raw_text = saved_file.read_text(encoding="utf-8")
        # NFR-08: tuyệt đối không ghi câu bài giảng (sentence/replaced) vào gói glossary
        assert "giúp chỉnh sửa gen chính xác" not in saved_raw_text
        assert "sentence" not in saved_raw_text
        assert len(load_glossary(saved_file)) >= 2

        # Chạy chuyển đổi chính
        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={
                "domain": "sinh_hoc",
                "skip": False,
                "keep_original": True,
                "approved_terms": approved_terms,
                "read_mode": "verbatim",
            },
        )
        assert res_run.status_code in (200, 202)
        run_status = _poll_until_done(client, session_id)
        assert run_status["error"] is None

        srt = client.get(f"/api/sessions/{session_id}/files/srt").text
        assert "CRISPR" in srt
        assert "Polymerase" in srt


def test_run_with_approved_terms_without_saving_glossary(tmp_path: Path) -> None:
    """Chạy /run với approved_terms mà không gọi /glossary vẫn hợp lệ và không ghi đĩa glossary."""
    wav_path = _create_sample_wav(tmp_path / "temp_terms.wav", duration_s=2.0)
    glossaries_dir = tmp_path / "glossaries"
    glossaries_dir.mkdir(parents=True, exist_ok=True)

    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.8, text="Hệ thống dùng ku bơ nét để triển khai.")])
    fake_llm = FakeLLM()

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=glossaries_dir,
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )

    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("temp_terms.wav", fh, "audio/wav")},
            ).status_code == 200

        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={
                "domain": None,
                "skip": False,
                "keep_original": True,
                "approved_terms": [
                    {
                        "term": "Kubernetes",
                        "variants": ["ku bơ nét"],
                        "keep_english": True,
                        "source": "asr_raw",
                    }
                ],
                "read_mode": "smooth",
            },
        )
        assert res_run.status_code in (200, 202)
        status = _poll_until_done(client, session_id)
        assert status["error"] is None

        result = client.get(f"/api/sessions/{session_id}/result").json()
        assert "Kubernetes" in result["processed"][0]["text"]
        assert list(glossaries_dir.glob("*.json")) == []


def test_candidates_before_prepare_returns_clear_vietnamese_error(tmp_path: Path) -> None:
    app = create_app(sessions_dir=tmp_path / "sessions", glossaries_dir=tmp_path / "glossaries")
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        resp = client.get(f"/api/sessions/{session_id}/candidates")
        assert resp.status_code == 409
        body = resp.json()
        assert "message_vi" in body and body["message_vi"]
        assert "hint_vi" in body and body["hint_vi"]
        assert "Traceback" not in resp.text


def test_run_validation_rejects_missing_domain_approved_terms_and_skip(tmp_path: Path) -> None:
    wav_path = _create_sample_wav(tmp_path / "val.wav", duration_s=1.5)
    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.2, text="Nội dung bài giảng.")])
    fake_llm = FakeLLM()

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]

        # Chưa tải âm thanh thì không cho chạy prepare với use_transcript=True
        prep_no_audio = client.post(
            f"/api/sessions/{session_id}/prepare",
            json={"topic": "CNTT", "use_wiki": False, "use_transcript": True},
        )
        assert prep_no_audio.status_code == 400
        assert "message_vi" in prep_no_audio.json()

        # Tải âm thanh xong nhưng thiếu cả domain, approved_terms và skip=False -> bị từ chối
        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("val.wav", fh, "audio/wav")},
            ).status_code == 200

        res_bad = client.post(
            f"/api/sessions/{session_id}/run",
            json={"domain": "", "skip": False, "approved_terms": []},
        )
        assert res_bad.status_code == 400
        body = res_bad.json()
        assert "message_vi" in body and body["message_vi"]
        assert "hint_vi" in body and body["hint_vi"]

        # Đặt skip=True thì hợp lệ
        res_ok = client.post(
            f"/api/sessions/{session_id}/run",
            json={"domain": None, "skip": True, "approved_terms": []},
        )
        assert res_ok.status_code in (200, 202)
        assert _poll_until_done(client, session_id)["error"] is None


def test_audio_endpoint_http_range_206_and_416(tmp_path: Path) -> None:
    wav_path = _create_sample_wav(tmp_path / "range_audio.wav", duration_s=2.0)
    raw_bytes = wav_path.read_bytes()
    total_len = len(raw_bytes)
    assert total_len > 2048

    app = create_app(sessions_dir=tmp_path / "sessions", glossaries_dir=tmp_path / "glossaries")
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("range_audio.wav", fh, "audio/wav")},
            ).status_code == 200

        # Không gửi Range -> 200 với Accept-Ranges: bytes
        full_resp = client.get(f"/api/sessions/{session_id}/audio")
        assert full_resp.status_code == 200
        assert full_resp.headers.get("accept-ranges") == "bytes"
        assert full_resp.content == raw_bytes

        # Gửi Range: bytes=0-1023 -> 206 Partial Content
        part_resp = client.get(
            f"/api/sessions/{session_id}/audio",
            headers={"Range": "bytes=0-1023"},
        )
        assert part_resp.status_code == 206
        assert part_resp.headers.get("accept-ranges") == "bytes"
        assert part_resp.headers.get("content-range") == f"bytes 0-1023/{total_len}"
        assert int(part_resp.headers.get("content-length", "0")) == 1024
        assert part_resp.content == raw_bytes[0:1024]

        # Gửi Range mở cuối: bytes=1024- -> 206
        tail_resp = client.get(
            f"/api/sessions/{session_id}/audio",
            headers={"Range": "bytes=1024-"},
        )
        assert tail_resp.status_code == 206
        assert tail_resp.headers.get("content-range") == f"bytes 1024-{total_len - 1}/{total_len}"
        assert tail_resp.content == raw_bytes[1024:]

        # Range không hợp lệ -> 416
        bad_resp = client.get(
            f"/api/sessions/{session_id}/audio",
            headers={"Range": f"bytes={total_len + 100}-"},
        )
        assert bad_resp.status_code == 416
        assert "message_vi" in bad_resp.json()


def test_edits_updates_outputs_and_preserves_timestamps(tmp_path: Path) -> None:
    wav_path = _create_sample_wav(tmp_path / "edit_demo.wav", duration_s=2.0)
    fake_asr = FakeASR(
        [
            Segment(id=0, start=0.0, end=0.9, text="Câu gốc thứ nhất."),
            Segment(id=1, start=1.0, end=1.9, text="Câu gốc thứ hai."),
        ]
    )
    fake_llm = FakeLLM()

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("edit_demo.wav", fh, "audio/wav")},
            ).status_code == 200

        client.post(f"/api/sessions/{session_id}/run", json={"skip": True})
        assert _poll_until_done(client, session_id)["error"] is None

        edit_resp = client.put(
            f"/api/sessions/{session_id}/edits",
            json={
                "segments": [
                    {"id": 0, "start": 0.0, "end": 0.9, "text": "Phụ đề đã sửa đoạn một."},
                    {"id": 1, "start": 1.0, "end": 1.9, "text": "Phụ đề đã sửa đoạn hai."},
                ],
                "paragraphs": [
                    {"start": 0.0, "end": 1.9, "text": "Bản đọc đã biên tập hoàn chỉnh."}
                ],
            },
        )
        assert edit_resp.status_code == 200

        srt_text = client.get(f"/api/sessions/{session_id}/files/srt").text
        assert "00:00:00,000 --> 00:00:00,900" in srt_text
        assert "00:00:01,000 --> 00:00:01,900" in srt_text
        assert "Phụ đề đã sửa đoạn một." in srt_text
        assert "Phụ đề đã sửa đoạn hai." in srt_text

        txt_text = client.get(f"/api/sessions/{session_id}/files/txt").text
        assert txt_text.strip() == "Bản đọc đã biên tập hoàn chỉnh."

        docx_bytes = client.get(f"/api/sessions/{session_id}/files/docx").content
        doc = Document(io.BytesIO(docx_bytes))
        assert "Bản đọc đã biên tập hoàn chỉnh." in "\n".join(p.text for p in doc.paragraphs)

        # Kiểm tra từ chối mốc thời gian lỗi (end <= start)
        bad_edit = client.put(
            f"/api/sessions/{session_id}/edits",
            json={
                "segments": [{"id": 0, "start": 2.0, "end": 1.0, "text": "Sai mốc"}],
                "paragraphs": [],
            },
        )
        assert bad_edit.status_code == 400
        assert "message_vi" in bad_edit.json()


def test_delete_session_removes_entire_directory_and_new_file_clears_old_artifacts(tmp_path: Path) -> None:
    wav_path = _create_sample_wav(tmp_path / "del.wav", duration_s=2.0)
    sessions_dir = tmp_path / "sessions"
    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Bài giảng về pai thon.")])
    fake_llm = FakeLLM(
        extract_payload=[
            {"term": "Python", "keep_english": True, "variants": [{"text": "pai thon", "segment_id": 0}]}
        ]
    )

    app = create_app(
        sessions_dir=sessions_dir,
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("del.wav", fh, "audio/wav")},
            ).status_code == 200

        assert client.post(
            f"/api/sessions/{session_id}/doc",
            files={"file": ("notes.txt", "Tài liệu Python".encode("utf-8"), "text/plain")},
        ).status_code == 200

        client.post(
            f"/api/sessions/{session_id}/prepare",
            json={"topic": "", "use_wiki": False, "use_transcript": True},
        )
        assert _poll_until_done(client, session_id)["error"] is None

        session_dir = sessions_dir / session_id
        assert list(session_dir.glob("raw_pass_*.json"))

        # Tải tệp âm thanh mới vào cùng phiên phải xóa lượt ASR thô và đặt lại prepare_done
        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("del2.wav", fh, "audio/wav")},
            ).status_code == 200
        assert list(session_dir.glob("raw_pass_*.json")) == []
        assert client.get(f"/api/sessions/{session_id}/candidates").status_code == 409

        # Chạy lại prepare + run rồi DELETE
        client.post(
            f"/api/sessions/{session_id}/prepare",
            json={"topic": "", "use_wiki": False, "use_transcript": True},
        )
        assert _poll_until_done(client, session_id)["error"] is None
        client.post(f"/api/sessions/{session_id}/run", json={"skip": True})
        assert _poll_until_done(client, session_id)["error"] is None

        assert session_dir.exists()
        assert list(session_dir.glob("raw_pass_*.json"))

        del_resp = client.delete(f"/api/sessions/{session_id}")
        assert del_resp.status_code == 200
        assert not session_dir.exists()
        assert client.get(f"/api/sessions/{session_id}/status").status_code == 404


def test_upload_size_limit_enforcement_returns_413(tmp_path: Path) -> None:
    cfg = load_config()
    cfg.max_file_mb = 0.01  # ~10 KB
    cfg.transcript.max_doc_mb = 0.005  # ~5 KB
    sessions_dir = tmp_path / "sessions"

    app = create_app(
        cfg=cfg,
        sessions_dir=sessions_dir,
        glossaries_dir=tmp_path / "glossaries",
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]

        oversized_audio = b"\x00" * (30 * 1024)
        res_file = client.post(
            f"/api/sessions/{session_id}/file",
            files={"file": ("big.wav", oversized_audio, "audio/wav")},
        )
        assert res_file.status_code == 413
        body_f = res_file.json()
        assert "message_vi" in body_f and "hint_vi" in body_f

        oversized_doc = ("A" * (15 * 1024)).encode("utf-8")
        res_doc = client.post(
            f"/api/sessions/{session_id}/doc",
            files={"file": ("big.txt", oversized_doc, "text/plain")},
        )
        assert res_doc.status_code == 413
        body_d = res_doc.json()
        assert "message_vi" in body_d and "hint_vi" in body_d

        # Đảm bảo không còn tệp rác một phần trong thư mục phiên
        session_dir = sessions_dir / session_id
        assert list(session_dir.iterdir()) == []


def test_cleanup_expired_preserves_active_and_fresh_sessions(tmp_path: Path) -> None:
    sessions_dir = tmp_path / "sessions"
    app = create_app(
        sessions_dir=sessions_dir,
        glossaries_dir=tmp_path / "glossaries",
        session_ttl_s=60.0,
    )
    with TestClient(app) as client:
        s_expired = client.post("/api/sessions").json()["session_id"]
        s_active = client.post("/api/sessions").json()["session_id"]
        s_fresh = client.post("/api/sessions").json()["session_id"]

        mgr = app.state.session_manager
        old_time = time.time() - 3600.0
        mgr.get_session(s_expired, touch=False).last_accessed = old_time
        active_obj = mgr.get_session(s_active, touch=False)
        active_obj.last_accessed = old_time
        active_obj.active = True

        removed = mgr.cleanup_expired()
        assert s_expired in removed
        assert s_active not in removed
        assert s_fresh not in removed

        assert not (sessions_dir / s_expired).exists()
        assert (sessions_dir / s_active).exists()
        assert (sessions_dir / s_fresh).exists()

        # Phiên hết hạn trả 404; hai phiên còn lại vẫn truy cập được
        assert client.get(f"/api/sessions/{s_expired}/status").status_code == 404
        assert client.get(f"/api/sessions/{s_active}/status").status_code == 200
        assert client.get(f"/api/sessions/{s_fresh}/status").status_code == 200


def test_privacy_no_lecture_or_doc_text_in_application_logs(tmp_path: Path, caplog) -> None:
    """NFR-08: log ứng dụng tuyệt đối không chứa văn bản bài giảng, tài liệu hay bằng chứng."""
    wav_path = _create_sample_wav(tmp_path / "secret.wav", duration_s=2.0)
    lecture_secret = "NOI_DUNG_BAI_GIANG_BI_MAT_88421"
    doc_secret = "TAI_LIEU_THAM_KHAO_BI_MAT_99317"

    fake_asr = FakeASR(
        [Segment(id=0, start=0.0, end=1.8, text=f"{lecture_secret} dùng pai thon.")]
    )
    fake_llm = FakeLLM(
        extract_payload=[
            {
                "term": "Python",
                "keep_english": True,
                "variants": [{"text": "pai thon", "segment_id": 0}],
            }
        ]
    )

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )

    with caplog.at_level(logging.DEBUG):
        with TestClient(app) as client:
            session_id = client.post("/api/sessions").json()["session_id"]
            with wav_path.open("rb") as fh:
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("secret.wav", fh, "audio/wav")},
                )
            client.post(
                f"/api/sessions/{session_id}/doc",
                files={"file": ("secret.txt", f"{doc_secret} Python".encode("utf-8"), "text/plain")},
            )
            client.post(
                f"/api/sessions/{session_id}/prepare",
                json={"topic": "", "use_wiki": False, "use_transcript": True},
            )
            _poll_until_done(client, session_id)
            cands = client.get(f"/api/sessions/{session_id}/candidates").json()["candidates"]
            client.post(
                f"/api/sessions/{session_id}/run",
                json={"skip": False, "approved_terms": [c["term"] for c in cands]},
            )
            _poll_until_done(client, session_id)
            client.get(f"/api/sessions/{session_id}/result")
            client.delete(f"/api/sessions/{session_id}")

    assert lecture_secret not in caplog.text
    assert doc_secret not in caplog.text


def test_invalid_session_id_and_path_traversal_blocked(tmp_path: Path) -> None:
    app = create_app(sessions_dir=tmp_path / "sessions", glossaries_dir=tmp_path / "glossaries")
    with TestClient(app) as client:
        r1 = client.get("/api/sessions/not-a-valid-uuid/status")
        assert r1.status_code == 404
        assert "message_vi" in r1.json()
        assert "Traceback" not in r1.text

        session_id = client.post("/api/sessions").json()["session_id"]
        r2 = client.post(
            f"/api/sessions/{session_id}/glossary",
            json={
                "domain": "../escape",
                "approved_terms": [{"term": "Python", "variants": [], "keep_english": True}],
            },
        )
        assert r2.status_code == 400
        assert "message_vi" in r2.json()


def test_llm_outage_falls_back_gracefully_and_web_mode_enforced(tmp_path: Path) -> None:
    """Khi LLM lỗi, /run vẫn hoàn tất với cảnh báo tiếng Việt và luôn ép mode='web'."""
    wav_path = _create_sample_wav(tmp_path / "fallback.wav", duration_s=2.0)
    cfg = load_config()
    cfg.mode = "experiment"  # create_app phải tự ép về 'web'

    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.6, text="Bài học về pai thon.")])
    fake_llm = FakeLLM(fail=True)

    app = create_app(
        cfg=cfg,
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )
    assert app.state.cfg.mode == "web"

    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("fallback.wav", fh, "audio/wav")},
            ).status_code == 200

        # Kiểm tra RequestValidationError trả JSON tiếng Việt {message_vi, hint_vi}
        bad_mode = client.post(
            f"/api/sessions/{session_id}/run",
            json={"skip": True, "read_mode": "khong_hop_le"},
        )
        assert bad_mode.status_code == 422
        assert "message_vi" in bad_mode.json() and "hint_vi" in bad_mode.json()

        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={
                "skip": False,
                "approved_terms": [
                    {"term": "Python", "variants": ["pai thon"], "keep_english": True}
                ],
                "read_mode": "smooth",
            },
        )
        assert res_run.status_code == 202
        status = _poll_until_done(client, session_id)
        assert status["error"] is None

        result = client.get(f"/api/sessions/{session_id}/result").json()
        assert "Python" in result["processed"][0]["text"]
        assert len(result["paragraphs"]) == 1
        assert len(result["warnings"]) >= 1
        assert client.get(f"/api/sessions/{session_id}/files/srt").status_code == 200


def test_run_reuses_precomputed_raw_pass_when_no_terms_and_reruns_with_prompt_when_terms_present(
    tmp_path: Path,
) -> None:
    """Chống tái dùng chéo pipeline khi raw!=main; tái sử dụng khi cùng pipeline và không có thuật ngữ."""
    wav_path = _create_sample_wav(tmp_path / "reuse.wav", duration_s=1.8)
    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Giới thiệu cơ bản.")])
    fake_llm = FakeLLM()

    app = create_app(
        sessions_dir=tmp_path / "sessions_cross",
        glossaries_dir=tmp_path / "glossaries_cross",
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("reuse.wav", fh, "audio/wav")},
            )

        client.post(
            f"/api/sessions/{session_id}/prepare",
            json={"topic": "", "use_wiki": False, "use_transcript": True},
        )
        assert _poll_until_done(client, session_id)["error"] is None
        assert fake_asr.calls == [(None, None, "batched")]

        # Mặc định raw_pipeline='batched' != main_pipeline='standard' -> không tái sử dụng dù skip=True
        client.post(f"/api/sessions/{session_id}/run", json={"skip": True})
        assert _poll_until_done(client, session_id)["error"] is None
        assert len(fake_asr.calls) == 2
        assert fake_asr.calls[1] == (None, None, "standard")

        # Chạy có approved_terms -> gọi ASR kèm hotwords="Docker" trên pipeline="standard"
        client.post(
            f"/api/sessions/{session_id}/run",
            json={
                "skip": False,
                "approved_terms": [{"term": "Docker", "variants": ["đóc cơ"], "keep_english": True}],
            },
        )
        assert _poll_until_done(client, session_id)["error"] is None
        assert len(fake_asr.calls) == 3
        assert fake_asr.calls[2] == (None, "Docker", "standard")

    # Khi raw_pipeline == main_pipeline == "standard": skip=True tái sử dụng raw_segments
    cfg_same = load_config()
    cfg_same.asr.raw_pipeline = "standard"
    cfg_same.asr.main_pipeline = "standard"
    fake_asr_same = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Giới thiệu cơ bản.")])
    app_same = create_app(
        cfg=cfg_same,
        sessions_dir=tmp_path / "sessions_same",
        glossaries_dir=tmp_path / "glossaries_same",
        asr_backend=fake_asr_same,
        llm_client=FakeLLM(),
    )
    with TestClient(app_same) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("reuse.wav", fh, "audio/wav")},
            )
        client.post(
            f"/api/sessions/{session_id}/prepare",
            json={"topic": "", "use_wiki": False, "use_transcript": True},
        )
        assert _poll_until_done(client, session_id)["error"] is None
        assert fake_asr_same.calls == [(None, None, "standard")]

        client.post(f"/api/sessions/{session_id}/run", json={"skip": True})
        assert _poll_until_done(client, session_id)["error"] is None
        assert len(fake_asr_same.calls) == 1


def test_worker_lazy_caches_single_asr_backend_across_prepare_and_run(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Khi asr_backend=None, JobWorker gọi get_backend đúng 1 lần và dùng chung cho /prepare (batched) và /run (standard)."""
    import jobs

    wav_path = _create_sample_wav(tmp_path / "shared_backend.wav", duration_s=1.8)
    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Giới thiệu cơ bản.")])
    get_backend_calls: list[str] = []

    def _fake_get_backend(cfg: Any) -> FakeASR:
        get_backend_calls.append(cfg.asr.backend)
        return fake_asr

    monkeypatch.setattr(jobs, "get_backend", _fake_get_backend)

    app = create_app(
        sessions_dir=tmp_path / "sessions_lazy",
        glossaries_dir=tmp_path / "glossaries_lazy",
        asr_backend=None,
        llm_client=FakeLLM(),
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert (
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("shared_backend.wav", fh, "audio/wav")},
                ).status_code
                == 200
            )

        assert (
            client.post(
                f"/api/sessions/{session_id}/prepare",
                json={"topic": "", "use_wiki": False, "use_transcript": True},
            ).status_code
            == 202
        )
        assert _poll_until_done(client, session_id)["error"] is None

        assert (
            client.post(
                f"/api/sessions/{session_id}/run",
                json={"skip": True},
            ).status_code
            == 202
        )
        assert _poll_until_done(client, session_id)["error"] is None

    assert len(get_backend_calls) == 1
    assert fake_asr.calls == [(None, None, "batched"), (None, None, "standard")]


def _install_llm_spies(
    monkeypatch: Any,
    jobs_mod: Any,
) -> tuple[list[tuple[str, float]], list[tuple[str, str]], list[Any]]:
    """Thay thế OpenAICompatibleLLM và CachedLLM trên module jobs để ghi nhận model, interval và cache."""
    from llm_client import CachedLLM

    created_llms: list[tuple[str, float]] = []
    completed_calls: list[tuple[str, str]] = []
    created_caches: list[Any] = []
    real_cached_cls = CachedLLM

    class _SpyOpenAILLM:
        def __init__(self, model: str = "gpt-4o-mini", request_interval_s: float = 1.0, **_kw: Any) -> None:
            self.model = model
            self.request_interval_s = request_interval_s
            created_llms.append((model, request_interval_s))

        def complete(self, system: str, prompt: str) -> str:
            completed_calls.append((self.model, system))
            return FakeLLM().complete(system, prompt)

    class _SpyCachedLLM(real_cached_cls):  # type: ignore[valid-type, misc]
        def __init__(
            self,
            inner: Any,
            model: str = "gpt-4o-mini",
            cache_dir: Path | None = None,
            mode: str = "experiment",
        ) -> None:
            super().__init__(inner=inner, model=model, cache_dir=cache_dir, mode=mode)
            created_caches.append(self)

    monkeypatch.setattr(jobs_mod, "OpenAICompatibleLLM", _SpyOpenAILLM)
    monkeypatch.setattr(jobs_mod, "CachedLLM", _SpyCachedLLM)
    return created_llms, completed_calls, created_caches


def test_run_job_enable_flow2_false_uses_segments_to_paragraphs_and_fast_llm(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Khi enable_flow2=False (mặc định), bỏ qua LLM Luồng 2, gom đoạn qua segments_to_paragraphs và tóm tắt bằng fast_llm."""
    import jobs

    wav_path = _create_sample_wav(tmp_path / "flow2_off.wav", duration_s=6.0)
    fake_asr = FakeASR(
        [
            Segment(id=0, start=0.0, end=1.0, text="À ừm đoạn một."),
            Segment(id=1, start=1.2, end=2.2, text="Đoạn hai nói tiếp."),
            Segment(id=2, start=4.5, end=5.5, text="Đoạn ba sau khoảng lặng."),
        ]
    )
    created_llms, completed_calls, created_caches = _install_llm_spies(monkeypatch, jobs)

    cfg = load_config()
    assert cfg.llm.enable_flow2 is False
    cfg.llm.model = "openai/gpt-oss-120b"
    cfg.llm.fast_model = "openai/gpt-oss-20b"
    cfg.llm.request_interval_s = 0.25

    app = create_app(
        cfg=cfg,
        sessions_dir=tmp_path / "sessions_f2_off",
        glossaries_dir=tmp_path / "glossaries_f2_off",
        asr_backend=fake_asr,
        llm_client=None,
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert (
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("flow2_off.wav", fh, "audio/wav")},
                ).status_code
                == 200
            )
        assert (
            client.post(
                f"/api/sessions/{session_id}/run",
                json={"skip": True, "read_mode": "smooth"},
            ).status_code
            == 202
        )
        status = _poll_until_done(client, session_id)
        assert status["error"] is None

        result = client.get(f"/api/sessions/{session_id}/result").json()
        assert len(result["paragraphs"]) == 2
        assert result["paragraphs"][0]["start"] == 0.0
        assert result["paragraphs"][0]["end"] == 2.2
        assert result["paragraphs"][0]["text"] == "À ừm đoạn một. Đoạn hai nói tiếp."
        assert result["paragraphs"][1]["start"] == 4.5
        assert result["paragraphs"][1]["end"] == 5.5
        assert result["paragraphs"][1]["text"] == "Đoạn ba sau khoảng lặng."
        assert result["summary"]["overall"] != ""

    assert not any("Luồng 2" in sys_p for _, sys_p in completed_calls)
    summarize_calls = [(m, s) for m, s in completed_calls if "tóm tắt bài giảng tiếng Việt" in s]
    assert len(summarize_calls) == 1
    assert summarize_calls[0][0] == "openai/gpt-oss-20b"
    assert ("openai/gpt-oss-120b", 0.25) in created_llms
    assert ("openai/gpt-oss-20b", 0.25) in created_llms
    assert len(created_caches) == 2
    assert created_caches[0]._cache_key("sys", "usr") != created_caches[1]._cache_key("sys", "usr")


def test_run_job_fast_model_routing_and_distinct_cache_keys_when_flow2_enabled(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Khi fast_model khác model và enable_flow2=True, Luồng 1 dùng model chính, Luồng 2 & summarize dùng fast_model và tách key cache."""
    import jobs
    from schemas import Word

    wav_path = _create_sample_wav(tmp_path / "flow2_on.wav", duration_s=4.0)
    fake_asr = FakeASR(
        [
            Segment(
                id=0,
                start=0.0,
                end=1.4,
                text="Học pai thon cơ bản.",
                avg_logprob=-0.9,
                no_speech_prob=0.1,
                words=[Word(start=0.0, end=0.5, text="Học", probability=0.3)],
            ),
            Segment(
                id=1,
                start=1.5,
                end=2.8,
                text="Ứng dụng thực tế.",
                avg_logprob=-0.2,
                no_speech_prob=0.05,
                words=[Word(start=1.5, end=2.0, text="Ứng", probability=0.95)],
            ),
        ]
    )
    created_llms, completed_calls, created_caches = _install_llm_spies(monkeypatch, jobs)

    cfg = load_config()
    cfg.llm.model = "openai/gpt-oss-120b"
    cfg.llm.fast_model = "openai/gpt-oss-20b"
    cfg.llm.enable_flow2 = True
    cfg.llm.request_interval_s = 0.5

    sessions_dir = tmp_path / "sessions_f2_on"
    app = create_app(
        cfg=cfg,
        sessions_dir=sessions_dir,
        glossaries_dir=tmp_path / "glossaries_f2_on",
        asr_backend=fake_asr,
        llm_client=None,
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert (
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("flow2_on.wav", fh, "audio/wav")},
                ).status_code
                == 200
            )
        assert (
            client.post(
                f"/api/sessions/{session_id}/run",
                json={"skip": True, "read_mode": "smooth"},
            ).status_code
            == 202
        )
        status = _poll_until_done(client, session_id)
        assert status["error"] is None

        # Kiểm tra worker giữ cơ chế bọc CachedLLM khác model ngay cả khi inject llm_client giả
        worker = app.state.job_worker
        worker.llm_client = FakeLLM()
        c_main = worker._get_llm_client(cfg)
        c_fast = worker._get_llm_client(cfg, model_name=cfg.llm.fast_model)
        assert c_main.model == "openai/gpt-oss-120b"  # type: ignore[attr-defined]
        assert c_fast.model == "openai/gpt-oss-20b"  # type: ignore[attr-defined]
        assert c_main._cache_key("sys", "usr") != c_fast._cache_key("sys", "usr")  # type: ignore[attr-defined]

    flow1_calls = [(m, s) for m, s in completed_calls if "Luồng 1" in s]
    flow2_calls = [(m, s) for m, s in completed_calls if "Luồng 2" in s]
    sum_calls = [(m, s) for m, s in completed_calls if "tóm tắt bài giảng tiếng Việt" in s]
    assert len(flow1_calls) == 1 and flow1_calls[0][0] == "openai/gpt-oss-120b"
    assert len(flow2_calls) == 1 and flow2_calls[0][0] == "openai/gpt-oss-20b"
    assert len(sum_calls) == 1 and sum_calls[0][0] == "openai/gpt-oss-20b"
    assert created_llms == [
        ("openai/gpt-oss-120b", 0.5),
        ("openai/gpt-oss-20b", 0.5),
    ]
    assert [c.model for c in created_caches] == [
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
    ]
    meta = json.loads((sessions_dir / session_id / "outputs" / "metadata.json").read_text(encoding="utf-8"))
    assert meta["models"]["llm_model"] == "openai/gpt-oss-120b"
    assert meta["models"]["fast_llm_model"] == "openai/gpt-oss-20b"


def test_run_job_llm_exception_fallback_uses_segments_to_paragraphs(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Khi nhánh LLM trong _execute_run ném ngoại lệ ngoài dự kiến, fallback gom Paragraph theo segments_to_paragraphs."""
    import jobs

    wav_path = _create_sample_wav(tmp_path / "fallback_group.wav", duration_s=6.0)
    fake_asr = FakeASR(
        [
            Segment(id=0, start=0.0, end=1.0, text="Câu một."),
            Segment(id=1, start=1.2, end=2.2, text="Câu hai."),
            Segment(id=2, start=4.5, end=5.5, text="Câu ba."),
        ]
    )

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr(jobs, "run_flow1", _boom)

    app = create_app(
        sessions_dir=tmp_path / "sessions_fb_group",
        glossaries_dir=tmp_path / "glossaries_fb_group",
        asr_backend=fake_asr,
        llm_client=FakeLLM(),
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert (
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("fallback_group.wav", fh, "audio/wav")},
                ).status_code
                == 200
            )
        assert client.post(f"/api/sessions/{session_id}/run", json={"skip": True}).status_code == 202
        status = _poll_until_done(client, session_id)
        assert status["error"] is None

        result = client.get(f"/api/sessions/{session_id}/result").json()
        assert len(result["paragraphs"]) == 2
        assert result["paragraphs"][0]["text"] == "Câu một. Câu hai."
        assert result["paragraphs"][1]["text"] == "Câu ba."
        assert any("hậu xử lý LLM" in w for w in result["warnings"])

