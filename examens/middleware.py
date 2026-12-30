from django.utils.cache import add_never_cache_headers


class SansCacheMiddleware:
    """Gère la durée de la session et interdit au navigateur de garder les pages d'une personne connectée.

    Sur un ordinateur partagé, le bouton « Précédent » ne doit pas montrer
    le dossier d'un patient après la déconnexion.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        reponse = self.get_response(request)
        if request.user.is_authenticated:
            # Prolonge la session à chaque action de la personne, mais pas pour
            # les vérifications automatiques de alertes.js : sinon un poste
            # abandonné resterait connecté.
            if 'X-Arriere-Plan' not in request.headers:
                request.session.modified = True
            add_never_cache_headers(reponse)
        return reponse
