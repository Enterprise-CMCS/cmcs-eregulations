from django.core.management.base import BaseCommand, CommandError

from admin_drafts.services import expire_drafts


class Command(BaseCommand):
    help = "Delete inactive Admin drafts and their staged attachments."

    def add_arguments(self, parser):
        parser.add_argument("--batch-size", type=int, default=100)

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        if batch_size <= 0:
            raise CommandError("--batch-size must be greater than zero")
        count = expire_drafts(batch_size=batch_size)
        self.stdout.write(self.style.SUCCESS(f"Deleted {count} Admin draft(s)."))
