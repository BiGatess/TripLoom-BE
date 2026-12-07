import re

from .models import AuditEntry


def audit_text(value):
    # Reasons and labels are free text. Mask pasted credential assignments and OTPs.
    value = re.sub(r"(?i)\b(password|mật khẩu|otp|token|secret|sessionid|csrftoken|api[_ -]?key)\s*[:=]\s*\S+",
                   r"\1=[ẩn]", value)
    return re.sub(r"\b\d{6}\b", "[ẩn]", value)


def record_event(actor, target_type, target_id, label, action, action_label, reason="", before=None, after=None):
    return AuditEntry.objects.create(
        actor=actor, actor_name=audit_text(actor.full_name)[:150] if actor else "Khách yêu cầu mã",
        target_type=target_type, target_id=str(target_id), target_label=audit_text(label)[:200],
        action=action, action_label=action_label, reason=audit_text(reason)[:500],
        before={k: audit_text(v) for k, v in (before or {}).items()},
        after={k: audit_text(v) for k, v in (after or {}).items()},
    )
