import csv
import io
from django.db import transaction
from .models import Plant


def _parse_bool(val, default=False):
    if val is None:
        return default
    s = str(val).strip().lower()
    if s in ('1', 'true', 'yes', 'y'):
        return True
    if s in ('0', 'false', 'no', 'n'):
        return False
    return default


def _parse_int(val, default):
    try:
        return max(1, int(str(val).strip()))
    except (TypeError, ValueError):
        return default


def import_plants_from_csv(file_obj):
    """
    Bulk import or update Plant knowledge-base entries from UTF-8 CSV.
    Required columns: name_en, name_ur, scientific_name.
    """
    raw = file_obj.read()
    if isinstance(raw, bytes):
        text = raw.decode('utf-8-sig')
    else:
        text = raw

    reader = csv.DictReader(io.StringIO(text))
    valid_categories = {c[0] for c in Plant.CATEGORY_CHOICES}
    created_count = 0
    updated_count = 0
    skipped_count = 0

    with transaction.atomic():
        for row in reader:
            sci = (row.get('scientific_name') or '').strip()
            name_en = (row.get('name_en') or '').strip()
            name_ur = (row.get('name_ur') or '').strip()
            if not sci or not name_en or not name_ur:
                skipped_count += 1
                continue

            cat = (row.get('category') or 'ORNAMENTAL').strip().upper()
            if cat not in valid_categories:
                cat = 'ORNAMENTAL'

            defaults = {
                'name_en': name_en,
                'name_ur': name_ur,
                'name_roman': (row.get('name_roman') or '').strip(),
                'category': cat,
                'description_en': (row.get('description_en') or f"{name_en} botanical profile.").strip(),
                'description_ur': (row.get('description_ur') or f"{name_ur} کی تفصیل۔").strip(),
                'watering_interval_days': _parse_int(row.get('watering_interval_days'), 3),
                'fertilizer_interval_days': _parse_int(row.get('fertilizer_interval_days'), 30),
                'pruning_season': (row.get('pruning_season') or '').strip(),
                'sunlight_requirement': (row.get('sunlight_requirement') or 'Full Sun').strip(),
                'is_indoor_suitable': _parse_bool(row.get('is_indoor_suitable'), False),
                'climate_notes_pakistan': (row.get('climate_notes_pakistan') or '').strip(),
            }
            _, created = Plant.objects.update_or_create(
                scientific_name=sci,
                defaults=defaults,
            )
            if created:
                created_count += 1
            else:
                updated_count += 1

    return {'created': created_count, 'updated': updated_count, 'skipped': skipped_count}
