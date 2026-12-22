"""Pages of the portal, for the external person (``runtime.portal_urls``): ``/portal/<org>/apps/med_portal/``."""

from django.urls import path

from . import portal_views

urlpatterns = [
    path("", portal_views.home, name="home"),
    path("consultas/<uuid:appointment_id>/", portal_views.appointment, name="appointment"),
    path("consultas/<uuid:appointment_id>/mudar/", portal_views.change_appointment, name="change"),
    path("marcar/", portal_views.booking, name="booking"),
    path("marcar/<uuid:schedule_id>/<uuid:type_id>/", portal_views.slots, name="slots"),
    path("recibos/", portal_views.receipts, name="receipts"),
    path("recibos/<uuid:receipt_id>/", portal_views.receipt, name="receipt"),
    path("documentos/", portal_views.documents, name="documents"),
    path("documentos/<uuid:document_id>/<uuid:pdf_id>/", portal_views.document_download, name="document_download"),
    path("acompanhantes/", portal_views.companions, name="companions"),
    path("termos/<uuid:term_id>/<uuid:patient_id>/", portal_views.term, name="term"),
]
