"""DRF serializers with strict structural redaction of PrivateDetail."""
from rest_framework import serializers

from .models import (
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


class ItemCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ItemCategory
        fields = ['id', 'name', 'slug', 'parent', 'custom_attributes', 'retention_days']


class LocationSerializer(serializers.ModelSerializer):
    full_label = serializers.CharField(read_only=True)

    class Meta:
        model = Location
        fields = ['id', 'building', 'floor', 'zone', 'code', 'map_x', 'map_y', 'full_label']


class PublicItemSerializer(serializers.ModelSerializer):
    """
    Public-safe serializer for Item.
    Structurally has ZERO access to PrivateDetail.
    """
    category_name = serializers.CharField(source='category.name', read_only=True)
    location_label = serializers.CharField(source='location.full_label', read_only=True)
    reported_by_username = serializers.CharField(source='reported_by.username', read_only=True)

    class Meta:
        model = Item
        fields = [
            'id',
            'title',
            'public_description',
            'contact_phone',
            'status',
            'category',
            'category_name',
            'location',
            'location_label',
            'reported_by_username',
            'image',
            'timestamp',
            'created_at',
        ]
        read_only_fields = ['id', 'reported_by_username', 'created_at']


class PrivateDetailSerializer(serializers.ModelSerializer):
    """Security-only serializer for encrypted PrivateDetail."""
    details = serializers.SerializerMethodField()

    class Meta:
        model = PrivateDetail
        fields = ['id', 'item', 'details', 'created_at', 'updated_at']

    def get_details(self, obj):
        return obj.get_details()


class MatchSuggestionSerializer(serializers.ModelSerializer):
    lost_item = PublicItemSerializer(read_only=True)
    found_item = PublicItemSerializer(read_only=True)

    class Meta:
        model = MatchSuggestion
        fields = [
            'id',
            'lost_item',
            'found_item',
            'confidence_score',
            'text_score',
            'category_score',
            'location_score',
            'time_score',
            'status',
            'created_at',
        ]


class VerificationChallengeSerializer(serializers.ModelSerializer):
    class Meta:
        model = VerificationChallenge
        fields = ['id', 'questions', 'answers', 'auto_score', 'max_score', 'passed', 'submitted_at']
        read_only_fields = ['id', 'questions', 'auto_score', 'max_score', 'passed', 'submitted_at']


class ClaimSerializer(serializers.ModelSerializer):
    claimant_username = serializers.CharField(source='claimant.username', read_only=True)
    item_title = serializers.CharField(source='item.title', read_only=True)
    challenge = VerificationChallengeSerializer(read_only=True)

    class Meta:
        model = Claim
        fields = [
            'id',
            'item',
            'item_title',
            'claimant',
            'claimant_username',
            'status',
            'claimant_note',
            'verification_score',
            'security_notes',
            'challenge',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'claimant',
            'claimant_username',
            'status',
            'verification_score',
            'created_at',
            'updated_at',
        ]


class CustodyRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustodyRecord
        fields = [
            'id',
            'item',
            'custody_location',
            'intake_by',
            'intake_at',
            'handover_to',
            'handover_by',
            'handover_at',
            'otp_verified',
            'signature_name',
            'proof_photo',
        ]
        read_only_fields = ['id', 'intake_by', 'intake_at', 'handover_by', 'handover_at', 'otp_verified']


class DisposalRecordSerializer(serializers.ModelSerializer):
    item_title = serializers.CharField(source='item.title', read_only=True)

    class Meta:
        model = DisposalRecord
        fields = [
            'id',
            'item',
            'item_title',
            'flagged_at',
            'retention_days',
            'disposal_method',
            'disposed_by',
            'disposed_at',
            'notes',
        ]
