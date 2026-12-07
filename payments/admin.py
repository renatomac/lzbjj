from django.contrib import admin

from .models import Invoice, PaymentAttempt, GatewayReceipt, WebhookEvent
from .models import MembershipBilling, RecurringAgreement, PaymentOperation, PaymentAudit


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ("id", "payer", "member", "amount", "due_date")

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields] if obj else ["id", "currency", "created_at"]

    def has_delete_permission(self, request, obj=None):
        return False


class ReadOnlyAdmin(admin.ModelAdmin):
    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PaymentAttempt)
class AttemptAdmin(ReadOnlyAdmin):
    list_display = ("reference", "state", "environment", "updated_at")
    list_filter = ("state", "environment")


admin.site.register(GatewayReceipt, ReadOnlyAdmin)
admin.site.register(WebhookEvent, ReadOnlyAdmin)
admin.site.register(MembershipBilling, ReadOnlyAdmin)
admin.site.register(RecurringAgreement, ReadOnlyAdmin)
admin.site.register(PaymentOperation, ReadOnlyAdmin)
admin.site.register(PaymentAudit, ReadOnlyAdmin)
