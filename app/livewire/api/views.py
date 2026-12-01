# livewire/api/views.py

import time

import jwt
from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from chat.models import Conversation, ConversationParticipant


User = get_user_model()


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def livewire_token(request):
    now = int(time.time())
    claims = {
        "sub": str(request.user.id),
        "username": request.user.get_username(),
        "iat": now,
        "nbf": now,
        "exp": now + 60 * 30,  # 30 minutes; adjust as you like
        "iss": settings.LIVEWIRE_JWT_ISS,
        "aud": settings.LIVEWIRE_JWT_AUD,
    }
    from accounts import security
    source = security.claims_from_request(request)
    verified, assumption = security.validate_claims(source, request.user)
    if security.available():
        claims["security_v"] = 1
    claims.update(security.bound_claims(source))
    if verified:
        deadline = min(verified.expires_at, assumption.expires_at) if assumption else verified.expires_at
        claims["exp"] = min(claims["exp"], int(deadline.timestamp()))
    token = jwt.encode(
        claims,
        settings.LIVEWIRE_JWT_SECRET,
        algorithm=getattr(settings, "LIVEWIRE_JWT_ALG", "HS256"),
    )
    return Response({"token": token, "exp": claims["exp"]})



def _verify_ws_token(token: str) -> dict:
    """Verify the WS token minted for Socket.IO handshake."""
    return jwt.decode(
        token,
        settings.LIVEWIRE_JWT_SECRET,
        algorithms=[getattr(settings, "LIVEWIRE_JWT_ALG", "HS256")],
        issuer=getattr(settings, "LIVEWIRE_JWT_ISS", "mixtape"),
        audience=getattr(settings, "LIVEWIRE_JWT_AUD", "livewire"),
        options={"require": ["exp", "iat", "nbf", "iss", "aud"]},
    )


def _mint_service_token(
    user_id: str,
    scopes: list[str],
    conv: str | None = None,
    binding: dict | None = None,
    deadline: int | None = None,
) -> dict:
    """Mint a short-lived, scoped service token for Node->Django calls."""
    now = int(time.time())
    ttl = int(getattr(settings, "SERVICE_JWT_TTL_SECONDS", 600))
    claims = {
        "sub": user_id,
        "scopes": scopes,                 # e.g., ["chat:write"]
        "iat": now, "nbf": now, "exp": now + ttl,
        "iss": getattr(settings, "SERVICE_JWT_ISS", "mixtape"),
        "aud": getattr(settings, "SERVICE_JWT_AUD", "django-api"),
    }
    from accounts.security import available
    if available():
        claims["security_v"] = 1
    if binding:
        claims.update(binding)
    if deadline:
        claims["exp"] = min(claims["exp"], deadline)
    if conv:
        claims["conv"] = conv            # optional: bind token to a conversation
    token = jwt.encode(
        claims,
        settings.SERVICE_JWT_SECRET,
        algorithm=getattr(settings, "SERVICE_JWT_ALG", "HS256"),
    )
    return {"service_token": token, "exp": claims["exp"]}


@api_view(["POST"])
@permission_classes([AllowAny])  # we verify WS token ourselves here
def exchange_ws_for_service_token(request):
    """
    Body: { "ws_token": "<WS token from client>", "conv": "<optional conversation slug>" }
    Returns: { "service_token": "...", "exp": <unix> }
    """
    data = request.data or {}
    ws_token = data.get("ws_token")
    conv = data.get("conv")
    if not ws_token:
        return Response({"detail": "ws_token required"}, status=status.HTTP_400_BAD_REQUEST)

    try:
        ws_claims = _verify_ws_token(ws_token)
        uid = ws_claims.get("sub")
        uname = ws_claims.get("username")

        user_obj = None
        if uid is not None:
            try:
                user_obj = User.objects.get(pk=uid)
            except User.DoesNotExist:
                user_obj = None

        if user_obj is None and uname:
            try:
                user_obj = User.objects.get(**{User.USERNAME_FIELD: uname})
            except User.DoesNotExist:
                user_obj = None

        if user_obj is None:
            return Response({"detail": "user not found for WS token"}, status=401)

        if conv:
            try:
                conversation = Conversation.objects.get(slug=conv)
            except Conversation.DoesNotExist:
                return Response({"detail": "conversation not found"}, status=status.HTTP_404_NOT_FOUND)
            if not ConversationParticipant.objects.filter(
                conversation=conversation,
                user=user_obj,
            ).exists():
                return Response({"detail": "not a participant in this conversation"}, status=status.HTTP_403_FORBIDDEN)

        from accounts import security
        from rest_framework.exceptions import AuthenticationFailed
        if security.available() and ws_claims.get("security_v") != 1:
            raise AuthenticationFailed("Reconnect with a fresh websocket token.")
        verified, assumption = security.validate_claims(ws_claims, user_obj)
        if not user_obj.is_active or ws_claims.get("username") != user_obj.username:
            raise AuthenticationFailed("Invalid websocket identity.")
        deadline = None
        if verified:
            deadline = int((min(verified.expires_at, assumption.expires_at) if assumption else verified.expires_at).timestamp())
        result = _mint_service_token(
            user_id=str(user_obj.pk), scopes=["chat:write", "dispatch:write"], conv=conv,
            binding=security.bound_claims(ws_claims), deadline=deadline,
        )

        return Response(result, status=status.HTTP_200_OK)

    except jwt.PyJWTError as e:
        return Response({"detail": f"invalid ws token: {e}"}, status=status.HTTP_401_UNAUTHORIZED)
