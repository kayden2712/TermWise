"""Ngoại lệ hướng người dùng bằng tiếng Việt (không lộ stack trace thô)."""

from __future__ import annotations


class UserError(Exception):
    """Lỗi hiển thị trực tiếp cho người dùng cuối với thông báo và gợi ý tiếng Việt."""

    message_vi: str
    hint_vi: str

    def __init__(self, message_vi: str, hint_vi: str = "") -> None:
        self.message_vi = message_vi
        self.hint_vi = hint_vi
        text = f"{message_vi} {hint_vi}".strip()
        super().__init__(text)


class PipelineCancelled(Exception):
    """Ngoại lệ nội bộ báo hiệu pipeline đã bị hủy giữa chừng theo yêu cầu."""
