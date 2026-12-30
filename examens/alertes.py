"""Alerte par e-mail : le radiologue choisi, ou tous les radiologues pour un examen urgent."""
import logging

from django.core.mail import EmailMessage

from .roles import radiologues

logger = logging.getLogger(__name__)


def prevenir_radiologues(examen, lien):
    """Envoie un seul message, sans aucune information sur le patient."""
    destinataires = radiologues()
    if examen.radiologue_choisi_id:
        destinataires = destinataires.filter(pk=examen.radiologue_choisi_id)
    elif not examen.urgent:
        return  # pas de message à tout le monde pour un examen normal
    adresses = sorted(set(destinataires.exclude(email='').values_list('email', flat=True)))
    if not adresses:
        return
    try:
        EmailMessage(
            subject="Examen urgent à interpréter" if examen.urgent else "Examen à interpréter",
            body=(
                f"Un examen {'urgent ' if examen.urgent else ''}"
                f"{'vous est adressé' if examen.radiologue_choisi_id else 'attend une interprétation'}"
                f" (examen n° {examen.pk}).\n\n"
                f"Connectez-vous pour le prendre en charge :\n{lien}\n"
            ),
            bcc=adresses,  # chacun ne voit que sa propre adresse
        ).send()
    except Exception:
        # L'examen est déjà enregistré : une panne d'e-mail ne doit pas bloquer l'envoi.
        logger.exception("Alerte non envoyée pour l'examen %s", examen.pk)


def prevenir_remplacement(examen, remplacant):
    """Dit au radiologue choisi qu'un confrère a pris l'examen à sa place."""
    choisi = examen.radiologue_choisi
    if not choisi.email or not choisi.is_active:
        return
    try:
        EmailMessage(
            subject=f"Examen n° {examen.pk} pris en charge par un confrère",
            body=(
                f"L'examen n° {examen.pk} vous avait été envoyé. En votre absence, "
                f"il a été pris en charge par Dr {remplacant}, pour que le patient n'attende pas.\n\n"
                "Vous n'avez rien à faire.\n"
            ),
            to=[choisi.email],
        ).send()
    except Exception:
        # L'examen est déjà pris en charge : une panne d'e-mail ne doit pas bloquer.
        logger.exception("Remplacement non signalé pour l'examen %s", examen.pk)
