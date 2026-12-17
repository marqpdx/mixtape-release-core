"""Bazaar permissions share sponsor and seller access predicates."""

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from rest_framework import permissions

from bazaar.access import can_manage_sales, is_sponsor_admin
from bazaar.sponsors import sponsor_content_type


class IsAuthenticated(permissions.IsAuthenticated):
    pass


class IsSponsorOrReadOnly(permissions.BasePermission):
    def has_object_permission(self, request, view, obj):
        return request.method in permissions.SAFE_METHODS or is_sponsor_admin(request.user, obj.sponsor)


class IsSponsor(permissions.BasePermission):
    def has_object_permission(self, request, view, obj):
        return is_sponsor_admin(request.user, obj.sponsor)


class IsBuyerOrVendor(permissions.BasePermission):
    def has_object_permission(self, request, view, obj):
        return obj.buyer == request.user or can_manage_sales(request.user, obj.offering.sponsor)


class IsBuyer(permissions.BasePermission):
    def has_object_permission(self, request, view, obj):
        return obj.buyer == request.user


class IsVendor(permissions.BasePermission):
    def has_object_permission(self, request, view, obj):
        offering = getattr(obj, 'offering', obj)
        return can_manage_sales(request.user, offering.sponsor)


class CanCreateOffering(permissions.BasePermission):
    def has_permission(self, request, view):
        if request.method != 'POST':
            return True
        sponsor_type = request.data.get('sponsor_type')
        sponsor_id = request.data.get('sponsor_id')
        if not sponsor_type or not sponsor_id:
            return True  # Serializer reports missing or invalid sponsors.
        try:
            sponsor = sponsor_content_type(sponsor_type).get_object_for_this_type(pk=sponsor_id)
        except (ObjectDoesNotExist, ValueError, ValidationError):
            return False
        return is_sponsor_admin(request.user, sponsor)
