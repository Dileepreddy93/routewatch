import os
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")
application = get_wsgi_application()

from django.conf import settings
from whitenoise import WhiteNoise

application = WhiteNoise(application)
if (settings.UI_DIST / "assets").is_dir():
    application.add_files(str(settings.UI_DIST / "assets"), prefix="assets/")
