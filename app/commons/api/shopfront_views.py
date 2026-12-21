from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import NotFound

from classifications.models import Category, ClassificationUsage
from commons.access import can_act_for_sponsor
from commons.models import CommonsItem, Leaf
from commons.presentation import group_strip
from commons.services import validate_shop_place
from groups.capabilities import group_has_capability
from groups.models import Group
from writing.models import LeafPlacement
from writing.api.serializers import LeafPlacementSerializer


class ShopfrontView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, slug):
        # Human/client routes use the Group slug. Never choose a first match
        # if legacy data violates the intended global Group-slug rule.
        groups = list(Group.objects.filter(slug=slug, deleted_at__isnull=True,
                                           is_active=True).select_related('emblem')[:2])
        if len(groups) != 1 or not group_has_capability(groups[0], 'can__Offer'):
            raise NotFound('Shopfront not found.')
        group = groups[0]
        group_ct = ContentType.objects.get_for_model(Group)
        entries = list(CommonsItem.objects.filter(sponsor_content_type=group_ct,
            sponsor_object_id=group.pk, deleted_at__isnull=True).select_related('place__location')[:2])
        if len(entries) > 1:
            raise NotFound('The shop Place is not available.')
        place = entries[0].place if entries else None
        place_data = None
        if place is not None and place.deleted_at is None and place.location.deleted_at is None:
            place_data = {'id': str(place.pk), 'name': place.name,
                          'latitude': place.location.latitude, 'longitude': place.location.longitude}
            if group_has_capability(group, 'has__Location'):
                try:
                    validate_shop_place(entries[0])
                except ValidationError as exc:
                    raise NotFound('The shop Place is not available.') from exc
                place_data.update(address=place.location.address, hours=place.hours)
        category_ct = ContentType.objects.get_for_model(Category)
        categories = []
        for usage in group.categories.filter(deleted_at__isnull=True, classification_content_type=category_ct):
            category = usage.classification
            if category is not None and category.deleted_at is None:
                categories.append({'id': category.pk, 'slug': category.slug, 'name': category.title})
        placements = LeafPlacement.objects.filter(
            target_content_type=group_ct, target_object_id=group.pk, status='active',
            deleted_at__isnull=True, leaf__deleted_at__isnull=True, leaf__visibility='public',
        ).select_related('leaf__author', 'leaf__sponsor_content_type', 'placed_by',
                         'target_content_type').order_by('-appeared_at', '-created_at', '-pk')
        category_filter = request.query_params.get('category')
        if category_filter:
            ids = [row['id'] for row in categories
                   if row['slug'] == category_filter or str(row['id']) == category_filter]
            leaf_ids = list(ClassificationUsage.objects.filter(
                classification_client_content_type=ContentType.objects.get_for_model(Leaf),
                classification_content_type=category_ct, classification_object_id__in=ids,
                deleted_at__isnull=True,
            ).values_list('classification_client_object_id', flat=True))
            placements = placements.filter(leaf_id__in=leaf_ids)
        cards = []
        for placement in placements:
            owned = (placement.leaf.sponsor_content_type_id == group_ct.pk
                     and placement.leaf.sponsor_object_id == group.pk)
            if not owned and not can_act_for_sponsor(placement.placed_by, group):
                continue
            placement.target = group
            cards.append(placement)
        return Response({
            'header': {'slug': group.slug, 'name': group.title, 'tagline': group.tagline,
                       'banner_url': group.background_image_url, 'emblem': group_strip(group)},
            'place': place_data, 'categories': categories,
            'placements': LeafPlacementSerializer(cards, many=True, context={'request': request}).data,
        })
