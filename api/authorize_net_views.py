from __future__ import annotations

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import authentication_classes
from rest_framework.response import Response

from crm.models import Member
from .authorize_net import get_member_payment_status


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@authentication_classes([SessionAuthentication])
def authorize_net_verify_transaction(request):
    """Verify an Authorize.Net transaction by id and return member payment status."""
    transaction_id = (request.data or {}).get('transaction_id')
    member_id = (request.data or {}).get('member_id')

    if not transaction_id:
        return Response({'error': 'transaction_id is required'}, status=400)

    from payments.models import PaymentAttempt
    from payments.views import visible_invoices
    attempt = PaymentAttempt.objects.filter(gateway_id=str(transaction_id), invoice__in=visible_invoices(request.user)).first()
    if not attempt:
        return Response({'error': 'Payment not found'}, status=404)
    return Response({'state': attempt.state, 'payment_verified': attempt.state == 'settled'})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@authentication_classes([SessionAuthentication])
def authorize_net_member_status(request, member_id):
    """Return member membership and payment verification status for a member."""
    member = Member.objects.filter(id=member_id).first()
    if not member:
        return Response({'error': 'Member not found'}, status=404)
    if not request.user.is_active or (member.user_id != request.user.pk and not request.user.has_perm('payments.view_invoice')):
        return Response({'error': 'Member not found'}, status=404)

    return Response(get_member_payment_status(member))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@authentication_classes([SessionAuthentication])
def authorize_net_capture_payment(request):
    """Legacy direct-charge route is retired; card entry belongs at the gateway."""
    return Response({'error': 'Use the invoice checkout at /payments/.'}, status=410)
