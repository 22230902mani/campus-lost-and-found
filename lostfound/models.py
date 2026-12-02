"""PostgreSQL models for Campus Lost & Found (P09) with strict PrivateDetail separation."""
import secrets
from datetime import timedelta
from django.contrib.auth.models import AbstractUser
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.core.exceptions import PermissionDenied
from django.db import models
from django.utils import timezone

from .crypto import decrypt_json, encrypt_json


class User(AbstractUser):
    class Role(models.TextChoices):
        STUDENT_STAFF = 'STUDENT_STAFF', 'Student / Staff'
        SECURITY = 'SECURITY', 'Security Personnel'
        CAMPUS_ADMIN = 'CAMPUS_ADMIN', 'Campus Administrator'
        SYSTEM_ADMIN = 'SYSTEM_ADMIN', 'System Administrator'

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STUDENT_STAFF)
    campus_id = models.CharField(max_length=32, blank=True)
    phone = models.CharField(max_length=24, blank=True)

    @property
    def is_security(self) -> bool:
        return self.role in (self.Role.SECURITY, self.Role.SYSTEM_ADMIN) or self.is_superuser

    @property
    def is_campus_admin(self) -> bool:
        return self.role in (self.Role.CAMPUS_ADMIN, self.Role.SYSTEM_ADMIN) or self.is_superuser

    @property
    def is_system_admin(self) -> bool:
        return self.role == self.Role.SYSTEM_ADMIN or self.is_superuser

    @property
    def can_access_private_details(self) -> bool:
        return self.is_security

    @property
    def can_view_admin_dashboard(self) -> bool:
        return self.role in (
            self.Role.SECURITY,
            self.Role.CAMPUS_ADMIN,
            self.Role.SYSTEM_ADMIN,
        ) or self.is_superuser


class ItemCategory(models.Model):
    parent = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.CASCADE, related_name='children'
    )
    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=90, unique=True)
    custom_attributes = models.JSONField(default=list, blank=True)
    retention_days = models.PositiveIntegerField(default=30)

    class Meta:
        verbose_name_plural = 'Item Categories'
        ordering = ['name']

    def __str__(self) -> str:
        if self.parent:
            return f"{self.parent.name} / {self.name}"
        return self.name


class Location(models.Model):
    parent = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.CASCADE, related_name='children'
    )
    building = models.CharField(max_length=100)
    floor = models.CharField(max_length=40, blank=True)
    zone = models.CharField(max_length=100, blank=True)
    code = models.CharField(max_length=40, unique=True)
    map_x = models.FloatField(default=50.0)
    map_y = models.FloatField(default=50.0)

    class Meta:
        ordering = ['building', 'floor', 'zone']

    @property
    def full_label(self) -> str:
        parts = [p for p in (self.building, self.floor, self.zone) if p]
        return ' · '.join(parts)

    def __str__(self) -> str:
        return self.full_label


class Item(models.Model):
    class Status(models.TextChoices):
        LOST = 'LOST', 'Lost'
        FOUND = 'FOUND', 'Found'
        CLAIMED = 'CLAIMED', 'Claimed'
        RECOVERED = 'RECOVERED', 'Recovered'
        HANDED_OVER = 'HANDED_OVER', 'Handed Over'
        DISPOSED = 'DISPOSED', 'Disposed'

    title = models.CharField(max_length=140)
    public_description = models.TextField(blank=True)
    contact_phone = models.CharField(max_length=24, blank=True, default='')
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.FOUND, db_index=True)
    category = models.ForeignKey(ItemCategory, on_delete=models.PROTECT, related_name='items')
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name='items')
    reported_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='reported_items')
    image = models.ImageField(upload_to='items/%Y/%m/', null=True, blank=True)
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)
    search_vector = SearchVectorField(null=True, blank=True)
    disposal_flagged_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-timestamp', '-id']
        indexes = [
            GinIndex(fields=['search_vector']),
            GinIndex(name='item_title_trgm_idx', fields=['title'], opclasses=['gin_trgm_ops']),
            GinIndex(name='item_desc_trgm_idx', fields=['public_description'], opclasses=['gin_trgm_ops']),
        ]

    def __str__(self) -> str:
        return f"[{self.status}] {self.title}"


class PrivateDetailManager(models.Manager):
    """Restricted manager: public views have zero structural access to PrivateDetail."""

    def public_redacted(self):
        return self.none()

    def for_security(self, user):
        if not user or not user.is_authenticated or not user.can_access_private_details:
            raise PermissionDenied("Only Security Personnel may access private item details.")
        return self.get_queryset()

    def for_verification(self):
        """Internal accessor for automated verification challenge generation and scoring."""
        return self.get_queryset()


class PrivateDetail(models.Model):
    """
    Completely separate model holding encrypted identifying details for Found items.
    NEVER serialized or exposed on public endpoints or templates.
    """
    item = models.OneToOneField(Item, on_delete=models.CASCADE, related_name='private_detail')
    encrypted_payload = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = PrivateDetailManager()

    def set_details(self, details: dict) -> None:
        cleaned = {str(k): str(v).strip() for k, v in details.items() if v is not None and str(v).strip()}
        self.encrypted_payload = encrypt_json(cleaned)

    def get_details(self) -> dict:
        return decrypt_json(self.encrypted_payload)

    def generate_challenge_questions(self) -> list[dict]:
        """Build verification questions from stored private attributes without exposing answers."""
        details = self.get_details()
        prompt_map = {
            'serial_number': 'Enter the serial number, engraved ID, or last 4 digits on the item.',
            'lock_screen': 'Describe the lock screen wallpaper, sticker, or case artwork.',
            'exact_contents': 'List the exact contents inside (e.g., cards, keys, notebooks, cables).',
            'unique_marks': 'Describe any unique scratches, dents, initials, or hidden markings.',
        }
        questions = []
        for key, label in prompt_map.items():
            if details.get(key):
                questions.append({'key': key, 'prompt': label})
        for key, val in details.items():
            if key not in prompt_map and val:
                questions.append({
                    'key': key,
                    'prompt': f"Specify the item's {key.replace('_', ' ')}."
                })
        if not questions:
            questions.append({
                'key': 'general_proof',
                'prompt': 'Describe a specific identifying detail not visible on the public board.'
            })
        return questions

    def __str__(self) -> str:
        return f"PrivateDetail(item_id={self.item_id})"


class MatchSuggestion(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        CONFIRMED = 'CONFIRMED', 'Confirmed'
        DISMISSED = 'DISMISSED', 'Dismissed'

    lost_item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='lost_matches')
    found_item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='found_matches')
    confidence_score = models.FloatField(default=0.0)
    text_score = models.FloatField(default=0.0)
    category_score = models.FloatField(default=0.0)
    location_score = models.FloatField(default=0.0)
    time_score = models.FloatField(default=0.0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('lost_item', 'found_item')
        ordering = ['-confidence_score', '-created_at']

    def __str__(self) -> str:
        return f"Match({self.lost_item_id} <-> {self.found_item_id}: {self.confidence_score:.2f})"


class Claim(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        CHALLENGE_SENT = 'CHALLENGE_SENT', 'Challenge Sent'
        VERIFIED = 'VERIFIED', 'Verified'
        APPROVED = 'APPROVED', 'Approved'
        REJECTED = 'REJECTED', 'Rejected'
        COMPLETED = 'COMPLETED', 'Completed'

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='claims')
    claimant = models.ForeignKey(User, on_delete=models.CASCADE, related_name='claims')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.CHALLENGE_SENT)
    claimant_note = models.TextField(blank=True)
    verification_score = models.FloatField(default=0.0)
    security_notes = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name='reviewed_claims'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-verification_score', '-created_at']

    def __str__(self) -> str:
        return f"Claim #{self.id} on Item #{self.item_id} ({self.status})"


class VerificationChallenge(models.Model):
    claim = models.OneToOneField(Claim, on_delete=models.CASCADE, related_name='challenge')
    questions = models.JSONField(default=list)
    answers = models.JSONField(default=dict, blank=True)
    auto_score = models.FloatField(default=0.0)
    max_score = models.FloatField(default=100.0)
    passed = models.BooleanField(default=False)
    submitted_at = models.DateTimeField(null=True, blank=True)

    def evaluate_answers(self, answers: dict) -> float:
        """Score claimant answers against decrypted PrivateDetail using normalized token/substring overlap."""
        self.answers = answers
        try:
            priv = PrivateDetail.objects.for_verification().get(item=self.claim.item)
            truth = priv.get_details()
        except PrivateDetail.DoesNotExist:
            truth = {}

        if not self.questions:
            self.auto_score = 0.0
            self.passed = False
            self.submitted_at = timezone.now()
            self.save()
            return 0.0

        total_points = 0.0
        scored_questions = 0
        for q in self.questions:
            key = q['key']
            expected = str(truth.get(key, '')).strip().lower()
            given = str(answers.get(key, '')).strip().lower()
            if not expected:
                if given:
                    total_points += 0.5
                scored_questions += 1
                continue
            scored_questions += 1
            if given == expected or (len(given) >= 3 and given in expected) or (len(expected) >= 3 and expected in given):
                total_points += 1.0
            else:
                exp_tokens = set(expected.split())
                giv_tokens = set(given.split())
                if exp_tokens and giv_tokens:
                    overlap = len(exp_tokens & giv_tokens) / len(exp_tokens)
                    total_points += overlap

        score = round((total_points / max(scored_questions, 1)) * 100.0, 1)
        self.auto_score = score
        self.passed = score >= 60.0
        self.submitted_at = timezone.now()
        self.save()

        self.claim.verification_score = score
        self.claim.status = Claim.Status.VERIFIED if self.passed else Claim.Status.PENDING
        self.claim.save(update_fields=['verification_score', 'status', 'updated_at'])
        return score


class CustodyRecord(models.Model):
    item = models.OneToOneField(Item, on_delete=models.CASCADE, related_name='custody')
    custody_location = models.CharField(max_length=120, default='Main Gate Security Desk')
    intake_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='custody_intakes')
    intake_at = models.DateTimeField(default=timezone.now)
    handover_to = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name='received_handovers'
    )
    handover_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name='executed_handovers'
    )
    handover_at = models.DateTimeField(null=True, blank=True)
    otp_code = models.CharField(max_length=6, blank=True)
    otp_expires_at = models.DateTimeField(null=True, blank=True)
    otp_verified = models.BooleanField(default=False)
    signature_name = models.CharField(max_length=120, blank=True)
    proof_photo = models.ImageField(upload_to='handovers/%Y/%m/', null=True, blank=True)

    def issue_otp(self, recipient: User) -> str:
        code = f"{secrets.randbelow(1000000):06d}"
        self.otp_code = code
        self.otp_expires_at = timezone.now() + timedelta(minutes=30)
        self.handover_to = recipient
        self.otp_verified = False
        self.save(update_fields=['otp_code', 'otp_expires_at', 'handover_to', 'otp_verified'])
        return code


class DisposalRecord(models.Model):
    class Method(models.TextChoices):
        DONATED = 'DONATED', 'Donated'
        RECYCLED = 'RECYCLED', 'Recycled'
        DESTROYED = 'DESTROYED', 'Securely Destroyed'
        AUCTIONED = 'AUCTIONED', 'Campus Auction'

    item = models.OneToOneField(Item, on_delete=models.CASCADE, related_name='disposal')
    flagged_at = models.DateTimeField(default=timezone.now)
    retention_days = models.PositiveIntegerField(default=30)
    disposal_method = models.CharField(max_length=20, choices=Method.choices, default=Method.DONATED)
    disposed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name='disposals'
    )
    disposed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)


class AuditEntry(models.Model):
    actor = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='audit_logs')
    action = models.CharField(max_length=64, db_index=True)
    target_type = models.CharField(max_length=40)
    target_id = models.CharField(max_length=40)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError("AuditEntry records are immutable and cannot be modified.")
        return super().save(*args, **kwargs)
