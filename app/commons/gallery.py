"""Ordered LeafEntry photos, with a legacy cover and private-entry filtering."""

from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from commons.access import can_act_for_leaf
from commons.models import Leaf, LeafEntry
from files.models import StoredFile


def gallery_limit():
    return getattr(settings, 'COMMONS_MAX_LEAF_IMAGES', 10)


def gallery_prefetch():
    return Prefetch('entries', queryset=LeafEntry.objects.filter(kind='image', deleted_at__isnull=True)
        .select_related('image_file', 'thumbnail_file').order_by('position', 'pk'), to_attr='_gallery_entries')


def gallery_images(leaf, *, include_unshared=False):
    entries = getattr(leaf, '_gallery_entries', None)
    if entries is None:
        entries = list(leaf.entries.filter(kind='image', deleted_at__isnull=True)
                       .select_related('image_file', 'thumbnail_file').order_by('position', 'pk'))
    result = []
    for entry in entries:
        image = entry.image_file
        if image is None or image.deleted_at is not None or (not include_unshared and not entry.shared):
            continue
        thumbnail = entry.thumbnail_file
        if thumbnail is not None and thumbnail.deleted_at is not None:
            thumbnail = None
        item = {'id': str(entry.pk), 'position': len(result), 'image_file': str(image.pk),
                'image_url': image.url, 'thumbnail_file': str(thumbnail.pk) if thumbnail else None,
                'thumbnail_url': thumbnail.url if thumbnail else None}
        if include_unshared:
            item['shared'] = entry.shared
        result.append(item)
    if not entries and leaf.image_file is not None and leaf.image_file.deleted_at is None:
        result.append({'id': None, 'position': 0, 'image_file': str(leaf.image_file_id),
                       'image_url': leaf.image_file.url, 'thumbnail_file': None, 'thumbnail_url': None})
    return result


@transaction.atomic
def replace_gallery(*, leaf, images, actor):
    locked = Leaf.objects.select_for_update().get(pk=leaf.pk)
    if not can_act_for_leaf(actor, locked):
        raise PermissionDenied('You cannot edit this Leaf gallery.')
    if len(images) > gallery_limit():
        raise ValidationError({'images': f'At most {gallery_limit()} photos are allowed.'})
    entries = list(locked.entries.filter(kind='image', deleted_at__isnull=True).order_by('position', 'pk'))
    existing = {}
    allowed = {str(locked.image_file_id)} if locked.image_file_id else set()
    for entry in entries:
        if entry.image_file_id:
            existing.setdefault(str(entry.image_file_id), entry)
            allowed.add(str(entry.image_file_id))
        if entry.thumbnail_file_id:
            allowed.add(str(entry.thumbnail_file_id))
    ids = set()
    prepared = []
    seen = set()
    for image in images:
        full_id = str(image['image_file'])
        if full_id in seen:
            raise ValidationError({'images': 'Each full-size image may appear only once.'})
        seen.add(full_id)
        current = existing.get(full_id)
        thumbnail_id = image.get('thumbnail_file', current.thumbnail_file_id if current else None)
        thumbnail_id = str(thumbnail_id) if thumbnail_id else None
        legacy = (current is not None and current.thumbnail_file_id is None) or (
            not entries and full_id == str(locked.image_file_id))
        if thumbnail_id is None and not legacy:
            raise ValidationError({'images': 'Each new photo needs a thumbnail_file.'})
        if thumbnail_id == full_id:
            raise ValidationError({'images': 'Full-size and thumbnail files must be separate.'})
        ids.add(full_id)
        if thumbnail_id:
            ids.add(thumbnail_id)
        prepared.append((full_id, thumbnail_id, image.get('shared', current.shared if current else True), current))
    files = {str(item.pk): item for item in StoredFile.objects.filter(pk__in=ids, deleted_at__isnull=True)}
    if set(files) != ids or any(not item.file_type.startswith('image/') or (
            item.uploaded_by_id != actor.pk and key not in allowed) for key, item in files.items()):
        raise ValidationError({'images': 'Use your image uploads or files already in this Leaf gallery.'})
    retained = []
    for position, (full_id, thumbnail_id, shared, entry) in enumerate(prepared):
        if entry is None:
            entry = LeafEntry.objects.create(leaf=locked, kind='image', position=position,
                image_file=files[full_id], thumbnail_file=files.get(thumbnail_id), shared=shared)
        else:
            changes = {'position': position, 'thumbnail_file_id': files[thumbnail_id].pk if thumbnail_id else None, 'shared': shared}
            changed = [field for field, value in changes.items() if getattr(entry, field) != value]
            if changed:
                for field in changed:
                    setattr(entry, field, changes[field])
                entry.save(update_fields=[*changed, 'updated_at'])
        retained.append(entry.pk)
    locked.entries.filter(kind='image', deleted_at__isnull=True).exclude(pk__in=retained).update(deleted_at=timezone.now())
    first = files[prepared[0][0]] if prepared else None
    if locked.image_file_id != (first.pk if first else None):
        locked.image_file = first
        locked.save(update_fields=['image_file', 'updated_at'])
    leaf.image_file = first
    if hasattr(leaf, '_gallery_entries'):
        del leaf._gallery_entries
    getattr(leaf, '_prefetched_objects_cache', {}).pop('entries', None)
    return leaf
