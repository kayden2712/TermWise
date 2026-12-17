import { describe, it, expect, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  initialWizardState,
  wizardReducer,
  buildRunPayload,
} from "../hooks/useWizardState";
import { ErrorAlert } from "../components/ErrorAlert";
import { Stepper } from "../components/Stepper";
import { PrivacyBanner } from "../components/PrivacyBanner";
import { StageTimeline } from "../components/StageTimeline";

describe("useWizardState helpers and wizardReducer", () => {
  it("buildRunPayload sends null topic when empty/whitespace and NFC-normalized topic when provided", () => {
    expect(
      buildRunPayload({
        topic: "   ",
        keepOriginal: true,
        readMode: "smooth",
      })
    ).toEqual({
      topic: null,
      title: null,
      description: null,
      speaker: null,
      company: null,
      keep_original: true,
      read_mode: "smooth",
    });

    const nfd = "  Kinh tế lượng  ".normalize("NFD");
    expect(
      buildRunPayload({
        topic: nfd,
        keepOriginal: false,
        readMode: "verbatim",
      })
    ).toEqual({
      topic: "Kinh tế lượng".normalize("NFC"),
      title: null,
      description: null,
      speaker: null,
      company: null,
      keep_original: false,
      read_mode: "verbatim",
    });
  });

  it("SET_TOPIC, START_RUN_FLOW, UPLOAD_SUCCESS, and RESET_SESSION update state cleanly", () => {
    let state = wizardReducer(initialWizardState, {
      type: "SET_TOPIC",
      value: "Học sâu",
    });
    expect(state.topic).toBe("Học sâu");

    const runReq = buildRunPayload(state);
    state = wizardReducer(state, {
      type: "START_RUN_FLOW",
      runRequest: runReq,
    });
    expect(state.step).toBe(3);
    expect(state.lastRunRequest).toEqual(runReq);
    expect(state.result).toBeNull();

    state = wizardReducer(state, {
      type: "UPLOAD_SUCCESS",
      sessionId: "sess-1",
      filename: "bai-giang.mp3",
      duration: 120,
      sizeBytes: 1024,
    });
    expect(state.uploadedFile?.filename).toBe("bai-giang.mp3");
    expect(state.lastRunRequest).toBeNull();
    expect(state.result).toBeNull();

    const reset = wizardReducer(state, { type: "RESET_SESSION" });
    expect(reset).toEqual(initialWizardState);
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
  it("renders 3 steps and marks currentStep with aria-current='step'", () => {
    render(<Stepper currentStep={3} />);

    const nav = screen.getByRole("navigation", {
      name: "Tiến trình các bước",
    });
    expect(nav).toBeInTheDocument();

    const currentItem = nav.querySelector('[aria-current="step"]');
    expect(currentItem).not.toBeNull();
    expect(currentItem).toHaveTextContent("Chuyển đổi");

    const completedSrLabels = within(nav).getAllByText("(Đã hoàn thành)");
    expect(completedSrLabels).toHaveLength(2);
    expect(screen.getByText("Bước 3/3")).toBeInTheDocument();
  });

  it("supports locked state and header variant without breaking navigation semantics", () => {
    render(<Stepper currentStep={3} locked={true} variant="header" />);

    const nav = screen.getByRole("navigation", {
      name: "Tiến trình các bước",
    });
    expect(nav.querySelector('[aria-current="step"]')).toHaveTextContent(
      "Chuyển đổi"
    );
    expect(
      nav.querySelectorAll('[title="Đã khóa trong khi đang xử lý"]')
    ).toHaveLength(2);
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
