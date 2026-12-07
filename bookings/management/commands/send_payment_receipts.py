from time import sleep

from django.core.management.base import BaseCommand
from django.db import InterfaceError, OperationalError, close_old_connections, connections

from bookings.receipts import process_one


class Command(BaseCommand):
    help = "Gửi thư xác nhận đang chờ. Thêm --watch để tiếp tục xử lý."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true")

    def handle(self, *args, **options):
        while True:
            close_old_connections()
            try:
                if process_one():
                    continue
            except (OperationalError, InterfaceError):
                if not options["watch"]:
                    raise
                # A lost acknowledgement after SMTP is recovered as UNCERTAIN by claim().
                connections.close_all()
                self.stderr.write("Mất kết nối database. Worker sẽ kết nối lại.")
            if not options["watch"]:
                return
            sleep(5)
