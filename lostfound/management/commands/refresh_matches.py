"""Management command: nightly match refresh for active Lost & Found items."""
from django.core.management.base import BaseCommand
from lostfound.matching import compute_matches_for_item
from lostfound.models import Item


class Command(BaseCommand):
    help = 'Refresh PostgreSQL full-text & trigram match suggestions for all active Lost/Found items.'

    def handle(self, *args, **options):
        active_items = Item.objects.filter(status__in=[Item.Status.LOST, Item.Status.FOUND])
        total_matches = 0
        for item in active_items:
            matches = compute_matches_for_item(item)
            total_matches += len(matches)
        self.stdout.write(
            self.style.SUCCESS(f'Refreshed matches across {active_items.count()} items ({total_matches} suggestions).')
        )
