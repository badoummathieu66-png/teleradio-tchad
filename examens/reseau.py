from django.conf import settings


def adresse_ip(request):
    """Adresse de la personne. En ligne, l'hébergeur la donne dans un en-tête à part."""
    if request is None:
        return 'inconnue'
    if settings.DERRIERE_PROXY and request.META.get('HTTP_X_REAL_IP'):
        return request.META['HTTP_X_REAL_IP']
    return request.META.get('REMOTE_ADDR', 'inconnue')
