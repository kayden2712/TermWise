import { useCallback, useEffect, useRef, useState } from "react";
import type { JSX } from "react";
import { BookOpenText, Trash2 } from "lucide-react";
import { apiClient, toUserError } from "../api/client";
import type {
  ApiClient,
  ErrorResponse,
  WizardCompletePayload,
  WizardStep,
} from "../api/types";
import { StepCandidates } from "../components/StepCandidates";
import { StepConvert } from "../components/StepConvert";
import { StepPrepare } from "../components/StepPrepare";
import { StepTopic } from "../components/StepTopic";
import { StepUpload } from "../components/StepUpload";
import { Stepper } from "../components/Stepper";
import {
  buildApprovedTerms,
  buildPreparePayload,
  buildRunPayload,
  computeNeedsPrepare,
  useWizardState,
} from "../hooks/useWizardState";

export interface WizardProps {
  client?: ApiClient;
  pollIntervalMs?: number;
  onComplete?: (payload: WizardCompletePayload) => void;
}

export function Wizard({
  client = apiClient,
  pollIntervalMs,
  onComplete,
}: WizardProps): JSX.Element {
  const { state, dispatch } = useWizardState();

  const [isSubmittingTopic, setIsSubmittingTopic] = useState(false);
  const [topicSubmitError, setTopicSubmitError] =
    useState<ErrorResponse | null>(null);

  const [isSubmittingCandidates, setIsSubmittingCandidates] = useState(false);
  const [candidatesSubmitError, setCandidatesSubmitError] =
    useState<ErrorResponse | null>(null);

  const [confirmingHeaderEnd, setConfirmingHeaderEnd] = useState(false);
  const [isEndingFromHeader, setIsEndingFromHeader] = useState(false);

  const isMountedRef = useRef(true);
  const mainRef = useRef<HTMLElement>(null);
  const prevStepRef = useRef<WizardStep>(state.step);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (state.sessionId === null) {
      setConfirmingHeaderEnd(false);
      setIsEndingFromHeader(false);
    }
  }, [state.sessionId]);

  useEffect(() => {
    if (prevStepRef.current === state.step) {
      return;
    }
    prevStepRef.current = state.step;

    const mainEl = mainRef.current;
    if (!mainEl) {
      return;
    }
    const heading = mainEl.querySelector<HTMLElement>("h2");
    if (heading) {
      if (!heading.hasAttribute("tabindex")) {
        heading.setAttribute("tabindex", "-1");
      }
      heading.focus();
    } else {
      mainEl.focus();
    }
  }, [state.step]);

  const resetLocalTransientState = useCallback(() => {
    setConfirmingHeaderEnd(false);
    setIsEndingFromHeader(false);
    setTopicSubmitError(null);
    setCandidatesSubmitError(null);
    setIsSubmittingTopic(false);
    setIsSubmittingCandidates(false);
  }, []);

  const handleConfirmHeaderEndSession = useCallback(async () => {
    const activeSessionId = state.sessionId;
    if (!activeSessionId || isEndingFromHeader) {
      return;
    }
    setIsEndingFromHeader(true);
    try {
      await client.deleteSession(activeSessionId);
    } catch {
      // Best-effort cleanup: always reset client state even if session was already removed.
    } finally {
      if (isMountedRef.current) {
        resetLocalTransientState();
        dispatch({ type: "RESET_SESSION" });
      }
    }
  }, [
    client,
    dispatch,
    isEndingFromHeader,
    resetLocalTransientState,
    state.sessionId,
  ]);

  const handleTopicSubmit = useCallback(async () => {
    if (!state.sessionId || isSubmittingTopic) {
      return;
    }
    setTopicSubmitError(null);
    setIsSubmittingTopic(true);

    const needsPrepare = computeNeedsPrepare(state);
    try {
      if (needsPrepare) {
        await client.startPrepare(state.sessionId, buildPreparePayload(state));
        if (isMountedRef.current) {
          dispatch({ type: "SET_USED_PREPARE", value: true });
          dispatch({ type: "SET_STEP", step: 3 });
        }
      } else {
        const runPayload = buildRunPayload({ ...state, candidates: [] });
        await client.startRun(state.sessionId, runPayload);
        if (isMountedRef.current) {
          dispatch({ type: "SET_USED_PREPARE", value: false });
          dispatch({ type: "SET_LAST_RUN_REQUEST", request: runPayload });
          dispatch({ type: "SET_RESULT", result: null });
          dispatch({ type: "SET_STEP", step: 5 });
        }
      }
    } catch (err) {
      if (isMountedRef.current) {
        setTopicSubmitError(toUserError(err));
      }
    } finally {
      if (isMountedRef.current) {
        setIsSubmittingTopic(false);
      }
    }
  }, [client, dispatch, isSubmittingTopic, state]);

  const handleCandidatesSubmit = useCallback(async () => {
    if (!state.sessionId || isSubmittingCandidates) {
      return;
    }
    setCandidatesSubmitError(null);
    setIsSubmittingCandidates(true);

    try {
      const approvedTerms = buildApprovedTerms(state.candidates);
      if (state.saveGlossaryEnabled && approvedTerms.length > 0) {
        await client.saveGlossary(state.sessionId, {
          domain: state.glossaryDomainName.trim().normalize("NFC"),
          approved_terms: approvedTerms,
        });
      }

      const runPayload = buildRunPayload(state);
      await client.startRun(state.sessionId, runPayload);
      if (isMountedRef.current) {
        dispatch({ type: "SET_LAST_RUN_REQUEST", request: runPayload });
        dispatch({ type: "SET_RESULT", result: null });
        dispatch({ type: "SET_STEP", step: 5 });
      }
    } catch (err) {
      if (isMountedRef.current) {
        setCandidatesSubmitError(toUserError(err));
      }
    } finally {
      if (isMountedRef.current) {
        setIsSubmittingCandidates(false);
      }
    }
  }, [client, dispatch, isSubmittingCandidates, state]);

  const handleRetryPrepare = useCallback(async () => {
    if (!state.sessionId) {
      return;
    }
    await client.startPrepare(state.sessionId, buildPreparePayload(state));
  }, [client, state]);

  const handleRetryRun = useCallback(async () => {
    if (!state.sessionId) {
      return;
    }
    const payload = state.lastRunRequest ?? buildRunPayload(state);
    await client.startRun(state.sessionId, payload);
  }, [client, state]);

  const handleSessionEnded = useCallback(() => {
    resetLocalTransientState();
    dispatch({ type: "RESET_SESSION" });
  }, [dispatch, resetLocalTransientState]);

  const skipPrepareSteps =
    state.step >= 3 ? !state.usedPrepare : !computeNeedsPrepare(state);

  const preparePayload = buildPreparePayload(state);
  const contentWidthClass = state.step === 4 ? "max-w-5xl" : "max-w-3xl";

  return (
    <div className="min-h-dvh bg-[var(--color-bg)] text-[var(--color-ink)] flex flex-col font-sans">
      <a
        href="#wizard-main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-lg focus:bg-primary focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-white focus:shadow-md"
      >
        Chuyển đến nội dung chính
      </a>

      <header className="border-b border-[var(--color-border)] bg-[var(--color-surface)]">
        <div className="mx-auto flex w-full max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary-soft text-primary">
              <BookOpenText
                className="h-5 w-5"
                strokeWidth={1.75}
                aria-hidden="true"
              />
            </div>
            <div className="min-w-0">
              <h1 className="font-serif text-xl font-bold tracking-tight text-ink sm:text-2xl">
                Termwise
              </h1>
              <p className="text-xs text-ink-muted sm:text-sm">
                Chuyển đổi bài giảng tiếng Việt chính xác thuật ngữ
              </p>
            </div>
          </div>

          {state.sessionId !== null && (
            <div className="shrink-0">
              {!confirmingHeaderEnd ? (
                <button
                  type="button"
                  onClick={() => setConfirmingHeaderEnd(true)}
                  className="inline-flex min-h-[44px] items-center gap-2 rounded-lg border border-border bg-surface px-3.5 py-2 text-sm font-medium text-ink-muted transition-colors hover:border-danger/40 hover:bg-danger-soft hover:text-danger"
                >
                  <Trash2
                    className="h-4 w-4 shrink-0"
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  <span>Kết thúc phiên</span>
                </button>
              ) : (
                <div
                  role="group"
                  aria-label="Xác nhận xóa phiên hiện tại"
                  className="flex flex-wrap items-center gap-2 rounded-xl border border-danger/30 bg-danger-soft/70 px-3 py-1.5"
                >
                  <button
                    type="button"
                    disabled={isEndingFromHeader}
                    onClick={() => {
                      void handleConfirmHeaderEndSession();
                    }}
                    className="inline-flex min-h-[44px] items-center justify-center rounded-lg bg-danger px-3.5 py-2 text-sm font-semibold text-white transition-colors hover:bg-danger/90 disabled:opacity-60"
                  >
                    {isEndingFromHeader ? "Đang xóa..." : "Xác nhận xóa"}
                  </button>
                  <button
                    type="button"
                    disabled={isEndingFromHeader}
                    onClick={() => setConfirmingHeaderEnd(false)}
                    className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-border bg-surface px-3.5 py-2 text-sm font-medium text-ink transition-colors hover:bg-surface-muted disabled:opacity-60"
                  >
                    Hủy
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </header>

      <div
        className={`mx-auto w-full px-4 pt-6 sm:px-6 ${contentWidthClass}`}
      >
        <Stepper
          currentStep={state.step}
          skipPrepareSteps={skipPrepareSteps}
        />
      </div>

      <main
        id="wizard-main"
        ref={mainRef}
        tabIndex={-1}
        className={`mx-auto w-full flex-1 px-4 py-6 focus:outline-none sm:px-6 sm:py-8 ${contentWidthClass}`}
      >
        {state.step === 1 && (
          <StepUpload
            sessionId={state.sessionId}
            uploadedFile={state.uploadedFile}
            client={client}
            onSessionCreated={(sessionId) =>
              dispatch({ type: "SET_SESSION", sessionId })
            }
            onFileUploaded={(file) =>
              dispatch({ type: "SET_UPLOADED_FILE", file })
            }
            onNext={() => dispatch({ type: "SET_STEP", step: 2 })}
          />
        )}

        {state.step === 2 && state.sessionId !== null && (
          <StepTopic
            sessionId={state.sessionId}
            topicMode={state.topicMode}
            selectedDomain={state.selectedDomain}
            newTopic={state.newTopic}
            useWiki={state.useWiki}
            useTranscript={state.useTranscript}
            keepOriginal={state.keepOriginal}
            readMode={state.readMode}
            userTermsInfo={state.userTermsInfo}
            referenceDocInfo={state.referenceDocInfo}
            isSubmitting={isSubmittingTopic}
            submitError={topicSubmitError}
            client={client}
            onTopicModeChange={(mode) => {
              setTopicSubmitError(null);
              dispatch({ type: "SET_TOPIC_MODE", mode });
            }}
            onSelectedDomainChange={(domain) => {
              setTopicSubmitError(null);
              dispatch({ type: "SET_SELECTED_DOMAIN", domain });
            }}
            onNewTopicChange={(topic) => {
              setTopicSubmitError(null);
              dispatch({ type: "SET_NEW_TOPIC", topic });
            }}
            onUseWikiChange={(value) => {
              setTopicSubmitError(null);
              dispatch({ type: "SET_USE_WIKI", value });
            }}
            onUseTranscriptChange={(value) => {
              setTopicSubmitError(null);
              dispatch({ type: "SET_USE_TRANSCRIPT", value });
            }}
            onKeepOriginalChange={(value) =>
              dispatch({ type: "SET_KEEP_ORIGINAL", value })
            }
            onReadModeChange={(mode) =>
              dispatch({ type: "SET_READ_MODE", mode })
            }
            onUserTermsUploaded={(info) =>
              dispatch({ type: "SET_USER_TERMS_INFO", info })
            }
            onReferenceDocUploaded={(info) =>
              dispatch({ type: "SET_REFERENCE_DOC_INFO", info })
            }
            onBack={() => {
              setTopicSubmitError(null);
              dispatch({ type: "SET_STEP", step: 1 });
            }}
            onSubmit={() => {
              void handleTopicSubmit();
            }}
          />
        )}

        {state.step === 3 && state.sessionId !== null && (
          <StepPrepare
            sessionId={state.sessionId}
            useWiki={preparePayload.use_wiki}
            useTranscript={preparePayload.use_transcript}
            pollIntervalMs={pollIntervalMs}
            client={client}
            onPrepared={(data) => {
              dispatch({
                type: "SET_CANDIDATES",
                candidates: data.candidates,
                warnings: data.warnings,
              });
              dispatch({ type: "SET_STEP", step: 4 });
            }}
            onRetryPrepare={handleRetryPrepare}
            onBack={() => dispatch({ type: "SET_STEP", step: 2 })}
          />
        )}

        {state.step === 4 && state.sessionId !== null && (
          <StepCandidates
            candidates={state.candidates}
            warnings={state.candidateWarnings}
            topicMode={state.topicMode}
            selectedDomain={state.selectedDomain}
            saveGlossaryEnabled={state.saveGlossaryEnabled}
            glossaryDomainName={state.glossaryDomainName}
            isSubmitting={isSubmittingCandidates}
            submitError={candidatesSubmitError}
            onToggleCandidate={(id) =>
              dispatch({ type: "TOGGLE_CANDIDATE", id })
            }
            onSelectBySource={(source, matchingIds) =>
              dispatch({ type: "SELECT_BY_SOURCE", source, matchingIds })
            }
            onDeselectBySource={(source, matchingIds) =>
              dispatch({ type: "DESELECT_BY_SOURCE", source, matchingIds })
            }
            onRemoveVariant={(id, variant) =>
              dispatch({ type: "REMOVE_VARIANT", id, variant })
            }
            onUndoRemoveVariant={(id) =>
              dispatch({ type: "UNDO_REMOVE_VARIANT", id })
            }
            onToggleKeepEnglish={(id) =>
              dispatch({ type: "TOGGLE_CANDIDATE_KEEP_ENGLISH", id })
            }
            onSaveGlossaryEnabledChange={(value) => {
              setCandidatesSubmitError(null);
              dispatch({ type: "SET_SAVE_GLOSSARY_ENABLED", value });
            }}
            onGlossaryDomainNameChange={(name) => {
              setCandidatesSubmitError(null);
              dispatch({ type: "SET_GLOSSARY_DOMAIN_NAME", name });
            }}
            onBack={() => {
              setCandidatesSubmitError(null);
              dispatch({ type: "SET_STEP", step: 2 });
            }}
            onSubmit={() => {
              void handleCandidatesSubmit();
            }}
            onRetry={() => {
              void handleCandidatesSubmit();
            }}
          />
        )}

        {state.step === 5 && state.sessionId !== null && (
          <StepConvert
            sessionId={state.sessionId}
            result={state.result}
            usedPrepare={state.usedPrepare}
            pollIntervalMs={pollIntervalMs}
            client={client}
            onResultLoaded={(result) =>
              dispatch({ type: "SET_RESULT", result })
            }
            onRetryRun={handleRetryRun}
            onBack={() =>
              dispatch({ type: "SET_STEP", step: state.usedPrepare ? 4 : 2 })
            }
            onComplete={onComplete}
            onSessionEnded={handleSessionEnded}
          />
        )}
      </main>
    </div>
  );
}
