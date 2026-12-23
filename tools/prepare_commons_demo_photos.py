"""Download six curated free Unsplash demo photos; keep only sized JPEG derivatives.

Run with core's env/bin/python tools/prepare_commons_demo_photos.py OUTPUT_DIR.
This creates an offline photo pack; it never connects to Django or a database.
"""
from io import BytesIO
import json
import html
import re
from pathlib import Path
import sys
import subprocess
from urllib.parse import urlsplit

from PIL import Image, ImageOps

PHOTOS = {
    'vintage': [
        ('gLBENb1GmK4', 'Clint McKoy', 'A lamp and a chair'),
        ('Qec7g-5Xipg', 'Valentin Karisch', 'Vintage armchair and lamp'),
        ('pSVYyO-XlJk', 'Irene Kredenets', 'Brown leather bag'),
    ],
    'ceramics': [
        ('CipURjPCXOo', 'Katja Vogt', 'Two handmade ceramic mugs'),
        ('NPPIq1XFdck', 'Vladimir Gladkov', 'Ceramic cups and vase'),
        ('IJZY2yXYsp8', 'Angèle Kamp', 'Ceramic mugs and bowls'),
    ],
}
PHOTO_PATHS = {
    'gLBENb1GmK4': 'a-lamp-and-a-chair-gLBENb1GmK4',
    'Qec7g-5Xipg': 'vintage-armchair-and-lamp-in-dimly-lit-room-Qec7g-5Xipg',
    'pSVYyO-XlJk': 'brown-leather-bag-pSVYyO-XlJk',
    'CipURjPCXOo': 'two-white-ceramic-mug-CipURjPCXOo',
    'NPPIq1XFdck': 'white-and-brown-ceramic-bowls-NPPIq1XFdck',
    'IJZY2yXYsp8': 'flatlay-photo-of-ceramic-mugs-and-bowls-IJZY2yXYsp8',
}


def fetch(url):
    return subprocess.run(['curl', '--fail', '--silent', '--show-error', '--max-time', '45', url],
        check=True, stdout=subprocess.PIPE).stdout


def main(directory):
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for kind, photos in PHOTOS.items():
        manifest[kind] = []
        for index, (photo_id, photographer, description) in enumerate(photos, 1):
            page = f'https://unsplash.com/photos/{PHOTO_PATHS[photo_id]}'
            row = {'photo_id': photo_id, 'photographer': photographer, 'page_url': page,
                'license_url': 'https://unsplash.com/license', 'description': description}
            names = {str(size): f'{kind}-{index}-{size}.jpg' for size in (2048, 400)}
            if not all((directory / name).exists() for name in names.values()):
                markup = fetch(page).decode('utf-8')
                match = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', markup)
                if not match:
                    raise ValueError('Public photo page did not provide an image')
                source_url = urlsplit(html.unescape(match.group(1)))
                if source_url.scheme != 'https' or source_url.hostname != 'images.unsplash.com':
                    raise ValueError('Unexpected photo host')
                data = fetch(f'https://images.unsplash.com{source_url.path}?fm=jpg&w=2048&fit=max&q=85')
                if len(data) > 20 * 1024 * 1024:
                    raise ValueError('Photo exceeded the demo download limit')
                with Image.open(BytesIO(data)) as source:
                    image = ImageOps.exif_transpose(source).convert('RGB')
                    for size, name in names.items():
                        ImageOps.fit(image, (int(size), int(size)), method=Image.Resampling.LANCZOS).save(
                            directory / name, format='JPEG', quality=85)
            row.update(names)
            manifest[kind].append(row)
            print(f'{kind}: {description} — {photographer}')
    (directory / 'photos.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'Offline demo photo pack ready: {directory}')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Usage: prepare_commons_demo_photos.py OUTPUT_DIR')
    main(Path(sys.argv[1]))
