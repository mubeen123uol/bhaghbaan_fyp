import io
import logging
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)


def optimize_catalog_media(
    media_root,
    max_bytes=450_000,
    max_dim=1200,
    quality=82,
    subdirs=('plants', 'products', 'diseases'),
):
    """Compress oversized catalog JPEG/PNG assets in-place while preserving filenames."""
    root = Path(media_root)
    scanned = 0
    optimized = 0
    bytes_saved = 0

    for subdir in subdirs:
        target_dir = root / subdir
        if not target_dir.exists():
            continue

        for path in target_dir.rglob('*'):
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix not in {'.jpg', '.jpeg', '.png'}:
                continue

            scanned += 1
            try:
                original_size = path.stat().st_size
            except OSError:
                continue

            if original_size <= max_bytes:
                continue

            tmp_path = path.with_name(f'.{path.name}.opt.tmp')
            try:
                with Image.open(path) as opened:
                    img = ImageOps.exif_transpose(opened)
                    img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

                    buf = io.BytesIO()
                    if suffix in {'.jpg', '.jpeg'}:
                        if img.mode in ('RGBA', 'LA', 'P'):
                            rgba = img.convert('RGBA')
                            background = Image.new('RGB', rgba.size, (255, 255, 255))
                            background.paste(rgba, mask=rgba.getchannel('A'))
                            rgb_img = background
                        elif img.mode != 'RGB':
                            rgb_img = img.convert('RGB')
                        else:
                            rgb_img = img
                        rgb_img.save(
                            buf,
                            format='JPEG',
                            quality=quality,
                            optimize=True,
                            progressive=True,
                        )
                    else:
                        target_mode = 'RGBA' if 'A' in img.getbands() else 'RGB'
                        png_img = img if img.mode == target_mode else img.convert(target_mode)
                        png_img.save(buf, format='PNG', optimize=True)

                out_bytes = buf.getvalue()
                if len(out_bytes) < original_size:
                    tmp_path.write_bytes(out_bytes)
                    os.replace(tmp_path, path)
                    optimized += 1
                    bytes_saved += original_size - len(out_bytes)
            except Exception as exc:
                logger.warning('Failed to optimize media asset %s: %s', path, exc)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

    return {
        'scanned': scanned,
        'optimized': optimized,
        'bytes_saved': bytes_saved,
    }


class Command(BaseCommand):
    help = 'Compress oversized plant, product, and disease images in MEDIA_ROOT.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--max-kb',
            type=int,
            default=450,
            help='Optimize images larger than this size in kilobytes (default: 450).',
        )
        parser.add_argument(
            '--max-dim',
            type=int,
            default=1200,
            help='Maximum width or height in pixels (default: 1200).',
        )
        parser.add_argument(
            '--quality',
            type=int,
            default=82,
            help='JPEG compression quality (default: 82).',
        )

    def handle(self, *args, **options):
        max_bytes = max(1, options['max_kb']) * 1000
        stats = optimize_catalog_media(
            settings.MEDIA_ROOT,
            max_bytes=max_bytes,
            max_dim=options['max_dim'],
            quality=options['quality'],
        )
        saved_mb = stats['bytes_saved'] / (1024 * 1024)
        self.stdout.write(
            self.style.SUCCESS(
                f"Scanned {stats['scanned']} catalog images; optimized {stats['optimized']} files "
                f"(saved {saved_mb:.2f} MB)."
            )
        )
