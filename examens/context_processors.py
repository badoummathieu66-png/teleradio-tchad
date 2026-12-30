from django.conf import settings

from .models import Examen
from .roles import is_radiologue, is_technicien


def menu(request):
    """Informations dont le menu a besoin sur toutes les pages."""
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated or request.path.startswith('/admin/'):
        return {'demo': settings.DEMO}
    radiologue = is_radiologue(user)
    contexte = {'demo': settings.DEMO, 'est_radiologue': radiologue, 'est_technicien': is_technicien(user)}
    if radiologue:
        file = Examen.objects.file_attente(user)
        contexte['remplacements'] = (Examen.objects.pris_par_un_confrere(user)
                                     .select_related('patient', 'radiologue_compte'))
        contexte['nb_attente'] = file.count()
        contexte['nb_urgents'] = file.filter(urgent=True).count()
    return contexte
