"""Management command: seed realistic campus Lost & Found demo data with sample photos."""
from datetime import timedelta
from io import BytesIO

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand
from django.utils import timezone
from PIL import Image, ImageDraw

from lostfound.images import strip_exif_and_resize
from lostfound.matching import compute_matches_for_item
from lostfound.models import (
    CustodyRecord,
    Item,
    ItemCategory,
    Location,
    PrivateDetail,
    User,
)


def _render_item_photo(kind: str, bg_top: tuple, bg_bot: tuple, accent: tuple) -> SimpleUploadedFile:
    """Generate a clean 960x600 studio-style item photo and strip EXIF via Pillow pipeline."""
    w, h = 960, 600
    img = Image.new('RGB', (w, h), bg_top)
    draw = ImageDraw.Draw(img)

    # Soft studio gradient background
    for y in range(h):
        t = y / h
        r = int(bg_top[0] * (1 - t) + bg_bot[0] * t)
        g = int(bg_top[1] * (1 - t) + bg_bot[1] * t)
        b = int(bg_top[2] * (1 - t) + bg_bot[2] * t)
        draw.line([(0, y), (w, y)], fill=(r, g, b))

    # Subtle surface shadow
    draw.ellipse([240, 420, 720, 485], fill=(max(0, bg_bot[0] - 28), max(0, bg_bot[1] - 28), max(0, bg_bot[2] - 28)))

    if kind == 'laptop':
        # Space grey laptop silhouette
        draw.rounded_rectangle([270, 145, 690, 415], radius=18, fill=(58, 62, 70), outline=(35, 38, 44), width=4)
        draw.rounded_rectangle([288, 163, 672, 395], radius=8, fill=(24, 34, 62))
        draw.polygon([(220, 415), (740, 415), (765, 442), (195, 442)], fill=(140, 146, 158))
        draw.rounded_rectangle([440, 418, 520, 426], radius=4, fill=(95, 100, 110))
    elif kind == 'wallet':
        # Navy leather cardholder
        draw.rounded_rectangle([320, 185, 640, 415], radius=20, fill=(26, 44, 84), outline=(18, 30, 60), width=4)
        draw.line([(335, 245), (625, 245)], fill=accent, width=3)
        draw.line([(335, 305), (625, 305)], fill=(65, 92, 150), width=2)
        draw.rounded_rectangle([360, 165, 520, 225], radius=8, fill=(240, 244, 255))
    elif kind == 'headphones':
        # Over-ear wireless headphones
        draw.arc([330, 115, 630, 395], start=180, end=360, fill=(28, 30, 34), width=22)
        draw.rounded_rectangle([310, 255, 375, 405], radius=32, fill=(32, 34, 38), outline=accent, width=3)
        draw.rounded_rectangle([585, 255, 650, 405], radius=32, fill=(32, 34, 38), outline=accent, width=3)
    elif kind == 'bottle':
        # Cobalt insulated water bottle
        draw.rounded_rectangle([415, 115, 545, 155], radius=10, fill=(30, 32, 36))
        draw.rounded_rectangle([395, 152, 565, 455], radius=28, fill=accent, outline=(25, 55, 175), width=4)
        draw.rectangle([397, 290, 563, 330], fill=(255, 255, 255))
    elif kind == 'airpods':
        # White earbuds charging case
        draw.rounded_rectangle([375, 170, 585, 415], radius=48, fill=(248, 249, 252), outline=(210, 214, 222), width=4)
        draw.line([(377, 255), (583, 255)], fill=(205, 210, 218), width=3)
        draw.ellipse([474, 290, 486, 302], fill=accent)
    else:
        # Backpack
        draw.rounded_rectangle([340, 145, 620, 445], radius=42, fill=(34, 38, 44), outline=(20, 22, 26), width=4)
        draw.rounded_rectangle([375, 285, 585, 415], radius=18, fill=(48, 54, 64), outline=accent, width=3)
        draw.arc([435, 105, 525, 175], start=180, end=360, fill=(34, 38, 44), width=12)

    buf = BytesIO()
    img.save(buf, format='JPEG', quality=90)
    buf.seek(0)
    raw = SimpleUploadedFile(f'{kind}.jpg', buf.read(), content_type='image/jpeg')
    return strip_exif_and_resize(raw, prefix=f'sample_{kind}')


class Command(BaseCommand):
    help = 'Seed demo campus categories, locations, RBAC users, and Lost/Found items with photos.'

    def handle(self, *args, **options):
        student, _ = User.objects.get_or_create(
            username='student1',
            defaults={'role': User.Role.STUDENT_STAFF, 'campus_id': 'STU-2026-0412', 'email': 'student1@campus.edu'},
        )
        student.set_password('demo1234')
        student.save()

        security, _ = User.objects.get_or_create(
            username='security1',
            defaults={'role': User.Role.SECURITY, 'campus_id': 'SEC-009', 'email': 'security@campus.edu'},
        )
        security.set_password('demo1234')
        security.save()

        admin_user, _ = User.objects.get_or_create(
            username='admin1',
            defaults={'role': User.Role.CAMPUS_ADMIN, 'campus_id': 'ADM-001', 'email': 'admin@campus.edu', 'is_staff': True},
        )
        admin_user.set_password('demo1234')
        admin_user.save()

        cats = {}
        for name, slug, days in [
            ('Electronics', 'electronics', 60),
            ('Keys & Access Cards', 'keys-cards', 30),
            ('Bags & Wallets', 'bags-wallets', 45),
            ('Books & Notebooks', 'books-notebooks', 30),
            ('Personal Accessories', 'accessories', 30),
        ]:
            obj, _ = ItemCategory.objects.get_or_create(slug=slug, defaults={'name': name, 'retention_days': days})
            cats[slug] = obj

        locs = {}
        for building, floor, zone, code, mx, my in [
            ('Main Library', 'Floor 2', 'Quiet Study Zone', 'LIB-2Q', 32, 28),
            ('Main Library', 'Floor 1', 'Reference Desk', 'LIB-1R', 35, 34),
            ('Engineering Block A', 'Floor 3', 'Robotics Lab', 'ENG-3R', 68, 30),
            ('Student Union', 'Ground Floor', 'Food Court', 'STU-GF', 48, 62),
            ('Science Complex', 'Floor 1', 'Lecture Hall 102', 'SCI-102', 74, 68),
            ('Main Gate', 'Ground Floor', 'Security Desk', 'GATE-01', 18, 78),
        ]:
            obj, _ = Location.objects.get_or_create(
                code=code,
                defaults={'building': building, 'floor': floor, 'zone': zone, 'map_x': mx, 'map_y': my},
            )
            locs[code] = obj

        now = timezone.now()
        sample_specs = [
            {
                'title': 'Space Grey MacBook Pro 14"',
                'desc': 'Found in a charcoal sleeve near the power outlets.',
                'status': Item.Status.FOUND,
                'cat': cats['electronics'],
                'loc': locs['LIB-2Q'],
                'user': security,
                'ts': now - timedelta(hours=6),
                'kind': 'laptop',
                'bg': ((238, 242, 255), (218, 226, 250)),
                'priv': {'serial_number': 'C02YM492JGH5', 'lock_screen': 'Blue cobalt wave wallpaper', 'unique_marks': 'Tiny scratch on bottom left corner'},
                'custody': 'Main Gate Security Desk',
            },
            {
                'title': 'Lost MacBook Pro 14 Space Grey',
                'desc': 'Left in charcoal laptop sleeve on second floor study tables.',
                'status': Item.Status.LOST,
                'cat': cats['electronics'],
                'loc': locs['LIB-2Q'],
                'user': student,
                'ts': now - timedelta(hours=8),
                'kind': 'laptop',
                'bg': ((244, 245, 248), (226, 229, 236)),
                'priv': None,
                'custody': None,
            },
            {
                'title': 'Navy Leather Cardholder Wallet',
                'desc': 'Slim navy cardholder found near coffee counter.',
                'status': Item.Status.FOUND,
                'cat': cats['bags-wallets'],
                'loc': locs['STU-GF'],
                'user': security,
                'ts': now - timedelta(days=1),
                'kind': 'wallet',
                'bg': ((238, 242, 255), (215, 224, 248)),
                'priv': {'exact_contents': 'Campus ID ending 0412 and metro pass', 'unique_marks': 'Embossed initials K.V. inside flap'},
                'custody': 'Student Union Desk',
            },
            {
                'title': 'Sony WH-1000XM5 Headphones',
                'desc': 'Black over-ear wireless headphones in fabric case.',
                'status': Item.Status.FOUND,
                'cat': cats['electronics'],
                'loc': locs['ENG-3R'],
                'user': security,
                'ts': now - timedelta(days=2),
                'kind': 'headphones',
                'bg': ((240, 243, 250), (220, 226, 240)),
                'priv': {'exact_contents': 'USB-C braided cable and airplane adapter', 'unique_marks': 'Silver sticker inside left earcup'},
                'custody': 'Main Gate Security Desk',
            },
            {
                'title': 'Cobalt Insulated Bottle 32oz',
                'desc': 'Matte cobalt stainless water bottle left in front row.',
                'status': Item.Status.FOUND,
                'cat': cats['accessories'],
                'loc': locs['SCI-102'],
                'user': security,
                'ts': now - timedelta(hours=14),
                'kind': 'bottle',
                'bg': ((242, 246, 255), (222, 231, 252)),
                'priv': {'unique_marks': 'Small dent on base rim and campus sticker'},
                'custody': 'Science Complex Desk',
            },
            {
                'title': 'Apple AirPods Pro (2nd Gen)',
                'desc': 'White charging case found by reference desk.',
                'status': Item.Status.FOUND,
                'cat': cats['electronics'],
                'loc': locs['LIB-1R'],
                'user': security,
                'ts': now - timedelta(hours=20),
                'kind': 'airpods',
                'bg': ((235, 240, 252), (212, 221, 245)),
                'priv': {'serial_number': 'H99K23LMN8', 'unique_marks': 'Initials M.R. engraved on back'},
                'custody': 'Main Gate Security Desk',
            },
            {
                'title': 'Charcoal Commuter Backpack',
                'desc': 'Medium black commuter pack with padded laptop sleeve.',
                'status': Item.Status.LOST,
                'cat': cats['bags-wallets'],
                'loc': locs['STU-GF'],
                'user': student,
                'ts': now - timedelta(days=1, hours=4),
                'kind': 'backpack',
                'bg': ((244, 245, 248), (224, 228, 236)),
                'priv': None,
                'custody': None,
            },
        ]

        created_items = []
        for spec in sample_specs:
            item, created = Item.objects.get_or_create(
                title=spec['title'],
                defaults={
                    'public_description': spec['desc'],
                    'status': spec['status'],
                    'category': spec['cat'],
                    'location': spec['loc'],
                    'reported_by': spec['user'],
                    'timestamp': spec['ts'],
                },
            )
            if not item.image:
                item.image = _render_item_photo(spec['kind'], spec['bg'][0], spec['bg'][1], (47, 99, 255))
                item.save(update_fields=['image'])
            if spec['priv'] and not hasattr(item, 'private_detail'):
                priv = PrivateDetail(item=item)
                priv.set_details(spec['priv'])
                priv.save()
            if spec['custody'] and not hasattr(item, 'custody'):
                CustodyRecord.objects.create(item=item, custody_location=spec['custody'], intake_by=security)
            created_items.append(item)

        for item in created_items:
            compute_matches_for_item(item)

        cache.clear()
        self.stdout.write(self.style.SUCCESS(f'Demo data seeded with {len(created_items)} pictured items.'))
