# Thiết kế Frontend Task 15b – Luồng Wizard 5 bước (Tải tệp → Chuyển đổi)

**Ngày:** 2026-12-12  
**Phạm vi:** Task 15b trong `Backend/plan/spec.md` (FR-05, FR-38, FR-42–44, FR-54, FR-59, NFR-10)  
**Trạng thái:** Đang chờ duyệt thiết kế (trước khi lập implementation plan)

---

## 1. Mục tiêu và lý do (Intent & Why)

Xây dựng giao diện web tiếng Việt trên `Frontend/` (Vite + React + TypeScript + Tailwind CSS) để giảng viên, sinh viên và người dùng không rành kỹ thuật (Mốc 3) có thể tải lên bản ghi bài giảng, cấu hình hoặc dựng gói thuật ngữ cho lĩnh vực mới, duyệt ứng viên dựa trên bằng chứng thực tế trong bản thô, rồi chạy chuyển đổi toàn luồng trên máy cục bộ (`127.0.0.1`) thông qua API FastAPI đã hoàn tất ở Task 15a.

Thiết kế này giữ ranh giới sạch giữa **Task 15b** (Wizard 5 bước từ tải tệp đến khi chuyển đổi hoàn tất) và **Task 16** (màn hình `Review.tsx` để phát âm thanh, đối chiếu 2 cột, sửa trực tiếp và tải xuống sau sửa).

---

## 2. Mục tiêu, Phi mục tiêu và Phản mục tiêu

### Mục tiêu (Goals)
- Luồng Wizard 5 bước rõ ràng có thanh chỉ bước (`Stepper`): **1. Tải tệp → 2. Chủ đề → 3. Chuẩn bị → 4. Duyệt thuật ngữ → 5. Chuyển đổi**.
- Tự động rút gọn (bỏ qua Bước 3 và Bước 4, không gọi `/prepare`) khi người dùng chọn bỏ qua hoặc chọn lĩnh vực có sẵn mà không bật phát hiện thuật ngữ / Wikipedia.
- Hiển thị thông báo quyền riêng tư rõ ràng **trước ô tải tệp** (nêu rõ nội dung bản ghi và tài liệu tham khảo sẽ được gửi tới dịch vụ LLM ở bước chuẩn bị khi bật phát hiện thuật ngữ).
- Cho phép tải tệp âm thanh/video (kéo-thả hoặc bấm chọn) với **thanh tiến độ tải thực tế (0–100%)**.
- Đảm bảo an toàn thuật ngữ ở Bước 4: không có ứng viên nào tự tick sẵn (đặc biệt `asr_raw`), hiển thị đầy đủ câu gốc (`sentence`), câu sau khi thay (`replaced`), số đoạn khớp (`match_count`) và cờ cảnh báo (`flags`), lọc và "Chọn tất cả" theo nguồn mà không kéo theo nguồn khác.
- Sau khi Bước 5 hoàn tất: hiện tóm tắt kết quả ngắn, cảnh báo (nếu có), nút tải nhanh 4 định dạng (`.srt`, `.vtt`, `.txt`, `.docx`), nút bắt đầu phiên mới / kết thúc phiên (`DELETE`), đồng thời cung cấp callback `onComplete` sẵn sàng cắm `Review.tsx` ở Task 16.
- Mọi thông báo lỗi từ API hiển thị rõ `message_vi` và `hint_vi`, không lộ stack trace, có nút thử lại.
- Điều hướng được hoàn toàn bằng bàn phím và sử dụng tốt trên màn hình hẹp (mobile/tablet).

### Phi mục tiêu (Non-goals – thuộc Task 16 hoặc ngoài phạm vi)
- Không dựng màn hình xem lại/chỉnh sửa phụ đề & bản đọc (`Review.tsx`), trình phát âm thanh tua theo câu (`GET /api/sessions/{id}/audio`), `PUT /api/sessions/{id}/edits` (thuộc Task 16).
- Không sửa chữ ký hoặc hành vi của Backend Task 15a (`main.py`, `routes.py`, `api_schemas.py`, `jobs.py`, `session.py`).
- Không hỗ trợ đa người dùng, đăng nhập hay triển khai internet (chỉ phục vụ localhost `127.0.0.1`).

### Phản mục tiêu (Anti-goals – lỗi coi như thất bại dù chạy được)
- Ứng viên từ bản thô (`asr_raw`) bị tick sẵn hoặc bị nút "Chọn tất cả" vô tình chọn khi người dùng chỉ muốn chọn nhóm Wikipedia.
- Bỏ qua đề tài và tắt phát hiện thuật ngữ nhưng vẫn gọi `POST /api/sessions/{id}/prepare`.
- Nút chính ở Bước 2 cho bấm chạy khi người dùng chưa chọn lĩnh vực có sẵn, chưa nhập/bật đề tài mới và chưa chọn "Bỏ qua".
- Gửi `POST /api/sessions/{id}/run` với `{domain: null, approved_terms: [], skip: false}` khiến backend trả lỗi 400 sau khi người dùng đã đi qua Bước 4 nhưng không duyệt mục nào.
- Dùng client-side path routing (`/step-2`) làm lỗi 404 khi F5 dưới `StaticFiles(..., html=True)` của FastAPI.
- Lộ thông báo lỗi tiếng Anh thô hoặc stack trace ra giao diện.

---

## 3. Ràng buộc kỹ thuật từ dự án

1. **Công nghệ bắt buộc (`spec.md` Task 15b):** Vite, React, TypeScript, Tailwind CSS, Vitest, React Testing Library; ghim phiên bản bằng `Frontend/package-lock.json`.
2. **Phục vụ Dev & Production:**
   - Dev: Vite proxy `/api` → `http://127.0.0.1:8000` (`vite.config.ts`).
   - Production: `npm run build` xuất ra `Frontend/dist`; `Backend/main.py` đã mount sẵn `../Frontend/dist` tại `/` bằng `StaticFiles(..., html=True)`.
3. **Hợp đồng Backend API (`Backend/routes.py`, `Backend/api_schemas.py`, `Backend/jobs.py`):**
   - `GET /api/domains` → `{ domains: { id, name, term_count }[] }`
   - `POST /api/sessions` → `{ session_id }`
   - `POST /api/sessions/{id}/file` (multipart `file`) → `{ duration, filename }` (hỗ trợ `.mp3`, `.wav`, `.m4a`, `.mp4`, tối đa 500 MB)
   - `POST /api/sessions/{id}/terms` (multipart `file`) → `{ count }` (`.csv`, `.txt`, tối đa 20 MB)
   - `POST /api/sessions/{id}/doc` (multipart `file`) → `{ chars }` (`.txt`, `.md`, `.pdf`, tối đa 20 MB)
   - `POST /api/sessions/{id}/prepare` `{ topic, use_wiki, use_transcript }` → `202 { status, session_id }`
   - `GET /api/sessions/{id}/candidates` → `{ candidates: CandidateDTO[], warnings: string[] }`
   - `POST /api/sessions/{id}/glossary` `{ domain, approved_terms }` → `{ domain, saved_count, filename }`
   - `POST /api/sessions/{id}/run` `{ domain, skip, keep_original, approved_terms, read_mode }` → `202 { status, session_id }`
   - `GET /api/sessions/{id}/status` → `{ stage, progress, error: { message_vi, hint_vi } | null, state: "idle"|"queued"|"running"|"done"|"error", job_type: "prepare"|"run"|null }`
   - `GET /api/sessions/{id}/result` → `{ raw, processed, paragraphs, replacements, summary, warnings, duration, files, rtf }`
   - `GET /api/sessions/{id}/files/{format}` (`txt`, `docx`, `srt`, `vtt`) → tải tệp trực tiếp
   - `DELETE /api/sessions/{id}` → `{ deleted, session_id }`
   - Mọi lỗi HTTP đều trả `{ message_vi, hint_vi }`.
   - Các chuỗi `stage` từ `Backend/jobs.py`:
     - Prepare: `"đang chờ"`, `"tra cứu Wikipedia"`, `"ASR thô"`, `"trích thuật ngữ"`, `"hoàn tất"`, `"lỗi"`.
     - Run: `"đang chờ"`, `"tiền xử lý"`, `"ASR"`, `"khớp luật"`, `"LLM"`, `"xuất tệp"`, `"hoàn tất"`, `"lỗi"`.
4. **Chuẩn hóa tiếng Việt & quyền riêng tư:** Chuẩn hóa NFC (`str.normalize("NFC")`) cho chuỗi nhập từ người dùng (tên đề tài, tên gói glossary) trước khi gửi API; không log văn bản bài giảng ra `console`.

---

## 4. Các phương án kiến trúc đã cân nhắc

| Phương án | Mô tả | Đánh đổi |
| --- | --- | --- |
| **A. State-Machine nhẹ (`useReducer`) + Custom Hooks + Tailwind semantic + `lucide-react` (Đã chọn)** | `src/api/client.ts` (typed 1-1 với `api_schemas.py`, `XMLHttpRequest` cho upload có tiến độ thực + `fetch` cho JSON), `useWizardState` + `useStatusPolling`, điều hướng bằng state tại `/`, tách gọn component theo 5 bước. | Ít dependency nhất, khớp chặt layout `Frontend/src/{api,pages,components}` trong `spec.md`, test Vitest/RTL sạch không cần bọc nhiều Provider, không vỡ `StaticFiles(html=True)`. Đổi lại tự viết hook polling nhỏ (~40 dòng) và dùng HTML semantic chuẩn. |
| B. HashRouter + TanStack Query | Dùng `react-router-dom` (`HashRouter`) cho từng bước và `@tanstack/react-query` cho polling/cache. | Polling/cache sẵn có nhưng kéo thêm thư viện nặng cho app localhost 1 người dùng; dễ lệch trạng thái URL khi F5/Back giữa chừng lúc job đang chạy; test phải bọc nhiều Provider. |
| C. State-Machine nhẹ + Radix UI primitives | Giống A nhưng dùng thêm `@radix-ui/react-*` cho accordion, checkbox, radio, progress. | Tăng số gói và boilerplate wrapper trong khi Wizard 5 bước dùng phần tử HTML semantic (`<details>`, `<fieldset>`, `role="radiogroup"`, `<input type="checkbox">`) đã đáp ứng trọn vẹn bàn phím và màn hình hẹp. |

**Lý do chọn Phương án A:** Người dùng đã chọn Phương án A vì sự gọn nhẹ, dễ kiểm thử theo TDD và khớp trực tiếp kiến trúc Backend Task 15a.

---

## 5. Thiết kế chi tiết theo từng phần

### 5.1. Hệ thống thiết kế, Thẩm mỹ & Chuẩn WCAG 2.2 AA (Đã nâng cấp theo UI/UX Pro Max)
- **Hướng thẩm mỹ:** *Học thuật tinh gọn (Clean Academic / Editorial Light Mode)* — cân bằng giữa sự trang trọng dễ đọc của tài liệu học thuật và độ rõ ràng cao cho người dùng không rành kỹ thuật (Mốc 3).
- **Hệ token màu semantic (`@theme` trong `Frontend/src/index.css` — không dùng mã hex rời rạc trong component):**
  - `--color-bg: #FAFAF9` (giấy sáng ấm `stone-50`)
  - `--color-surface: #FFFFFF` (thẻ chính), `--color-surface-muted: #F5F5F4` (`stone-100`)
  - `--color-border: #E7E5E4` (`stone-200`)
  - `--color-ink: #1C1917` (`stone-900`, tương phản > 15:1), `--color-ink-muted: #57534E` (`stone-600`, tương phản > 7:1)
  - `--color-primary: #4338CA` (Xanh chàm đậm `indigo-700`, tương phản 8.6:1 với chữ trắng), `--color-primary-hover: #3730A3` (`indigo-800`), `--color-primary-soft: #EEF2FF` (`indigo-50`)
  - `--color-verified: #0F766E` (Teal xác thực `teal-700`, tương phản 5.4:1 với chữ trắng), `--color-verified-soft: #F0FDFA` (`teal-50`)
  - `--color-warning: #B45309` (Hổ phách cảnh báo `amber-700`), `--color-warning-soft: #FFFBEB` (`amber-50`)
  - `--color-danger: #BE123C` (Đỏ hồng lỗi `rose-700`), `--color-danger-soft: #FFF1F2` (`rose-50`)
- **Typography & Đóng gói offline 100%:**
  - Tiêu đề (`h1`, `h2`, `.font-serif`): **`Lora`** đóng gói cục bộ qua `@fontsource/lora` (500, 600, 700, hỗ trợ đầy đủ dấu tiếng Việt).
  - Nội dung & UI (`.font-sans`): **`Be Vietnam Pro`** đóng gói cục bộ qua `@fontsource/be-vietnam-pro` (400, 500, 600, 700, tối ưu dấu tiếng Việt trên màn hình).
  - Số liệu, phần trăm, thời lượng, số đoạn khớp: bắt buộc dùng `tabular-nums` để chống giật bố cục khi cập nhật.
  - Cỡ chữ nội dung cơ sở `16px` (`line-height: 1.5–1.6`); tên tệp dài/URL dùng `overflow-wrap: anywhere` (không dùng `word-break: break-all` cho văn bản thường).
- **Bố cục tổng thể & Thanh chỉ bước (`Top Stepper`):**
  - Khung trang tập trung một cột (`min-h-dvh`), không cuộn ngang ở `375px` (breakpoint chuẩn `375 / 768 / 1024 / 1440`).
  - Header tối giản: tên ứng dụng **Termwise** (font `Lora` đậm) + mô tả 1 dòng + nút phụ tách biệt "Kết thúc phiên" (chỉ hiện khi đã có phiên).
  - `Top Stepper` nằm ngang phía trên nội dung chính: hiển thị rõ 5 bước (đánh dấu trạng thái *Đã xong / Đang làm / Bỏ qua / Sắp tới* bằng cả icon lẫn chữ, không chỉ dựa vào màu), tự co gọn thành dạng số bước + tên bước hiện tại trên màn hình hẹp `< 640px`.
  - Khung nội dung căn giữa `max-w-3xl`, tự mở rộng sang `max-w-5xl` ở Bước 4 để bảng duyệt thuật ngữ thoáng mắt; mỗi màn hình có **duy nhất 1 nút chính (`Primary CTA`)**.
- **Biểu tượng, Tương tác, Chuyển động & Accessibility (WCAG 2.2 AA):**
  - **100% SVG qua `lucide-react`** (độ dày nét đồng nhất `1.75`, icon trang trí gắn `aria-hidden="true"`, tuyệt đối không dùng emoji làm icon UI).
  - Mọi phần tử bấm được có `cursor-pointer`, `touch-action: manipulation`, vùng chạm tối thiểu `44×44px` trên nút/thẻ/ô nhập chính và khoảng cách tối thiểu `8px` giữa các nút chạm.
  - Chuyển động tinh tế `150–250ms` chỉ dùng `transition-colors` / `transition-opacity` / `transition-transform` (không animate `width`/`height` gây CLS); tuân thủ `prefers-reduced-motion: reduce`.
  - Có liên kết `Chuyển đến nội dung chính` (`skip-links`), tự chuyển tiêu điểm bàn phím tới tiêu đề bước mới khi chuyển bước (`focus-on-route-change`), `ErrorAlert` focusable (`role="alert" tabindex="-1"`), vòng focus rõ (`focus-visible:outline-2 focus-visible:outline-offset-2`), và chỉ dùng một vùng thông báo động có ngữ cảnh (`role="status" aria-atomic="true"`).

### 5.2. Kiến trúc thư mục `Frontend/`
```text
Frontend/
├── index.html
├── package.json
├── package-lock.json
├── tsconfig.json
├── vite.config.ts               # Proxy /api -> http://127.0.0.1:8000, cấu hình Vitest
└── src/
    ├── main.tsx                 # Import @fontsource/lora & @fontsource/be-vietnam-pro
    ├── index.css                # Tailwind CSS v4 + @theme semantic tokens
    ├── App.tsx                  # Gắn Wizard (và chỗ nối sẵn Review cho Task 16)
    ├── api/
    │   ├── types.ts             # TypeScript DTO khớp 1-1 với Backend/api_schemas.py
    │   └── client.ts            # ApiClientError, fetch JSON + XHR upload có onProgress
    ├── hooks/
    │   ├── useWizardState.ts    # Reducer quản lý toàn bộ trạng thái 5 bước
    │   └── useStatusPolling.ts  # Poll GET /sessions/{id}/status cho prepare & run
    ├── pages/
    │   └── Wizard.tsx           # Điều phối 5 bước, nhận prop onComplete?(payload)
    ├── components/
    │   ├── Stepper.tsx
    │   ├── PrivacyBanner.tsx
    │   ├── ErrorAlert.tsx
    │   ├── StageTimeline.tsx    # Mốc chặng tiến độ dùng chung cho Bước 3 & Bước 5
    │   ├── EvidenceDiff.tsx     # Tô sáng khác biệt Trước -> Sau trong bằng chứng Bước 4
    │   ├── StepUpload.tsx       # Bước 1
    │   ├── StepTopic.tsx        # Bước 2
    │   ├── StepPrepare.tsx      # Bước 3
    │   ├── StepCandidates.tsx   # Bước 4
    │   └── StepConvert.tsx      # Bước 5 (đang chạy + hoàn tất + tải nhanh 4 định dạng)
    └── test/
        ├── setup.ts             # @testing-library/jest-dom
        ├── client.test.ts       # Unit test API client & ApiClientError
        ├── Wizard.test.tsx      # Integration tests toàn luồng theo yêu cầu spec.md
        └── StepCandidates.test.tsx  # Unit/component tests chi tiết bảng duyệt Bước 4
```

### 5.3. Thiết kế chi tiết từng bước Wizard

#### Bước 1 – Tải tệp (`StepUpload.tsx`)
1. **Thông báo quyền riêng tư (`PrivacyBanner`):** đặt **phía trên** vùng tải tệp, kiểu thông báo tin cậy (icon `ShieldCheck`, nền xanh chàm rất nhạt `--color-primary-soft`, không dùng màu cảnh báo gắt), tóm gọn 2 dòng dễ quét bằng tiếng Việt (có mục mở rộng chi tiết nếu người dùng muốn đọc kỹ hơn):
   - Tệp âm thanh được xử lý cục bộ trên máy này và xóa khi kết thúc phiên hoặc quá hạn.
   - Khi bật tính năng phát hiện thuật ngữ / hậu xử lý AI, **nội dung bản ghi và tài liệu tham khảo (nếu tải lên)** sẽ được gửi tới dịch vụ LLM đã cấu hình; không tải lên dữ liệu mật nếu không được phép.
2. **Vùng kéo-thả & chọn tệp đa trạng thái (`idle` → `drag-over` → `uploading` → `uploaded`):**
   - Hỗ trợ kéo-thả kèm nút bấm **"Chọn tệp từ máy tính"** hiển thị rõ ràng bên trong (đáp ứng chuẩn WCAG 2.2 AA `dragging-alternative`, hoạt động trọn vẹn bằng 1 chạm hoặc bàn phím `Enter`/`Space`, `accept=".mp3,.wav,.m4a,.mp4"`). Ghi rõ 4 định dạng hỗ trợ và giới hạn (500 MB, tối đa 120 phút).
   - Khi kéo tệp vào: đổi viền nét đứt sang `--color-primary` và tô nền `--color-primary-soft` nhẹ nhàng.
3. **Vòng đời phiên & Tiến độ tải:**
   - Khi người dùng chọn tệp lần đầu mà chưa có `session_id`: tự động gọi `POST /api/sessions` rồi gọi `POST /api/sessions/{id}/file` qua `XMLHttpRequest` để cập nhật thanh tiến độ 0–100% (`tabular-nums`, kèm dung lượng đã tải / tổng MB).
   - Nếu đã có `session_id` và người dùng chọn tệp khác: gọi lại `POST /api/sessions/{id}/file` (backend tự dọn âm thanh/kết quả cũ qua `clear_audio_and_derived`), đồng thời reset trạng thái Bước 3–5 ở client.
   - Tải xong chuyển sang **thẻ tóm tắt tệp gọn gàng** (icon `FileAudio`, tên tệp có `overflow-wrap: anywhere`, thời lượng `mm:ss` / `hh:mm:ss` dạng `tabular-nums`, nút phụ "Đổi tệp khác") và kích hoạt nút chính **"Tiếp tục chọn chủ đề"**.
   - Nếu lỗi (sai định dạng, quá dung lượng, tệp hỏng, lỗi mạng): hiện `ErrorAlert` focusable gồm `message_vi`, `hint_vi` và nút **"Thử lại"** / chọn tệp khác.

#### Bước 2 – Chủ đề & Tùy chọn (`StepTopic.tsx`)
1. **3 thẻ chọn lớn (dạng radio group điều hướng được bằng phím mũi tên & Tab, có icon Lucide, vòng radio rõ, viền và nền nổi khi được chọn):**
   - **Thẻ 1: Chọn lĩnh vực có sẵn** — hiển thị danh sách dạng pill/thẻ chọn lấy từ `GET /api/domains` (ví dụ `cntt · 210 thuật ngữ`), dùng khung skeleton mảnh trong lúc chờ tải để không gây nhảy bố cục (CLS = 0). Khi chọn thẻ này:
     - Mặc định **tắt** `use_transcript` và `use_wiki` (luồng nhanh: bỏ qua Bước 3–4, chạy thẳng `/run`).
     - Vẫn hiển thị tùy chọn checkbox **"Phát hiện thêm thuật ngữ từ chính bản ghi"** (mặc định chưa tick) để người dùng có thể chủ động bật nếu muốn tìm thêm thuật ngữ mới ngoài gói có sẵn.
   - **Thẻ 2: Nhập đề tài mới** — dành cho lĩnh vực chưa có gói sẵn:
     - Ô nhập tên đề tài có nhãn `<label>` rõ ràng và văn bản gợi ý (ví dụ: *"Kinh tế vĩ mô"*, *"Giải phẫu học"*).
     - Checkbox **"Phát hiện thuật ngữ từ chính bản ghi"** **tự động bật sẵn** (`use_transcript = true`).
     - Checkbox **"Tra cứu thêm thuật ngữ trên Wikipedia theo đề tài"** mặc định bật (`use_wiki = true`), tự vô hiệu hóa (hoặc tự gửi `false`) nếu ô tên đề tài đang trống — người dùng vẫn có thể chạy chỉ bằng phát hiện từ bản ghi nếu muốn.
   - **Thẻ 3: Bỏ qua chủ đề** — chạy chuyển đổi trực tiếp không dùng gói thuật ngữ (`skip = true`, không gọi `/prepare`).
2. **Tùy chọn mặc định bên dưới 3 thẻ:**
   - Checkbox **"Giữ nguyên thuật ngữ gốc (không dịch sang tiếng Việt)"** — **mặc định bật (`keep_original = true`)**.
3. **Mục thu gọn "Tùy chọn thêm" (`<details>` hoặc nút mở/đóng có `aria-expanded` + huy hiệu đếm số tùy chọn đã bật/tải khi đang thu gọn):**
   - **Chế độ bản đọc (`read_mode`):** chọn giữa `"smooth"` (*Mượt mà – bỏ từ đệm, chia đoạn văn*, mặc định) và `"verbatim"` (*Nguyên văn – chỉ sửa chính tả và dấu câu*).
   - **Tải danh sách thuật ngữ riêng (`.csv` / `.txt`):** gọi `POST /api/sessions/{id}/terms`, hiện số thuật ngữ đã nạp (`count`), hỗ trợ báo lỗi `message_vi`/`hint_vi`. Luôn khả dụng ở cả 3 thẻ vì `Backend/jobs.py` áp dụng `user_terms` trong mọi chế độ (kể cả khi `skip=true`).
   - **Tải tài liệu tham khảo (`.txt` / `.md` / `.pdf`, tối đa 20 MB):** gọi `POST /api/sessions/{id}/doc`, hiện số ký tự đã trích (`chars`), báo lỗi rõ nếu PDF quét ảnh không có lớp văn bản. **Quyết định của tôi (có thể chỉnh):** vì `Backend/jobs.py` chỉ đọc `doc_text` khi `use_transcript === true` ở `/prepare`, ô tải tài liệu được khóa (`disabled`) kèm chú thích tiếng Việt *"Chỉ dùng khi bật 'Phát hiện thuật ngữ từ chính bản ghi'"* mỗi khi `use_transcript` đang tắt, tránh trường hợp người dùng tải PDF lớn nhưng hệ thống bỏ qua âm thầm.
4. **Quy tắc khóa nút chính, payload API & điều hướng:**
   - Nút chính bị **vô hiệu hóa (`disabled`)** kèm 1 dòng gợi ý nhẹ ngay bên dưới giải thích cần chọn gì để tiếp tục khi:
     - Chưa chọn thẻ nào, HOẶC
     - Chọn Thẻ 1 nhưng chưa chọn 1 lĩnh vực cụ thể, HOẶC
     - Chọn Thẻ 2 nhưng tên đề tài trống **và** tắt cả `use_transcript` (không có gì để chuẩn bị hay chạy).
   - **Bảng payload chính xác gửi xuống Backend (`POST /prepare` và `POST /run`):**
     - **Thẻ 1 (`existing`) + `use_transcript = false`:** không gọi `/prepare`; gọi thẳng `/run` với `{ domain: selectedDomain, skip: false, keep_original, approved_terms: [], read_mode }`.
     - **Thẻ 1 (`existing`) + `use_transcript = true`:** gọi `/prepare` với `{ topic: selectedDomain, use_wiki: false, use_transcript: true }` → Bước 3–4 → gọi `/run` với `{ domain: selectedDomain, skip: false, keep_original, approved_terms: selectedTerms, read_mode }` (luôn giữ `domain: selectedDomain` dù người dùng có lưu gói mới ở Bước 4 hay không, để không mất gói gốc).
     - **Thẻ 2 (`new_topic`):** gọi `/prepare` với `{ topic: trimmedTopic || null, use_wiki: useWiki && trimmedTopic !== "", use_transcript }` → Bước 3–4 → nếu người dùng chọn lưu gói thì gọi `POST /glossary` trước, sau đó gọi `/run` với `{ domain: null, skip: selectedTerms.length === 0, keep_original, approved_terms: selectedTerms, read_mode }` (chỉ áp dụng đúng các thuật ngữ đã duyệt trong phiên hiện tại; gói vừa lưu trên đĩa dùng cho các phiên sau).
     - **Thẻ 3 (`skip`):** không gọi `/prepare`; gọi thẳng `/run` với `{ domain: null, skip: true, keep_original, approved_terms: [], read_mode }`.
   - Nhãn nút chính tự thích ứng:
     - Nếu `needsPrepare` (`(mode === "new_topic" && (use_transcript || (use_wiki && topic.trim() !== ""))) || (mode === "existing" && use_transcript)`): nhãn **"Chuẩn bị thuật ngữ"** → gọi `POST /api/sessions/{id}/prepare` và chuyển sang **Bước 3**.
     - Ngược lại (`mode === "skip"` hoặc `mode === "existing" && !use_transcript`): nhãn **"Bắt đầu chuyển đổi"** → bỏ qua Bước 3 & 4 (không gọi `/prepare`), gọi thẳng `POST /api/sessions/{id}/run` và chuyển sang **Bước 5**.

#### Bước 3 – Chuẩn bị (`StepPrepare.tsx`)
- Chỉ chạy khi `needsPrepare === true`.
- Dùng `useStatusPolling` gọi `GET /api/sessions/{id}/status` định kỳ (mặc định `1000ms`, dừng ngay khi `state === "done" | "error"` hoặc unmount).
- Hiển thị bằng component `StageTimeline`:
  - Thanh tiến độ tổng (`Math.round(progress * 100)%`, `tabular-nums`, `role="progressbar"`) + tên giai đoạn hiện tại bằng tiếng Việt (`role="status" aria-live="polite"`).
  - Chuỗi mốc chặng trực quan (`đang chờ` → `tra cứu Wikipedia` → `ASR thô` → `trích thuật ngữ` → `hoàn tất`, chỉ liệt kê các chặng được bật) với icon `CheckCircle2` màu teal (đã xong), chấm nhịp nhẹ màu chàm (đang chạy, tắt chuyển động khi `prefers-reduced-motion`), và vòng tròn nhạt (sắp tới).
  - Khi `state === "done"`: tự động gọi `GET /api/sessions/{id}/candidates` rồi chuyển sang **Bước 4**.
  - Khi `state === "error"` hoặc lỗi mạng: hiển thị `ErrorAlert` focusable (`message_vi` + `hint_vi`), nút **"Thử lại bước chuẩn bị"** (gọi lại `/prepare` với cùng cấu hình) và nút phụ **"Quay lại bước Chủ đề"**.

#### Bước 4 – Duyệt thuật ngữ (`StepCandidates.tsx`)
1. **Cảnh báo từ bước chuẩn bị:** nếu `warnings.length > 0` (ví dụ Wikipedia timeout nhưng vẫn có ứng viên từ bản thô), hiển thị hộp cảnh báo màu hổ phách gọn (icon `AlertTriangle`) phía trên.
2. **Thanh công cụ lọc & chọn nhanh:**
   - Bộ lọc nguồn dạng tab/pill có số lượng (`tabular-nums`): **Tất cả**, **Wikipedia (`wiki`)**, **Bản ghi thô (`asr_raw`)**, **Tài liệu (`doc`)**.
   - Ô tìm kiếm nhanh có nhãn ẩn rõ ràng (`aria-label`) và nút xóa nhanh theo tên thuật ngữ hoặc biến thể.
   - Nút **"Chọn tất cả [nguồn đang lọc]"** và **"Bỏ chọn [nguồn đang lọc]"**:
     - **Quan trọng:** Khi chọn theo một nguồn cụ thể (ví dụ `Wikipedia`), hành động chỉ tác động lên các ứng viên thuộc đúng nguồn đó, **tuyệt đối không** tick các mục thuộc nguồn khác (như `asr_raw`). Khi đang ở tab "Tất cả", nút chọn nhanh chỉ áp dụng cho nhóm tin cậy (*"Chọn tất cả Wikipedia (N)"*) để không vô tình kéo nhóm chưa kiểm chứng `asr_raw` vào.
3. **Bảng ứng viên (`max-w-5xl`, tự chuyển thành dạng thẻ xếp chồng trên màn hình hẹp `< 768px`, kèm `scroll-pb-32` tránh bị sticky footer che tiêu điểm bàn phím):**
   - **Trạng thái ban đầu:** TẤT CẢ ứng viên đều **chưa tick sẵn** (`selected = false`, đặc biệt `asr_raw` không bao giờ tick sẵn).
   - **4 cột chính (cộng cột checkbox ở đầu):**
     1. **Thuật ngữ:** tên `term.term` in đậm, nút bật/tắt nhanh **"Giữ tiếng Anh"** (`keep_english`) cho từng dòng, kèm `vi_equivalent` (nếu có).
     2. **Nguồn:** huy hiệu màu phân biệt kèm icon (`Wikipedia`, `Bản ghi thô`, `Tài liệu`) và tiêu đề trang Wikipedia (`source_title`) nếu có.
     3. **Biến thể (`flex flex-wrap gap-2`):** hiển thị dạng chip gọn (`min-w-0 whitespace-nowrap truncate`), mỗi chip có nút gỡ `×` (`shrink-0`, `aria-label="Gỡ biến thể <tên>"`). Nếu người dùng vừa gỡ biến thể trên dòng đó, hiện liên kết nhẹ **"Hoàn tác"** ngay cuối danh sách chip để khôi phục nhanh nếu bấm nhầm.
     4. **Trạng thái & Cờ:** hiển thị trạng thái (`Chưa xác thực` / `Đã chọn`) bằng cả chữ và màu; các cờ cảnh báo (`flags`, ví dụ `"khớp nhiều đoạn"`) dùng huy hiệu màu hổ phách kèm icon `AlertTriangle`.
   - **Khối bằng chứng Inline Diff (`EvidenceDiff.tsx`) cho mục `unverified` có `evidence.length > 0`:**
     - **Mở sẵn ví dụ đầu tiên** ngay dưới dòng ứng viên `asr_raw` (và các mục `unverified` có bằng chứng); nếu có từ 2 ví dụ trở lên, hiển thị nút mở rộng **"+N ví dụ khác"** (`aria-expanded`) để bảng 40–100 thuật ngữ luôn gọn gàng, dễ quét.
     - Trong mỗi ví dụ hiển thị rõ:
       - Dòng **`Trước`** (`sentence`): tô sáng phần biến thể gốc bằng nền hổ phách nhẹ + gạch ngang mờ (`bg-amber-100/80 text-amber-950 line-through decoration-amber-700/60 px-1 rounded`).
       - Dòng **`Sau`** (`replaced`): tô sáng thuật ngữ chuẩn bằng nền teal nhẹ + chữ đậm (`bg-teal-100 text-teal-900 font-medium px-1 rounded`).
       - Nhãn số đoạn khớp (`tabular-nums`, ví dụ: *"Khớp 4 đoạn trong bài"*).
4. **Thanh hành động ghim đáy màn hình (`sticky bottom-0 z-20`, nền `bg-white/95 backdrop-blur-sm border-t`):**
   - Bộ đếm động hợp ngữ cảnh: `<span role="status" aria-atomic="true">Đã chọn X trên Y thuật ngữ</span>` (`tabular-nums`).
   - Tùy chọn **Lưu thành gói để dùng lại**: checkbox (chỉ bật khi có ít nhất 1 thuật ngữ đã chọn) + ô nhập **Tên gói lĩnh vực** (gợi ý sẵn theo `topic` ở Bước 2 nếu có).
   - Khi bấm nút chính: nếu có tick lưu gói, gọi `POST /api/sessions/{id}/glossary` trước. Nếu backend báo lỗi (ví dụ tên gói chứa `/` hoặc `..`), hiện `ErrorAlert` ngay tại Bước 4 để người dùng sửa tên mà không mất danh sách đã tick. Lưu thành công mới gọi tiếp `POST /api/sessions/{id}/run`.
   - Nút phụ **"Quay lại Chủ đề"** và nút chính duy nhất **"Bắt đầu chuyển đổi"**.
5. **Xử lý trường hợp biên – Không duyệt thuật ngữ nào (0 selected) và không có `domain` có sẵn:**
   - Nếu không có thuật ngữ nào được tick (hoặc `candidates` rỗng) và người dùng đang ở nhánh "Đề tài mới" (không có `domain` sẵn): hiển thị thông báo rõ *"Bạn chưa chọn thuật ngữ nào — hệ thống sẽ chạy chuyển đổi không dùng gói thuật ngữ"*, và khi bấm nút chính **"Tiếp tục chuyển đổi (không dùng gói)"**, frontend gửi `skip: true` trong `POST /api/sessions/{id}/run` để phù hợp ràng buộc kiểm tra của `Backend/jobs.py`.

#### Bước 5 – Chuyển đổi & Hoàn tất (`StepConvert.tsx`)
1. **Trạng thái đang chạy (`queued` / `running`):**
   - Poll `GET /api/sessions/{id}/status` mỗi `1000ms`.
   - Hiển thị bằng `StageTimeline`: thanh tiến độ tổng (`0–100%`, `tabular-nums`), tên giai đoạn tiếng Việt (`đang chờ`, `tiền xử lý`, `ASR`, `khớp luật`, `LLM`, `xuất tệp`, `hoàn tất`) trong vùng `role="status" aria-live="polite"`, và danh sách 5 chặng chuyển đổi kèm trạng thái đã qua / đang chạy / sắp tới.
2. **Trạng thái lỗi (`error`):**
   - Hiển thị `ErrorAlert` focusable (`message_vi` + `hint_vi`), nút **"Thử lại chuyển đổi"** (gọi lại `/run` với cùng payload) và nút phụ **"Quay lại"** (quay về Bước 4 nếu có chuẩn bị, hoặc Bước 2 nếu bỏ qua chuẩn bị).
3. **Trạng thái hoàn tất (`done`):**
   - Tự động gọi `GET /api/sessions/{id}/result` để hiển thị màn hình kết quả gọn gàng, thân thiện:
     - Tiêu đề hoàn tất (icon `CheckCircle2` màu teal) + **4 ô số liệu tóm tắt (`tabular-nums`)**: *Thời lượng*, *Đoạn phụ đề*, *Đoạn bản đọc*, *Thuật ngữ đã chuẩn hóa*.
     - Danh sách `warnings` từ kết quả (nếu có, ví dụ fallback khi LLM lỗi) trong khung cảnh báo màu hổ phách.
     - **Lưới 2×2 nút tải xuống nhanh** (xếp 1 cột trên mobile) ứng với `result.files` trỏ tới `GET /api/sessions/{id}/files/{fmt}`, mỗi thẻ có icon, tên định dạng và mô tả ngắn bằng tiếng Việt dễ hiểu:
       - `.srt` — *Phụ đề phổ biến (VLC, YouTube)*
       - `.vtt` — *Phụ đề web (HTML5)*
       - `.txt` — *Bản đọc văn bản thuần (UTF-8)*
       - `.docx` — *Tài liệu Word để chỉnh sửa*
     - **Điểm nối sang Task 16 (`onComplete`):** Bước 5 **không tự động chuyển trang** khi có kết quả (để người dùng luôn xem được tóm tắt và dùng ngay 4 thẻ tải nhanh). Khi component cha truyền prop `onComplete?: (payload: { sessionId: string; result: ResultResponse }) => void`, Bước 5 hiển thị nút chính **"Xem lại & chỉnh sửa chi tiết"** và chỉ gọi `onComplete({ sessionId, result })` khi người dùng bấm nút đó.
     - **Nút hành động xóa phiên tách biệt về thị giác (`destructive-nav-separation`):** nút phụ **"Kết thúc phiên & chuyển tệp mới"** tách riêng khỏi cụm tải về, yêu cầu xác nhận nhanh ngay tại chỗ trước khi gọi `DELETE /api/sessions/{id}` (dù thất bại 404 vẫn dọn state client an toàn) và reset Wizard về Bước 1.

---

## 6. Các quyết định kỹ thuật tôi đề xuất (Our Engineering Calls)

Những điểm dưới đây là lựa chọn kỹ thuật hợp lý không làm thay đổi hành vi nghiệp vụ — bạn có thể kiểm tra nhanh khi duyệt tài liệu:

1. **Tạo phiên lười (Lazy session creation):** Chỉ gọi `POST /api/sessions` khi người dùng thực sự chọn/thả tệp đầu tiên (thay vì gọi ngay khi mở trang), tránh sinh thư mục phiên rỗng trên đĩa.
2. **Upload có tiến độ thực bằng `XMLHttpRequest`:** Hàm `uploadAudioFile` trong `client.ts` dùng `XMLHttpRequest` với `xhr.upload.onprogress` và nhận tùy chọn `xhrFactory` để test dễ dàng bằng fake XHR mà không cần thư viện ngoài như Axios. Các endpoint nhỏ hơn (`/terms`, `/doc`, JSON) dùng `fetch`.
3. **Chu kỳ polling & dọn dẹp:** `useStatusPolling` poll mỗi `1000ms` (có thể cấu hình qua prop/option cho test chạy tức thì với fake timers), tự hủy request (`AbortController`) khi component unmount hoặc job kết thúc.
4. **Dọn phiên khi bấm "Kết thúc phiên / Bắt đầu lại":** Gọi `DELETE /api/sessions/{id}` tốt nhất có thể (best-effort) để xóa ngay tệp âm thanh, tài liệu và cache ASR thô khỏi đĩa theo đúng quy định quyền riêng tư của `spec.md`.
5. **Tailwind CSS v4 + `@tailwindcss/vite` + `lucide-react` + `@fontsource/lora` + `@fontsource/be-vietnam-pro`:** Cấu hình tối giản với CSS semantic tokens `@theme`, icon SVG đồng bộ và font chữ tiếng Việt đóng gói hoàn toàn offline.
6. **Chuyển tiếp `onComplete` ở Bước 5 theo bấm nút tường minh:** Không tự động unmount Bước 5 trong `useEffect` khi có `onComplete`, để tóm tắt nhanh và 4 nút tải xuống luôn tiếp cận được; chỉ gọi `onComplete({ sessionId, result })` khi người dùng bấm **"Xem lại & chỉnh sửa chi tiết"**.
7. **Khóa ô tải tài liệu tham khảo khi `use_transcript` đang tắt:** Vì `Backend/jobs.py` chỉ dùng `doc_text` khi `use_transcript === true`, khóa ô tải `.txt`/`.md`/`.pdf` kèm chú thích tiếng Việt giúp tránh tải tệp lớn nhưng bị backend bỏ qua âm thầm.
8. **Payload `/run` sau khi lưu gói ở Bước 4:** Ở nhánh Đề tài mới (`new_topic`), `/run` luôn gửi `{ domain: null, approved_terms: selectedTerms, skip: selectedTerms.length === 0 }` (áp dụng đúng tập thuật ngữ vừa duyệt; gói đã lưu trên đĩa để tái sử dụng cho phiên sau). Ở nhánh Lĩnh vực có sẵn (`existing`) có bật `use_transcript`, `/prepare` gửi `topic: selectedDomain, use_wiki: false` và `/run` luôn giữ `domain: selectedDomain` kèm `approved_terms`.

---

## 7. Những phần để ngỏ cho người triển khai (Left to the Builder)

- Chi tiết bố cục CSS cụ thể (spacing, kích thước chữ, animation chuyển trạng thái nhẹ) trong phạm vi bảng màu Học thuật tinh gọn đã định ở mục 5.1.
- Cách định dạng chi tiết thông điệp cảnh báo khi tải danh sách lĩnh vực thất bại tạm thời ở Bước 2 (vẫn phải dùng tiếng Việt và cho phép chọn "Đề tài mới" hoặc "Bỏ qua").
- Thiết kế các fixture/mock dữ liệu test cụ thể trong `Frontend/src/test/`.

---

## 8. Kiểm thử bắt buộc (TDD – Vitest & Testing Library)

Mọi test phải được viết trước (RED), xác nhận fail, rồi mới cài đặt mã tối thiểu để xanh (GREEN), cuối cùng chạy toàn bộ `npm test` và `npm run build` (cùng `pytest` ở Backend để chắc chắn không ảnh hưởng gì):

1. **Khóa nút bắt đầu ở Bước 2:** nút chính bị `disabled` khi chưa chọn lĩnh vực có sẵn, chưa nhập/bật đề tài mới và chưa chọn "Bỏ qua".
2. **Mặc định giữ thuật ngữ gốc:** ô "Giữ nguyên thuật ngữ gốc" mặc định bật (`checked`), gửi `keep_original: true` khi chạy `/run`.
3. **Bỏ qua `/prepare` đúng điều kiện:** chọn "Bỏ qua" (hoặc chọn lĩnh vực có sẵn mà không bật phát hiện thuật ngữ) thì **không gọi** `POST /api/sessions/{id}/prepare` và gọi thẳng `POST /api/sessions/{id}/run`.
4. **Tự động bật phát hiện thuật ngữ cho lĩnh vực mới:** chọn thẻ "Đề tài mới" thì ô "Phát hiện thuật ngữ từ chính bản ghi" tự động bật sẵn.
5. **Mục `asr_raw` không tick sẵn:** danh sách ứng viên ở Bước 4 render với mọi mục `asr_raw` ở trạng thái chưa chọn (`not.toBeChecked()`).
6. **"Chọn tất cả" theo nguồn cô lập:** chọn bộ lọc nguồn `Wikipedia` rồi bấm "Chọn tất cả" chỉ chọn các mục `wiki`, **không** chọn mục `asr_raw` hay `doc`.
7. **Hiển thị bằng chứng & Inline Diff đúng:** mục `unverified` mở sẵn ví dụ đầu tiên hiển thị đúng câu gốc (`sentence` có tô sáng biến thể gốc), câu sau khi thay (`replaced` có tô sáng thuật ngữ chuẩn), số đoạn khớp (`match_count`), cờ cảnh báo (`flags`) và nút `+N ví dụ khác` mở rộng được khi có nhiều hơn 1 bằng chứng.
8. **Gỡ biến thể, hoàn tác & đổi `keep_english` tại Bước 4:** gỡ một biến thể (và có thể bấm "Hoàn tác" để khôi phục) cùng đổi cờ `keep_english` trên 1 ứng viên được duyệt phải phản ánh chính xác vào `approved_terms` gửi tới `/glossary` và `/run`.
9. **Trường hợp 0 ứng viên được duyệt (nhánh đề tài mới):** không gửi payload bị backend từ chối 400 mà gửi `skip: true`.
10. **Hiển thị lỗi chuẩn tiếng Việt:** khi API trả lỗi `{ message_vi, hint_vi }` (upload, prepare, glossary hoặc run), giao diện hiển thị cả `message_vi` và `hint_vi` kèm nút thử lại.
11. **Lưu gói thuật ngữ & chạy chuyển đổi trọn luồng:** tick "Lưu thành gói để dùng lại" gọi `POST /api/sessions/{id}/glossary` trước rồi mới gọi `POST /api/sessions/{id}/run`; hoàn tất hiển thị đủ 4 liên kết tải tệp và nút "Kết thúc phiên" gọi `DELETE /api/sessions/{id}`.
