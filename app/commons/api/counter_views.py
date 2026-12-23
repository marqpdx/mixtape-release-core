"""Authorized catalog projection for a Group's makers."""
from django.contrib.contenttypes.models import ContentType
from django.db.models import Case, CharField, Exists, OuterRef, Prefetch, Value, When
from rest_framework import generics, permissions, serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from commons.access import can_act_for_sponsor
from commons.models import Leaf
from groups.models import Group
from writing.models import LeafPlacement
from writing.api.serializers import LeafSerializer


class CatalogPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


class CatalogSerializer(LeafSerializer):
    state = serializers.CharField(source='catalog_state', read_only=True)
    placements = serializers.SerializerMethodField()

    class Meta(LeafSerializer.Meta):
        fields = [*LeafSerializer.Meta.fields, 'state', 'placements']

    def get_placements(self, leaf):
        return [{'id': str(row.pk), 'status': row.status, 'scheduled_for': row.scheduled_for,
                 'appeared_at': row.appeared_at} for row in leaf.catalog_placements]


class CounterCatalogView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = CatalogSerializer
    pagination_class = CatalogPagination

    def get_serializer_context(self):
        return {**super().get_serializer_context(), 'include_unshared_images': True}

    def get_queryset(self):
        groups = list(Group.objects.filter(slug=self.kwargs['slug'], deleted_at__isnull=True, is_active=True)[:2])
        if len(groups) != 1:
            raise NotFound('Group not found.')
        group = groups[0]
        if not can_act_for_sponsor(self.request.user, group):
            raise PermissionDenied('You cannot act for this Group.')
        placements = LeafPlacement.objects.filter(leaf_id=OuterRef('pk'), deleted_at__isnull=True)
        queryset = Leaf.objects.filter(sponsor_content_type=ContentType.objects.get_for_model(Group),
            sponsor_object_id=group.pk, deleted_at__isnull=True).annotate(
                has_active=Exists(placements.filter(status='active')),
                has_schedule=Exists(placements.filter(status='scheduled', appeared_at__isnull=True)),
            ).annotate(catalog_state=Case(When(has_active=True, then=Value('placed')),
                When(has_schedule=True, then=Value('scheduled')),
                When(published_at__isnull=True, then=Value('draft')),
                default=Value('placed'), output_field=CharField()))
        state = self.request.query_params.get('state')
        if state:
            if state not in ('draft', 'scheduled', 'placed'):
                raise ValidationError({'state': 'Use draft, scheduled or placed.'})
            queryset = queryset.filter(catalog_state=state)
        return queryset.select_related('author', 'image_file', 'audio_file', 'source_content_type').prefetch_related(
            Prefetch('placements', queryset=LeafPlacement.objects.filter(deleted_at__isnull=True)
                     .order_by('-created_at', '-pk'), to_attr='catalog_placements')).order_by('-updated_at', '-pk')
