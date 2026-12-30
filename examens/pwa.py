"""Rend l'application installable sur un téléphone ou un ordinateur (PWA)."""
from django.http import JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.cache import never_cache


def manifeste(request):
    """Carte d'identité de l'application : son nom, son icône et ses couleurs."""
    def icone(nom, taille, usage='any'):
        return {'src': static(f'examens/{nom}.png'), 'sizes': f'{taille}x{taille}',
                'type': 'image/png', 'purpose': usage}
    return JsonResponse({
        'id': '/',
        'name': "Télé-Radio du Tchad",
        'short_name': "Télé-Radio",
        'description': "Envoi et interprétation des examens d'imagerie à distance.",
        'lang': 'fr',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'background_color': '#ffffff',
        'theme_color': '#002664',
        'icons': [icone('icone-192', 192), icone('icone-512', 512),
                  icone('icone-pleine-512', 512, 'maskable')],
    }, content_type='application/manifest+json')


@never_cache
def service_worker(request):
    # À la racine du site, pour s'appliquer à toutes les pages.
    return render(request, 'examens/sw.js', content_type='text/javascript; charset=utf-8')


def hors_ligne(request):
    return render(request, 'examens/hors_ligne.html')
