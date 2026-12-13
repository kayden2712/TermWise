import { useCallback, useEffect, useRef, useState } from "react";
import { AudioLines, LogOut } from "lucide-react";
import { apiClient, toApiClientError } from "../api/client";
import type { ApiClientError } from "../api/client";
import type {
  ApiClient,
  CandidatesResponse,
  ResultResponse,
  WizardCompletePayload,
} from "../api/types";
import { StepCandidates } from "../components/StepCandidates";
import { StepConvert } from "../components/StepConvert";
import { StepPrepare } from "../components/StepPrepare";
import { Stepper } from "../components/Stepper";
import { StepTopic } from "../components/StepTopic";
import { StepUpload } from "../components/StepUpload";
import {
  buildPreparePayload,
  buildRunPayload,
  computeNeedsPrepare,
  useWizardState,
} from "../hooks/useWizardState";

export interface WizardProps {
  api?: ApiClient;
  pollIntervalMs?: number;
  onComplete?: (payload: WizardCompletePayload) => void;
}

export function Wizard({
  api = apiClient,
  pollIntervalMs = 1000,
  onComplete,
}: WizardProps = {}) {
  const { state, dispatch } = useWizardState();

  const [isSubmittingTopic, setIsSubmittingTopic] = useState(false);
  const [topicSubmitError, setTopicSubmitError] =
    useState<ApiClientError | null>(null);

  const [isSubmittingCandidates, setIsSubmittingCandidates] = useState(false);
  const [candidatesSubmitError, setCandidatesSubmitError] =
    useState<ApiClientError | null>(null);

  const [confirmingHeaderEnd, setConfirmingHeaderEnd] = useState(false);
  const [isEndingSession, setIsEndingSession] = useState(false);
  const [sessionResetKey, setSessionResetKey] = useState(0);

  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const hasMountedRef = useRef(false);
  const mountedRef = useRef(true);
  const resetEpochRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const hasResult = Boolean(state.result);

  useEffect(() => {
    setConfirmingHeaderEnd(false);
    if (!hasMountedRef.current) {
      hasMountedRef.current = true;
      return;
    }
    headingRef.current?.focus();
  }, [state.step, hasResult]);

  const skipPrepareSteps =
    (state.step === 5 && !state.usedPrepare) ||
    (state.step === 2 &&
      state.topicMode !== null &&
      !computeNeedsPrepare(state));

  const isProcessingStep =
    state.step === 3 || (state.step === 5 && state.result === null);

  const mainContainerClass =
    state.step === 4
      ? "max-w-5xl"
      : isProcessingStep
        ? "max-w-[680px]"
        : "max-w-[840px]";

  const handleEndSession = useCallback(async () => {
    if (isEndingSession) {
      return;
    }
    const sid = state.sessionId;
    resetEpochRef.current += 1;
    const nextEpoch = resetEpochRef.current;
    setIsEndingSession(true);
    try {
      if (sid) {
        await api.deleteSession(sid).catch(() => {});
      }
      if (mountedRef.current) {
        setTopicSubmitError(null);
        setCandidatesSubmitError(null);
        setConfirmingHeaderEnd(false);
        setSessionResetKey(nextEpoch);
        dispatch({ type: "RESET_SESSION" });
      }
    } finally {
      if (mountedRef.current) {
        setIsEndingSession(false);
      }
    }
  }, [api, dispatch, isEndingSession, state.sessionId]);

  const handleUploadSessionCreated = useCallback(
    (epoch: number, sessionId: string) => {
      if (epoch !== resetEpochRef.current) {
        return;
      }
      dispatch({ type: "SET_SESSION_ID", sessionId });
    },
    [dispatch]
  );

  const handleUploadSuccess = useCallback(
    (
      epoch: number,
      info: { filename: string; duration: number; sizeBytes: number }
    ) => {
      if (epoch !== resetEpochRef.current) {
        return;
      }
      dispatch({
        type: "UPLOAD_SUCCESS",
        filename: info.filename,
        duration: info.duration,
        sizeBytes: info.sizeBytes,
      });
    },
    [dispatch]
  );

  const handleTopicSubmit = useCallback(async () => {
    if (!state.sessionId || isSubmittingTopic) {
      return;
    }
    const epoch = resetEpochRef.current;
    setTopicSubmitError(null);
    setIsSubmittingTopic(true);

    try {
      if (computeNeedsPrepare(state)) {
        const payload = buildPreparePayload(state);
        await api.startPrepare(state.sessionId, payload);
        if (mountedRef.current && epoch === resetEpochRef.current) {
          dispatch({ type: "START_PREPARE_FLOW" });
        }
      } else {
        const runPayload = buildRunPayload(state, { includeCandidates: false });
        await api.startRun(state.sessionId, runPayload);
        if (mountedRef.current && epoch === resetEpochRef.current) {
          dispatch({
            type: "START_RUN_FLOW",
            runRequest: runPayload,
            usedPrepare: false,
          });
        }
      }
    } catch (err: unknown) {
      if (mountedRef.current && epoch === resetEpochRef.current) {
        setTopicSubmitError(toApiClientError(err));
      }
    } finally {
      if (mountedRef.current) {
        setIsSubmittingTopic(false);
      }
    }
  }, [api, dispatch, isSubmittingTopic, state]);

  const handlePrepared = useCallback(
    (data: CandidatesResponse) => {
      dispatch({
        type: "PREPARE_LOADED",
        candidates: data.candidates,
        warnings: data.warnings,
      });
    },
    [dispatch]
  );

  const handleRetryPrepare = useCallback(async () => {
    if (!state.sessionId) {
      return;
    }
    await api.startPrepare(state.sessionId, buildPreparePayload(state));
  }, [api, state]);

  const handleCandidatesStartConvert = useCallback(async () => {
    if (!state.sessionId || isSubmittingCandidates) {
      return;
    }
    const epoch = resetEpochRef.current;
    setCandidatesSubmitError(null);
    setIsSubmittingCandidates(true);

    try {
      const runPayload = buildRunPayload(state, { includeCandidates: true });
      if (state.saveGlossaryEnabled && runPayload.approved_terms.length > 0) {
        await api.saveGlossary(state.sessionId, {
          domain: state.glossaryDomainName.normalize("NFC").trim(),
          approved_terms: runPayload.approved_terms,
        });
      }

      if (!mountedRef.current || epoch !== resetEpochRef.current) {
        return;
      }

      await api.startRun(state.sessionId, runPayload);
      if (mountedRef.current && epoch === resetEpochRef.current) {
        dispatch({
          type: "START_RUN_FLOW",
          runRequest: runPayload,
          usedPrepare: true,
        });
      }
    } catch (err: unknown) {
      if (mountedRef.current && epoch === resetEpochRef.current) {
        setCandidatesSubmitError(toApiClientError(err));
      }
    } finally {
      if (mountedRef.current) {
        setIsSubmittingCandidates(false);
      }
    }
  }, [api, dispatch, isSubmittingCandidates, state]);

  const handleResultLoaded = useCallback(
    (result: ResultResponse) => {
      dispatch({ type: "SET_RESULT", result });
    },
    [dispatch]
  );

  const handleRetryRun = useCallback(async () => {
    if (!state.sessionId) {
      return;
    }
    const payload =
      state.lastRunRequest ??
      buildRunPayload(state, { includeCandidates: state.usedPrepare });
    await api.startRun(state.sessionId, payload);
  }, [api, state]);

  const handleOpenReview = useCallback(
    (payload: WizardCompletePayload) => {
      onComplete?.({
        ...payload,
        filename: payload.filename ?? state.uploadedFile?.filename,
      });
    },
    [onComplete, state.uploadedFile?.filename]
  );

  const preparePayload = buildPreparePayload(state);

  return (
    <div className="flex min-h-dvh flex-col bg-canvas-bg font-sans text-on-surface">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-lg focus:bg-primary focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-on-primary focus:shadow-md"
      >
        Chuyển đến nội dung chính
      </a>

      {/* Stitch Dark Studio Sticky Header */}
      <header className="sticky top-0 z-20 border-b border-card-border bg-surface">
        <div className="mx-auto flex h-16 w-full max-w-7xl items-center justify-between gap-4 px-4 sm:px-6">
          {/* Brand Logo */}
          <div className="flex shrink-0 items-center gap-2.5">
            <span
              aria-hidden="true"
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary text-on-primary"
            >
              <AudioLines className="h-4.5 w-4.5" />
            </span>
            <p className="font-sans text-lg font-semibold tracking-tight text-on-surface">
              Termwise
            </p>
          </div>

          {/* Inline Horizontal Pill Stepper (desktop lg+) */}
          <div className="hidden min-w-0 flex-1 justify-center lg:flex">
            <Stepper
              currentStep={state.step}
              skipPrepareSteps={skipPrepareSteps}
              locked={isProcessingStep}
              variant="header"
            />
          </div>

          {/* Isolated Secondary Action */}
          <div className="flex shrink-0 items-center gap-2">
            {state.sessionId !== null &&
              (confirmingHeaderEnd ? (
                <div
                  role="group"
                  aria-label="Xác nhận kết thúc phiên"
                  className="flex flex-wrap items-center gap-2 rounded-lg border border-error bg-error-container px-3 py-1.5"
                >
                  <span className="text-xs font-medium text-on-error-container">
                    Xóa phiên này?
                  </span>
                  <button
                    type="button"
                    disabled={isEndingSession}
                    onClick={() => {
                      void handleEndSession();
                    }}
                    className="inline-flex min-h-[34px] items-center justify-center rounded-md bg-error px-3 py-1 text-xs font-semibold text-on-primary transition-colors hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    {isEndingSession ? "Đang kết thúc..." : "Xác nhận kết thúc"}
                  </button>
                  <button
                    type="button"
                    disabled={isEndingSession}
                    onClick={() => setConfirmingHeaderEnd(false)}
                    className="inline-flex min-h-[34px] items-center justify-center rounded-md border border-card-border bg-card-surface px-3 py-1 text-xs font-medium text-on-surface transition-colors hover:bg-surface-elevated disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    Hủy
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setConfirmingHeaderEnd(true)}
                  className="inline-flex min-h-[40px] items-center gap-2 rounded-lg border border-card-border bg-card-surface px-3.5 py-2 text-xs font-medium text-on-surface transition-colors hover:border-outline hover:bg-surface-elevated sm:text-sm"
                >
                  <LogOut className="h-4 w-4 shrink-0 text-on-surface-variant" aria-hidden="true" />
                  <span>Kết thúc phiên</span>
                </button>
              ))}
          </div>
        </div>
      </header>

      {/* Mobile / Tablet Stepper below header (< lg) */}
      <div className={`mx-auto w-full px-4 pt-4 sm:px-6 lg:hidden ${mainContainerClass}`}>
        <Stepper
          currentStep={state.step}
          skipPrepareSteps={skipPrepareSteps}
          locked={isProcessingStep}
          variant="standalone"
        />
      </div>

      {/* Main Content */}
      <main
        id="main-content"
        className={`mx-auto flex w-full flex-1 flex-col px-4 py-6 pb-12 sm:px-6 sm:py-8 ${mainContainerClass}`}
      >
        {state.step === 1 && (
          <StepUpload
            key={sessionResetKey}
            api={api}
            sessionId={state.sessionId}
            uploadedFile={state.uploadedFile}
            onSessionCreated={(sessionId) =>
              handleUploadSessionCreated(sessionResetKey, sessionId)
            }
            onUploaded={(info) => handleUploadSuccess(sessionResetKey, info)}
            onNext={() => dispatch({ type: "GO_TO_STEP", step: 2 })}
            headingRef={headingRef}
          />
        )}

        {state.step === 2 && state.sessionId && (
          <StepTopic
            api={api}
            sessionId={state.sessionId}
            state={state}
            dispatch={dispatch}
            onBack={() => {
              setTopicSubmitError(null);
              dispatch({ type: "GO_TO_STEP", step: 1 });
            }}
            onSubmit={handleTopicSubmit}
            isSubmitting={isSubmittingTopic}
            submitError={topicSubmitError}
            headingRef={headingRef}
          />
        )}

        {state.step === 3 && state.sessionId && (
          <StepPrepare
            api={api}
            sessionId={state.sessionId}
            useWiki={preparePayload.use_wiki}
            useTranscript={preparePayload.use_transcript}
            filename={state.uploadedFile?.filename}
            duration={state.uploadedFile?.duration}
            pollIntervalMs={pollIntervalMs}
            onPrepared={handlePrepared}
            onRetryPrepare={handleRetryPrepare}
            onBack={() => {
              setTopicSubmitError(null);
              dispatch({ type: "GO_TO_STEP", step: 2 });
            }}
            headingRef={headingRef}
          />
        )}

        {state.step === 4 && state.sessionId && (
          <StepCandidates
            state={state}
            dispatch={dispatch}
            onBack={() => {
              setCandidatesSubmitError(null);
              setTopicSubmitError(null);
              dispatch({ type: "GO_TO_STEP", step: 2 });
            }}
            onStartConvert={handleCandidatesStartConvert}
            isSubmitting={isSubmittingCandidates}
            submitError={candidatesSubmitError}
            headingRef={headingRef}
          />
        )}

        {state.step === 5 && state.sessionId && (
          <StepConvert
            api={api}
            sessionId={state.sessionId}
            result={state.result}
            usedPrepare={state.usedPrepare}
            filename={state.uploadedFile?.filename}
            duration={state.uploadedFile?.duration}
            pollIntervalMs={pollIntervalMs}
            onResultLoaded={handleResultLoaded}
            onRetryRun={handleRetryRun}
            onBack={() => {
              setCandidatesSubmitError(null);
              setTopicSubmitError(null);
              dispatch({
                type: "GO_TO_STEP",
                step: state.usedPrepare ? 4 : 2,
              });
            }}
            onComplete={onComplete ? handleOpenReview : undefined}
            onEndSession={handleEndSession}
            headingRef={headingRef}
          />
        )}
      </main>
    </div>
  );
}
