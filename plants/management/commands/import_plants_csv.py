from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from plants.services import import_plants_from_csv


class Command(BaseCommand):
    help = 'Bulk import Pakistani plant knowledge-base entries from a CSV file (FR-X3).'

    def add_arguments(self, parser):
        parser.add_argument('csv_path', type=str, help='Path to UTF-8 CSV file of plants')

    def handle(self, *args, **options):
        csv_file = Path(options['csv_path'])
        if not csv_file.exists():
            raise CommandError(f"CSV file not found: {csv_file}")

        with csv_file.open('rb') as handle:
            stats = import_plants_from_csv(handle)

        self.stdout.write(
            self.style.SUCCESS(
                f"CSV import complete: created={stats['created']}, updated={stats['updated']}, skipped={stats['skipped']}"
            )
        )
