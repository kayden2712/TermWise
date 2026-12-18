"""Kiểm thử Task 15a: API backend FastAPI (FR-02, FR-05, FR-42–44, NFR-07, NFR-08, AT-13)."""

from __future__ import annotations

import io
import json
import logging
import re
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from glossary import load_glossary
from jobs import JobWorker
from llm_client import CachedLLM, ModelCooldowns, OpenAICompatibleLLM
from main import create_app
from schemas import Segment, Word
from session import SessionManager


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


def _create_sample_pptx(out_path: Path, slides: list[str]) -> Path:
    with zipfile.ZipFile(out_path, "w") as zf:
        for idx, text in enumerate(slides, start=1):
            xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                "<p:cSld><p:spTree><p:sp><p:txBody>"
                f"<a:p><a:r><a:t>{text}</a:t></a:r></a:p>"
                "</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", xml.encode("utf-8"))
    return out_path


class FakeLLM:
    """FakeLLM phục vụ nhận diện chủ đề, glossary động 4 nguồn, Luồng 1, Luồng 2 và Tóm tắt."""

    def __init__(
        self,
        *,
        extract_payload: list[dict[str, Any]] | None = None,
        metadata_terms_payload: list[dict[str, Any]] | None = None,
        topic_payload: dict[str, Any] | None = None,
        domain_terms_payload: list[dict[str, Any]] | None = None,
        raw_signals_payload: list[dict[str, Any]] | None = None,
        chunk_analysis_payload: list[dict[str, Any]] | None = None,
        fail: bool = False,
        parallel_barrier: threading.Barrier | None = None,
    ) -> None:
        self.extract_payload = extract_payload or []
        self.metadata_terms_payload = metadata_terms_payload or []
        self.topic_payload = topic_payload or {
            "domain_slug": "cntt",
            "domain_label": "Công nghệ thông tin",
            "topic_summary": "Bài giảng công nghệ thông tin",
            "subtopics": ["Python", "API"],
        }
        self.domain_terms_payload = domain_terms_payload or []
        self.raw_signals_payload = raw_signals_payload or []
        self.chunk_analysis_payload = chunk_analysis_payload
        self.fail = fail
        self.parallel_barrier = parallel_barrier
        self._lock = threading.Lock()
        self.calls: int = 0
        self.calls_by_kind: dict[str, int] = {
            "metadata_terms": 0,
            "topic": 0,
            "domain_terms": 0,
            "raw_signals": 0,
            "chunk_analysis": 0,
            "extract": 0,
            "flow1": 0,
            "flow2": 0,
            "summary": 0,
        }
        self.prompts: list[tuple[str, str]] = []
        self.barrier_passed: int = 0

    def _record_call(self, kind: str, system: str, prompt: str) -> None:
        with self._lock:
            self.calls += 1
            self.calls_by_kind[kind] += 1
            self.prompts.append((system, prompt))

    def complete(self, system: str, prompt: str) -> str:
        if self.fail:
            with self._lock:
                self.calls += 1
                self.prompts.append((system, prompt))
            raise RuntimeError("Simulated LLM outage")

        # 1a. Trích thuật ngữ từ metadata & slide (Nguồn 1)
        if "metadata và slide bài giảng" in system:
            self._record_call("metadata_terms", system, prompt)
            return json.dumps(self.metadata_terms_payload, ensure_ascii=False)

        # 1b. Phân loại chủ đề bài giảng
        if "phân loại chủ đề bài giảng tiếng Việt" in system:
            self._record_call("topic", system, prompt)
            return json.dumps(self.topic_payload, ensure_ascii=False)

        # 1c. Thuật ngữ kiến thức chuyên ngành LLM (Nguồn 2)
        if "biên soạn từ điển thuật ngữ chuyên ngành" in system:
            self._record_call("domain_terms", system, prompt)
            return json.dumps(self.domain_terms_payload, ensure_ascii=False)

        # 1d. Giải mã tín hiệu ASR Lượt 1 (Nguồn 3)
        if "chuẩn hóa thuật ngữ bị nhận diện sai" in system:
            self._record_call("raw_signals", system, prompt)
            return json.dumps(self.raw_signals_payload, ensure_ascii=False)

        # 1d-bis. Phân tích thuật ngữ mức chunk (Stage 1)
        if "phân tích bài giảng và chuẩn hóa thuật ngữ" in system:
            self._record_call("chunk_analysis", system, prompt)
            if self.chunk_analysis_payload is not None:
                return json.dumps({"chunks": self.chunk_analysis_payload}, ensure_ascii=False)
            chunk_ids = [int(cid) for cid in re.findall(r"--- Chunk (\d+)\b", prompt)] or [0]
            return json.dumps(
                {
                    "chunks": [
                        {
                            "chunk_id": cid,
                            "chunk_topic": "",
                            "continues_previous": None if cid == 0 else True,
                            "subtopics": [],
                            "slide_refs": [],
                            "resolved_terms": [],
                            "related_terms": [],
                        }
                        for cid in chunk_ids
                    ]
                },
                ensure_ascii=False,
            )

        # 1e. Trích xuất ứng viên từ bản thô cũ (nếu gọi)
        if "trích xuất thuật ngữ chuyên ngành" in system:
            self._record_call("extract", system, prompt)
            return json.dumps(self.extract_payload, ensure_ascii=False)

        # 2. Tóm tắt & mục lục (Task 12)
        if "tóm tắt bài giảng tiếng Việt" in system:
            self._record_call("summary", system, prompt)
            if self.parallel_barrier is not None:
                self.parallel_barrier.wait()
                with self._lock:
                    self.barrier_passed += 1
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
            self._record_call("flow2", system, prompt)
            if self.parallel_barrier is not None:
                self.parallel_barrier.wait()
                with self._lock:
                    self.barrier_passed += 1
            marker = "Các đoạn cần biên tập"
            idx = prompt.find(marker)
            json_start = prompt.find("\n[", idx) + 1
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
        self._record_call("flow1", system, prompt)
        marker = "Các đoạn cần hiệu đính"
        idx = prompt.find(marker)
        json_start = prompt.find("\n[", idx) + 1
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

    cfg = load_config()
    cfg.llm.use_summary = True

    app = create_app(
        cfg=cfg,
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=glossaries_dir,
        asr_backend=fake_asr,
        llm_client=fake_llm,
        wiki_session=FakeWikiSession(),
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

        # 4. Chạy pipeline trực tiếp với đề tài đã lưu
        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={
                "topic": "cntt",
                "keep_original": True,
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


def test_domains_endpoint_hides_wiki_only_and_counts_only_clean_terms(tmp_path: Path) -> None:
    """Review Focus #3: GET /api/domains ẩn gói chỉ chứa source=='wiki' và chỉ đếm thuật ngữ sạch."""
    glossaries_dir = tmp_path / "glossaries"
    _write_sample_glossary(glossaries_dir, "cntt")

    (glossaries_dir / "logistic.json").write_text(
        json.dumps(
            {
                "domain": "logistic",
                "terms": [
                    {"term": "Thomas Malthus", "variants": [], "keep_english": True, "source": "wiki"},
                    {"term": "Sigmoid", "variants": [], "keep_english": True, "source": "wiki"},
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (glossaries_dir / "music.json").write_text(
        json.dumps(
            {
                "domain": "music",
                "terms": [
                    {"term": "NBA", "variants": [], "keep_english": True, "source": "wiki"},
                    {"term": "Tempo", "variants": ["tem pô"], "keep_english": True, "source": "user_correction"},
                    {"term": "Arpeggio", "variants": [], "keep_english": True, "source": "builtin"},
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=glossaries_dir,
    )
    with TestClient(app) as client:
        resp = client.get("/api/domains")
        assert resp.status_code == 200
        domains = resp.json()["domains"]
        by_id = {d["id"]: d["term_count"] for d in domains}
        assert "logistic" not in by_id
        assert by_id == {"cntt": 2, "music": 2}


def test_topic_uses_saved_memory_without_wiki_and_isolates_llm_domain(tmp_path: Path) -> None:
    """Khi chọn đề tài đã có gói lưu, hệ thống dùng Bộ nhớ tích lũy (lọc bỏ wiki cũ), không gọi Wikipedia và không ghi bẩn glossaries_dir."""
    wav_path = _create_sample_wav(tmp_path / "bio.wav", duration_s=2.0)
    sessions_dir = tmp_path / "sessions"
    glossaries_dir = tmp_path / "glossaries"
    glossaries_dir.mkdir(parents=True, exist_ok=True)
    (glossaries_dir / "sinh_hoc.json").write_text(
        json.dumps(
            {
                "domain": "sinh_hoc",
                "terms": [
                    {"term": "Python", "variants": ["pai thon"], "keep_english": True, "source": "builtin"},
                    {"term": "CRISPR", "variants": ["cờ rít pơ"], "keep_english": True, "source": "user_correction"},
                    {"term": "Thomas Malthus", "variants": ["môn thớt"], "keep_english": True, "source": "wiki"},
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    fake_asr = FakeASR(
        [
            Segment(id=0, start=0.0, end=1.0, text="Hôm nay học lập trình pai thon và môn thớt."),
            Segment(id=1, start=1.1, end=1.9, text="Công nghệ cờ rít pơ giúp chỉnh sửa gen."),
        ]
    )
    fake_llm = FakeLLM(
        topic_payload={
            "domain_slug": "sinh_hoc",
            "domain_label": "Sinh học phân tử",
            "topic_summary": "Chỉnh sửa gen với CRISPR",
            "subtopics": ["CRISPR", "Gene editing"],
        },
        domain_terms_payload=[
            {"term": "Cas9", "keep_english": True, "vi_equivalent": "enzyme cắt DNA"},
        ],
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

        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={
                "topic": "sinh_hoc",
                "keep_original": True,
                "read_mode": "verbatim",
            },
        )
        assert res_run.status_code == 202
        run_status = _poll_until_done(client, session_id)
        assert run_status["error"] is None

        # Không gọi Wikipedia; không tự ghi LLM domain term (Cas9) vào glossaries/sinh_hoc.json
        assert fake_wiki.requests_count == 0
        saved_terms = {t.term for t in load_glossary(glossaries_dir / "sinh_hoc.json")}
        assert "Cas9" not in saved_terms

        # Pass 2 ASR nhận bias từ bộ nhớ sạch + LLM domain, tuyệt đối không chứa rác wiki
        assert len(fake_asr.calls) == 2
        assert fake_asr.calls[0][2] == "batched"
        pass2_prompt, pass2_hotwords, pass2_pipe = fake_asr.calls[1]
        assert pass2_pipe == "standard"
        assert "Thomas Malthus" not in (pass2_prompt or "")
        assert "Thomas Malthus" not in (pass2_hotwords or "")
        assert "CRISPR" in (pass2_hotwords or "") or "CRISPR" in (pass2_prompt or "")

        result = client.get(f"/api/sessions/{session_id}/result").json()
        assert result["detected_topic"]["domain_slug"] == "sinh_hoc"
        assert result["glossary_stats"]["memory"] >= 2
        assert result["glossary_stats"]["llm_domain"] >= 1

        srt = client.get(f"/api/sessions/{session_id}/files/srt").text
        assert "Python" in srt
        assert "CRISPR" in srt
        assert "Thomas Malthus" not in srt


def test_new_topic_builds_dynamic_glossary_without_wiki_or_dirtying_domains(tmp_path: Path) -> None:
    """Khi nhập đề tài mới chưa có gói, hệ thống dùng glossary động 4 nguồn (không tra Wiki, không ghi bẩn glossaries_dir)."""
    wav_path = _create_sample_wav(tmp_path / "new_topic.wav", duration_s=2.0)
    glossaries_dir = tmp_path / "glossaries"
    glossaries_dir.mkdir(parents=True, exist_ok=True)

    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.8, text="Công nghệ cờ rít pơ rất hữu ích.")])
    fake_llm = FakeLLM(
        topic_payload={
            "domain_slug": "sinh_hoc_phan_tu",
            "domain_label": "Sinh học phân tử",
            "topic_summary": "Công nghệ sinh học CRISPR",
            "subtopics": ["CRISPR"],
        },
        domain_terms_payload=[
            {"term": "CRISPR", "keep_english": True, "vi_equivalent": "chỉnh sửa gen"},
        ],
    )
    fake_wiki = FakeWikiSession()

    app = create_app(
        sessions_dir=tmp_path / "sessions",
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
                files={"file": ("new_topic.wav", fh, "audio/wav")},
            ).status_code == 200

        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={"topic": "Sinh học phân tử", "keep_original": True, "read_mode": "smooth"},
        )
        assert res_run.status_code == 202
        assert _poll_until_done(client, session_id)["error"] is None

        assert fake_wiki.requests_count == 0
        # Không tự ghi gói mới chưa xác nhận vào glossaries_dir
        assert not (glossaries_dir / "sinh_hoc_phan_tu.json").exists()
        assert client.get("/api/domains").json()["domains"] == []

        # Pass 2 ASR vẫn nhận bias từ LLM domain
        assert len(fake_asr.calls) == 2
        p2_prompt, p2_hotwords, _ = fake_asr.calls[1]
        assert "CRISPR" in (p2_prompt or "") or "CRISPR" in (p2_hotwords or "")

        result = client.get(f"/api/sessions/{session_id}/result").json()
        assert result["detected_topic"]["domain_slug"] == "sinh_hoc_phan_tu"
        assert result["glossary_stats"]["llm_domain"] == 1


def test_empty_topic_auto_detects_topic_and_builds_4source_glossary(tmp_path: Path) -> None:
    """Khi để trống topic, pipeline 2 lượt tự nhận diện chủ đề từ ASR Lượt 1, gộp user terms + 4 nguồn và không ghi vào glossaries_dir."""
    wav_path = _create_sample_wav(tmp_path / "no_topic.wav", duration_s=1.8)
    glossaries_dir = tmp_path / "glossaries"
    glossaries_dir.mkdir(parents=True, exist_ok=True)

    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Hệ thống dùng ku bơ nét.")])
    fake_llm = FakeLLM(
        topic_payload={
            "domain_slug": "devops",
            "domain_label": "DevOps & Hạ tầng đám mây",
            "topic_summary": "Triển khai container với Kubernetes",
            "subtopics": ["Kubernetes", "Container"],
        },
        domain_terms_payload=[
            {"term": "Docker", "keep_english": True, "vi_equivalent": None},
        ],
    )

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=glossaries_dir,
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )

    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]

        # Chưa tải âm thanh thì bị từ chối 400
        res_no_audio = client.post(f"/api/sessions/{session_id}/run", json={})
        assert res_no_audio.status_code == 400
        assert "message_vi" in res_no_audio.json()

        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("no_topic.wav", fh, "audio/wav")},
            ).status_code == 200

        csv_content = "term,variants,keep_english,vi_equivalent\nKubernetes,ku bơ nét,true,\n"
        assert client.post(
            f"/api/sessions/{session_id}/terms",
            files={"file": ("user.csv", csv_content.encode("utf-8"), "text/csv")},
        ).status_code == 200

        res_ok = client.post(
            f"/api/sessions/{session_id}/run",
            json={"topic": None, "keep_original": True, "read_mode": "smooth"},
        )
        assert res_ok.status_code == 202
        assert _poll_until_done(client, session_id)["error"] is None

        assert len(fake_asr.calls) == 2
        assert fake_asr.calls[0] == (None, None, "batched")
        assert fake_asr.calls[1][2] == "standard"

        result = client.get(f"/api/sessions/{session_id}/result").json()
        assert "Kubernetes" in result["processed"][0]["text"]
        assert result["detected_topic"]["domain_slug"] == "devops"
        assert result["glossary_stats"]["user"] == 1
        assert result["glossary_stats"]["llm_domain"] == 1
        assert list(glossaries_dir.glob("*.json")) == []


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

        client.post(f"/api/sessions/{session_id}/run", json={"topic": None})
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
    fake_llm = FakeLLM()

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

        client.post(f"/api/sessions/{session_id}/run", json={"topic": None})
        assert _poll_until_done(client, session_id)["error"] is None

        session_dir = sessions_dir / session_id
        assert (session_dir / "outputs").exists()
        assert client.get(f"/api/sessions/{session_id}/result").status_code == 200

        # Tải tệp âm thanh mới vào cùng phiên phải xóa kết quả cũ và đặt lại run_done
        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("del2.wav", fh, "audio/wav")},
            ).status_code == 200
        assert not (session_dir / "outputs").exists()
        assert client.get(f"/api/sessions/{session_id}/result").status_code == 409

        # Chạy lại run rồi DELETE
        client.post(f"/api/sessions/{session_id}/run", json={"topic": None})
        assert _poll_until_done(client, session_id)["error"] is None
        assert session_dir.exists()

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

        oversized_terms = ("A" * (15 * 1024)).encode("utf-8")
        res_terms = client.post(
            f"/api/sessions/{session_id}/terms",
            files={"file": ("big.txt", oversized_terms, "text/plain")},
        )
        assert res_terms.status_code == 413
        body_t = res_terms.json()
        assert "message_vi" in body_t and "hint_vi" in body_t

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


def test_privacy_no_lecture_text_in_application_logs(tmp_path: Path, caplog) -> None:
    """NFR-08: log ứng dụng tuyệt đối không chứa văn bản bài giảng."""
    wav_path = _create_sample_wav(tmp_path / "secret.wav", duration_s=2.0)
    lecture_secret = "NOI_DUNG_BAI_GIANG_BI_MAT_88421"

    fake_asr = FakeASR(
        [Segment(id=0, start=0.0, end=1.8, text=f"{lecture_secret} dùng pai thon.")]
    )
    fake_llm = FakeLLM()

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
            csv_content = "term,variants,keep_english,vi_equivalent\nPython,pai thon,true,\n"
            client.post(
                f"/api/sessions/{session_id}/terms",
                files={"file": ("secret_terms.csv", csv_content.encode("utf-8"), "text/csv")},
            )
            client.post(f"/api/sessions/{session_id}/run", json={"topic": None})
            _poll_until_done(client, session_id)
            client.get(f"/api/sessions/{session_id}/result")
            client.delete(f"/api/sessions/{session_id}")

    assert lecture_secret not in caplog.text


def test_invalid_session_id_and_path_traversal_blocked(tmp_path: Path) -> None:
    wav_path = _create_sample_wav(tmp_path / "trav.wav", duration_s=1.5)
    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=FakeASR([Segment(id=0, start=0.0, end=1.0, text="Test.")]),
        llm_client=FakeLLM(),
    )
    with TestClient(app) as client:
        r1 = client.get("/api/sessions/not-a-valid-uuid/status")
        assert r1.status_code == 404
        assert "message_vi" in r1.json()
        assert "Traceback" not in r1.text

        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert client.post(
                f"/api/sessions/{session_id}/file",
                files={"file": ("trav.wav", fh, "audio/wav")},
            ).status_code == 200

        res = client.post(
            f"/api/sessions/{session_id}/run",
            json={"topic": "../escape"},
        )
        assert res.status_code == 202
        final_status = _poll_until_done(client, session_id)
        assert final_status["state"] == "error"
        assert final_status["error"] is not None
        assert "message_vi" in final_status["error"]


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

        csv_content = "term,variants,keep_english,vi_equivalent\nPython,pai thon,true,\n"
        assert client.post(
            f"/api/sessions/{session_id}/terms",
            files={"file": ("terms.csv", csv_content.encode("utf-8"), "text/csv")},
        ).status_code == 200

        # Kiểm tra RequestValidationError trả JSON tiếng Việt {message_vi, hint_vi}
        bad_mode = client.post(
            f"/api/sessions/{session_id}/run",
            json={"topic": None, "read_mode": "khong_hop_le"},
        )
        assert bad_mode.status_code == 422
        assert "message_vi" in bad_mode.json() and "hint_vi" in bad_mode.json()

        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={"topic": None, "keep_original": True, "read_mode": "smooth"},
        )
        assert res_run.status_code == 202
        status = _poll_until_done(client, session_id)
        assert status["error"] is None

        result = client.get(f"/api/sessions/{session_id}/result").json()
        assert "Python" in result["processed"][0]["text"]
        assert len(result["paragraphs"]) == 1
        assert len(result["warnings"]) >= 1
        assert client.get(f"/api/sessions/{session_id}/files/srt").status_code == 200


def test_worker_lazy_caches_single_asr_backend_across_runs(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """Khi asr_backend=None, JobWorker gọi get_backend đúng 1 lần và dùng chung cho các lượt /run."""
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
                f"/api/sessions/{session_id}/run",
                json={"topic": None},
            ).status_code
            == 202
        )
        assert _poll_until_done(client, session_id)["error"] is None

        assert (
            client.post(
                f"/api/sessions/{session_id}/run",
                json={"topic": None},
            ).status_code
            == 202
        )
        assert _poll_until_done(client, session_id)["error"] is None

    assert len(get_backend_calls) == 1
    assert len(fake_asr.calls) == 4
    assert fake_asr.calls[0] == (None, None, "batched")
    assert fake_asr.calls[1][2] == "standard"
    assert fake_asr.calls[2] == (None, None, "batched")
    assert fake_asr.calls[3][2] == "standard"


@pytest.mark.parametrize(
    ("read_mode", "use_summary", "expected_flow2", "expected_summary"),
    [
        ("verbatim", False, 0, 0),
        ("verbatim", True, 0, 1),
        ("smooth", False, 1, 0),
        ("smooth", True, 1, 1),
    ],
)
def test_run_routes_flow2_and_summary_by_read_mode_and_use_summary(
    tmp_path: Path,
    read_mode: str,
    use_summary: bool,
    expected_flow2: int,
    expected_summary: int,
) -> None:
    """Task 8: Kiểm tra 4 tổ hợp (read_mode, use_summary) gọi đúng các tác vụ LLM."""
    wav_path = _create_sample_wav(tmp_path / f"route_{read_mode}_{use_summary}.wav", duration_s=2.0)
    cfg = load_config()
    cfg.llm.use_summary = use_summary

    fake_asr = FakeASR(
        [
            Segment(id=0, start=0.0, end=0.9, text="Xin chào các bạn học Python."),
            Segment(id=1, start=1.0, end=1.9, text="Hôm nay ta tìm hiểu về API."),
        ]
    )
    fake_llm = FakeLLM()

    app = create_app(
        cfg=cfg,
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert (
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("lecture.wav", fh, "audio/wav")},
                ).status_code
                == 200
            )

        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={"topic": None, "read_mode": read_mode},
        )
        assert res_run.status_code == 202
        final_status = _poll_until_done(client, session_id)
        assert final_status["error"] is None

        res_result = client.get(f"/api/sessions/{session_id}/result")
        assert res_result.status_code == 200
        body = res_result.json()

        assert fake_llm.calls_by_kind["topic"] == 1
        assert fake_llm.calls_by_kind["flow1"] == 1
        assert fake_llm.calls_by_kind["flow2"] == expected_flow2
        assert fake_llm.calls_by_kind["summary"] == expected_summary

        assert len(body["paragraphs"]) >= 1
        if use_summary:
            assert body["summary"]["overall"] != ""
            assert len(body["summary"]["sections"]) >= 1
        else:
            assert body["summary"] == {
                "overall": "",
                "sections": [],
                "keywords": [],
                "questions": [],
                "warnings": [],
            }

        txt_resp = client.get(f"/api/sessions/{session_id}/files/txt")
        assert txt_resp.status_code == 200
        assert "Python" in txt_resp.text

        docx_resp = client.get(f"/api/sessions/{session_id}/files/docx")
        assert docx_resp.status_code == 200
        doc = Document(io.BytesIO(docx_resp.content))
        assert "Python" in "\n".join(p.text for p in doc.paragraphs)


def test_smooth_with_summary_runs_flow2_and_summarize_concurrently(tmp_path: Path) -> None:
    """Task 8: Khi smooth + use_summary=True, Luồng 2 và Tóm tắt chạy song song qua Barrier(2)."""
    wav_path = _create_sample_wav(tmp_path / "parallel_smooth.wav", duration_s=2.0)
    cfg = load_config()
    cfg.llm.use_summary = True

    barrier = threading.Barrier(2, timeout=2.0)
    fake_asr = FakeASR(
        [
            Segment(id=0, start=0.0, end=1.0, text="Bài giảng về mạng nơ-ron."),
            Segment(id=1, start=1.1, end=1.9, text="Ta xét quá trình lan truyền ngược."),
        ]
    )
    fake_llm = FakeLLM(parallel_barrier=barrier)

    app = create_app(
        cfg=cfg,
        sessions_dir=tmp_path / "sessions_parallel",
        glossaries_dir=tmp_path / "glossaries_parallel",
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert (
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("parallel.wav", fh, "audio/wav")},
                ).status_code
                == 200
            )

        assert (
            client.post(
                f"/api/sessions/{session_id}/run",
                json={"topic": None, "read_mode": "smooth"},
            ).status_code
            == 202
        )
        final_status = _poll_until_done(client, session_id)
        assert final_status["error"] is None

        body = client.get(f"/api/sessions/{session_id}/result").json()
        assert not barrier.broken
        assert fake_llm.barrier_passed == 2
        assert fake_llm.calls_by_kind["flow2"] == 1
        assert fake_llm.calls_by_kind["summary"] == 1
        assert body["warnings"] == []
        assert body["summary"]["overall"] != ""


def test_job_worker_get_llm_client_routes_models_and_shares_cooldowns(tmp_path: Path) -> None:
    """Task 8: _get_llm_client trả đúng model, reasoning_effort, fallback_models và chung ModelCooldowns."""
    cfg = load_config()
    cfg.llm.model = "default-model"
    cfg.llm.flow1_model = "model-flow1"
    cfg.llm.flow2_model = "model-flow2"
    cfg.llm.summary_model = "model-summary"
    cfg.llm.fallback_models = ["fallback-a", "fallback-b"]
    cfg.llm.reasoning_effort = "medium"

    worker = JobWorker(
        session_manager=SessionManager(tmp_path / "sessions"),
        cfg=cfg,
        glossaries_dir=tmp_path / "glossaries",
    )

    c_flow1 = worker._get_llm_client(cfg, model_override=cfg.llm.model_for("flow1"))
    c_flow2 = worker._get_llm_client(cfg, model_override=cfg.llm.model_for("flow2"))
    c_summary = worker._get_llm_client(cfg, model_override=cfg.llm.model_for("summary"))

    for client, expected_model in [
        (c_flow1, "model-flow1"),
        (c_flow2, "model-flow2"),
        (c_summary, "model-summary"),
    ]:
        assert isinstance(client, CachedLLM)
        assert client.mode == "web"
        assert client.model == expected_model
        assert isinstance(client.inner, OpenAICompatibleLLM)
        assert client.inner.model == expected_model
        assert client.inner.reasoning_effort == "medium"
        assert client.inner.fallback_models == ["fallback-a", "fallback-b"]

    assert isinstance(c_flow1.inner.cooldowns, ModelCooldowns)
    assert c_flow1.inner.cooldowns is c_flow2.inner.cooldowns
    assert c_flow2.inner.cooldowns is c_summary.inner.cooldowns

    # Client inject qua self.llm_client vẫn dùng thẳng
    injected = FakeLLM()
    worker_injected = JobWorker(
        session_manager=SessionManager(tmp_path / "sessions_inj"),
        cfg=cfg,
        glossaries_dir=tmp_path / "glossaries_inj",
        llm_client=injected,
    )
    c_inj = worker_injected._get_llm_client(cfg, model_override=cfg.llm.model_for("flow2"))
    assert isinstance(c_inj, CachedLLM)
    assert c_inj.model == "model-flow2"
    assert c_inj.inner is injected


def test_context_doc_upload_pptx_txt_413_and_delete_clears_before_run(tmp_path: Path) -> None:
    """Review Focus #5: Upload .pptx/.txt + giới hạn 413 + DELETE /context-doc xóa sạch trước /run."""
    wav_path = _create_sample_wav(tmp_path / "slides_audio.wav", duration_s=2.0)
    pptx_path = _create_sample_pptx(
        tmp_path / "deck.pptx",
        ["SlideSecretTermX99 giới thiệu kiến trúc hệ thống microservices."],
    )
    cfg = load_config()
    cfg.transcript.max_doc_mb = 0.01  # ~10 KB

    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.6, text="Hôm nay học về Docker.")])
    fake_llm = FakeLLM(
        topic_payload={
            "domain_slug": "cntt",
            "domain_label": "CNTT",
            "topic_summary": "Docker",
            "subtopics": ["Docker"],
        }
    )

    sessions_dir = tmp_path / "sessions"
    app = create_app(
        cfg=cfg,
        sessions_dir=sessions_dir,
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )

    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]

        # 1. Upload .txt hợp lệ
        res_txt = client.post(
            f"/api/sessions/{session_id}/context-doc",
            files={"file": ("notes.txt", "Tài liệu Docker Compose.".encode("utf-8"), "text/plain")},
        )
        assert res_txt.status_code == 200
        assert res_txt.json()["filename"] == "notes.txt"
        assert res_txt.json()["char_count"] == len("Tài liệu Docker Compose.")
        mgr = app.state.session_manager
        sess_txt = mgr.get_session(session_id, touch=False)
        assert sess_txt.context_doc_slides == []
        assert sess_txt.context_doc_kind == "txt"

        # 2. Ghi đè bằng .pptx hợp lệ
        with pptx_path.open("rb") as fh:
            res_pptx = client.post(
                f"/api/sessions/{session_id}/context-doc",
                files={
                    "file": (
                        "deck.pptx",
                        fh,
                        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    )
                },
            )
        assert res_pptx.status_code == 200
        assert res_pptx.json()["filename"] == "deck.pptx"
        assert res_pptx.json()["char_count"] > 10
        sess_pptx = mgr.get_session(session_id, touch=False)
        assert sess_pptx.context_doc_kind == "pptx"
        assert len(sess_pptx.context_doc_slides) == 1
        assert "SlideSecretTermX99" in sess_pptx.context_doc_slides[0].ranked_terms

        # 3. Quá dung lượng -> 413
        oversized = ("X" * (20 * 1024)).encode("utf-8")
        res_413 = client.post(
            f"/api/sessions/{session_id}/context-doc",
            files={"file": ("huge.txt", oversized, "text/plain")},
        )
        assert res_413.status_code == 413
        assert "message_vi" in res_413.json() and "hint_vi" in res_413.json()

        # 4. Định dạng không hỗ trợ -> 400
        res_bad = client.post(
            f"/api/sessions/{session_id}/context-doc",
            files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
        )
        assert res_bad.status_code == 400
        assert "message_vi" in res_bad.json()

        # 5. Đổi file âm thanh giữ nguyên context_doc đang có; sau đó DELETE /context-doc xóa sạch
        with wav_path.open("rb") as fh:
            assert (
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("slides_audio.wav", fh, "audio/wav")},
                ).status_code
                == 200
            )
        mgr = app.state.session_manager
        assert mgr.get_session(session_id, touch=False).context_doc_text is not None

        res_del = client.delete(f"/api/sessions/{session_id}/context-doc")
        assert res_del.status_code == 200
        assert res_del.json() == {"deleted": True}
        sess_obj = mgr.get_session(session_id, touch=False)
        assert sess_obj.context_doc_path is None
        assert sess_obj.context_doc_filename is None
        assert sess_obj.context_doc_text is None
        assert sess_obj.context_doc_slides == []
        assert sess_obj.context_doc_kind is None

        # 6. Chặn 409 khi phiên đang chạy
        with mgr.lock:
            sess_obj.state = "running"
        assert client.delete(f"/api/sessions/{session_id}/context-doc").status_code == 409
        with mgr.lock:
            sess_obj.state = "idle"

        # 7. Chạy /run sau khi đã DELETE context-doc: slide cũ không được xuất hiện trong prompt hay bias
        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={
                "title": "Docker cơ bản",
                "description": "Giới thiệu container",
                "speaker": "Minh",
                "company": "Termwise",
            },
        )
        assert res_run.status_code == 202
        assert _poll_until_done(client, session_id)["error"] is None

        for sys_p, usr_p in fake_llm.prompts:
            assert "SlideSecretTermX99" not in sys_p
            assert "SlideSecretTermX99" not in usr_p
        for p_init, p_hot, _ in fake_asr.calls:
            assert "SlideSecretTermX99" not in (p_init or "")
            assert "SlideSecretTermX99" not in (p_hot or "")


def test_result_new_fields_edits_suggestions_and_save_glossary_terms_nfr08(
    tmp_path: Path, caplog
) -> None:
    """Kiểm tra WordDTO.probability, detected_topic, suspicious, glossary_stats, PUT /edits diff, POST /glossaries/{domain}/terms và NFR-08."""
    wav_path = _create_sample_wav(tmp_path / "logistics.wav", duration_s=2.5)
    glossaries_dir = tmp_path / "glossaries"
    glossaries_dir.mkdir(parents=True, exist_ok=True)
    # Có rác wiki cũ trong file để kiểm chứng save_user_corrections tự dọn sạch
    (glossaries_dir / "logistics.json").write_text(
        json.dumps(
            {
                "domain": "logistics",
                "terms": [
                    {"term": "Thomas Malthus", "variants": [], "keep_english": True, "source": "wiki"}
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    secret_transcript = "NOI_DUNG_RIENG_TU_9911"
    fake_asr = FakeASR(
        [
            Segment(
                id=0,
                start=0.0,
                end=2.0,
                text=f"{secret_transcript} cần áp dụng in cô tơm ngay.",
                words=[
                    Word(start=0.0, end=0.5, text=secret_transcript, probability=0.92),
                    Word(start=1.2, end=1.8, text="in cô tơm", probability=0.35),
                ],
            )
        ]
    )
    fake_llm = FakeLLM(
        topic_payload={
            "domain_slug": "logistics",
            "domain_label": "Logistics & Chuỗi cung ứng",
            "topic_summary": "Giao nhận quốc tế",
            "subtopics": ["Incoterms"],
        },
        metadata_terms_payload=[
            {"term": "FOB", "keep_english": True, "vi_equivalent": "giao lên tàu"}
        ],
    )

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=glossaries_dir,
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )

    with caplog.at_level(logging.DEBUG):
        with TestClient(app) as client:
            session_id = client.post("/api/sessions").json()["session_id"]
            with wav_path.open("rb") as fh:
                assert (
                    client.post(
                        f"/api/sessions/{session_id}/file",
                        files={"file": ("logistics.wav", fh, "audio/wav")},
                    ).status_code
                    == 200
                )

            assert (
                client.post(
                    f"/api/sessions/{session_id}/run",
                    json={
                        "title": "Thương mại quốc tế",
                        "description": "Các điều kiện FOB và vận tải biển",
                        "speaker": "Lan Anh",
                        "company": "VNPost",
                    },
                ).status_code
                == 202
            )
            assert _poll_until_done(client, session_id)["error"] is None

            result = client.get(f"/api/sessions/{session_id}/result").json()
            assert result["detected_topic"]["domain_slug"] == "logistics"
            assert result["detected_topic"]["domain_label"] == "Logistics & Chuỗi cung ứng"
            assert result["glossary_stats"]["metadata"] >= 1
            assert any(item["reason"] == "low_asr_prob" for item in result["suspicious"])
            assert result["processed"][0]["words"][1]["probability"] == pytest.approx(0.35)

            # Người dùng sửa "in cô tơm" -> "Incoterms" qua PUT /edits
            edits_resp = client.put(
                f"/api/sessions/{session_id}/edits",
                json={
                    "segments": [
                        {
                            "id": 0,
                            "start": 0.0,
                            "end": 2.0,
                            "text": f"{secret_transcript} cần áp dụng Incoterms ngay.",
                        }
                    ],
                    "paragraphs": [
                        {"start": 0.0, "end": 2.0, "text": f"{secret_transcript} cần áp dụng Incoterms ngay."}
                    ],
                },
            )
            assert edits_resp.status_code == 200
            edits_data = edits_resp.json()
            assert edits_data["suggested_domain"] == "logistics"
            assert len(edits_data["suggested_terms"]) >= 1
            first_sug = edits_data["suggested_terms"][0]
            assert first_sug["original"] == "in cô tơm"
            assert first_sug["replacement"] == "Incoterms"
            assert first_sug["keep_english"] is True
            assert first_sug["occurrences"] == 1

            # Lưu xác nhận vào POST /api/glossaries/{domain}/terms
            save_resp = client.post(
                "/api/glossaries/logistics/terms",
                json={
                    "terms": [
                        {
                            "original": first_sug["original"],
                            "term": first_sug["replacement"],
                            "keep_english": first_sug["keep_english"],
                        }
                    ]
                },
            )
            assert save_resp.status_code == 200
            assert save_resp.json() == {
                "domain": "logistics",
                "saved_count": 1,
                "total_terms": 1,
            }

            saved_terms = load_glossary(glossaries_dir / "logistics.json")
            assert len(saved_terms) == 1
            assert saved_terms[0].term == "Incoterms"
            assert saved_terms[0].source == "user_correction"
            assert "in cô tơm" in saved_terms[0].variants

            # Domain slug không hợp lệ -> 400
            bad_save = client.post(
                "/api/glossaries/..bad/terms",
                json={"terms": [{"term": "Incoterms", "keep_english": True}]},
            )
            assert bad_save.status_code == 400
            assert "message_vi" in bad_save.json()

            # GET /api/domains giờ hiển thị logistics với 1 thuật ngữ sạch
            domains = client.get("/api/domains").json()["domains"]
            assert domains == [{"id": "logistics", "name": "logistics", "term_count": 1}]

    assert secret_transcript not in caplog.text


def test_web_run_without_llm_api_key_completes_without_llm_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Important #1: Web /run với llm_client=None và thiếu LLM_API_KEY hoàn tất êm, 0 llm_fallback."""
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    wav_path = _create_sample_wav(tmp_path / "offline_web.wav", duration_s=2.0)
    fake_asr = FakeASR(
        [
            Segment(
                id=0,
                start=0.0,
                end=1.8,
                text="Hôm nay học về kho vận.",
                words=[Word(start=0.0, end=0.5, text="Hôm", probability=0.95)],
            )
        ]
    )

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=fake_asr,
        llm_client=None,
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert (
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("offline_web.wav", fh, "audio/wav")},
                ).status_code
                == 200
            )
        res_run = client.post(f"/api/sessions/{session_id}/run", json={})
        assert res_run.status_code == 202
        status = _poll_until_done(client, session_id)
        assert status["state"] == "done"
        assert status["error"] is None

        result = client.get(f"/api/sessions/{session_id}/result").json()
        llm_fallback_count = sum(
            1 for item in result["suspicious"] if item["reason"] == "llm_fallback"
        )
        assert llm_fallback_count == 0
        assert any("LLM_API_KEY" in w for w in result["warnings"])
        assert [s["text"] for s in result["processed"]] == ["Hôm nay học về kho vận."]


def test_web_download_filename_and_docx_heading_consistent_before_and_after_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Important #2: Tải .docx/.srt dùng tên tệp gốc (không dùng 'audio') và tiêu đề .docx nhất quán trước/sau /edits."""
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    wav_path = _create_sample_wav(tmp_path / "sample.wav", duration_s=2.0)
    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.8, text="Nội dung bài giảng.")])

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=fake_asr,
        llm_client=None,
    )
    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]
        with wav_path.open("rb") as fh:
            assert (
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("Bai giang Logistics 01.wav", fh, "audio/wav")},
                ).status_code
                == 200
            )
        assert client.post(f"/api/sessions/{session_id}/run", json={}).status_code == 202
        assert _poll_until_done(client, session_id)["error"] is None

        from urllib.parse import unquote

        srt_resp = client.get(f"/api/sessions/{session_id}/files/srt")
        assert srt_resp.status_code == 200
        assert "Bai giang Logistics 01.srt" in unquote(
            srt_resp.headers.get("content-disposition", "")
        )

        docx_before = client.get(f"/api/sessions/{session_id}/files/docx")
        assert docx_before.status_code == 200
        assert "Bai giang Logistics 01.docx" in unquote(
            docx_before.headers.get("content-disposition", "")
        )
        doc_before = Document(io.BytesIO(docx_before.content))
        assert doc_before.paragraphs[0].text == "Bai giang Logistics 01"

        edits_resp = client.put(
            f"/api/sessions/{session_id}/edits",
            json={
                "segments": [{"id": 0, "start": 0.0, "end": 1.8, "text": "Nội dung đã sửa."}],
                "paragraphs": [{"start": 0.0, "end": 1.8, "text": "Nội dung đã sửa."}],
            },
        )
        assert edits_resp.status_code == 200

        docx_after = client.get(f"/api/sessions/{session_id}/files/docx")
        assert docx_after.status_code == 200
        assert "Bai giang Logistics 01.docx" in unquote(
            docx_after.headers.get("content-disposition", "")
        )
        doc_after = Document(io.BytesIO(docx_after.content))
        assert doc_after.paragraphs[0].text == "Bai giang Logistics 01"
        assert "Nội dung đã sửa." in "\n".join(p.text for p in doc_after.paragraphs)


def test_save_glossary_terms_concurrent_requests_no_lost_updates(tmp_path: Path) -> None:
    """Important #4: Nhiều POST /api/glossaries/{domain}/terms đồng thời không làm mất thuật ngữ."""
    from concurrent.futures import ThreadPoolExecutor

    glossaries_dir = tmp_path / "glossaries"
    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=glossaries_dir,
        asr_backend=FakeASR([]),
        llm_client=None,
    )

    with TestClient(app) as client:
        barrier = threading.Barrier(8)

        def _post_term(idx: int) -> int:
            barrier.wait(timeout=5.0)
            resp = client.post(
                "/api/glossaries/logistics/terms",
                json={
                    "terms": [
                        {
                            "original": f"raw_{idx}",
                            "term": f"ConcurrentTerm{idx:02d}",
                            "keep_english": True,
                        }
                    ]
                },
            )
            return resp.status_code

        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = list(pool.map(_post_term, range(8)))

        assert all(code == 200 for code in statuses)
        saved_terms = load_glossary(glossaries_dir / "logistics.json")
        saved_names = {t.term for t in saved_terms}
        assert {f"ConcurrentTerm{i:02d}" for i in range(8)} <= saved_names


def test_web_run_with_pptx_slides_uses_stage1_and_writes_no_chunk_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Task 8: Upload .pptx slides -> Stage 1 nhận outline slide, Pass 2 hotwords loại llm_domain/related_terms, 0 ghi cache chunk."""
    import chunk_glossary

    real_cache_dir = chunk_glossary.DEFAULT_CHUNK_CACHE_DIR
    before_real_cache = (
        sorted(p.name for p in real_cache_dir.rglob("*") if p.is_file())
        if real_cache_dir.exists()
        else []
    )
    isolated_cache_dir = tmp_path / "chunk_cache"
    monkeypatch.setattr(chunk_glossary, "DEFAULT_CHUNK_CACHE_DIR", isolated_cache_dir)

    wav_path = _create_sample_wav(tmp_path / "stage1_web.wav", duration_s=2.5)
    pptx_path = _create_sample_pptx(
        tmp_path / "lecture_slides.pptx",
        [
            "SlideAnchorTermAlpha kiến trúc Kubernetes",
            "SlideAnchorTermBeta triển khai Ingress",
        ],
    )

    fake_asr = FakeASR(
        [
            Segment(
                id=0,
                start=0.0,
                end=2.2,
                text="Hôm nay học về cu bơ nét trong hệ thống.",
                words=[
                    Word(start=0.6, end=0.9, text="cu", probability=0.31),
                    Word(start=0.9, end=1.2, text="bơ", probability=0.33),
                    Word(start=1.2, end=1.5, text="nét", probability=0.34),
                ],
            )
        ]
    )
    fake_llm = FakeLLM(
        metadata_terms_payload=[{"term": "SlideAnchorTermAlpha", "keep_english": True}],
        topic_payload={
            "domain_slug": "cntt",
            "domain_label": "Công nghệ thông tin",
            "topic_summary": "Kubernetes",
            "subtopics": ["Kubernetes"],
        },
        domain_terms_payload=[{"term": "DomainOnlyTermY77", "keep_english": True}],
        chunk_analysis_payload=[
            {
                "chunk_id": 0,
                "chunk_topic": "Giới thiệu Kubernetes",
                "continues_previous": None,
                "subtopics": ["Kubernetes"],
                "slide_refs": [1],
                "resolved_terms": [
                    {
                        "raw_form": "cu bơ nét",
                        "canonical": "Kubernetes",
                        "keep_english": True,
                        "evidence": "cu bơ nét trong hệ thống",
                        "confidence": "high",
                    }
                ],
                "related_terms": ["RelatedOnlyTermZ88"],
            }
        ],
    )

    app = create_app(
        sessions_dir=tmp_path / "sessions",
        glossaries_dir=tmp_path / "glossaries",
        asr_backend=fake_asr,
        llm_client=fake_llm,
    )

    with TestClient(app) as client:
        session_id = client.post("/api/sessions").json()["session_id"]

        with wav_path.open("rb") as fh:
            assert (
                client.post(
                    f"/api/sessions/{session_id}/file",
                    files={"file": ("stage1_web.wav", fh, "audio/wav")},
                ).status_code
                == 200
            )

        with pptx_path.open("rb") as fh:
            res_pptx = client.post(
                f"/api/sessions/{session_id}/context-doc",
                files={
                    "file": (
                        "lecture_slides.pptx",
                        fh,
                        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    )
                },
            )
            assert res_pptx.status_code == 200

        sess = app.state.session_manager.get_session(session_id, touch=False)
        assert len(sess.context_doc_slides) == 2

        res_run = client.post(
            f"/api/sessions/{session_id}/run",
            json={"title": "Hệ thống phân tán", "description": "Slide Kubernetes"},
        )
        assert res_run.status_code == 202
        status = _poll_until_done(client, session_id)
        assert status["state"] == "done"
        assert status["error"] is None

        # 1. Stage 1 (analyze_chunks) được gọi và nhận dàn ý từ session.context_doc_slides
        assert fake_llm.calls_by_kind["chunk_analysis"] == 1
        chunk_prompts = [
            user_prompt
            for sys_prompt, user_prompt in fake_llm.prompts
            if "phân tích bài giảng và chuẩn hóa thuật ngữ" in sys_prompt
        ]
        assert len(chunk_prompts) == 1
        assert "Dàn ý slide/tài liệu:" in chunk_prompts[0]
        assert "SlideAnchorTermAlpha" in chunk_prompts[0]
        assert "SlideAnchorTermBeta" in chunk_prompts[0]

        # 2. Pass 2 hotwords chỉ nhận nguồn có bằng chứng, loại trừ llm_domain và related_terms
        assert len(fake_asr.calls) == 2
        pass2_prompt, pass2_hotwords, _ = fake_asr.calls[1]
        assert pass2_hotwords is not None
        assert "Kubernetes" in pass2_hotwords
        assert "SlideAnchorTermAlpha" in pass2_hotwords
        assert "DomainOnlyTermY77" not in pass2_hotwords
        assert "RelatedOnlyTermZ88" not in pass2_hotwords
        assert pass2_prompt is not None

        # Kiểm tra thống kê kết quả API
        result = client.get(f"/api/sessions/{session_id}/result").json()
        assert result["glossary_stats"]["asr_raw"] == 1
        assert result["glossary_stats"]["llm_domain"] == 1
        assert result["glossary_stats"]["related_terms"] == 1

    # 3. Web mode (NFR-07/NFR-08) không ghi bất kỳ tệp nào vào chunk_analysis cache
    assert not isolated_cache_dir.exists()
    after_real_cache = (
        sorted(p.name for p in real_cache_dir.rglob("*") if p.is_file())
        if real_cache_dir.exists()
        else []
    )
    assert after_real_cache == before_real_cache


