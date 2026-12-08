import uuid
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from .forms import OperationForm
from .models import PaymentAttempt
from .operations import request_operation


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def operation(request, attempt_id):
    if not request.user.has_perm("payments.issue_refund"):
        raise PermissionDenied
    attempt = get_object_or_404(PaymentAttempt.objects.select_related("invoice"), pk=attempt_id)
    form = OperationForm(request.POST or None, initial={"amount": attempt.invoice.amount})
    token = request.POST.get("operation_token") or signing.dumps({"id": str(uuid.uuid4()), "attempt": str(attempt.pk), "actor": request.user.pk}, salt="operation")
    if request.method == "POST" and form.is_valid():
        try:
            payload = signing.loads(token, salt="operation", max_age=900)
            if payload["actor"] != request.user.pk or payload["attempt"] != str(attempt.pk):
                raise signing.BadSignature()
            request_operation(attempt, form.cleaned_data, request.user, payload["id"])
        except signing.BadSignature:
            form.add_error(None, "Confirmation expired. Reload and review the payment.")
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            return redirect("payments:operation", attempt_id=attempt.pk)
    return render(request, "payments/operation.html", {"attempt": attempt, "form": form, "operation_token": token})
