from django.urls import path
from . import views
from . import member_views
from . import recurring_views
from . import operation_views
from . import invitations

app_name = "payments"
urlpatterns = [
    path("invite/<str:token>/", invitations.invitation, name="invitation"),
    path("invoices/<uuid:invoice_id>/share/", invitations.share, name="share"),
    path("attempts/<uuid:attempt_id>/operation/", operation_views.operation, name="operation"),
    path("members/<int:member_id>/autopay/", recurring_views.offer, name="autopay-offer"),
    path("autopay/<uuid:agreement_id>/", recurring_views.agreement, name="autopay"),
    path("members/<int:member_id>/", member_views.member_billing, name="member-billing"),
    path("members/<int:member_id>/request/", member_views.invoice_request, name="invoice-request"),
    path("invoices/<uuid:invoice_id>/cancel/", member_views.invoice_cancel, name="invoice-cancel"),
    path("", views.invoices, name="invoices"),
    path("invoices/<uuid:invoice_id>/", views.checkout, name="checkout"),
    path("attempts/<uuid:attempt_id>/", views.status, name="status"),
    path("webhook/", views.webhook, name="webhook"),
]
