"""Management command: flag unclaimed items past retention period into DisposalRecord queue."""
from datetime import timedelta
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from lostfound.models import AuditEntry, DisposalRecord, Item


class Command(BaseCommand):
    help = 'Flag unclaimed items past retention period into the disposal queue.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=None, help='Override retention days threshold')

    def handle(self, *args, **options):
        override_days = options.get('days')
        now = timezone.now()
        flagged_count = 0

        candidates = Item.objects.filter(
            status__in=[Item.Status.FOUND, Item.Status.CLAIMED],
            disposal__isnull=True,
        ).select_related('category')

        for item in candidates:
            retention = override_days if override_days is not None else (
                item.category.retention_days or getattr(settings, 'DEFAULT_RETENTION_DAYS', 30)
            )
            cutoff = now - timedelta(days=retention)
            if item.timestamp <= cutoff:
                DisposalRecord.objects.create(
                    item=item,
                    flagged_at=now,
                    retention_days=retention,
                )
                item.disposal_flagged_at = now
                item.save(update_fields=['disposal_flagged_at', 'updated_at'])
                AuditEntry.objects.create(
                    action='ITEM_FLAGGED_FOR_DISPOSAL',
                    target_type='Item',
                    target_id=str(item.pk),
                    metadata={'retention_days': retention},
                )
                flagged_count += 1

        self.stdout.write(self.style.SUCCESS(f'Flagged {flagged_count} ageing item(s) for disposal.'))
