from django.core.management.base import BaseCommand

from admin_drafts.services import expire_drafts


class Command(BaseCommand):
    help = "Expire inactive Admin drafts and remove their staged attachments."

    def add_arguments(self, parser):
        parser.add_argument("--batch-size", type=int, default=100)

    def handle(self, *args, **options):
        count = expire_drafts(batch_size=options["batch_size"])
        self.stdout.write(self.style.SUCCESS(f"Expired {count} Admin draft(s)."))
