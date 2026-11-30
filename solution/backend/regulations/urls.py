from django.contrib.auth import views as auth_views
from django.urls import include, path, register_converter
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from regulations import converters
from regulations.views.about import AboutView
from regulations.views.get_account_access import GetAccountAccessView
from regulations.views.goto import GoToRedirectView
from regulations.views.homepage import HomepageView
from regulations.views.login import LoginView
from regulations.views.manual import ManualView
from regulations.views.obbba import OBBBAView
from regulations.views.pl_119_21 import PL_119_21View
from regulations.views.policy_repository import PolicyRepositoryView
from regulations.views.reader import (
    AppendixReaderView,
    PartReaderView,
    SectionReaderView,
    SubpartReaderView,
)
from regulations.views.redirect import RegulationRedirectView
from regulations.views.regulation_landing import RegulationLandingView
from regulations.views.resources import ResourcesView
from regulations.views.search import SearchView
from regulations.views.session_security import session_activity
from regulations.views.statute import StatuteView
from regulations.views.statutes import ActListViewSet, GetStatuteLinkAPIView, StatuteLinkConverterViewSet
from regulations.views.subjects import SubjectsView

register_converter(converters.NumericConverter, 'numeric')
register_converter(converters.SubpartConverter, 'subpart')
register_converter(converters.AppendixConverter, 'appendix')

urlpatterns = [
    path('', HomepageView.as_view(), name='homepage'),
    path('about/', AboutView.as_view(), name='about'),
    path('get-account-access/', GetAccountAccessView.as_view(), name='get_account_access'),
    path('login/', LoginView.as_view(), name='custom_login'),
    path('obbba/', OBBBAView, name='obbba'),
    path('pl119-21/', PL_119_21View.as_view(), name='pl_119_21'),
    path('<numeric:title>/<numeric:part>/', RegulationLandingView.as_view(), name="regulation_landing_view"),
    path('<numeric:title>/<numeric:part>/full/', PartReaderView.as_view(), name='reader_view'),
    path('<numeric:title>/<numeric:part>/<numeric:section>/', SectionReaderView.as_view(), name='reader_view'),
    path('<numeric:title>/<numeric:part>/<numeric:section>/<str:version>/', SectionReaderView.as_view(), name='reader_view'),
    path('<numeric:title>/<numeric:part>/Subpart-<subpart:subpart>/<str:version>/',
         SubpartReaderView.as_view(),
         name="reader_view"),
    path('<numeric:title>/<numeric:part>/Subpart-<subpart:subpart>/',
         SubpartReaderView.as_view(),
         name="reader_view"),
    path('<numeric:title>/<numeric:part>/<appendix:appendix>/',
         AppendixReaderView.as_view(),
         name="reader_view"),
    path('<numeric:title>/<numeric:part>/<appendix:appendix>/<str:version>/',
         AppendixReaderView.as_view(),
         name="reader_view"),
    path('<numeric:title>/<numeric:part>/<str:version>/', PartReaderView.as_view(), name='reader_view'),
    path('goto/', GoToRedirectView.as_view(), name='goto'),
    path('search/', SearchView.as_view(), name='search'),
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/swagger/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('resources/', ResourcesView, name='resources'),
    path('statutes/', StatuteView.as_view(), name='statutes'),
    path('manual/', ManualView.as_view(), name='manual'),
    path('reg_redirect/', RegulationRedirectView.as_view(), name="reg_redirect"),
    path('policy-repository/', PolicyRepositoryView, name='policy-repository'),
    path('subjects/', SubjectsView.as_view(), name='subjects'),
    path("v3/", include([
        path("statutes", StatuteLinkConverterViewSet.as_view({
            "get": "list",
        })),
        path("acts", ActListViewSet.as_view({
            "get": "list",
        })),
        path("statute-link/", GetStatuteLinkAPIView.as_view(), name="statute-link"),
    ])),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('session/activity/', session_activity, name='session_activity'),
]
