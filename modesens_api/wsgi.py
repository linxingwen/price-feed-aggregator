"""WSGI config for modesens-etl-demo."""

import os
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "modesens_api.settings")
application = get_wsgi_application()
