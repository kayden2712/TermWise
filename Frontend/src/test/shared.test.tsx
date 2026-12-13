import { describe, it, expect, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  initialWizardState,
  wizardReducer,
  toEditableCandidates,
  computeNeedsPrepare,
  canProceedFromTopic,
  buildPreparePayload,
  buildApprovedTerms,
  buildRunPayload,
} from "../hooks/useWizardState";
import { EvidenceDiff } from "../components/EvidenceDiff";
import { ErrorAlert } from "../components/ErrorAlert";
import { Stepper } from "../components/Stepper";
import { PrivacyBanner } from "../components/PrivacyBanner";
import { StageTimeline } from "../components/StageTimeline";
import type { CandidateDTO, VariantEvidenceDTO } from "../api/types";

function makeCandidate(
  term: string,
  source: CandidateDTO["term"]["source"],
  variants: string[],
  keepEnglish = true
): CandidateDTO {
  return {
    term: {
      term,
      variants,
      keep_english: keepEnglish,
      vi_equivalent: null,
      source,
      source_title: null,
      source_page: null,
      retrieved_at: null,
      score: 0.9,
    },
    evidence: [],
    status: "pending",
    flags: [],
  };
}

describe("useWizardState helpers and wizardReducer", () => {
  it("SET_TOPIC_MODE('new_topic') auto-enables useTranscript and useWiki", () => {
    const next = wizardReducer(initialWizardState, {
      type: "SET_TOPIC_MODE",
      mode: "new_topic",
    });
    expect(next.topicMode).toBe("new_topic");
    expect(next.useTranscript).toBe(true);
    expect(next.useWiki).toBe(true);
  });

  it("SET_TOPIC_MODE('existing') defaults useTranscript and useWiki to false", () => {
    const fromNewTopic = wizardReducer(initialWizardState, {
      type: "SET_TOPIC_MODE",
      mode: "new_topic",
    });
    const next = wizardReducer(fromNewTopic, {
      type: "SET_TOPIC_MODE",
      mode: "existing",
    });
    expect(next.topicMode).toBe("existing");
    expect(next.useTranscript).toBe(false);
    expect(next.useWiki).toBe(false);
  });

  it("toEditableCandidates leaves ALL candidates unchecked regardless of source", () => {
    const raw: CandidateDTO[] = [
      makeCandidate("Transformer", "wiki", ["chan phom mo"]),
      makeCandidate("Backpropagation", "asr_raw", ["bach pro"]),
      makeCandidate("Gradient Descent", "doc", ["gra di en"]),
    ];
    const editable = toEditableCandidates(raw);

    expect(editable).toHaveLength(3);
    expect(editable.map((c) => c.id)).toEqual(["cand-0", "cand-1", "cand-2"]);
    expect(editable.every((c) => c.selected === false)).toBe(true);
    expect(editable[0].variants).toEqual(["chan phom mo"]);
    expect(editable[0].removedVariants).toEqual([]);
    expect(editable[0].keepEnglish).toBe(true);
  });

  it("SELECT_BY_SOURCE('wiki', true) only selects wiki candidates, never asr_raw or doc", () => {
    const candidates = [
      makeCandidate("Kubernetes", "wiki", ["cu be net"]),
      makeCandidate("Docker", "asr_raw", ["doc co"]),
      makeCandidate("Helm", "doc", ["hem"]),
    ];
    let state = wizardReducer(initialWizardState, {
      type: "PREPARE_LOADED",
      candidates,
      warnings: [],
    });
    expect(state.step).toBe(4);
    expect(state.candidates.every((c) => !c.selected)).toBe(true);

    state = wizardReducer(state, {
      type: "SELECT_BY_SOURCE",
      source: "wiki",
      selected: true,
    });

    expect(state.candidates[0].selected).toBe(true);
    expect(state.candidates[1].selected).toBe(false);
    expect(state.candidates[2].selected).toBe(false);
  });

  it("REMOVE_VARIANT and UNDO_REMOVED_VARIANTS update and restore variants cleanly", () => {
    const candidates = [
      makeCandidate("PostgreSQL", "wiki", ["pot gre", "post gres", "pót gre"]),
    ];
    let state = wizardReducer(initialWizardState, {
      type: "PREPARE_LOADED",
      candidates,
      warnings: [],
    });

    state = wizardReducer(state, {
      type: "REMOVE_VARIANT",
      id: "cand-0",
      variant: "post gres",
    });
    expect(state.candidates[0].variants).toEqual(["pot gre", "pót gre"]);
    expect(state.candidates[0].removedVariants).toEqual(["post gres"]);

    state = wizardReducer(state, {
      type: "UNDO_REMOVED_VARIANTS",
      id: "cand-0",
    });
    expect(state.candidates[0].variants).toEqual([
      "pot gre",
      "pót gre",
      "post gres",
    ]);
    expect(state.candidates[0].removedVariants).toEqual([]);
  });

  it("buildRunPayload sends skip: true when new_topic has 0 approved terms", () => {
    const candidates = toEditableCandidates([
      makeCandidate("Attention", "wiki", ["a ten san"]),
    ]);
    const payload = buildRunPayload({
      topicMode: "new_topic",
      selectedDomain: null,
      keepOriginal: true,
      readMode: "smooth",
      candidates,
    });

    expect(payload).toEqual({
      domain: null,
      skip: true,
      keep_original: true,
      approved_terms: [],
      read_mode: "smooth",
    });
  });

  it("buildRunPayload keeps domain and approved_terms on existing topicMode", () => {
    const candidates = toEditableCandidates([
      makeCandidate("Microservices", "wiki", ["mai cro so vit"], true),
      makeCandidate("Monolith", "asr_raw", ["mo no lit"], false),
    ]);
    candidates[0].selected = true;
    candidates[0].keepEnglish = false;

    const payload = buildRunPayload({
      topicMode: "existing",
      selectedDomain: "cntt",
      keepOriginal: false,
      readMode: "verbatim",
      candidates,
    });

    expect(payload.domain).toBe("cntt");
    expect(payload.skip).toBe(false);
    expect(payload.keep_original).toBe(false);
    expect(payload.read_mode).toBe("verbatim");
    expect(payload.approved_terms).toHaveLength(1);
    expect(payload.approved_terms[0].term).toBe("Microservices");
    expect(payload.approved_terms[0].keep_english).toBe(false);
    expect(buildApprovedTerms(candidates)).toEqual(payload.approved_terms);
  });

  it("computeNeedsPrepare, canProceedFromTopic, and buildPreparePayload enforce topic rules", () => {
    expect(
      computeNeedsPrepare({
        topicMode: "new_topic",
        newTopic: "   ",
        useWiki: true,
        useTranscript: false,
      })
    ).toBe(false);
    expect(
      computeNeedsPrepare({
        topicMode: "new_topic",
        newTopic: "Học máy",
        useWiki: true,
        useTranscript: false,
      })
    ).toBe(true);
    expect(
      computeNeedsPrepare({
        topicMode: "existing",
        newTopic: "",
        useWiki: false,
        useTranscript: false,
      })
    ).toBe(false);
    expect(
      computeNeedsPrepare({
        topicMode: "existing",
        newTopic: "",
        useWiki: false,
        useTranscript: true,
      })
    ).toBe(true);

    expect(
      canProceedFromTopic({
        topicMode: "skip",
        selectedDomain: null,
        newTopic: "",
        useWiki: false,
        useTranscript: false,
      })
    ).toBe(true);
    expect(
      canProceedFromTopic({
        topicMode: "existing",
        selectedDomain: "cntt",
        newTopic: "",
        useWiki: false,
        useTranscript: false,
      })
    ).toBe(true);
    expect(
      canProceedFromTopic({
        topicMode: "existing",
        selectedDomain: null,
        newTopic: "",
        useWiki: false,
        useTranscript: false,
      })
    ).toBe(false);

    expect(
      buildPreparePayload({
        topicMode: "new_topic",
        selectedDomain: null,
        newTopic: "  Toán rời rạc  ",
        useWiki: true,
        useTranscript: true,
      })
    ).toEqual({
      topic: "Toán rời rạc",
      use_wiki: true,
      use_transcript: true,
    });
  });

  it("UPLOAD_SUCCESS resets downstream fields and RESET_SESSION restores initial state", () => {
    let state = wizardReducer(initialWizardState, {
      type: "PREPARE_LOADED",
      candidates: [makeCandidate("Redis", "wiki", ["re dit"])],
      warnings: ["Cảnh báo mẫu"],
    });
    state = wizardReducer(state, {
      type: "UPLOAD_SUCCESS",
      sessionId: "sess-1",
      filename: "bai-giang.mp3",
      duration: 120,
      sizeBytes: 1024,
    });

    expect(state.uploadedFile?.filename).toBe("bai-giang.mp3");
    expect(state.candidates).toEqual([]);
    expect(state.candidateWarnings).toEqual([]);
    expect(state.result).toBeNull();
    expect(state.usedPrepare).toBe(false);

    const reset = wizardReducer(state, { type: "RESET_SESSION" });
    expect(reset).toEqual(initialWizardState);
  });

  it("PREPARE_LOADED pre-fills glossaryDomainName and candidate toggles work cleanly", () => {
    let state = wizardReducer(initialWizardState, {
      type: "SET_NEW_TOPIC",
      value: "Học sâu",
    });
    state = wizardReducer(state, { type: "START_PREPARE_FLOW" });
    expect(state.step).toBe(3);
    expect(state.usedPrepare).toBe(true);

    state = wizardReducer(state, {
      type: "PREPARE_LOADED",
      candidates: [makeCandidate("C++", "wiki", ["xi cong cong"], true)],
      warnings: ["Cảnh báo 1"],
    });
    expect(state.step).toBe(4);
    expect(state.glossaryDomainName).toBe("Học sâu");
    expect(state.candidateWarnings).toEqual(["Cảnh báo 1"]);

    state = wizardReducer(state, { type: "TOGGLE_CANDIDATE", id: "cand-0" });
    state = wizardReducer(state, {
      type: "TOGGLE_CANDIDATE_KEEP_ENGLISH",
      id: "cand-0",
    });
    expect(state.candidates[0].selected).toBe(true);
    expect(state.candidates[0].keepEnglish).toBe(false);
  });

  it("START_PREPARE_FLOW resets glossaryDomainName and saveGlossaryEnabled so re-running Prepare pre-fills the new topic", () => {
    let state = wizardReducer(initialWizardState, {
      type: "SET_TOPIC_MODE",
      mode: "new_topic",
    });
    state = wizardReducer(state, {
      type: "SET_NEW_TOPIC",
      value: "Kinh tế",
    });
    state = wizardReducer(state, { type: "START_PREPARE_FLOW" });
    state = wizardReducer(state, {
      type: "PREPARE_LOADED",
      candidates: [makeCandidate("GDP", "wiki", ["gi đi pi"])],
      warnings: [],
    });
    state = wizardReducer(state, {
      type: "SET_SAVE_GLOSSARY_ENABLED",
      value: true,
    });

    expect(state.glossaryDomainName).toBe("Kinh tế");
    expect(state.saveGlossaryEnabled).toBe(true);

    state = wizardReducer(state, {
      type: "SET_NEW_TOPIC",
      value: "Y sinh",
    });
    state = wizardReducer(state, { type: "START_PREPARE_FLOW" });
    state = wizardReducer(state, {
      type: "PREPARE_LOADED",
      candidates: [makeCandidate("mRNA", "wiki", ["em rờ en ây"])],
      warnings: [],
    });

    expect(state.glossaryDomainName).toBe("Y sinh");
    expect(state.saveGlossaryEnabled).toBe(false);
  });

  it("buildRunPayload omits approved_terms when usedPrepare is false or includeCandidates is false", () => {
    const candidates = toEditableCandidates([
      makeCandidate("GDP", "wiki", ["gi đi pi"]),
    ]);
    candidates[0].selected = true;

    const payloadFromUsedPrepare = buildRunPayload({
      topicMode: "existing",
      selectedDomain: "cntt",
      keepOriginal: true,
      readMode: "smooth",
      candidates,
      usedPrepare: false,
    });
    expect(payloadFromUsedPrepare.approved_terms).toEqual([]);

    const payloadExplicitOption = buildRunPayload(
      {
        topicMode: "existing",
        selectedDomain: "cntt",
        keepOriginal: true,
        readMode: "smooth",
        candidates,
        usedPrepare: true,
      },
      { includeCandidates: false }
    );
    expect(payloadExplicitOption.approved_terms).toEqual([]);
  });
});

describe("EvidenceDiff", () => {
  const sampleEvidence: VariantEvidenceDTO[] = [
    {
      variant: "chan phom mo",
      segment_id: 1,
      sentence: "Mô hình chan phom mo hoạt động dựa trên cơ chế chú ý.",
      replaced: "Mô hình Transformer hoạt động dựa trên cơ chế chú ý.",
      match_count: 3,
    },
    {
      variant: "chan phom",
      segment_id: 4,
      sentence: "Kiến trúc chan phom thay thế RNN trong nhiều bài toán.",
      replaced: "Kiến trúc Transformer thay thế RNN trong nhiều bài toán.",
      match_count: 2,
    },
  ];

  it("renders first example with highlighted marks and match_count when defaultOpen=true, and expands remaining examples on click", async () => {
    const user = userEvent.setup();
    render(
      <EvidenceDiff
        evidence={sampleEvidence}
        canonicalTerm="Transformer"
        defaultOpen={true}
      />
    );

    expect(screen.getByText("Trước")).toBeInTheDocument();
    expect(screen.getByText("Sau")).toBeInTheDocument();
    expect(screen.getByText(/Khớp 3 đoạn/)).toBeInTheDocument();

    const beforeMark = screen.getByText("chan phom mo");
    expect(beforeMark.tagName).toBe("MARK");

    const afterMark = screen.getByText("Transformer");
    expect(afterMark.tagName).toBe("MARK");

    expect(screen.queryByText(/Kiến trúc/)).not.toBeInTheDocument();

    const expandButton = screen.getByRole("button", {
      name: /\+1 ví dụ khác/i,
    });
    expect(expandButton).toHaveAttribute("aria-expanded", "false");

    await user.click(expandButton);

    expect(expandButton).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(/Khớp 2 đoạn/)).toBeInTheDocument();
    expect(screen.getByText("chan phom").tagName).toBe("MARK");
  });

  it("starts collapsed when defaultOpen=false and opens on toggle", async () => {
    const user = userEvent.setup();
    render(
      <EvidenceDiff
        evidence={sampleEvidence}
        canonicalTerm="Transformer"
        defaultOpen={false}
      />
    );

    expect(screen.queryByText("chan phom mo")).not.toBeInTheDocument();
    const openBtn = screen.getByRole("button", { name: /Xem 2 ví dụ/i });
    expect(openBtn).toHaveAttribute("aria-expanded", "false");

    await user.click(openBtn);
    expect(screen.getByText("chan phom mo")).toBeInTheDocument();
    expect(screen.getByText("chan phom")).toBeInTheDocument();
  });

  it("handles regex special characters safely without HTML injection", () => {
    render(
      <EvidenceDiff
        evidence={[
          {
            variant: "c++ (goc)",
            segment_id: 2,
            sentence: "Ngôn ngữ C++ (GOC) rất mạnh về hiệu năng.",
            replaced: "Ngôn ngữ C++ rất mạnh về hiệu năng.",
            match_count: 1,
          },
        ]}
        canonicalTerm="C++"
        defaultOpen={true}
      />
    );

    expect(screen.getByText("C++ (GOC)").tagName).toBe("MARK");
    expect(screen.getByText("C++").tagName).toBe("MARK");
  });
});

describe("ErrorAlert", () => {
  it("displays message_vi and hint_vi, focuses alert when autoFocus=true, and invokes onRetry", async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();

    render(
      <ErrorAlert
        message_vi="Không thể tải tệp âm thanh lên máy chủ."
        hint_vi="Kiểm tra lại định dạng tệp hoặc dung lượng tối đa."
        onRetry={onRetry}
        retryLabel="Thử tải lại"
        autoFocus={true}
      />
    );

    const alertEl = screen.getByRole("alert");
    expect(alertEl).toHaveFocus();
    expect(screen.getByText("Nguyên nhân")).toBeInTheDocument();
    expect(screen.getByText("Hướng xử lý")).toBeInTheDocument();
    expect(
      screen.getByText("Không thể tải tệp âm thanh lên máy chủ.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Kiểm tra lại định dạng tệp hoặc dung lượng tối đa.")
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Thử tải lại/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});

describe("Stepper", () => {
  it("marks steps 3 and 4 as Bỏ qua when skipPrepareSteps=true and marks currentStep with aria-current='step'", () => {
    render(<Stepper currentStep={5} skipPrepareSteps={true} />);

    const nav = screen.getByRole("navigation", {
      name: "Tiến trình các bước",
    });
    expect(nav).toBeInTheDocument();

    const skippedBadges = screen.getAllByText("Bỏ qua");
    expect(skippedBadges).toHaveLength(2);

    const currentItem = nav.querySelector('[aria-current="step"]');
    expect(currentItem).not.toBeNull();
    expect(currentItem).toHaveTextContent("Chuyển đổi");

    const completedSrLabels = within(nav).getAllByText("(Đã hoàn thành)");
    expect(completedSrLabels).toHaveLength(2);
  });

  it("supports locked state and header variant without breaking navigation semantics", () => {
    render(
      <Stepper
        currentStep={3}
        skipPrepareSteps={false}
        locked={true}
        variant="header"
      />
    );

    const nav = screen.getByRole("navigation", {
      name: "Tiến trình các bước",
    });
    expect(nav.querySelector('[aria-current="step"]')).toHaveTextContent(
      "Chuẩn bị"
    );
    expect(
      nav.querySelectorAll('[title="Đã khóa trong khi đang xử lý"]')
    ).toHaveLength(2);
    expect(nav.querySelectorAll('[title="Chưa mở khóa"]')).toHaveLength(2);
  });
});

describe("PrivacyBanner", () => {
  it("explicitly mentions nội dung bản ghi, tài liệu tham khảo, and dịch vụ LLM", () => {
    render(<PrivacyBanner />);

    const text = document.body.textContent ?? "";
    expect(text).toMatch(/nội dung bản ghi/i);
    expect(text).toMatch(/tài liệu tham khảo/i);
    expect(text).toMatch(/dịch vụ LLM/i);
    expect(screen.getByText(/Xem chi tiết quyền riêng tư/i)).toBeInTheDocument();
  });
});

describe("StageTimeline", () => {
  it("renders progressbar attributes, live status region, and milestones", () => {
    render(
      <StageTimeline
        title="Đang xử lý bài giảng"
        stage="Nhận dạng giọng nói"
        progress={42}
        milestones={[
          "Chuẩn bị âm thanh",
          "Nhận dạng giọng nói",
          "Hiệu đính thuật ngữ",
        ]}
        fileMeta={{ filename: "bai-giang.mp4", duration: 4460 }}
      />
    );

    const progressbar = screen.getByRole("progressbar");
    expect(progressbar).toHaveAttribute("aria-valuenow", "42");
    expect(progressbar).toHaveAttribute("aria-valuemin", "0");
    expect(progressbar).toHaveAttribute("aria-valuemax", "100");
    expect(screen.getByRole("status")).toHaveTextContent(
      "Giai đoạn hiện tại: Nhận dạng giọng nói"
    );
    expect(screen.getByText("42%")).toBeInTheDocument();
    expect(screen.getByText(/bai-giang\.mp4/)).toBeInTheDocument();
    expect(screen.getByText("01:14:20")).toBeInTheDocument();
  });
});
