# writing/api/streams_views.py

from rest_framework import generics, permissions

from fundamentals.services.follow_service import get_following_ids
from commons.models import Leaf

from .serializers import LeafSerializer


class StreamsView(generics.ListAPIView):
    """
    GET /api/writing/streams → chronological feed from followed users.
    No algorithmic logic. Pure chronological from explicit follows.
    """
    serializer_class = LeafSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        from writing.follow_feed import stream_leaves
        return stream_leaves(self.request.user)

    def filter_queryset(self, queryset):
        # The feed is already scoped and ordered by release time; it is a list
        # because a repost can legitimately contain the same Leaf twice.
        return queryset
