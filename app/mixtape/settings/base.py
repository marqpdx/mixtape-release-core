# mixtape/settings/base.py

import os
from datetime import timedelta
from pathlib import Path

import environ
from dotenv import load_dotenv


# Build paths inside the project like this: BASE_DIR / 'subdir'.
# BASE_DIR = Path(__file__).resolve().parent.parent
BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(os.path.join(BASE_DIR, ".env"))

# TODO - sort this: https://django-environ.readthedocs.io/en/latest/quickstart.html
env = environ.Env(
    ON_SERVER=(bool, True),
    LOGGING_LEVEL=(str, "INFO"),
    DEBUG=(bool, False)
)

# The repo is public: no personal address in code. Set both in the environment.
SITE_ADMIN_EMAIL = os.getenv("SITE_ADMIN_EMAIL", "")
CONTACT_NOTIFICATION_EMAIL = os.getenv("CONTACT_NOTIFICATION_EMAIL", "")

DEFAULT_FROM_EMAIL = "Crossroads <connect@crossroads.place>"

PROSPECTS_NOTIFY_EMAIL = os.getenv("PROSPECTS_NOTIFY_EMAIL", "")

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")

# Field-level encryption (Fernet/AES-128-CBC). Used by EncryptedTextField.
# Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
FIELD_ENCRYPTION_KEY = os.getenv("FIELD_ENCRYPTION_KEY")

# Sourcework Google OAuth
SOURCEWORK_GOOGLE_OAUTH_CLIENT_CONFIG_JSON = os.getenv("SOURCEWORK_GOOGLE_OAUTH_CLIENT_CONFIG_JSON", "")
SOURCEWORK_GOOGLE_OAUTH_CLIENT_SECRETS_FILE = os.getenv("SOURCEWORK_GOOGLE_OAUTH_CLIENT_SECRETS_FILE", "")

# Pause Folio local tending without interrupting capture or transcription.
# Set false in production until local generation has sufficient memory.
FOLIO_AUTO_TENDING_ENABLED = env.bool("FOLIO_AUTO_TENDING_ENABLED", default=True)

# AI / Initiatives
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
AI_PROVIDER = os.getenv("AI_PROVIDER", "anthropic")

# Atrium Dialogues (ST-3 Part B): every turn runs on the runtime worker as the
# Dialogue owner's own account. Each Dialogue gets a fixed, empty working directory
# under this root (default: <tmp>/atrium-dialogues), so the CLI can resume its session.
ATRIUM_DIALOGUE_ROOT = os.getenv("ATRIUM_DIALOGUE_ROOT", "")

# The Course interview (build plan unit D1; a bound experiment inside ST-2): off unless a Course's slug is
# named here, comma-separated. One hard-wired folder is copied for the agent to read; see earthlab/interview_service.py.
COURSE_INTERVIEW_COURSE_SLUGS = tuple(
    s.strip() for s in os.getenv("COURSE_INTERVIEW_COURSE_SLUGS", "").split(",") if s.strip()
)

# D2 (staging): the Course interview's agent may change its own copy of the folder (never trial/ itself).
# Off unless this is "1": with it off an interview is read-only, exactly as before. Needs the host's Dialogue
# folder in the runtime group (puddlejump zz/build-plan-course-interview-in-mixtape-2026-12-09.md, section 11).
COURSE_INTERVIEW_STAGING = os.getenv("COURSE_INTERVIEW_STAGING", "").strip().lower() in ("1", "true", "yes")

# Optional: a folder inside Puddlejump (relative to PUDDLEJUMP_PATH) for the interview to read instead of the default
# trial/ folder, to try the interview on another set of files. Reset the interview after changing it.
COURSE_INTERVIEW_SOURCE_DIR = os.getenv("COURSE_INTERVIEW_SOURCE_DIR", "").strip()


# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/4.2/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
# SECRET_KEY = 'django-insecure-=voin^2bh$c%_azyddk3kdk3kdk22s1dv-#_x_8xu9+7vkouk*p-$d0'

# SECURITY WARNING: don't run with debug turned on in production!
# DEBUG = True

ALLOWED_HOSTS = []

# ============================================================================
# QDRANT & INKWELL AI SERVICES
# ============================================================================
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")

# Ariadne's dedicated Qdrant collection, decided 2026-10-09 (build spec §2),
# isolated from Stackroom's member-facing collection(s). Name reserved here;
# NOT created yet -- Qdrant collections are vector-size-bound at creation
# (see mixtape-release-stackroom/app/stackroom/qdrant/client.py), and the
# embedding model/dimension choice is still open (build spec §17.3). Create
# it only once that's decided, to avoid a premature collection needing a
# teardown/recreate.
ARIADNE_QDRANT_COLLECTION = os.getenv("ARIADNE_QDRANT_COLLECTION", "ariadne_corpus")

INKWELL_BASE_URL = os.getenv(
    "INKWELL_BASE_URL",
    "https://inkwell.crossroads.place",  # default if not set
).rstrip("/")
INKWELL_SERVICE_JWT_SECRET = os.getenv("INKWELL_SERVICE_JWT_SECRET")
INKWELL_SERVICE_JWT_AUD    = os.getenv("INKWELL_SERVICE_JWT_AUD", "django-inkwell")
INKWELL_OCR_TIMEOUT_SECONDS = int(os.getenv("INKWELL_OCR_TIMEOUT_SECONDS", "240"))
INKWELL_SHAPING_TIMEOUT_SECONDS = int(os.getenv("INKWELL_SHAPING_TIMEOUT_SECONDS", "240"))
OCR_SPIKE_ENABLED = env.bool("OCR_SPIKE_ENABLED", default=False)
OCR_SPIKE_LOCAL_ENGINES = os.getenv("OCR_SPIKE_LOCAL_ENGINES", "tesseract,paddleocr")
# The OCR spike reads its recipe Shape from Contour, like Catalyst (CTO, 2026-10-29;
# ADR-0061 D9). Its old default, puddlejump/zz/shape-library, no longer exists, so it
# had been running on its built-in copy. Same default as CONTOUR_ROOT below.
OCR_SPIKE_SHAPE_LIBRARY_ROOT = os.getenv(
    "OCR_SPIKE_SHAPE_LIBRARY_ROOT",
    os.getenv("CONTOUR_ROOT", str((BASE_DIR / ".." / ".." / "puddlejump" / "reference" / "contour").resolve())),
)
OCR_SPIKE_PDF_RENDERER = os.getenv("OCR_SPIKE_PDF_RENDERER", "pdftoppm")
OCR_SPIKE_PDFTOPPM_CMD = os.getenv("OCR_SPIKE_PDFTOPPM_CMD", "pdftoppm")
OCR_SPIKE_PDF_DPI = int(os.getenv("OCR_SPIKE_PDF_DPI", "220"))
OCR_SPIKE_MAX_PDF_PAGES = int(os.getenv("OCR_SPIKE_MAX_PDF_PAGES", "20"))
OCR_SPIKE_PDF_RENDER_TIMEOUT_SECONDS = int(os.getenv("OCR_SPIKE_PDF_RENDER_TIMEOUT_SECONDS", "180"))

# Contour's manifest root for Catalyst's Shape Library adapter (HD-6, CTO,
# 2026-10-23). Defaults to the sibling-checkout path the loader always
# assumed; no production deploy step exists yet to put Contour there
# (ADR-0061 D9/OQ2 — Blue's finding, 2026-10-23).
CONTOUR_ROOT = os.getenv(
    "CONTOUR_ROOT",
    str((BASE_DIR / ".." / ".." / "puddlejump" / "reference" / "contour").resolve()),
)

# Ariadne — direct filesystem read of the Puddlejump repo, decided 2026-10-09
# (decisions/ariadne/ariadne-build-spec.md §2). Not through Stackroom's
# canon-bundle-replica MCP path.
ARIADNE_PUDDLEJUMP_PATH = os.getenv(
    "ARIADNE_PUDDLEJUMP_PATH",
    # Mechanical fix (2026-11-04, P6 handoff row 3): this default resolved
    # to mixtape-release-core/puddlejump, not the sibling checkout --
    # corpus.py's own fallback already walks up two levels like
    # CONTOUR_ROOT above; this default now agrees with it.
    str((BASE_DIR / ".." / ".." / "puddlejump").resolve()),
)
CLIO_KEEPER_ROUTE_TIMEOUT_SECONDS = int(os.getenv("CLIO_KEEPER_ROUTE_TIMEOUT_SECONDS", "15"))

# Application definition

# ============================================================================
# PHASE 1: MINIMAL INSTALLED_APPS (Authentication + Profiles Only)
# ============================================================================
# Removed apps: ai, chat, writing, groups, assets, identity, and many others
# These will be added back incrementally in future phases
# ============================================================================

INSTALLED_APPS = [
    "django_otp",
    # Django core
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_filters",
    "django_extensions",

    # Third-party
    "corsheaders",          # CORS handling for frontend
    "rest_framework",       # Django REST Framework
    "rest_framework_simplejwt",  # JWT authentication
    "oauth2_provider",      # OAuth2 authorization server
    "storages",            # S3 and cloud storage support

    # Local - MINIMAL for Phase 1
    "business",        # Small business hub (Supplier, SupplyRequest, FixItem)
    "accounts",        # Authentication (JWT, login, /auth/me)
    "activity",        # User activity tracking and notifications
    "almanac",         # Events and calendar system
    "appearance",      # Themes and such
    "assets",          # Asset management (deferred to Phase 2)
    "bazaar",          # E-commerce and payments
    "chat",            # Chat app, socket.io
    "classifications", # Tags and categories system
    "commons",         # Crossroads Commons atlas (curated initiatives)
    "concord",         # Audio transcription and interpretation (Whisper, EchoLine)
    "contexts",        # Context management
    "dispatch",        # Collaborative writing (yjs-based real-time editing)
    "earthlab",        # EarthLab learning/course system
    "feedback",        # Beacon + feedback system
    "files",           # Canonical stored files
    "fundamentals",    # BaseModel (timestamps, soft delete)
    "gristmill",       # Import and Promotion system
    "groups",          # Group model, GroupMembership, Invitations (Phase 2)
    "identity",        # Emblems etc..
    "inkwell",         # AI services, RAG, synopsis generation
    "lanternmail",     # Newsletter and email campaigns
    "lists",           # Lightweight text-first lists for Mill/Grist
    "mindmap",         # Spatial graph mind maps
    "ops",             # SysAdmin / Ops dashboard backend
    "profiles",        # UserProfile, Member API
    "projects",        # Project boards and tasks
    "publishing",      # Universal publishing system (BaseVersion, ContentPlacement)
    "spellbook",       # Shared spell dictionary for writing tools
    # "stackroom.apps.StackroomConfig",  # Stackroom integration
    "threadworks",     # Threadworks forums and discussions
    "broadcast",       # GroupBroadcast — steward-authored group notifications
    "users",           # CustomUser, Role models
    "utils",           # Utility functions and helpers
    "worksessions",    # Work Sessions (Artifact Stream Authoring)
    "writing",         # Writing app
    "prospects",       # Prospect intake — small business CRM
    "atelier",         # Atelier — intermediate shaping layer
    "initiatives",     # Initiatives — group-scoped AI-assisted inquiry sessions
    "surfaces",        # Surface profiles — ADR-0064, agents carried by a Surface
    "workbench",       # Workbench curation — WorkingItem assembly and promotion
    "curation",        # Django-native Collection curation layer (CP5)
    "puddlejump",      # Puddlejump — personal and group file library
    "distribution",    # External distribution — Source channels, PublishEvent, ShareRecord
    "switchboard",     # Switchboard proxy — async tool submission surface
    "reading",         # Reading — Dart annotations and ReadingStats
    "relations",       # Universal Relationship Fabric (ADR-0042)
    "living_book",     # Living Book — structured collaborative reading (ADR-0042 Phase 3)
    "console",         # Console — re-entry control surface
    "studio",          # Studio — unified member and group admin surface
    "clio",            # Clio — ambient intelligence layer (ClioState)
    "recurring_action", # RecurringAction — recurring operational nudges
    "scrap",           # Scrap — ad hoc capture primitive
    "drop",            # Drop — named ephemeral group knowledge packets
    "sprig",           # Sprig — mobile relational capture affordance (Mobile Capture ADR B)
    "bridge",          # Bridge — live gathering infrastructure (Bridge/Continuity ADR)
    "atrium",          # Atrium — personal AI session surface (AtriumSession, AtriumSessionEntry)
    "orchestration",   # Orchestration — governed verbs and Install specimens
    "tapestry",        # Tapestry — Place stub (CM-0, commons-adr.md D17); full GIS deferred
    "media_capture",   # MediaCapture — screencast & media ingestion pipeline (Bridge Phase D)
    "catalyst",        # Catalyst — per-tenant Codex provisioning and activation
    "tenant_runtime",  # TenantRuntime — shared per-tenant AI subprocess service layer
    "sourcework",      # Sourcework - SourceGrant, provisional things, and Working Sets
    "folio",           # Folio — Inception + Hildegard materiality prototype (Phase 0)
    "storyboard",      # Storyboard — shared arrangement layer (Storyboard/StoryboardItem), Fiction first consumer
    "heddle",          # Heddle — shared interpretation service (ADR-0061); Shuttle is its first caller
    "shuttle",         # Shuttle — fast, curated publishing to Tapestry (ADR-0058); packet contract only (SH-7a)
]

if OCR_SPIKE_ENABLED:
    INSTALLED_APPS.append("ocr_spike")  # OCR Spike — isolated local-first recognition pilot

ARIADNE_ENABLED = env.bool("ARIADNE_ENABLED", default=False)
if ARIADNE_ENABLED:
    INSTALLED_APPS.append("ariadne")  # Ariadne — Puddlejump concept-discovery PoC (decisions/ariadne/); P4-P6 schema + API, superuser-only

INSTALLED_APPS += ["rest_framework_simplejwt.token_blacklist"]

# ============================================================================
# DEFERRED APPS (Add back in later phases):
# - Phase 2: 'identity' (avatars), 'assets' (file storage)
# - Phase 3: 'groups', 'members' (if needed)
# - Phase 4+: 'ai', 'chat', 'writing', 'activity', 'almanac', 'classifications',
#             'contact', 'content', 'contexts', 'dispatch', 'earthlab',
#             'lantern', 'library', 'threadworks', 'utils'
# ============================================================================


# ============================================================================
# GROUPS
# ============================================================================
MIXTAPE_DEFAULT_GROUP_NAME = os.getenv("MIXTAPE_DEFAULT_GROUP_NAME", "Crossroads")
MIXTAPE_DEFAULT_GROUP_SLUG = os.getenv("MIXTAPE_DEFAULT_GROUP_SLUG", "crossroads")
MIXTAPE_DEFAULT_GROUP_UUID_NAMESPACE = os.getenv("MIXTAPE_DEFAULT_GROUP_UUID_NAMESPACE", "mixtape://default-group")

OPS_APPLICATION_SURFACES = {}
OPS_LIVEWIRE_MONITOR = {}
OPS_BACKUP_MONITORS = {}
PUDDLEJUMP_PATH = None


# ============================================================================
# LIVEWIRE (WebSocket/Real-time - Deferred to Phase 4+)
# ============================================================================
# LIVEWIRE_JWT_SECRET = os.getenv("LIVEWIRE_JWT_SECRET")
# LIVEWIRE_JWT_ALG = os.getenv("LIVEWIRE_JWT_ALG", "HS256")
# LIVEWIRE_JWT_ISS = os.getenv("LIVEWIRE_JWT_ISS", "mixtape")
# LIVEWIRE_JWT_AUD = os.getenv("LIVEWIRE_JWT_AUD", "livewire")
# LIVEWIRE_URL = os.getenv("LIVEWIRE_URL", "ws://127.0.0.1:5001")


# ============================================================================
# SERVICE JWT (Microservices - Deferred to Phase 4+)
# ============================================================================
# SERVICE_JWT_SECRET = os.getenv("SERVICE_JWT_SECRET")
# SERVICE_JWT_ALG = os.getenv("SERVICE_JWT_ALG", "HS256")
# SERVICE_JWT_ISS = os.getenv("SERVICE_JWT_ISS", "mixtape")
# SERVICE_JWT_AUD = os.getenv("SERVICE_JWT_AUD", "django-api")
# SERVICE_JWT_TTL_SECONDS = int(os.getenv("SERVICE_JWT_TTL_SECONDS", "600"))


# User info
AUTH_USER_MODEL = "users.CustomUser"

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",                  # 🔍 Handles CORS first to avoid preflight issues
    "django.middleware.security.SecurityMiddleware",          # 🛡️ Security headers like HSTS
    "django.contrib.sessions.middleware.SessionMiddleware",   # 🗂️ Session management for user sessions
    "django.middleware.common.CommonMiddleware",              # 🔄 Basic middleware like GZip, Conditional GET
    "django.middleware.csrf.CsrfViewMiddleware",              # 🔒 CSRF protection middleware
    "django.contrib.auth.middleware.AuthenticationMiddleware",# 🔑 Populates `request.user` ✅
    "django_otp.middleware.OTPMiddleware",
    "accounts.security_sessions.PrivilegedSessionMiddleware",
    "mixtape.middleware.TenantMiddleware",                    # 🏢 Resolves request.tenant from subdomain
    # 'users.middleware.AuthorizationMiddleware',               # 🚀 Our custom Authorization Middleware 🔥
    "django.contrib.messages.middleware.MessageMiddleware",   # ✉️ Flash messages for users
    "django.middleware.clickjacking.XFrameOptionsMiddleware", # ❌ Prevents clickjacking
]

# RolePermissionMiddleware goes after AuthenticationMiddleware because it needs the request.user.
# It goes before any view logic, so unauthorized access is blocked early.
# It allows us to fail fast and reduce load on DRF.

ROOT_URLCONF = "mixtape.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(BASE_DIR, "templates")],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "mixtape.wsgi.application"



# ============================================================================
# FILE STORAGE (Deferred to Phase 2)
# ============================================================================
# Using default Django file storage (local filesystem) for Phase 1
# Will add S3/cloud storage in Phase 2 when we implement image uploads
# ============================================================================
# DEFAULT_FILE_STORAGE = 'storages.backends.s3boto3.S3Boto3Storage'
AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID", "admin")
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY")
AWS_S3_SIGNATURE_VERSION = os.getenv("AWS_S3_SIGNATURE_VERSION", "s3v4")
AWS_S3_ENDPOINT_URL = os.getenv("AWS_S3_ENDPOINT_URL", "http://localhost:9000")
AWS_STORAGE_BUCKET_NAME = os.getenv("AWS_STORAGE_BUCKET_NAME", "mixtape-assets")
AWS_S3_REGION_NAME = os.getenv("AWS_S3_REGION_NAME", "us-east-1")
AWS_S3_USE_SSL = os.getenv("AWS_S3_USE_SSL", "false").lower() == "true"

STORAGES = {
    "default": {
        "BACKEND": "storages.backends.s3.S3Storage",
        # If you want, you can pass options here instead of via AWS_*,
        # but the classic AWS_* settings are fine too.
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}


# ============================================================================
# EARTHLAB (Deferred to Phase 4+)
# ============================================================================
# EARTHLAB_AUTO_CREATE_DEFAULT_CHAT = False


# ============================================================================
# LISTMONK (Deferred to Phase 3+)
# ============================================================================
# Email campaign settings - will add back when we implement newsletters
# LISTMONK_BASE_URL = os.getenv('LISTMONK_BASE_URL')
# LISTMONK_AUTH = (
#     os.getenv('LISTMONK_USERNAME'),
#     os.getenv('LISTMONK_PASSWORD')
# )



# Password validation
# https://docs.djangoproject.com/en/4.2/ref/settings/#auth-password-validators


AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

# Django default is 3 days (259200). 24 hours is standard practice.
PASSWORD_RESET_TIMEOUT = 86400


EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = "in-v3.mailjet.com"
EMAIL_PORT = "587"
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD")
EMAIL_USE_TLS = True


LISTMONK_BASE_URL = os.getenv("LISTMONK_BASE_URL", "")
LISTMONK_API_USER = os.getenv("LISTMONK_API_USER", "")
LISTMONK_API_TOKEN = os.getenv("LISTMONK_API_TOKEN", "")
LISTMONK_TIMEOUT = int(os.environ.get("LISTMONK_TIMEOUT", "10"))
LISTMONK_PUBLIC_URL = os.getenv("LISTMONK_PUBLIC_URL", LISTMONK_BASE_URL)
LISTMONK_INVITE_TEMPLATE_ID = os.getenv("LISTMONK_INVITE_TEMPLATE_ID")
LISTMONK_BROADCAST_TEMPLATE_ID = os.getenv("LISTMONK_BROADCAST_TEMPLATE_ID")  # required for email broadcasts


# Service JWT auth, for Stackroom, ...
SERVICE_JWT_ALG = os.getenv("SERVICE_JWT_ALG", "HS256")
SERVICE_JWT_ISS = os.getenv("SERVICE_JWT_ISS", "mixtape")
SERVICE_JWT_AUD_IR = os.getenv("SERVICE_JWT_AUD_IR", "django-ir")  # <-- Phase 1.2 audience

STACKROOM_BASE_URL = os.getenv("STACKROOM_BASE_URL", "http://127.0.0.1:8012")

# Core -> Stackroom (handoff-2026-12-10-opie-stackroom-key-split.md; Opie's
# review F1). Its own Stackroom-only secret, never SERVICE_JWT_SECRET: that
# one secret verifies every internal caller of core, and Stackroom's other
# callers must not hold it. Stackroom keeps one value per caller, picked by
# the `kid` header (STACKROOM_SERVICE_JWT_SECRET_CORE on its side). Unset
# means every Stackroom call fails closed, never a fall back.
STACKROOM_SERVICE_JWT_SECRET = os.getenv("STACKROOM_SERVICE_JWT_SECRET")
STACKROOM_SERVICE_JWT_KID = os.getenv("STACKROOM_SERVICE_JWT_KID", "core")

# Ariadne Cass-to-Crossroads result flow (decisions/ariadne/
# build-plan-cass-to-crossroads-result-flow.md) -- only set on Cass, where
# `ariadne_publish_review` runs; unused on Crossroads itself.
CROSSROADS_BASE_URL = os.getenv("CROSSROADS_BASE_URL")

# Atrium read-only bridge (Stage 1/1b, decisions/atrium-adr/atrium-readonly-bridge-addendum.md)
# ATRIUM_CANON_USER_ID is the Stackroom canon-bundle owner (the CTO's personal
# Puddlejump canon replica) — not a Mixtape Django User pk. Must match whatever
# STACKROOM_USER_ID the puddlejump/tools/post-push.sh ingest hook used.
ATRIUM_CANON_USER_ID = os.getenv("ATRIUM_CANON_USER_ID", "00000000-0000-0000-0000-000000000001")

# Read-only codebase roots Atrium's read_file/grep tools are scoped to.
ATRIUM_CODEBASE_ROOTS = {
    "mixtape-release-core": (BASE_DIR / ".." ).resolve(),
    "mixtape-release-frontend": (BASE_DIR / ".." / ".." / "mixtape-release-frontend").resolve(),
}

# Switchboard async proxy
SWITCHBOARD_DEFAULT_TENANT_ID = os.getenv("SWITCHBOARD_DEFAULT_TENANT_ID", "00000000-0000-0000-0000-000000000001")
SWITCHBOARD_DEFAULT_TENANT_NAMESPACE = os.getenv("SWITCHBOARD_DEFAULT_TENANT_NAMESPACE", "platform:crossroads")


# Internationalization
# https://docs.djangoproject.com/en/4.2/topics/i18n/

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

# Commons pilot: the CTO/L supplies the real centre and bounds. These are
# explicit placeholders; Lens reads remain empty until placeholder is false.
COMMONS_DEFAULT_AREA = 'portland'
COMMONS_AREAS = {
    'portland': {
        'name': 'Crossroads Commons: Portland',
        'centre': [0.0, 0.0],
        'bounds': [[0.0, 0.0], [0.0, 0.0]],
        'timezone': 'America/Los_Angeles',
        'placeholder': True,
    },
}

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/4.2/howto/static-files/

STATIC_URL = "/static/"
APPEND_SLASH=False

# ============================================================================
# SPONSOR MODELS (Polymorphic Content)
# ============================================================================
# Used by BaseContent for polymorphic sponsor relationships
# Maps token strings to model labels for content type resolution
# ============================================================================
SPONSOR_MODELS = {
    "member": AUTH_USER_MODEL,
    "group":  "groups.Group",
}

# REST Framework Configuration
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "oauth2_provider.contrib.rest_framework.OAuth2Authentication",  # OAuth2 first — returns None gracefully if token isn't OAuth
        "accounts.api.authentication.DenylistJWTAuthentication",        # JWT with JTI denylist check (auth11 H-05)
        # "rest_framework.authentication.SessionAuthentication",          # Session for Django admin/browsable API
    ),

    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],

    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.LimitOffsetPagination",
    "PAGE_SIZE": 10,


    # why one might want SessionAuth (see above)

    # Why you might enable SessionAuthentication
    # 1) “I want to hit the API from the browser without wiring JWT everywhere”
    # You log into /admin/ (or Django’s login) and now your browser has a session cookie.
    # With SessionAuthentication, API requests from that same browser session “just work” (no Bearer token needed).
    # Super convenient when you’re iterating fast.
    # etc.


    # ============================================================================
    # DEFERRED: Filtering (Phase 2+)
    # ============================================================================
    # "DEFAULT_FILTER_BACKENDS": [
    #     "django_filters.rest_framework.DjangoFilterBackend",
    #     "rest_framework.filters.OrderingFilter",
    # ],

    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],

    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/min",
        "user": "300/min",
        "login": "5/min",
        "signup": "10/min",
        "password_reset": "5/min",
        "token_refresh": "30/min",
        "intake": "30/min",
        "intake_upload": "10/min",
        "invite": "10/min",
        "assume": "10/min",
        "logout": "10/min",
    },

}

IMPERSONATION_MAX_SECONDS = 3600  # 1 hour; enforced in ExitAssumeUserView

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "cache_table",
    }
}

ACCESS_TOKEN_SIGNING_KEY = os.getenv("ACCESS_TOKEN_SIGNING_KEY")

# JWT Settings
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=5),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=30),
    "SIGNING_KEY": ACCESS_TOKEN_SIGNING_KEY,
     "ALGORITHM": "HS256",
}

SIMPLE_JWT.update({
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
})


# JWT_COOKIE_NAME = os.getenv("JWT_COOKIE_NAME", "refresh_token")
# JWT_COOKIE_SECURE = os.getenv("JWT_COOKIE_SECURE", "false").lower() in ("1", "true", "yes")
# JWT_COOKIE_SAMESITE = os.getenv("JWT_COOKIE_SAMESITE", "Lax")

JWT_COOKIE_NAME = os.getenv("JWT_COOKIE_NAME", "refresh_token")
JWT_COOKIE_SECURE = os.getenv("JWT_COOKIE_SECURE", "false").lower() in ("1","true","yes")
JWT_COOKIE_SAMESITE = os.getenv("JWT_COOKIE_SAMESITE", "Lax")  # "Lax" locally

SERVICE_JWT_SECRET = os.getenv("SERVICE_JWT_SECRET")
SERVICE_JWT_ALG = os.getenv("SERVICE_JWT_ALG", "HS256")
SERVICE_JWT_ISS = os.getenv("SERVICE_JWT_ISS", "mixtape")
SERVICE_JWT_AUD = os.getenv("SERVICE_JWT_AUD", "django-api")
SERVICE_JWT_TTL_SECONDS = int(os.getenv("SERVICE_JWT_TTL_SECONDS", "600"))

# Ariadne Cass-to-Crossroads publish flow (decisions/ariadne/
# build-plan-cass-to-crossroads-result-flow.md, Headnote 2026-11-07) --
# its own secret, never SERVICE_JWT_SECRET: that one secret verifies every
# internal service token, so a copy of it on Cass would let anyone there
# mint a production token for any service and scope. Held only by Cass
# and Crossroads; unset on either means the import endpoint refuses every
# request (fail closed), not a fall back to SERVICE_JWT_SECRET.
ARIADNE_PUBLISH_JWT_SECRET = os.getenv("ARIADNE_PUBLISH_JWT_SECRET")
ARIADNE_PUBLISH_JWT_ALG = os.getenv("ARIADNE_PUBLISH_JWT_ALG", "HS256")
ARIADNE_PUBLISH_JWT_ISS = os.getenv("ARIADNE_PUBLISH_JWT_ISS", "cass-ariadne")
ARIADNE_PUBLISH_JWT_AUD = os.getenv("ARIADNE_PUBLISH_JWT_AUD", "crossroads-ariadne-import")
ARIADNE_PUBLISH_JWT_TTL_SECONDS = int(os.getenv("ARIADNE_PUBLISH_JWT_TTL_SECONDS", "300"))

# P6a Concept lookup via Switchboard (handoff-2026-11-05-blue-ariadne-p9-live-
# p6a-folio-review.md row 2) moved onto SWITCHBOARD_CORE_JWT_SECRETS below
# as a 5th scoped endpoint, 2026-11-10 (ADR-0064 AC-5a). CONCEPT_LOOKUP_JWT_AUD
# removed with it.

# ADR-0064 AC-5, core -> Cass's Switchboard (decisions/surface-profile-adr/
# surface-profile-status.md, 2026-11-10 Headnote). The mirror image of
# ARIADNE_PUBLISH_JWT_SECRET above: there Cass mints and Crossroads verifies;
# here Crossroads (this settings module) mints and Cass's Switchboard
# verifies (app/services/argus_run_auth.py in mixtape-release-switchboard).
# Deliberately not SERVICE_JWT_SECRET: that one secret authenticates every
# internal caller of *core* (chat, dispatch, Inkwell, Livewire) and is never
# used in this direction. Its own secret, held only by Crossroads and Cass;
# unset means every mint attempt fails loudly rather than falling back.
ARGUS_RUN_JWT_SECRET = os.getenv("ARGUS_RUN_JWT_SECRET")
ARGUS_RUN_JWT_ALG = os.getenv("ARGUS_RUN_JWT_ALG", "HS256")
ARGUS_RUN_JWT_ISS = os.getenv("ARGUS_RUN_JWT_ISS", "crossroads-core")
ARGUS_RUN_JWT_AUD = os.getenv("ARGUS_RUN_JWT_AUD", "cass-switchboard-argus")
ARGUS_RUN_JWT_TTL_SECONDS = int(os.getenv("ARGUS_RUN_JWT_TTL_SECONDS", "120"))

# ADR-0064 AC-5a, the client side (zz/_handoffs/handoff-2026-11-11-blue-
# ac5-client-and-dispatch.md): core -> Cass's Switchboard for the two
# argus.* tools. Unset by default, same convention as CROSSROADS_BASE_URL
# above -- this is genuinely not provisioned until AC-3's tunnel exists, so
# there's no safe localhost default to fall back to. Dispatch (surfaces.
# services.argus_switchboard_client) treats unset the same as unreachable.
ARGUS_SWITCHBOARD_URL = os.getenv("ARGUS_SWITCHBOARD_URL")

# ADR-0064 AC-5a, Switchboard -> core (CTO-approved direction, 2026-11-10,
# resolving the gap Blue flagged while building ARGUS_RUN_JWT_SECRET above).
# Replaces SERVICE_JWT_SECRET for exactly the five Switchboard-facing calls
# named in app/switchboard/auth.py's docstring. Deliberately not one shared
# secret: Crossroads' own Switchboard and Cass's (once AC-1 deploys it)
# each hold their own secret value, keyed by `kid` in the token header, so
# revoking one deployment's credential never requires rotating the
# other's (Puddlejump's AC-5a review). Unset or an unrecognized kid means
# refuse, never a fall back to SERVICE_JWT_SECRET.
SWITCHBOARD_CORE_JWT_SECRETS = {
    kid: secret
    for kid, secret in {
        "crossroads-switchboard": os.getenv("SWITCHBOARD_CORE_JWT_SECRET_CROSSROADS"),
        "cass-switchboard": os.getenv("SWITCHBOARD_CORE_JWT_SECRET_CASS"),
    }.items()
    if secret
}
SWITCHBOARD_CORE_JWT_ALG = os.getenv("SWITCHBOARD_CORE_JWT_ALG", "HS256")
SWITCHBOARD_CORE_JWT_ISS = os.getenv("SWITCHBOARD_CORE_JWT_ISS", "mixtape")
SWITCHBOARD_CORE_JWT_AUD = os.getenv("SWITCHBOARD_CORE_JWT_AUD", "switchboard-core")

LIVEWIRE_JWT_SECRET = os.getenv("LIVEWIRE_JWT_SECRET")
LIVEWIRE_JWT_ALG = os.getenv("LIVEWIRE_JWT_ALG", "HS256")
LIVEWIRE_JWT_ISS = os.getenv("LIVEWIRE_JWT_ISS", "mixtape")
LIVEWIRE_JWT_AUD = os.getenv("LIVEWIRE_JWT_AUD", "livewire")
LIVEWIRE_INTERNAL_URL = os.getenv("LIVEWIRE_INTERNAL_URL", "http://127.0.0.1:5001")

# Bridge / LiveKit
LIVEKIT_API_KEY = os.getenv("LIVEKIT_API_KEY", "devkey")
LIVEKIT_API_SECRET = os.getenv("LIVEKIT_API_SECRET", "devsecret")
LIVEKIT_URL = os.getenv("LIVEKIT_URL", "ws://localhost:7880")
LIVEKIT_ROOM_TOKEN_TTL_SECONDS = int(os.getenv("LIVEKIT_ROOM_TOKEN_TTL_SECONDS", str(60 * 60 * 4)))
LIVEWIRE_NOTIFY_SECRET = os.getenv("LIVEWIRE_NOTIFY_SECRET", "")  # shared secret for /notify endpoint

# ============================================================================
# OAUTH2 PROVIDER SETTINGS (django-oauth-toolkit)
# ============================================================================
# Makes Mixtape an OAuth2 authorization server for desktop/mobile apps
# ============================================================================

OAUTH2_PROVIDER = {
    # Access token expires in 1 hour
    "ACCESS_TOKEN_EXPIRE_SECONDS": 3600,

    # Refresh token expires in 30 days
    "REFRESH_TOKEN_EXPIRE_SECONDS": 60 * 60 * 24 * 30,

    # Rotate refresh tokens on use
    "ROTATE_REFRESH_TOKEN": True,

    # Allowed grant types
    "ALLOWED_GRANT_TYPES": [
        "authorization_code",  # Standard OAuth2 flow for desktop/mobile
        "refresh_token",       # Allow token refresh
    ],

    # PKCE is required for public clients (desktop apps)
    "PKCE_REQUIRED": True,

    # Scopes available to OAuth2 clients
    "SCOPES": {
        "read": "Read access to your data",
        "write": "Write access to your data",
        "puddlejump": "Access to your Puddlejump library",
    },

    # Default scopes if none specified
    "DEFAULT_SCOPES": ["read", "write", "puddlejump"],

    # Use custom user model
    "OAUTH2_BACKEND_CLASS": "oauth2_provider.oauth2_backends.OAuthLibCore",

    # Allow application to be confidential or public
    "APPLICATION_MODEL": "oauth2_provider.Application",

    # Request approval prompt
    "REQUEST_APPROVAL_PROMPT": "auto",  # Only prompt if not previously approved

    # Allow custom URI schemes for desktop app callbacks (e.g. puddlejump://callback)
    "ALLOWED_REDIRECT_URI_SCHEMES": ["https", "http", "puddlejump"],
}

# OAuth2 login redirect — uses DRF's built-in session login view
LOGIN_URL = "/api-auth/login/"

# Default primary key field type
# https://docs.djangoproject.com/en/4.2/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# CORS defaults (safe for local dev)
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOW_CREDENTIALS = True

CORS_ALLOW_HEADERS = [
    'accept',
    'accept-encoding',
    'authorization',
    'content-type',
    'dnt',
    'origin',
    'user-agent',
    'x-csrftoken',
    'x-requested-with',
]

CORS_ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:3001",
    "http://localhost:3010",    # ← Mixtape Release Frontend (Phase 1)
    "http://localhost:3011",
    "http://localhost:4200",
    "http://localhost:8081",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:3001",
    "http://127.0.0.1:3010",    # ← Mixtape Release Frontend (Phase 1)
    "http://127.0.0.1:3011",
    "http://127.0.0.1:3020",
    "http://127.0.0.1:4200",
    "http://127.0.0.1:8081",
    "http://localhost:8011",
    "http://127.0.0.1:8011",

]



# # CORS
# CORS_ORIGIN_ALLOW_ALL = False
# CORS_ALLOW_CREDENTIALS = True

# CORS_ALLOWED_ORIGINS = [
#     "http://localhost:3000",
#     "http://localhost:3001",
#     "http://localhost:4200",
#     "http://localhost:8081",
#     "http://127.0.0.1:4200",
#     "http://127.0.0.1:3000",
#     "http://127.0.0.1:19006",
#     "https://crossroads-dashboard.vercel.app",
# ]

CSRF_TRUSTED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3010",
    "http://127.0.0.1:3010",
    "http://localhost:3011",
    "http://127.0.0.1:3011",
]

# CSRF_TRUSTED_ORIGINS = [
#     "http://localhost:3000",
#     "http://localhost:3001",
#     "http://localhost:4200",
#     "http://localhost:8081",
#     "http://127.0.0.1:4200",
#     "http://127.0.0.1:3000",
#     "http://127.0.0.1:19006",
#     'https://crossroads.network',
#     'https://api.crossroads.network',
#     'https://crossroads-dashboard.vercel.app/',
# ]



# ---------------------------------------------------------------------------
# Catalyst client intake form (pilot)
# Set False to disable POST /api/public/client-intake — returns 404.
# ---------------------------------------------------------------------------
INTAKE_FORM_ENABLED = True

# ---------------------------------------------------------------------------
# Catalyst Codex root — local filesystem path where per-tenant Codex
# directories are initialized and managed. Each tenant gets a subdirectory
# named by slug: {CATALYST_CODEX_ROOT}/{slug}/
#
# Must be a real POSIX path (not S3/SeaweedFS) — git runs here.
# Stash handles binary assets; zip exports of the Codex are uploaded to Stash.
# Override in local.py / production.py as needed.
# ---------------------------------------------------------------------------
CATALYST_CODEX_ROOT = BASE_DIR / "catalyst_codex"

# Path to the mixtape-release-catalyst seed repo (CORE + FIXTURE source).
# Override in local.py to point at your local checkout.
# Example: CATALYST_SEED_PATH = Path("/Users/you/Sites/ml/active/mixtape/release/mixtape-release-catalyst")
CATALYST_SEED_PATH = None


LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,

    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {name} {module} {message}",
            "style": "{",
        },
        "simple": {
            "format": "{levelname} {message}",
            "style": "{",
        },
        # Colors for status-coded server lines + (optionally) other console output
        "colored_server": {
            "()": "colorlog.ColoredFormatter",
            "format": "{log_color}{message}{reset}",
            "style": "{",
            "log_colors": {
                # After your filter runs, it rewrites the effective "level" by status code
                "DEBUG": "cyan",
                "INFO": "green",          # 2xx
                "WARNING": "yellow",      # you can map 3xx here if you want
                "ERROR": "red",           # 4xx
                "CRITICAL": "bold_red",   # 5xx
            },
        },
        # Colored but still “structured” for your app logs
        "colored_verbose": {
            "()": "colorlog.ColoredFormatter",
            "format": "{log_color}{levelname} {asctime} {name} {module} {message}{reset}",
            "style": "{",
            "log_colors": {
                "DEBUG": "cyan",
                "INFO": "white",
                "WARNING": "yellow",
                "ERROR": "red",
                "CRITICAL": "bold_red",
            },
        },
    },

    "filters": {
        # You said you added mixtape/logging.py with this filter
        "http_status_to_level": {
            "()": "mixtape.logging.HTTPStatusToLevelFilter",
        },
    },

    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
        "console_simple": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
        "console_colored": {
            "class": "logging.StreamHandler",
            "formatter": "colored_verbose",
        },
        # Only used for django runserver request lines (the “GET /... 404 ...” output)
        "server_colored": {
            "class": "logging.StreamHandler",
            "formatter": "colored_server",
            "filters": ["http_status_to_level"],
        },
    },

    # Root is “everything else”; keep it sane + structured.
    # Leave propagate=True in most loggers unless you really want to silence them.
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },

    "loggers": {
        # Django's internal logs (not request lines)
        "django": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },

        # This is THE runserver request logger
        # It prints: "GET /path HTTP/1.1" 404 56
        # and your filter will colorize by status.
        "django.server": {
            "handlers": ["server_colored"],
            "level": "INFO",
            "propagate": False,
        },

        # Optional: DB query logging (leave off unless debugging)
        # "django.db.backends": {
        #     "handlers": ["console_simple"],
        #     "level": "DEBUG",
        #     "propagate": False,
        # },

        # --- Your app loggers ---
        # If you want them colored and readable:
        "activity": {
            "handlers": ["console_colored"],
            "level": "INFO",
            "propagate": False,
        },
        # Your earlier choice: warn+ only (keep it, but still structured)
        "accounts": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },

        # If you have a general project logger you use everywhere:
        "mixtape": {
            "handlers": ["console_colored"],
            "level": "INFO",
            "propagate": False,
        },
    },
}




"""
Django settings for mixtape project.

Generated by 'django-admin startproject' using Django 4.2.3.

For more information on this file, see
https://docs.djangoproject.com/en/4.2/topics/settings/

For the full list of settings and their values, see
https://docs.djangoproject.com/en/4.2/ref/settings/
"""


# Compatibility code can be deployed before CTO enrollment/enforcement activation.
AUTH_SECURITY_ENABLED = os.getenv("AUTH_SECURITY_ENABLED", "false").lower() == "true"
PRIVILEGED_2FA_ENFORCED = os.getenv("PRIVILEGED_2FA_ENFORCED", "false").lower() == "true"
OAUTH2_PROVIDER["OAUTH2_VALIDATOR_CLASS"] = "accounts.security_oauth.VerifiedOAuth2Validator"
