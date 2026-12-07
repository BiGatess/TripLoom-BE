"""Delivery of committed payment receipts; no database lock spans SMTP I/O."""
from datetime import timedelta
from smtplib import SMTPDataError, SMTPRecipientsRefused, SMTPSenderRefused

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from accounts.mail import check_mail_config
from .models import PaymentReceipt


@transaction.atomic
def claim():
    now = timezone.now()
    # A stopped process may have delivered the message before recording the acknowledgement.
    PaymentReceipt.objects.filter(status="SENDING", claimed_at__lt=now-timedelta(minutes=10)).update(
        status="UNCERTAIN", error_kind="WorkerInterrupted")
    row = PaymentReceipt.objects.select_for_update(skip_locked=True).filter(
        status="QUEUED", next_attempt__lte=now).order_by("next_attempt", "pk").first()
    if row:
        row.status, row.claimed_at = "SENDING", now
        row.attempts += 1
        row.save(update_fields=["status", "claimed_at", "attempts"])
    return row


def message_for(payment, connection):
    b = payment.booking
    context = {"booking": b, "payment": payment, "hold": b.reservation,
               "amount": format(b.total, ",").replace(",", ".") + " đồng",
               "confirmed": timezone.localtime(payment.confirmed_at).strftime("%H:%M · %d/%m/%Y")}
    msg = EmailMultiAlternatives("TripLoom · Xác nhận thanh toán " + payment.code,
            render_to_string("bookings/receipt.txt", context), settings.DEFAULT_FROM_EMAIL,
            [b.customer_email], connection=connection)
    msg.attach_alternative(render_to_string("bookings/receipt.html", context), "text/html")
    return msg


def process_one():
    row = claim()
    if row is None:
        return False
    sending = False
    conn = None
    try:
        check_mail_config()
        conn = get_connection(fail_silently=False)
        msg = message_for(row.payment, conn)
        conn.open()
        sending = True
        delivered = msg.send()
        if delivered != 1:
            raise SMTPRecipientsRefused({})
    except Exception as exc:
        explicit_failure = isinstance(exc, (SMTPDataError, SMTPRecipientsRefused, SMTPSenderRefused))
        status = "UNCERTAIN" if sending and not explicit_failure else ("FAILED" if row.attempts >= 4 else "QUEUED")
        PaymentReceipt.objects.filter(pk=row.pk, status="SENDING").update(status=status, error_kind=type(exc).__name__,
                    next_attempt=timezone.now()+timedelta(minutes=2**row.attempts))
    else:
        PaymentReceipt.objects.filter(pk=row.pk, status="SENDING").update(status="SENT", sent_at=timezone.now(), error_kind="")
    finally:
        if conn:
            try:
                conn.close()
            except OSError:
                pass
    return True
