# Implementation Plan: Frontend Task 15b – Termwise 5-Step Wizard

**Goal:** Build the Vietnamese Vite + React + TypeScript + Tailwind CSS v4 frontend in `Frontend/` implementing Task 15b from `Backend/plan/spec.md` and `docs/superpowers/specs/2026-12-12-frontend-task-15b-design.md`, ready to be served from `Frontend/dist` by `Backend/main.py` and plugged into Task 16 (`Review.tsx`).

**Spec:** `docs/superpowers/specs/2026-12-12-frontend-task-15b-design.md`, `Backend/plan/spec.md` (Task 15b), `Backend/plan/rule.md`.

**Architecture & Parallel Wave Plan:**
- **Wave 0 (Task 1 – Foundation):** Scaffold `Frontend/` (Vite, React, TypeScript, Tailwind v4 `@tailwindcss/vite`, `lucide-react`, `@fontsource/lora`, `@fontsource/be-vietnam-pro`, Vitest, Testing Library, `package-lock.json`), semantic CSS tokens (`@theme`), and 1-1 API/Wizard TypeScript types (`src/api/types.ts`).
- **Wave 1 (Parallel – Tasks 2 & 3, disjoint files):**
  - **Task 2:** `src/api/client.ts` (typed API client, XHR upload progress, `ApiClientError`), `src/hooks/useStatusPolling.ts`, `src/test/client.test.ts`.
  - **Task 3:** `src/hooks/useWizardState.ts` (state machine + payload builders), `src/components/{Stepper,PrivacyBanner,ErrorAlert,StageTimeline,EvidenceDiff}.tsx`, `src/test/shared.test.tsx`.
- **Wave 2 (Parallel – Tasks 4, 5 & 6, disjoint files):**
  - **Task 4:** `src/components/StepUpload.tsx`, `src/components/StepTopic.tsx`, `src/test/steps12.test.tsx`.
  - **Task 5:** `src/components/StepCandidates.tsx`, `src/test/StepCandidates.test.tsx`.
  - **Task 6:** `src/components/StepPrepare.tsx`, `src/components/StepConvert.tsx`, `src/test/steps35.test.tsx`.
- **Wave 3 (Task 7 – Integration & Full Verification):**
  - `src/pages/Wizard.tsx`, `src/App.tsx`, `src/test/Wizard.test.tsx`, full `npm test`, `npm run build`, and `Backend/.venv/bin/pytest`.

## Global Constraints

1. **Strict Task 15b scope:** Do NOT modify Backend files (`Backend/*`). State-driven navigation at `/` only (compatible with FastAPI `StaticFiles(..., html=True)`).
2. **Exact Backend API contract (`Backend/routes.py`, `Backend/api_schemas.py`, `Backend/jobs.py`):**
   - Prefix `/api` (Vite proxy `/api` → `http://127.0.0.1:8000`).
   - All errors normalize to `{ message_vi: string, hint_vi: string }`; never expose raw stack traces or untranslated English errors.
   - Normalize user-entered Vietnamese text (`topic`, glossary `domain`) with `.normalize("NFC")`. Never log lecture transcript text to `console`.
3. **Design System (UI/UX Pro Max):**
   - Semantic CSS tokens in `src/index.css` `@theme`: `--color-bg: #FAFAF9`, `--color-surface: #FFFFFF`, `--color-surface-muted: #F5F5F4`, `--color-border: #E7E5E4`, `--color-ink: #1C1917`, `--color-ink-muted: #57534E`, `--color-primary: #4338CA`, `--color-primary-hover: #3730A3`, `--color-primary-soft: #EEF2FF`, `--color-verified: #0F766E`, `--color-verified-soft: #F0FDFA`, `--color-warning: #B45309`, `--color-warning-soft: #FFFBEB`, `--color-danger: #BE123C`, `--color-danger-soft: #FFF1F2`.
   - Fonts bundled offline: `@fontsource/lora` (headings) + `@fontsource/be-vietnam-pro` (body/UI) + `tabular-nums` for metrics/durations/percentages.
   - 100% `lucide-react` SVG icons (no emoji icons), `cursor-pointer`, `touch-action: manipulation`, ≥44×44px primary touch targets, `prefers-reduced-motion: reduce`, WCAG 2.2 AA focus rings & keyboard navigation.
4. **Core Behavioral Rules:**
   - Privacy banner BEFORE upload dropzone.
   - Step 2 Start button disabled until domain selected, new topic/detection configured, or Skip selected.
   - `keep_original` defaults to `true`.
   - `use_transcript` auto-enabled for `new_topic`; defaults OFF for `existing` domain (can be manually toggled ON).
   - Reference doc uploader (`/doc`) disabled when `use_transcript` is OFF with Vietnamese explanation; custom terms (`/terms`) enabled across all 3 cards.
   - Skipping topic and term detection MUST NOT call `/prepare`.
   - Step 4: NO candidate pre-checked (especially `asr_raw`); source-scoped "Chọn tất cả" NEVER selects other sources; `EvidenceDiff` highlights `Trước` → `Sau`, opens 1st example by default for `asr_raw` with `+N ví dụ khác` disclosure; variant chip removal + inline Undo + per-row `keep_english` toggle; sticky footer with `role="status" aria-atomic="true"` and `scroll-pb-32`; 0 approved terms on `new_topic` sends `skip: true`.
   - Step 5: `onComplete` invoked ONLY on explicit button click ("Xem lại & chỉnh sửa chi tiết"), never auto-unmounting the completion summary & 4 download links; "Kết thúc phiên & chuyển tệp mới" asks inline confirmation before `DELETE /api/sessions/{id}`.
5. **TDD & Clean Output:** Write failing tests first (RED), confirm failure, write minimal implementation (GREEN), ensure zero React/Vitest console warnings.

---

### Task 1: Project Scaffold, Tailwind v4 Semantic Tokens, Offline Fonts & Shared Types
- **Files:** `Frontend/package.json`, `Frontend/package-lock.json`, `Frontend/vite.config.ts`, `Frontend/tsconfig.json`, `Frontend/tsconfig.app.json`, `Frontend/tsconfig.node.json`, `Frontend/index.html`, `Frontend/src/index.css`, `Frontend/src/main.tsx`, `Frontend/src/api/types.ts`, `Frontend/src/test/setup.ts`, `Frontend/src/test/scaffold.test.ts`.
- **Goal:** Working Vite + React + TypeScript + Tailwind v4 + Vitest + Testing Library setup with offline fonts, semantic theme tokens, and 1-1 API/Wizard TypeScript interfaces.

### Task 2: API Client (`client.ts`) & Status Polling Hook (`useStatusPolling.ts`)
- **Files:** `Frontend/src/api/client.ts`, `Frontend/src/hooks/useStatusPolling.ts`, `Frontend/src/test/client.test.ts`.
- **Goal:** Complete typed API client matching all `/api/*` endpoints (XHR with `onProgress` + injectable `xhrFactory` for audio upload, `fetch` for JSON/terms/doc, `ApiClientError(message_vi, hint_vi, status)`, NFC normalization) and abort-safe polling hook.

### Task 3: Wizard State Machine (`useWizardState.ts`) & Shared UI Primitives
- **Files:** `Frontend/src/hooks/useWizardState.ts`, `Frontend/src/components/Stepper.tsx`, `Frontend/src/components/PrivacyBanner.tsx`, `Frontend/src/components/ErrorAlert.tsx`, `Frontend/src/components/StageTimeline.tsx`, `Frontend/src/components/EvidenceDiff.tsx`, `Frontend/src/test/shared.test.tsx`.
- **Goal:** Deterministic reducer & pure payload/validation selectors for all 5 steps, plus accessible UI primitives (`Stepper`, `PrivacyBanner`, focusable `ErrorAlert`, `StageTimeline`, `EvidenceDiff`).

### Task 4: Step 1 (`StepUpload.tsx`) & Step 2 (`StepTopic.tsx`)
- **Files:** `Frontend/src/components/StepUpload.tsx`, `Frontend/src/components/StepTopic.tsx`, `Frontend/src/test/steps12.test.tsx`.
- **Goal:** Privacy banner + tactile multi-state audio dropzone with real progress bar, and 3-card topic selector with skeleton domain list, auto/manual transcript toggle, collapsible "Tùy chọn thêm" with active badge, `read_mode`, `/terms`, and gated `/doc`.

### Task 5: Step 4 Candidate Review (`StepCandidates.tsx`)
- **Files:** `Frontend/src/components/StepCandidates.tsx`, `Frontend/src/test/StepCandidates.test.tsx`.
- **Goal:** Full candidate review table/responsive cards with source filter tabs, search, source-scoped "Chọn tất cả", all items unchecked initially, variant chip removal + inline Undo, per-row `keep_english` toggle, `EvidenceDiff` inline diff, sticky bottom bar with atomic live counter, save-glossary option, and 0-approved fallback notice.

### Task 6: Step 3 Prepare (`StepPrepare.tsx`) & Step 5 Convert & Complete (`StepConvert.tsx`)
- **Files:** `Frontend/src/components/StepPrepare.tsx`, `Frontend/src/components/StepConvert.tsx`, `Frontend/src/test/steps35.test.tsx`.
- **Goal:** Polling progress views powered by `StageTimeline`, error recovery with retry/back, and Step 5 completion summary (4 metric tiles, warnings, 2×2 download cards with Vietnamese descriptions, explicit `onComplete` button, inline-confirmed session deletion).

### Task 7: Wizard Page Integration (`Wizard.tsx`, `App.tsx`) & Full E2E Tests (`Wizard.test.tsx`)
- **Files:** `Frontend/src/pages/Wizard.tsx`, `Frontend/src/App.tsx`, `Frontend/src/test/Wizard.test.tsx`.
- **Goal:** Assemble all 5 steps with skip link, minimal header, `Top Stepper`, focus-on-step-change, full integration tests covering every required test case in `spec.md` Task 15b and design doc Section 8, plus `npm test`, `npm run build`, and `Backend/.venv/bin/pytest`.
