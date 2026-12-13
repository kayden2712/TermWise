import { ChevronDown, ShieldCheck } from "lucide-react";

export interface PrivacyBannerProps {
  className?: string;
}

export function PrivacyBanner({ className = "" }: PrivacyBannerProps) {
  return (
    <aside
      aria-label="Thông tin quyền riêng tư"
      className={`rounded-xl border border-amber-border bg-amber-tint px-4 py-3 text-sm text-on-amber-tint ${className}`.trim()}
    >
      <div className="flex items-start gap-3">
        <ShieldCheck
          className="mt-0.5 h-5 w-5 shrink-0 text-on-amber-tint"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1 space-y-1">
          <p className="text-[14px] leading-relaxed text-on-amber-tint text-pretty">
            Âm thanh được nhận dạng cục bộ ngay trên máy này và tự động xóa khi
            phiên kết thúc hoặc hết hạn.
          </p>
          <p className="text-xs leading-relaxed text-on-amber-tint/85 text-pretty">
            Khi bật phát hiện thuật ngữ hoặc hậu xử lý AI, nội dung bản ghi bài
            giảng và tài liệu tham khảo bạn tải lên sẽ được gửi tới dịch vụ LLM
            đã cấu hình.
          </p>

          <details className="group pt-0.5">
            <summary className="inline-flex min-h-[36px] list-none items-center gap-1 rounded text-xs font-semibold text-primary transition-colors hover:text-on-amber-tint">
              <span>Xem chi tiết quyền riêng tư</span>
              <ChevronDown
                className="h-3.5 w-3.5 transition-transform duration-200 group-open:rotate-180"
                aria-hidden="true"
              />
            </summary>
            <ul className="mt-2 list-disc space-y-1 border-t border-amber-border/60 pt-2 pl-4 text-xs leading-relaxed text-on-amber-tint/85">
              <li>
                Tệp âm thanh gốc chỉ được lưu tạm trong phiên hiện tại để nhận
                dạng giọng nói cục bộ, không gửi trực tiếp ra ngoài.
              </li>
              <li>
                Dữ liệu phiên tạm sẽ bị xóa ngay khi bạn bấm tạo phiên mới hoặc
                hết thời gian lưu phiên.
              </li>
              <li>
                Nếu bật đối chiếu thuật ngữ hoặc tóm tắt AI, hệ thống chỉ gửi
                văn bản nội dung bản ghi và tài liệu tham khảo đến dịch vụ LLM
                được thiết lập.
              </li>
            </ul>
          </details>
        </div>
      </div>
    </aside>
  );
}
