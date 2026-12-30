from django import template

register = template.Library()


@register.filter
def duree(delta):
    """Affiche une durée courte : 12 min, 3 h 20, 2 j 5 h."""
    if delta is None:
        return '—'
    minutes = max(0, int(delta.total_seconds() // 60))
    heures, minutes = divmod(minutes, 60)
    jours, heures = divmod(heures, 24)
    if jours >= 7:
        return f"{jours} j"
    if jours:
        return f"{jours} j {heures} h" if heures else f"{jours} j"
    if heures:
        return f"{heures} h {minutes:02d}"
    return f"{minutes} min"


@register.filter
def part_de_24h(delta):
    """Pourcentage de 24 heures déjà écoulé (100 au maximum), pour la jauge."""
    return max(2, min(100, int(delta.total_seconds() / 864)))
