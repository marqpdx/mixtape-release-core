from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound
from writing.api.serializers import LeafSerializer
from commons.lenses import area_leaves


class AreaLensView(generics.ListAPIView):
    permission_classes = [permissions.AllowAny]
    serializer_class = LeafSerializer

    def get_queryset(self):
        try:
            return area_leaves(self.request.query_params.get('area'))
        except ValueError as exc:
            raise NotFound(str(exc)) from exc
