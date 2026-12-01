"""DRF API views for Campus Lost & Found (P09)."""
import hashlib
from django.core.cache import cache
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .images import strip_exif_and_resize
from .matching import compute_matches_for_item
from .models import (
    AuditEntry,
    Claim,
    CustodyRecord,
    DisposalRecord,
    Item,
    ItemCategory,
    Location,
    MatchSuggestion,
    PrivateDetail,
    VerificationChallenge,
)
from .permissions import IsCampusOrSystemAdmin, IsSecurityPersonnel
from .serializers import (
    ClaimSerializer,
    CustodyRecordSerializer,
    DisposalRecordSerializer,
    MatchSuggestionSerializer,
    PublicItemSerializer,
)


def _invalidate_board_cache():
    cache.clear()


def _filter_items_qs(request):
    qs = Item.objects.select_related('category', 'location', 'reported_by').all()
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip().upper()
    category_id = request.GET.get('category', '').strip()
    location_id = request.GET.get('location', '').strip()
    date_from = request.GET.get('date_from', '').strip()
    date_to = request.GET.get('date_to', '').strip()

    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(public_description__icontains=q))
    if status_filter and status_filter in Item.Status.values:
        qs = qs.filter(status=status_filter)
    if category_id.isdigit():
        qs = qs.filter(Q(category_id=int(category_id)) | Q(category__parent_id=int(category_id)))
    if location_id.isdigit():
        qs = qs.filter(Q(location_id=int(location_id)) | Q(location__parent_id=int(location_id)))
    if date_from:
        qs = qs.filter(timestamp__date__gte=date_from)
    if date_to:
        qs = qs.filter(timestamp__date__lte=date_to)
    return qs


@api_view(['GET'])
@permission_classes([AllowAny])
def api_board(request):
    """Cached redacted public item board."""
    cache_key = 'api_board:' + hashlib.md5(request.META.get('QUERY_STRING', '').encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return Response(cached)

    qs = _filter_items_qs(request)[:100]
    data = PublicItemSerializer(qs, many=True, context={'request': request}).data
    cache.set(cache_key, data, getattr(settings, 'BOARD_CACHE_TTL', 60))
    return Response(data)


@api_view(['GET', 'POST'])
@permission_classes([AllowAny])
def api_items(request):
    """List redacted public items or report a new Lost/Found item."""
    if request.method == 'GET':
        qs = _filter_items_qs(request)[:100]
        return Response(PublicItemSerializer(qs, many=True, context={'request': request}).data)

    if not request.user.is_authenticated:
        return Response({'detail': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

    data = request.data
    title = (data.get('title') or '').strip()
    if not title:
        return Response({'title': ['This field is required.']}, status=status.HTTP_400_BAD_REQUEST)

    item_status = (data.get('status') or Item.Status.FOUND).upper()
    if item_status not in (Item.Status.LOST, Item.Status.FOUND):
        item_status = Item.Status.FOUND

    category = get_object_or_404(ItemCategory, pk=data.get('category'))
    location = get_object_or_404(Location, pk=data.get('location'))

    with transaction.atomic():
        item = Item(
            title=title,
            public_description=(data.get('public_description') or '').strip(),
            status=item_status,
            category=category,
            location=location,
            reported_by=request.user,
        )
        uploaded_img = request.FILES.get('image')
        if uploaded_img:
            item.image = strip_exif_and_resize(uploaded_img, prefix='item')
        item.save()

        # Store private identifying details in completely separate PrivateDetail model
        private_details = data.get('private_details')
        if isinstance(private_details, dict) and any(str(v).strip() for v in private_details.values()):
            priv = PrivateDetail(item=item)
            priv.set_details(private_details)
            priv.save()
        else:
            # Also support flat form keys like private_serial_number, private_unique_marks, etc.
            flat_priv = {}
            for k in ('serial_number', 'lock_screen', 'exact_contents', 'unique_marks'):
                v = data.get(f'private_{k}') or data.get(k)
                if v and str(v).strip():
                    flat_priv[k] = str(v).strip()
            if flat_priv:
                priv = PrivateDetail(item=item)
                priv.set_details(flat_priv)
                priv.save()

        AuditEntry.objects.create(
            actor=request.user,
            action='ITEM_REPORTED',
            target_type='Item',
            target_id=str(item.pk),
            metadata={'status': item.status},
        )

    compute_matches_for_item(item)
    _invalidate_board_cache()
    return Response(PublicItemSerializer(item, context={'request': request}).data, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([AllowAny])
def api_item_detail(request, item_id):
    item = get_object_or_404(Item.objects.select_related('category', 'location', 'reported_by'), pk=item_id)
    return Response(PublicItemSerializer(item, context={'request': request}).data)


@api_view(['GET'])
@permission_classes([AllowAny])
def api_item_matches(request, item_id):
    item = get_object_or_404(Item, pk=item_id)
    matches = MatchSuggestion.objects.filter(
        Q(lost_item=item) | Q(found_item=item)
    ).select_related('lost_item', 'found_item', 'lost_item__category', 'found_item__category', 'lost_item__location', 'found_item__location')
    return Response(MatchSuggestionSerializer(matches, many=True, context={'request': request}).data)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def api_claims(request):
    if request.method == 'GET':
        if request.user.is_security:
            qs = Claim.objects.select_related('item', 'claimant', 'challenge').all()
        else:
            qs = Claim.objects.filter(claimant=request.user).select_related('item', 'claimant', 'challenge')
        item_id = request.GET.get('item')
        if item_id and item_id.isdigit() and request.user.is_security:
            qs = qs.filter(item_id=int(item_id))
        return Response(ClaimSerializer(qs, many=True).data)

    item = get_object_or_404(Item, pk=request.data.get('item'))
    if item.status not in (Item.Status.FOUND, Item.Status.CLAIMED):
        return Response({'detail': 'Item is not open for claims.'}, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        claim, created = Claim.objects.get_or_create(
            item=item,
            claimant=request.user,
            defaults={
                'claimant_note': (request.data.get('claimant_note') or '').strip(),
                'status': Claim.Status.CHALLENGE_SENT,
            },
        )
        if not hasattr(claim, 'challenge'):
            try:
                priv = PrivateDetail.objects.for_verification().get(item=item)
                questions = priv.generate_challenge_questions()
            except PrivateDetail.DoesNotExist:
                questions = [
                    {'key': 'general_proof', 'prompt': 'Describe a specific identifying detail of the item.'}
                ]
            VerificationChallenge.objects.create(claim=claim, questions=questions)

        if item.status == Item.Status.FOUND:
            item.status = Item.Status.CLAIMED
            item.save(update_fields=['status', 'updated_at'])

        AuditEntry.objects.create(
            actor=request.user,
            action='CLAIM_SUBMITTED',
            target_type='Claim',
            target_id=str(claim.pk),
            metadata={'item_id': item.pk},
        )
        _invalidate_board_cache()

    return Response(ClaimSerializer(claim).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def api_claim_verify(request, claim_id):
    claim = get_object_or_404(Claim.objects.select_related('item', 'challenge'), pk=claim_id)
    action = (request.data.get('action') or 'submit_answers').lower()

    if action in ('approve', 'reject'):
        if not request.user.is_security:
            return Response({'detail': 'Security Personnel role required.'}, status=status.HTTP_403_FORBIDDEN)
        if action == 'approve':
            claim.status = Claim.Status.APPROVED
            claim.reviewed_by = request.user
            claim.security_notes = (request.data.get('security_notes') or '').strip()
            claim.save(update_fields=['status', 'reviewed_by', 'security_notes', 'updated_at'])
            # Reject competing claims on the same item
            Claim.objects.filter(item=claim.item).exclude(pk=claim.pk).update(status=Claim.Status.REJECTED)
            # Ensure CustodyRecord exists and issue 6-digit OTP
            custody, _ = CustodyRecord.objects.get_or_create(
                item=claim.item,
                defaults={'intake_by': request.user, 'custody_location': 'Main Gate Security Desk'},
            )
            otp = custody.issue_otp(claim.claimant)
            AuditEntry.objects.create(
                actor=request.user,
                action='CLAIM_APPROVED',
                target_type='Claim',
                target_id=str(claim.pk),
                metadata={'item_id': claim.item_id},
            )
            resp = ClaimSerializer(claim).data
            resp['otp_issued'] = otp
            return Response(resp)
        else:
            claim.status = Claim.Status.REJECTED
            claim.reviewed_by = request.user
            claim.security_notes = (request.data.get('security_notes') or '').strip()
            claim.save(update_fields=['status', 'reviewed_by', 'security_notes', 'updated_at'])
            AuditEntry.objects.create(
                actor=request.user,
                action='CLAIM_REJECTED',
                target_type='Claim',
                target_id=str(claim.pk),
                metadata={'item_id': claim.item_id},
            )
            return Response(ClaimSerializer(claim).data)

    if claim.claimant_id != request.user.id and not request.user.is_security:
        return Response({'detail': 'Not authorized for this claim.'}, status=status.HTTP_403_FORBIDDEN)

    answers = request.data.get('answers') or {}
    challenge = claim.challenge
    score = challenge.evaluate_answers(answers)
    AuditEntry.objects.create(
        actor=request.user,
        action='CHALLENGE_SUBMITTED',
        target_type='Claim',
        target_id=str(claim.pk),
        metadata={'score': score, 'passed': challenge.passed},
    )
    return Response(ClaimSerializer(claim).data)


@api_view(['GET', 'POST'])
@permission_classes([IsSecurityPersonnel])
def api_handovers(request):
    if request.method == 'GET':
        records = CustodyRecord.objects.select_related('item', 'intake_by', 'handover_to', 'handover_by').all()
        return Response(CustodyRecordSerializer(records, many=True).data)

    item = get_object_or_404(Item, pk=request.data.get('item'))
    action = (request.data.get('action') or 'handover').lower()

    if action == 'intake':
        custody, _ = CustodyRecord.objects.update_or_create(
            item=item,
            defaults={
                'custody_location': (request.data.get('custody_location') or 'Main Gate Security Desk').strip(),
                'intake_by': request.user,
                'intake_at': timezone.now(),
            },
        )
        AuditEntry.objects.create(
            actor=request.user,
            action='CUSTODY_INTAKE',
            target_type='Item',
            target_id=str(item.pk),
            metadata={'custody_location': custody.custody_location},
        )
        return Response(CustodyRecordSerializer(custody).data, status=status.HTTP_201_CREATED)

    # Execute handover: requires a claim that passed verification challenge (or approved) + valid 6-digit OTP
    claim = Claim.objects.filter(
        item=item,
        status__in=[Claim.Status.VERIFIED, Claim.Status.APPROVED],
    ).select_related('challenge', 'claimant').first()

    if not claim or not hasattr(claim, 'challenge') or not claim.challenge.passed:
        return Response(
            {'detail': 'Handover blocked: no verified claim that passed the verification challenge.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    custody = get_object_or_404(CustodyRecord, item=item)
    otp_input = str(request.data.get('otp_code') or '').strip()
    if not custody.otp_code or otp_input != custody.otp_code:
        return Response({'detail': 'Invalid 6-digit OTP code.'}, status=status.HTTP_400_BAD_REQUEST)
    if custody.otp_expires_at and custody.otp_expires_at < timezone.now():
        return Response({'detail': 'OTP code has expired.'}, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        custody.otp_verified = True
        custody.handover_by = request.user
        custody.handover_to = claim.claimant
        custody.handover_at = timezone.now()
        custody.signature_name = (request.data.get('signature_name') or claim.claimant.get_full_name() or claim.claimant.username).strip()
        proof = request.FILES.get('proof_photo')
        if proof:
            custody.proof_photo = strip_exif_and_resize(proof, prefix='handover')
        custody.save()

        claim.status = Claim.Status.COMPLETED
        claim.save(update_fields=['status', 'updated_at'])

        item.status = Item.Status.HANDED_OVER
        item.save(update_fields=['status', 'updated_at'])

        AuditEntry.objects.create(
            actor=request.user,
            action='ITEM_HANDED_OVER',
            target_type='Item',
            target_id=str(item.pk),
            metadata={'claim_id': claim.pk, 'recipient_id': claim.claimant_id},
        )
        _invalidate_board_cache()

    return Response(CustodyRecordSerializer(custody).data)


@api_view(['GET'])
@permission_classes([IsCampusOrSystemAdmin])
def api_disposals(request):
    records = DisposalRecord.objects.select_related('item', 'disposed_by').all()
    return Response(DisposalRecordSerializer(records, many=True).data)
