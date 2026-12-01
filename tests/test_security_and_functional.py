"""Automated security & functional acceptance test suite for Campus Lost & Found (P09)."""
from datetime import timedelta
from io import BytesIO

import pytest
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from lostfound.matching import compute_matches_for_item
from lostfound.models import (
    Claim,
    CustodyRecord,
    DisposalRecord,
    Item,
    ItemCategory,
    Location,
    MatchSuggestion,
    PrivateDetail,
    User,
)


@pytest.fixture
def seed_base(db):
    student1 = User.objects.create_user(
        username='stu1', password='pw', role=User.Role.STUDENT_STAFF, campus_id='S1'
    )
    student2 = User.objects.create_user(
        username='stu2', password='pw', role=User.Role.STUDENT_STAFF, campus_id='S2'
    )
    security = User.objects.create_user(
        username='sec1', password='pw', role=User.Role.SECURITY, campus_id='SEC1'
    )
    cat = ItemCategory.objects.create(name='Electronics', slug='electronics', retention_days=30)
    loc = Location.objects.create(
        building='Main Library', floor='Floor 2', zone='Quiet Zone', code='LIB-2'
    )
    return {
        'student1': student1,
        'student2': student2,
        'security': security,
        'cat': cat,
        'loc': loc,
    }


@pytest.mark.django_db
def test_zero_data_leakage_across_all_item_states(seed_base):
    """
    Criterion 1: Exhaustively test /api/board/, /api/items/, /board/, and /items/<id>/
    across all 5 item states to assert PrivateDetail fields NEVER appear publicly.
    """
    client = APIClient()
    sec = seed_base['security']
    cat = seed_base['cat']
    loc = seed_base['loc']

    secrets_list = []
    created_items = []
    for idx, st in enumerate(Item.Status.values):
        secret_serial = f'SECRET-SERIAL-{st}-{idx}-9988'
        secret_mark = f'SECRET-SCRATCH-{st}-{idx}-XYZ'
        secrets_list.extend([secret_serial, secret_mark])

        item = Item.objects.create(
            title=f'Laptop {st} {idx}',
            public_description=f'Public description for {st}',
            status=st,
            category=cat,
            location=loc,
            reported_by=sec,
        )
        priv = PrivateDetail(item=item)
        priv.set_details({'serial_number': secret_serial, 'unique_marks': secret_mark})
        priv.save()
        created_items.append(item)

    # Structural manager guard
    with pytest.raises(PermissionDenied):
        PrivateDetail.objects.for_security(seed_base['student1'])
    assert PrivateDetail.objects.public_redacted().count() == 0

    # Check API board & items endpoints
    for url in ('/api/board/', '/api/items/'):
        resp = client.get(url)
        assert resp.status_code == 200
        body = resp.content.decode('utf-8')
        for secret in secrets_list:
            assert secret not in body
        assert 'encrypted_payload' not in body
        assert 'private_detail' not in body

    # Check HTML board & individual item detail pages across all 5 states
    html_board = client.get('/board/').content.decode('utf-8')
    for secret in secrets_list:
        assert secret not in html_board

    for item in created_items:
        detail_api = client.get(f'/api/items/{item.id}/').content.decode('utf-8')
        detail_html = client.get(f'/items/{item.id}/').content.decode('utf-8')
        for secret in secrets_list:
            assert secret not in detail_api
            assert secret not in detail_html


@pytest.mark.django_db
def test_exif_and_gps_metadata_stripped_on_upload(seed_base, tmp_path, settings):
    """
    Criterion 2: Upload an image containing GPS EXIF metadata and assert the saved
    image file contains zero EXIF/GPS metadata.
    """
    settings.MEDIA_ROOT = tmp_path
    client = APIClient()
    client.force_authenticate(user=seed_base['student1'])

    img = Image.new('RGB', (400, 300), color=(47, 99, 255))
    exif = Image.Exif()
    exif[0x010F] = 'Apple'       # Make
    exif[0x0110] = 'iPhone 15'   # Model
    exif[0x8825] = {             # GPSInfo IFD
        1: 'N',
        2: (37.0, 46.0, 30.0),
        3: 'W',
        4: (122.0, 25.0, 10.0),
    }
    buf = BytesIO()
    img.save(buf, format='JPEG', exif=exif.tobytes())
    buf.seek(0)

    # Confirm input actually has EXIF before upload
    with Image.open(buf) as check_in:
        assert len(check_in.getexif()) > 0
    buf.seek(0)

    upload = SimpleUploadedFile('gps_photo.jpg', buf.read(), content_type='image/jpeg')
    resp = client.post('/api/items/', {
        'title': 'Found Camera With GPS',
        'public_description': 'Black camera body',
        'status': 'FOUND',
        'category': seed_base['cat'].id,
        'location': seed_base['loc'].id,
        'image': upload,
    }, format='multipart')
    assert resp.status_code == 201

    saved_item = Item.objects.get(pk=resp.data['id'])
    assert saved_item.image
    with Image.open(saved_item.image.path) as saved_img:
        saved_exif = saved_img.getexif()
        assert len(saved_exif) == 0
        assert 'exif' not in saved_img.info


@pytest.mark.django_db
def test_matching_accuracy_at_least_70_percent(seed_base):
    """
    Criterion 3: Seed 10 matching Lost/Found pairs and assert at least 70%
    return valid MatchSuggestion entries via PostgreSQL full-text + pg_trgm.
    """
    cat = seed_base['cat']
    loc = seed_base['loc']
    stu = seed_base['student1']
    sec = seed_base['security']

    pairs = [
        ('Silver MacBook Pro 14', 'Lost MacBook Pro 14 Silver'),
        ('Blue Hydroflask Water Bottle', 'Hydroflask Bottle Blue'),
        ('Black Sony WH-1000XM5 Headphones', 'Sony WH-1000XM5 Wireless Headphones'),
        ('Brown Leather Bifold Wallet', 'Lost Leather Wallet Brown'),
        ('Apple AirPods Pro Gen 2', 'Found AirPods Pro Case'),
        ('Casio Scientific Calculator FX-991', 'Casio FX-991 Calculator'),
        ('Red North Face Backpack', 'North Face Backpack Red'),
        ('Silver Honda Car Key Fob', 'Honda Car Key Fob'),
        ('iPad Air Space Grey with Pencil', 'Space Grey iPad Air'),
        ('Black Umbrella Compact Folding', 'Compact Black Umbrella'),
    ]

    matched_pairs = 0
    for found_title, lost_title in pairs:
        f_item = Item.objects.create(
            title=found_title,
            public_description=found_title,
            status=Item.Status.FOUND,
            category=cat,
            location=loc,
            reported_by=sec,
        )
        l_item = Item.objects.create(
            title=lost_title,
            public_description=lost_title,
            status=Item.Status.LOST,
            category=cat,
            location=loc,
            reported_by=stu,
        )
        compute_matches_for_item(f_item)
        suggestions = compute_matches_for_item(l_item)
        if any(s.found_item_id == f_item.id and s.lost_item_id == l_item.id for s in suggestions):
            matched_pairs += 1

    accuracy = matched_pairs / len(pairs)
    assert accuracy >= 0.70, f"Expected >= 70% matching accuracy, got {accuracy:.0%}"


@pytest.mark.django_db
def test_claim_and_handover_guards(seed_base, tmp_path, settings):
    """
    Criterion 4: Assert handover cannot be completed unless the claim passed the
    verification challenge AND the request is authenticated as Security Personnel.
    """
    settings.MEDIA_ROOT = tmp_path
    sec = seed_base['security']
    stu = seed_base['student1']

    item = Item.objects.create(
        title='Space Grey MacBook',
        public_description='Laptop in sleeve',
        status=Item.Status.FOUND,
        category=seed_base['cat'],
        location=seed_base['loc'],
        reported_by=sec,
    )
    priv = PrivateDetail(item=item)
    priv.set_details({'serial_number': 'C02TEST1234', 'unique_marks': 'Cobalt sticker'})
    priv.save()

    stu_client = APIClient()
    stu_client.force_authenticate(user=stu)
    sec_client = APIClient()
    sec_client.force_authenticate(user=sec)

    # 1. Student submits claim -> gets challenge
    c_resp = stu_client.post('/api/claims/', {'item': item.id, 'claimant_note': 'Mine!'}, format='json')
    assert c_resp.status_code == 201
    claim_id = c_resp.data['id']

    # 2. Student fails challenge first
    fail_resp = stu_client.post(f'/api/claims/{claim_id}/verify/', {
        'answers': {'serial_number': 'WRONG', 'unique_marks': 'NONE'}
    }, format='json')
    assert fail_resp.status_code == 200
    assert fail_resp.data['challenge']['passed'] is False

    # Log custody intake as security
    intake_resp = sec_client.post('/api/handovers/', {
        'action': 'intake',
        'item': item.id,
        'custody_location': 'Main Gate Security Desk',
    }, format='json')
    assert intake_resp.status_code == 201

    # Guard A: Handover blocked when claim has NOT passed verification challenge
    blocked_resp = sec_client.post('/api/handovers/', {
        'action': 'handover',
        'item': item.id,
        'otp_code': '123456',
    }, format='json')
    assert blocked_resp.status_code == 400

    # 3. Student passes verification challenge
    pass_resp = stu_client.post(f'/api/claims/{claim_id}/verify/', {
        'answers': {'serial_number': 'C02TEST1234', 'unique_marks': 'Cobalt sticker'}
    }, format='json')
    assert pass_resp.status_code == 200
    assert pass_resp.data['challenge']['passed'] is True

    # 4. Security approves claim -> issues 6-digit OTP
    app_resp = sec_client.post(f'/api/claims/{claim_id}/verify/', {'action': 'approve'}, format='json')
    assert app_resp.status_code == 200
    otp = app_resp.data['otp_issued']
    assert len(otp) == 6

    # Guard B: Non-security user cannot execute handover
    non_sec_resp = stu_client.post('/api/handovers/', {
        'action': 'handover',
        'item': item.id,
        'otp_code': otp,
    }, format='json')
    assert non_sec_resp.status_code == 403

    # 5. Security executes handover with valid OTP
    ok_resp = sec_client.post('/api/handovers/', {
        'action': 'handover',
        'item': item.id,
        'otp_code': otp,
        'signature_name': 'Student One',
    }, format='json')
    assert ok_resp.status_code == 200
    assert ok_resp.data['otp_verified'] is True
    item.refresh_from_db()
    assert item.status == Item.Status.HANDED_OVER


@pytest.mark.django_db
def test_competing_claims_and_ageing_disposal(seed_base):
    """
    Criterion 5: Test multiple competing claims on one item and verify unclaimed
    items move to the disposal queue after the configured retention interval.
    """
    sec = seed_base['security']
    stu1 = seed_base['student1']
    stu2 = seed_base['student2']

    item = Item.objects.create(
        title='Navy Leather Wallet',
        public_description='Found near food court',
        status=Item.Status.FOUND,
        category=seed_base['cat'],
        location=seed_base['loc'],
        reported_by=sec,
    )
    priv = PrivateDetail(item=item)
    priv.set_details({'exact_contents': 'Metro card and campus ID 0412'})
    priv.save()

    c1_client = APIClient()
    c1_client.force_authenticate(user=stu1)
    c2_client = APIClient()
    c2_client.force_authenticate(user=stu2)
    sec_client = APIClient()
    sec_client.force_authenticate(user=sec)

    r1 = c1_client.post('/api/claims/', {'item': item.id}, format='json')
    r2 = c2_client.post('/api/claims/', {'item': item.id}, format='json')
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert Claim.objects.filter(item=item).count() == 2

    # stu1 answers correctly, stu2 answers wrong
    c1_client.post(f"/api/claims/{r1.data['id']}/verify/", {
        'answers': {'exact_contents': 'Metro card and campus ID 0412'}
    }, format='json')
    c2_client.post(f"/api/claims/{r2.data['id']}/verify/", {
        'answers': {'exact_contents': 'Cash only'}
    }, format='json')

    # Security approves stu1 -> stu2's competing claim is automatically rejected
    app = sec_client.post(f"/api/claims/{r1.data['id']}/verify/", {'action': 'approve'}, format='json')
    assert app.status_code == 200
    assert Claim.objects.get(pk=r1.data['id']).status == Claim.Status.APPROVED
    assert Claim.objects.get(pk=r2.data['id']).status == Claim.Status.REJECTED

    # Ageing test: item older than 30 days moves to DisposalRecord queue
    old_item = Item.objects.create(
        title='Old Unclaimed Umbrella',
        public_description='Black umbrella',
        status=Item.Status.FOUND,
        category=seed_base['cat'],
        location=seed_base['loc'],
        reported_by=sec,
        timestamp=timezone.now() - timedelta(days=45),
    )
    call_command('flag_ageing_items')
    assert DisposalRecord.objects.filter(item=old_item).exists()
    old_item.refresh_from_db()
    assert old_item.disposal_flagged_at is not None
