"""PostgreSQL full-text search + pg_trgm matching engine for Lost & Found items."""
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector, TrigramSimilarity
from django.db.models import F
from django.db.models.functions import Greatest

from .models import AuditEntry, Item, MatchSuggestion


def update_item_search_vector(item: Item) -> None:
    """Populate PostgreSQL tsvector on Item."""
    Item.objects.filter(pk=item.pk).update(
        search_vector=SearchVector('title', weight='A') + SearchVector('public_description', weight='B')
    )


def compute_matches_for_item(item: Item, min_confidence: float = 0.25, limit: int = 8) -> list[MatchSuggestion]:
    """
    Find potential Lost <-> Found matches using PostgreSQL SearchRank + TrigramSimilarity,
    combined with category, location, and time proximity.
    """
    update_item_search_vector(item)
    if item.status not in (Item.Status.LOST, Item.Status.FOUND):
        return []

    target_status = Item.Status.FOUND if item.status == Item.Status.LOST else Item.Status.LOST
    query_text = f"{item.title} {item.public_description}".strip()
    search_query = SearchQuery(query_text, search_type='websearch')

    candidates = (
        Item.objects.filter(status=target_status)
        .select_related('category', 'category__parent', 'location')
        .annotate(
            rank=SearchRank(F('search_vector'), search_query),
            trgm_title=TrigramSimilarity('title', item.title),
            trgm_desc=TrigramSimilarity('public_description', item.public_description or item.title),
            trgm=Greatest(F('trgm_title'), F('trgm_desc')),
        )
        .order_by('-trgm', '-rank')[:40]
    )

    suggestions = []
    for cand in candidates:
        text_score = min(1.0, float(cand.trgm or 0.0) * 0.8 + min(float(cand.rank or 0.0), 1.0) * 0.4)

        if cand.category_id == item.category_id:
            cat_score = 1.0
        elif (
            cand.category.parent_id
            and item.category.parent_id
            and cand.category.parent_id == item.category.parent_id
        ) or cand.category.parent_id == item.category_id or item.category.parent_id == cand.category_id:
            cat_score = 0.6
        else:
            cat_score = 0.0

        if cand.location_id == item.location_id:
            loc_score = 1.0
        elif cand.location.building.lower() == item.location.building.lower():
            loc_score = 0.7
        else:
            loc_score = 0.15

        delta_days = abs((item.timestamp - cand.timestamp).total_seconds()) / 86400.0
        time_score = max(0.0, 1.0 - (delta_days / 30.0))

        confidence = round(
            0.45 * text_score + 0.25 * cat_score + 0.20 * loc_score + 0.10 * time_score,
            4,
        )
        if confidence < min_confidence:
            continue

        lost_obj, found_obj = (item, cand) if item.status == Item.Status.LOST else (cand, item)
        suggestion, _ = MatchSuggestion.objects.update_or_create(
            lost_item=lost_obj,
            found_item=found_obj,
            defaults={
                'confidence_score': confidence,
                'text_score': round(text_score, 4),
                'category_score': round(cat_score, 4),
                'location_score': round(loc_score, 4),
                'time_score': round(time_score, 4),
            },
        )
        suggestions.append(suggestion)

    suggestions.sort(key=lambda s: s.confidence_score, reverse=True)
    if suggestions:
        AuditEntry.objects.create(
            actor=item.reported_by,
            action='MATCHES_COMPUTED',
            target_type='Item',
            target_id=str(item.pk),
            metadata={'match_count': len(suggestions[:limit])},
        )
    return suggestions[:limit]
