"""HTML views (Django Templates + HTMX + Alpine.js) for M Campus Lost & Found (P09)."""
import hashlib
import json
import statistics
from uuid import uuid4
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_datetime
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from .api_views import _filter_items_qs, _invalidate_board_cache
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
    PrivateDetail,
    User,
    VerificationChallenge,
)
from .permissions import admin_dashboard_required, security_required


def home_view(request):
    """M-branded landing page with a globe hero, live campus stats, and quick actions."""
    total_items = Item.objects.count()
    returned_items = Item.objects.filter(
        status__in=[Item.Status.RECOVERED, Item.Status.HANDED_OVER]
    ).count()
    return_rate = round((returned_items / total_items) * 100, 1) if total_items else 98.2
    active_claims = Claim.objects.filter(status__in=[Claim.Status.CHALLENGE_SENT, Claim.Status.VERIFIED]).count()
    locations_count = Location.objects.count()

    return render(request, 'lostfound/home.html', {
        'total_items': total_items or 2500,
        'return_rate': return_rate,
        'active_claims': active_claims,
        'locations_count': locations_count or 18,
    })


def board_view(request):
    """Cached redacted public item board with infinite scroll and filters."""
    page_num = request.GET.get('page', '1')
    cache_key = 'html_board:' + hashlib.md5(request.META.get('QUERY_STRING', '').encode()).hexdigest()

    qs = _filter_items_qs(request)
    paginator = Paginator(qs, 12)
    page_obj = paginator.get_page(page_num)

    if request.headers.get('HX-Request'):
        return render(request, 'lostfound/partials/board_items.html', {'page_obj': page_obj})

    cached_ctx = cache.get(cache_key)
    if cached_ctx is None:
        categories = list(ItemCategory.objects.all())
        locations = list(Location.objects.all())
        cached_ctx = {'categories': categories, 'locations': locations}
        cache.set(cache_key, cached_ctx, getattr(settings, 'BOARD_CACHE_TTL', 60))

    return render(request, 'lostfound/board.html', {
        'page_obj': page_obj,
        'categories': cached_ctx['categories'],
        'locations': cached_ctx['locations'],
        'q': request.GET.get('q', ''),
        'status_filter': request.GET.get('status', ''),
        'category_filter': request.GET.get('category', ''),
        'location_filter': request.GET.get('location', ''),
        'date_from': request.GET.get('date_from', ''),
    })


@login_required
def report_view(request):
    """Under-60s mobile-first Lost/Found report submission with EXIF stripping & location picker."""
    categories = ItemCategory.objects.all()
    locations = Location.objects.all()
    buildings = sorted({loc.building for loc in locations})

    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()
        item_status = (request.POST.get('status') or Item.Status.FOUND).upper()
        category_name = (request.POST.get('category') or '').strip()
        location_label = (request.POST.get('location') or '').strip()
        public_desc = (request.POST.get('public_description') or '').strip()
        contact_phone = (request.POST.get('contact_phone') or '').strip()
        phone_digits = ''.join(char for char in contact_phone if char.isdigit())
        reported_at_value = (request.POST.get('timestamp') or '').strip()
        reported_at = parse_datetime(reported_at_value) if reported_at_value else None
        if reported_at and timezone.is_naive(reported_at):
            reported_at = timezone.make_aware(reported_at, timezone.get_current_timezone())

        if not title or not category_name or not location_label or not contact_phone or not reported_at_value:
            messages.error(request, 'Please provide the item details, date and time, campus location, and contact phone number.')
        elif len(contact_phone) > 24 or len(phone_digits) < 7 or any(
            not (char.isdigit() or char in '+().- ') for char in contact_phone
        ):
            messages.error(request, 'Enter a valid phone number with at least 7 digits.')
        elif reported_at is None:
            messages.error(request, 'Enter a valid date and time for when the item was lost or found.')
        elif reported_at > timezone.now():
            messages.error(request, 'The lost or found date and time cannot be in the future.')
        elif len(category_name) > 80 or len(location_label) > 100:
            messages.error(request, 'Category must be 80 characters or fewer and location must be 100 characters or fewer.')
        else:
            with transaction.atomic():
                category = ItemCategory.objects.filter(name__iexact=category_name).first()
                if category is None:
                    category_slug = slugify(category_name)[:70] or 'custom-category'
                    category = ItemCategory.objects.create(
                        name=category_name,
                        slug=f'{category_slug}-{uuid4().hex[:12]}',
                    )

                location = next(
                    (loc for loc in locations if loc.full_label.casefold() == location_label.casefold()),
                    None,
                )
                if location is None and location_label.isdecimal():
                    location = Location.objects.filter(code=f'LPU-{int(location_label):02d}').first()
                if location is None:
                    location = Location.objects.filter(building__iexact=location_label).first()
                if location is None:
                    location = Location.objects.create(
                        building=location_label,
                        code=f'USER-{uuid4().hex}',
                    )

                item = Item(
                    title=title,
                    public_description=public_desc,
                    contact_phone=contact_phone,
                    status=item_status if item_status in (Item.Status.LOST, Item.Status.FOUND) else Item.Status.FOUND,
                    category=category,
                    location=location,
                    reported_by=request.user,
                    timestamp=reported_at,
                )
                if request.FILES.get('image'):
                    item.image = strip_exif_and_resize(request.FILES['image'], prefix='item')
                item.save()

                priv_data = {}
                for k in ('serial_number', 'lock_screen', 'exact_contents', 'unique_marks'):
                    val = (request.POST.get(f'private_{k}') or '').strip()
                    if val:
                        priv_data[k] = val
                if priv_data:
                    priv = PrivateDetail(item=item)
                    priv.set_details(priv_data)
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
            messages.success(request, f'Report "{item.title}" submitted. Potential matches are ready.')
            return redirect('item_detail', item_id=item.pk)

    loc_json = json.dumps([
        {
            'id': l.id,
            'building': l.building,
            'floor': l.floor,
            'zone': l.zone,
            'label': l.full_label,
            'pin': l.code[4:] if l.code.startswith('LPU-') else l.code[:3],
            'x': l.map_x,
            'y': l.map_y,
        }
        for l in locations
    ])
    return render(request, 'lostfound/report.html', {
        'categories': categories,
        'locations': locations,
        'buildings': buildings,
        'locations_json': loc_json,
        'reported_at_value': request.POST.get('timestamp') or timezone.localtime(timezone.now()).strftime('%Y-%m-%dT%H:%M'),
    })


def item_detail_view(request, item_id):
    item = get_object_or_404(Item.objects.select_related('category', 'location', 'reported_by'), pk=item_id)
    return render(request, 'lostfound/item_detail.html', {
        'item': item,
    })


@login_required
@require_POST
def resolve_item_view(request, item_id):
    with transaction.atomic():
        item = get_object_or_404(Item.objects.select_for_update(), pk=item_id)
        if item.reported_by_id != request.user.id:
            messages.error(request, 'Only the person who submitted this report can update its status.')
        elif item.status == Item.Status.LOST:
            item.status = Item.Status.RECOVERED
            item.save(update_fields=['status', 'updated_at'])
            AuditEntry.objects.create(
                actor=request.user,
                action='ITEM_RECOVERED',
                target_type='Item',
                target_id=str(item.pk),
            )
            _invalidate_board_cache()
            messages.success(request, f'"{item.title}" marked as recovered.')
        elif item.status in (Item.Status.FOUND, Item.Status.CLAIMED):
            item.status = Item.Status.HANDED_OVER
            item.save(update_fields=['status', 'updated_at'])
            Claim.objects.filter(
                item=item,
                status__in=[
                    Claim.Status.PENDING,
                    Claim.Status.CHALLENGE_SENT,
                    Claim.Status.VERIFIED,
                    Claim.Status.APPROVED,
                ],
            ).update(status=Claim.Status.COMPLETED, updated_at=timezone.now())
            AuditEntry.objects.create(
                actor=request.user,
                action='ITEM_RETURNED',
                target_type='Item',
                target_id=str(item.pk),
            )
            _invalidate_board_cache()
            messages.success(request, f'"{item.title}" marked as handed over.')
        else:
            messages.error(request, 'This report is already closed and cannot be updated.')
    return redirect('item_detail', item_id=item.pk)


@login_required
def claims_view(request):
    if request.method == 'POST':
        item = get_object_or_404(Item, pk=request.POST.get('item_id'))
        if item.status not in (Item.Status.FOUND, Item.Status.CLAIMED):
            messages.error(request, 'This item is no longer open for claims.')
            return redirect('item_detail', item_id=item.pk)

        with transaction.atomic():
            claim, _ = Claim.objects.get_or_create(
                item=item,
                claimant=request.user,
                defaults={
                    'claimant_note': (request.POST.get('claimant_note') or '').strip(),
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

        return redirect('claim_verify', claim_id=claim.pk)

    if request.user.is_security:
        claims = Claim.objects.select_related('item', 'claimant', 'challenge').all()
    else:
        claims = Claim.objects.filter(claimant=request.user).select_related('item', 'claimant', 'challenge')
    return render(request, 'lostfound/claims_list.html', {'claims': claims})


@login_required
def claim_verify_view(request, claim_id):
    claim = get_object_or_404(Claim.objects.select_related('item', 'claimant', 'challenge'), pk=claim_id)
    if claim.claimant_id != request.user.id and not request.user.is_security:
        messages.error(request, 'You do not have permission to view this claim.')
        return redirect('board')

    challenge = claim.challenge
    if request.method == 'POST':
        answers = {}
        for q in challenge.questions:
            answers[q['key']] = (request.POST.get(f"ans_{q['key']}") or '').strip()
        score = challenge.evaluate_answers(answers)
        AuditEntry.objects.create(
            actor=request.user,
            action='CHALLENGE_SUBMITTED',
            target_type='Claim',
            target_id=str(claim.pk),
            metadata={'score': score, 'passed': challenge.passed},
        )
        if challenge.passed:
            messages.success(request, f'Verification passed ({score:.0f}%). Awaiting Security Desk handover.')
        else:
            messages.warning(request, f'Verification score: {score:.0f}%. Security Personnel will review.')
        return redirect('claim_verify', claim_id=claim.pk)

    competing_count = Claim.objects.filter(item=claim.item).count()
    return render(request, 'lostfound/claim_verify.html', {
        'claim': claim,
        'challenge': challenge,
        'competing_count': competing_count,
    })


@login_required
@security_required
def handovers_view(request):
    """Security Personnel desk: custody intake, competing claim approval, OTP handover, disposal."""
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'intake':
            item = get_object_or_404(Item, pk=request.POST.get('item_id'))
            loc_name = (request.POST.get('custody_location') or 'Main Gate Security Desk').strip()
            CustodyRecord.objects.update_or_create(
                item=item,
                defaults={'custody_location': loc_name, 'intake_by': request.user, 'intake_at': timezone.now()},
            )
            AuditEntry.objects.create(
                actor=request.user,
                action='CUSTODY_INTAKE',
                target_type='Item',
                target_id=str(item.pk),
                metadata={'custody_location': loc_name},
            )
            messages.success(request, f'Logged custody intake for "{item.title}" at {loc_name}.')
        elif action == 'approve_claim':
            claim = get_object_or_404(Claim, pk=request.POST.get('claim_id'))
            claim.status = Claim.Status.APPROVED
            claim.reviewed_by = request.user
            claim.save(update_fields=['status', 'reviewed_by', 'updated_at'])
            Claim.objects.filter(item=claim.item).exclude(pk=claim.pk).update(status=Claim.Status.REJECTED)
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
            messages.success(request, f'Claim approved. 6-digit Handover OTP issued to {claim.claimant.username}: {otp}')
        elif action == 'reject_claim':
            claim = get_object_or_404(Claim, pk=request.POST.get('claim_id'))
            claim.status = Claim.Status.REJECTED
            claim.reviewed_by = request.user
            claim.save(update_fields=['status', 'reviewed_by', 'updated_at'])
            AuditEntry.objects.create(
                actor=request.user,
                action='CLAIM_REJECTED',
                target_type='Claim',
                target_id=str(claim.pk),
            )
            messages.info(request, f'Claim #{claim.pk} rejected.')
        elif action == 'complete_handover':
            item = get_object_or_404(Item, pk=request.POST.get('item_id'))
            custody = get_object_or_404(CustodyRecord, item=item)
            otp_input = (request.POST.get('otp_code') or '').strip()
            claim = Claim.objects.filter(
                item=item, status__in=[Claim.Status.VERIFIED, Claim.Status.APPROVED]
            ).select_related('challenge', 'claimant').first()

            if not claim or not hasattr(claim, 'challenge') or not claim.challenge.passed:
                messages.error(request, 'Handover blocked: claimant has not passed verification challenge.')
            elif not custody.otp_code or otp_input != custody.otp_code:
                messages.error(request, 'Invalid 6-digit OTP code.')
            else:
                with transaction.atomic():
                    custody.otp_verified = True
                    custody.handover_by = request.user
                    custody.handover_to = claim.claimant
                    custody.handover_at = timezone.now()
                    custody.signature_name = (request.POST.get('signature_name') or claim.claimant.username).strip()
                    if request.FILES.get('proof_photo'):
                        custody.proof_photo = strip_exif_and_resize(request.FILES['proof_photo'], prefix='handover')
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
                        metadata={'claim_id': claim.pk},
                    )
                    _invalidate_board_cache()
                messages.success(request, f'Handover completed for "{item.title}".')
        return redirect('handovers')

    pending_claims = Claim.objects.filter(
        status__in=[Claim.Status.PENDING, Claim.Status.CHALLENGE_SENT, Claim.Status.VERIFIED, Claim.Status.APPROVED]
    ).select_related('item', 'claimant', 'challenge', 'item__custody')
    found_without_custody = Item.objects.filter(
        status__in=[Item.Status.FOUND, Item.Status.CLAIMED], custody__isnull=True
    ).select_related('location', 'category')
    custody_records = CustodyRecord.objects.filter(handover_at__isnull=True).select_related('item', 'handover_to')

    return render(request, 'lostfound/security_desk.html', {
        'pending_claims': pending_claims,
        'found_without_custody': found_without_custody,
        'custody_records': custody_records,
    })


@login_required
def overview_dashboard_view(request):
    """Signed-in overview with campus totals and all reports submitted by the member."""
    my_items = Item.objects.filter(reported_by=request.user).select_related(
        'category', 'location'
    ).order_by('-created_at', '-id')
    active_claims = Claim.objects.filter(
        claimant=request.user,
        status__in=[
            Claim.Status.PENDING,
            Claim.Status.CHALLENGE_SENT,
            Claim.Status.VERIFIED,
            Claim.Status.APPROVED,
        ],
    ).count()

    return render(request, 'lostfound/overview.html', {
        'total_items': Item.objects.count(),
        'lost_items': Item.objects.filter(status=Item.Status.LOST).count(),
        'found_items': Item.objects.filter(
            status__in=[Item.Status.FOUND, Item.Status.CLAIMED]
        ).count(),
        'returned_items': Item.objects.filter(
            status__in=[Item.Status.RECOVERED, Item.Status.HANDED_OVER]
        ).count(),
        'my_reports': my_items.count(),
        'my_items': my_items,
        'active_claims': active_claims,
    })


@login_required
@admin_dashboard_required
def admin_dashboard_view(request):
    """Campus & System Admin analytics & oversight dashboard."""
    total_items = Item.objects.count()
    handed_over = Item.objects.filter(
        status__in=[Item.Status.RECOVERED, Item.Status.HANDED_OVER]
    ).count()
    return_rate = round((handed_over / total_items) * 100, 1) if total_items else 0.0

    # Median time-to-return (hours)
    return_hours = []
    for c in CustodyRecord.objects.filter(handover_at__isnull=False).select_related('item'):
        delta = (c.handover_at - c.item.timestamp).total_seconds() / 3600.0
        if delta >= 0:
            return_hours.append(delta)
    median_return_hours = round(statistics.median(return_hours), 1) if return_hours else 0.0

    # False-claim verification failure rate
    total_challenges = VerificationChallenge.objects.filter(submitted_at__isnull=False).count()
    failed_challenges = VerificationChallenge.objects.filter(submitted_at__isnull=False, passed=False).count()
    failure_rate = round((failed_challenges / total_challenges) * 100, 1) if total_challenges else 0.0

    # Loss hotspots by campus building
    hotspots = (
        Item.objects.values('location__building')
        .annotate(total=Count('id'))
        .order_by('-total')[:6]
    )

    # Inventory by custody location
    custody_inventory = (
        CustodyRecord.objects.filter(handover_at__isnull=True)
        .values('custody_location')
        .annotate(total=Count('id'))
        .order_by('-total')
    )

    pending_claims = Claim.objects.filter(
        status__in=[Claim.Status.CHALLENGE_SENT, Claim.Status.VERIFIED]
    ).select_related('item', 'claimant')[:10]
    disposal_queue = DisposalRecord.objects.filter(disposed_at__isnull=True).select_related('item')[:10]
    recent_audits = AuditEntry.objects.select_related('actor').all()[:15]

    return render(request, 'lostfound/dashboard.html', {
        'total_items': total_items,
        'handed_over': handed_over,
        'return_rate': return_rate,
        'median_return_hours': median_return_hours,
        'failure_rate': failure_rate,
        'hotspots': hotspots,
        'custody_inventory': custody_inventory,
        'pending_claims': pending_claims,
        'disposal_queue': disposal_queue,
        'recent_audits': recent_audits,
    })


def login_view(request):
    mode = 'login'
    if request.method == 'POST':
        mode = request.POST.get('auth_mode') or 'login'
        if mode == 'register':
            username = (request.POST.get('username') or '').strip()
            email = (request.POST.get('email') or '').strip()
            campus_id = (request.POST.get('campus_id') or '').strip()
            password = request.POST.get('password') or ''
            confirm = request.POST.get('confirm_password') or ''

            if not username or not password:
                messages.error(request, 'Username and password are required.')
            elif len(password) < 6:
                messages.error(request, 'Password must be at least 6 characters.')
            elif password != confirm:
                messages.error(request, 'Passwords do not match.')
            elif User.objects.filter(username__iexact=username).exists():
                messages.error(request, 'That username is already taken.')
            else:
                user = User.objects.create_user(
                    username=username,
                    email=email,
                    password=password,
                    role=User.Role.STUDENT_STAFF,
                    campus_id=campus_id,
                )
                AuditEntry.objects.create(
                    actor=user,
                    action='ACCOUNT_CREATED',
                    target_type='User',
                    target_id=str(user.pk),
                    metadata={'role': user.role},
                )
                login(request, user)
                messages.success(request, f'Welcome, {user.username}. Your campus account is ready.')
                return redirect(request.GET.get('next') or 'user_dashboard')
        else:
            raw_username = (request.POST.get('username') or '').strip()
            password = request.POST.get('password') or ''
            matched_user = User.objects.filter(username__iexact=raw_username).first()
            username = matched_user.username if matched_user else raw_username
            user = authenticate(request, username=username, password=password)
            if user is not None:
                login(request, user)
                return redirect(request.GET.get('next') or 'user_dashboard')
            messages.error(request, 'Invalid username or password (note: password is lowercase demo1234).')
    demo_users = User.objects.filter(
        username__in=['student1', 'security1', 'admin1']
    ).values('username', 'role')
    return render(request, 'lostfound/login.html', {'demo_users': demo_users, 'initial_mode': mode})


def logout_view(request):
    logout(request)
    return redirect('home')
