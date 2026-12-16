import { ChevronDown, ShieldCheck } from "lucide-react";

export function PrivacyBanner() {
  return (
    <section
      aria-label="Thông tin quyền riêng tư"
      className="rounded-xl border border-primary/20 bg-primary-soft p-4 text-ink"
    >
      <div className="flex items-start gap-3">
        <ShieldCheck
          className="mt-0.5 h-5 w-5 shrink-0 text-primary"
          strokeWidth={1.75}
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1 space-y-1.5 text-sm leading-relaxed">
          <p className="font-medium text-ink">
            Âm thanh được xử lý cục bộ trên máy này và tự động xóa khi kết thúc
            phiên.
          </p>
          <p className="text-ink-muted">
            Nội dung bản ghi và tài liệu tham khảo (nếu tải lên) sẽ được gửi tới
            dịch vụ LLM ở bước chuẩn bị/hậu xử lý khi bật phát hiện thuật ngữ.
          </p>

          <details className="group pt-1">
            <summary className="inline-flex min-h-[44px] list-none items-center gap-1.5 rounded-lg text-sm font-medium text-primary transition-colors hover:text-primary-hover [&::-webkit-details-marker]:hidden">
              <span>Xem chi tiết cách xử lý dữ liệu</span>
              <ChevronDown
                className="h-4 w-4 transition-transform duration-200 group-open:rotate-180"
                strokeWidth={1.75}
                aria-hidden="true"
              />
            </summary>
            <ul className="mt-2 list-disc space-y-1.5 pl-5 text-sm text-ink-muted">
              <li>
                Tệp âm thanh/video chỉ được lưu tạm trên máy cục bộ trong suốt
                phiên và bị xóa ngay khi bạn chọn kết thúc phiên hoặc phiên quá
                hạn.
              </li>
              <li>
                Văn bản bản ghi và tài liệu tham khảo (nếu tải lên) chỉ được gửi
                tới dịch vụ LLM đã cấu hình cho bước phát hiện thuật ngữ và hậu
                xử lý; không tải lên tài liệu mật nếu chưa được phép.
              </li>
              <li>
                Nếu bỏ qua chủ đề và tắt phát hiện thuật ngữ, hệ thống không gửi
                bản ghi qua bước chuẩn bị thuật ngữ.
              </li>
            </ul>
          </details>
        </div>
      </div>
    </section>
  );
}
