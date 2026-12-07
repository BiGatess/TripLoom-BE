from time import sleep

from django.core.management.base import BaseCommand
from bookings.services import expire_batch


class Command(BaseCommand):
    help = "Giải phóng đơn quá hạn. Dùng --watch để kiểm tra liên tục mỗi 5 giây."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true")

    def handle(self, *args, **options):
        while True:
            count = expire_batch()
            if count or not options["watch"]:
                self.stdout.write(f"Expired bookings: {count}")
            if count == 100:
                continue
            if not options["watch"]:
                return
            sleep(5)
