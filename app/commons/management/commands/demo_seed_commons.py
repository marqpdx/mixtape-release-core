"""Small, removable Commons fixtures for the CTO's local UI work."""

from collections import Counter
from datetime import timedelta
from io import BytesIO
from hashlib import sha256
import json
from pathlib import Path

from PIL import Image, ImageDraw
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, default_storage
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models.deletion import Collector, ProtectedError
from django.db.models.signals import post_save
from django.utils import timezone

from bazaar.models import BazaarOffering
from bazaar.services import OfferingService
from commons.models import CommonsItem, Leaf, LeafEntry
from commons.services import capture_item, set_group_place
from files.models import StoredFile
from fundamentals.services.follow_service import follow_target
from groups.models import Group, GroupDecorator, GroupHasDecorator, GroupMembership
from groups.services.groups import GroupService
from tapestry.models import Location, Place
from writing.models import LeafPlacement, Seed
from writing.services import quick_post_leaf

MARKER = 'demo_seed_commons'
SHOPS = (
    ('vintage', 'Moss & Moth Vintage', '1812 SE Hawthorne Blvd, Portland, OR', 45.512, -122.647, '#927268'),
    ('ceramics', 'Fern Kiln Ceramics', '1425 NE Alberta St, Portland, OR', 45.559, -122.651, '#557c78'),
)


def require_local():
    database = connection.settings_dict
    name = str(database.get('NAME', ''))
    local_name = (name == 'crossroads_stage' or name.startswith('test_') or name.endswith(('_local', '_dev')))
    if (not settings.DEBUG or not getattr(settings, 'COMMONS_DEMO_LOCAL', False)
            or connection.vendor != 'postgresql' or not local_name
            or str(database.get('HOST', '')) not in ('', 'localhost', '127.0.0.1', '::1')
            or any(word in name.lower() for word in ('production', 'prod', 'live'))):
        raise CommandError('Demo seed requires DEBUG, COMMONS_DEMO_LOCAL and a loopback non-production PostgreSQL database.')
    root = Path(settings.MEDIA_ROOT).resolve()
    if (not root.name.startswith('demo_seed_') or not isinstance(default_storage, FileSystemStorage)
            or Path(default_storage.location).resolve() != root
            or settings.EMAIL_BACKEND != 'django.core.mail.backends.console.EmailBackend'
            or getattr(settings, 'CELERY_BROKER_URL', '') != 'memory://'):
        raise CommandError('Use the demo local settings: dedicated demo_seed_ media, filesystem storage, console mail and memory broker.')
    root.mkdir(parents=True, exist_ok=True)
    return root


class Command(BaseCommand):
    help = 'Seed local Commons shops; --purge removes only manifested demo rows and files.'

    def add_arguments(self, parser):
        action = parser.add_mutually_exclusive_group()
        action.add_argument('--purge', action='store_true')
        action.add_argument('--reset', action='store_true')
        parser.add_argument('--clear-generated-seeds', action='store_true',
            help='Remove only manifest-owned synthetic Seeds linked to demo pieces; preserve raw captures.')
        parser.add_argument('--photo-dir', type=Path,
            help='Offline photo pack with photos.json and processed 2048px/400px JPEGs.')

    def handle(self, *args, **options):
        self.root = require_local()
        self.manifest_path = self.root / f'{MARKER}_manifest.json'
        self.photo_dir = options.get('photo_dir')
        self.photos = {}
        if self.photo_dir:
            try:
                self.photos = json.loads((self.photo_dir / 'photos.json').read_text())
                if not isinstance(self.photos, dict):
                    raise ValueError('Photo manifest must be an object')
                for kind, *_ in SHOPS:
                    if not self.photos.get(kind):
                        raise ValueError('Missing shop photo selection')
                    for photo in self.photos[kind]:
                        for size in (2048, 400):
                            name = photo[str(size)]
                            if Path(name).name != name or not name.endswith('.jpg'):
                                raise ValueError('Photo filenames must be plain JPEG basenames')
                            with Image.open(self.photo_dir / name) as image:
                                if image.format != 'JPEG' or image.size != (size, size):
                                    raise ValueError('Photo pack must contain processed square JPEGs')
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise CommandError('Invalid offline photo pack; no data changed.') from exc
        self.clear_seeds = options.get('clear_generated_seeds', False)
        if options['purge'] or options['reset']:
            self.purge()
        if not options['purge']:
            self.seed()

    def load_manifest(self):
        database = str(connection.settings_dict['NAME'])
        if not self.manifest_path.exists():
            return {'marker': MARKER, 'database': database, 'rows': [], 'files': []}
        try:
            data = json.loads(self.manifest_path.read_text())
        except (ValueError, OSError) as exc:
            raise CommandError('Cannot read the demo manifest; refusing to infer ownership.') from exc
        if data.get('marker') != MARKER or data.get('database') != database:
            raise CommandError('Demo manifest belongs to another database or seed.')
        for path in data.get('files', []):
            candidate = Path(path)
            if candidate.parent != Path(MARKER) or not candidate.name.startswith(f'{MARKER}_') or candidate.suffix != '.jpg':
                raise CommandError('Invalid manifest media path; refusing any changes.')
        return data

    def lock(self):
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [2055612101])

    def owned(self, obj):
        key = [obj._meta.label_lower, str(obj.pk)]
        if key not in self.manifest['rows']:
            raise CommandError(f'Reserved demo identity collides with unmarked {obj._meta.label_lower}; refusing to modify it.')
        return obj

    def seed(self):
        created_files = []
        try:
            with transaction.atomic():
                self.lock()
                self.manifest = self.load_manifest()
                before = json.dumps(self.manifest, sort_keys=True)

                def record(sender, instance, created=False, **kwargs):
                    if created:
                        key = [instance._meta.label_lower, str(instance.pk)]
                        if key not in self.manifest['rows']:
                            self.manifest['rows'].append(key)

                post_save.connect(record, weak=False, dispatch_uid=MARKER)
                try:
                    self.make_dataset(created_files)
                    if self.clear_seeds:
                        self.clear_generated_seeds()
                    if self.photos:
                        self.manifest['photo_credits'] = self.photos
                finally:
                    post_save.disconnect(dispatch_uid=MARKER)
                after = json.dumps(self.manifest, sort_keys=True)
                if before != after:
                    self.manifest_path.write_text(json.dumps(self.manifest, indent=2) + '\n')
        except Exception:
            for path in created_files:
                default_storage.delete(path)
            raise
        self.stdout.write('Demo ready: 2 shops, 30 Leaves, 5 shoppers. No Stripe, email or push dispatched.')

    def user(self, suffix):
        username = f'{MARKER}_{suffix}'
        user, created = get_user_model().objects.get_or_create(username=username,
            defaults={'email': f'{username}@example.invalid', 'email_verified': True, 'is_active': True})
        self.owned(user)
        if created:
            user.set_unusable_password()
            user.save(update_fields=['password'])
        return user

    def image(self, owner, key, label, colour, size, created_files):
        name = f'{MARKER}_{key}_{size}.jpg'
        photo_bytes = None
        kind, number, *_ = key.split('_')
        if self.photos.get(kind):
            photo = self.photos[kind][(int(number) - 1) % len(self.photos[kind])]
            photo_bytes = (self.photo_dir / photo[str(size)]).read_bytes()
            name = f'{MARKER}_{key}_{size}_photo_{sha256(photo_bytes).hexdigest()[:12]}.jpg'
        path = f'{MARKER}/{name}'
        stored = StoredFile.objects.filter(file_path=path).first()
        if stored is not None:
            self.owned(stored)
        if not default_storage.exists(path):
            if photo_bytes is None:
                image = Image.new('RGB', (400, 400), colour)
                draw = ImageDraw.Draw(image)
                draw.text((28, 180), label, fill='white')
                draw.text((28, 210), 'COMMONS DEMO', fill='white')
                image = image.resize((size, size), Image.Resampling.LANCZOS)
                output = BytesIO()
                image.save(output, format='JPEG', quality=85)
                photo_bytes = output.getvalue()
            saved = default_storage.save(path, ContentFile(photo_bytes))
            if saved != path:
                default_storage.delete(saved)
                raise CommandError('Unexpected demo media name collision.')
            created_files.append(path)
            if path not in self.manifest['files']:
                self.manifest['files'].append(path)
        elif stored is None and path not in self.manifest['files']:
            raise CommandError('Unmarked media occupies a demo path; refusing to overwrite it.')
        if stored is None:
            stored = StoredFile.objects.create(file_path=path, file_name=name, file_type='image/jpeg',
                file_size=default_storage.size(path), uploaded_by=owner, source=MARKER)
        return stored

    def make_dataset(self, created_files):
        ct = ContentType.objects.get_for_model(Group)
        shops = []
        for kind, title, address, latitude, longitude, colour in SHOPS:
            owner = self.user(f'{kind}_owner')
            slug = f'demo-seed-commons-{kind}'
            candidates = list(Group.objects.filter(slug=slug)[:2])
            if len(candidates) > 1:
                raise CommandError('Ambiguous reserved demo shop slug.')
            group = self.owned(candidates[0]) if candidates else GroupService.create_group(
                title=title, slug=slug, group_type='community', created_by=owner,
                description='Made-up local demo shop; not a real business.')
            shops.append(group)
            for code in ('isA__Business', 'has__Location'):
                try:
                    decorator = GroupDecorator.objects.get(code=code)
                except GroupDecorator.DoesNotExist as exc:
                    raise CommandError('Commons capability reference data is missing; run the existing migrations first.') from exc
                link, _ = GroupHasDecorator.objects.get_or_create(group=group, decorator=decorator)
                self.owned(link)
            entries = list(CommonsItem.objects.filter(sponsor_content_type=ct, sponsor_object_id=group.pk))
            if len(entries) > 1:
                raise CommandError('Demo shop has more than one map entry.')
            if entries:
                item = self.owned(entries[0])
                place = self.owned(item.place)
            else:
                location = Location.objects.create(address=address, latitude=latitude, longitude=longitude)
                place = Place.objects.create(name=f'{title} (demo)', location=location, hours='Tue-Sat 11am-6pm; Sun noon-4pm')
                item = capture_item(owner, title=f'{title} demo map entry', sponsor=group)
                set_group_place(group=group, place=place, user=owner)
            for index in range(15):
                key = f'{kind}_{index + 1:02d}'
                label = f'{"Vintage piece" if kind == "vintage" else "Ceramic piece"} {index + 1:02d}'
                body = f'{label}\nGenerated placeholder for {title}. [{MARKER}:{key}]'
                leaf = Leaf.objects.filter(author=owner, body_text=body).first()
                if leaf is not None:
                    self.owned(leaf)
                    self.add_gallery(leaf, owner, key, label, colour, index, created_files)
                    continue
                full = self.image(owner, key, label, colour, 2048, created_files)
                self.image(owner, key, label, colour, 400, created_files)
                leaf = quick_post_leaf(author=owner, sponsor=group, body_text=body, kind='image',
                                       image_file=full, publish=index < 12)
                leaf.place = place
                leaf.state = 'closed' if index < 12 else 'open'
                leaf.save(update_fields=['place', 'state', 'updated_at'])
                LeafEntry.objects.create(leaf=leaf, kind='image', position=0, image_file=full, shared=True)
                self.add_gallery(leaf, owner, key, label, colour, index, created_files)
                if index < 12:
                    scheduled = timezone.now() + timedelta(days=index - 8) if index >= 9 else None
                    LeafPlacement.objects.create(leaf=leaf, placed_by=owner, target_content_type=ct,
                        target_object_id=group.pk, status='scheduled' if scheduled else 'active',
                        scheduled_for=scheduled, visibility='public')
                if index % 3 != 2:
                    offering = OfferingService.create_offering(sponsor=group, title=label, shape='product',
                        asset=leaf, price_amount=1800 + index * 500, submitted_by=owner, author=owner)
                    if index < 12:
                        OfferingService.publish_offering(offering)
        for index in range(5):
            shopper = self.user(f'shopper_{index + 1}')
            targets = shops if index % 2 == 0 else [shops[index % 2]]
            for group in targets:
                follow, _ = follow_target(follower=shopper, target=group, daily_cap=5)
                self.owned(follow)

    def add_gallery(self, leaf, owner, key, label, colour, index, created_files):
        from commons.gallery import replace_gallery
        images = []
        for angle in range(1 + index % 5):
            photo_key = key if angle == 0 else f'{key}_angle_{angle + 1}'
            full = self.image(owner, photo_key, f'{label} / {angle + 1}', colour, 2048, created_files)
            thumbnail = self.image(owner, photo_key, f'{label} / {angle + 1}', colour, 400, created_files)
            images.append({'image_file': str(full.pk), 'thumbnail_file': str(thumbnail.pk)})
        replace_gallery(leaf=leaf, images=images, actor=owner)

    def clear_generated_seeds(self):
        """Remove the old loader's provenance copies, never intentional captures."""
        expected = {tuple(row) for row in self.manifest['rows']}
        seed_ids = [pk for label, pk in expected if label == Seed._meta.label_lower]
        removed_ids = set()
        for seed in Seed.objects.filter(pk__in=seed_ids).select_for_update():
            leaves = list(Leaf.objects.filter(origin_seed=seed))
            matching = [leaf for leaf in leaves if (Leaf._meta.label_lower, str(leaf.pk)) in expected
                and leaf.author_id == seed.author_id and leaf.body_text == seed.body_text
                and f'[{MARKER}:' in leaf.body_text]
            if not matching or not seed.author.username.startswith(f'{MARKER}_'):
                continue
            if len(matching) != len(leaves):
                raise CommandError('Generated Seed has references outside the demo; no cleanup performed.')
            self.assert_owned_deletion(seed, expected)
            removed_ids.add(str(seed.pk))
            seed.delete()
        self.manifest['rows'] = [row for row in self.manifest['rows']
            if not (row[0] == Seed._meta.label_lower and row[1] in removed_ids)]
        self.stdout.write(f'Removed {len(removed_ids)} generated fixture Seeds; intentional captures preserved.')

    def assert_owned_deletion(self, obj, expected):
        collector = Collector(using='default')
        try:
            collector.collect([obj])
        except ProtectedError as exc:
            raise CommandError('Purge refused: demo rows have protected dependants. No rows were removed.') from exc
        for model, objects in collector.data.items():
            if any((model._meta.label_lower, str(item.pk)) not in expected for item in objects):
                raise CommandError(f'Purge would affect unmarked {model._meta.label_lower}; no rows removed.')
        for queryset in collector.fast_deletes:
            if any((queryset.model._meta.label_lower, str(pk)) not in expected for pk in queryset.values_list('pk', flat=True)):
                raise CommandError('Purge would cascade into unmarked rows; no rows removed.')
        for (field, _), batches in collector.field_updates.items():
            for batch in batches:
                if any((field.model._meta.label_lower, str(item.pk)) not in expected for item in batch):
                    raise CommandError('Purge would change unmarked references; no rows removed.')

    def purge(self):
        with transaction.atomic():
            self.lock()
            if not self.manifest_path.exists() and get_user_model().objects.filter(username__startswith=f'{MARKER}_').exists():
                raise CommandError('Demo users exist without their manifest; refusing to infer which rows to delete.')
            manifest = self.load_manifest()
            expected = {tuple(row) for row in manifest['rows']}
            users = [pk for model, pk in expected if model == get_user_model()._meta.label_lower]
            media_ids = [pk for model, pk in expected if model == StoredFile._meta.label_lower]
            if StoredFile.objects.filter(file_path__in=manifest['files']).exclude(pk__in=media_ids).exists():
                raise CommandError('Demo media is referenced by an unmarked file record; purge refused.')
            # This membership GFK is also removed by the User pre-delete signal.
            memberships = GroupMembership.objects.filter(member_content_type=ContentType.objects.get_for_model(get_user_model()),
                                                          member_object_id__in=users)
            if any((item._meta.label_lower, str(item.pk)) not in expected for item in memberships):
                raise CommandError('Demo users have unmarked memberships; purge refused.')
            counts = Counter()
            for label, pk in reversed(manifest['rows']):
                model = apps.get_model(label)
                obj = model._base_manager.filter(pk=pk).first()
                if obj is None:
                    continue
                self.assert_owned_deletion(obj, expected)
                _, removed = model._base_manager.filter(pk=pk).delete()
                counts.update(removed)
        for path in manifest['files']:
            if not path.startswith(f'{MARKER}/{MARKER}_') or '..' in Path(path).parts:
                raise CommandError('Invalid manifest media path; refusing file deletion.')
            default_storage.delete(path)
        self.manifest_path.unlink(missing_ok=True)
        self.stdout.write('Purged demo rows: ' + json.dumps(dict(sorted(counts.items()))))
