"""
URL configuration for StepsWeb project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
import os
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import HttpResponse
from django.urls import path, include

from integrations.urls import public as integrations_public
from prep.urls import api as prep_api, public as prep_public, ui as prep_ui
from squads.urls import api as squads_api, public as squads_public


def sw_view(request):
    sw_path = os.path.join(settings.BASE_DIR, 'static', 'sw.js')
    with open(sw_path) as f:
        content = f.read()
    response = HttpResponse(content, content_type='application/javascript; charset=utf-8')
    # Never cache the worker itself: a stale copy keeps serving stale files
    response['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response['CDN-Cache-Control'] = 'no-store'
    return response


urlpatterns = [
    path('sw.js', sw_view, name='sw'),
    path('admin/', admin.site.urls),
    path('internal/', include('console.urls')),
    path('accounts/', include('allauth.urls')),
    path('board/api/prep/', include(prep_ui)),
    path('board/', include('board.urls')),
    path('squads/api/', include(squads_api)),
    *squads_public,
    *integrations_public,
    path('api/prep/', include(prep_api)),
    *prep_public,
    path('', include('main.urls')),
    path('login/', include('main.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
