"""Contrôle des fichiers envoyés (utilisé par le modèle Image, donc partout : site et admin)."""
import os

from django.conf import settings
from django.core.exceptions import ValidationError


# Types de fichiers acceptés : extension -> type réel attendu dans le contenu
TYPES_PAR_EXTENSION = {
    '.jpg': 'jpeg',
    '.jpeg': 'jpeg',
    '.png': 'png',
    '.mp4': 'mp4_mov',
    '.mov': 'mp4_mov',
    '.webm': 'webm',
    '.avi': 'avi',
    '.dcm': 'dicom',
}

# Limites pour un seul envoi (modifiables ici si besoin).
# En démonstration, un envoi ne peut pas prendre toute la place disponible.
NOMBRE_MAX = 2000
TOTAL_MAX_MO = min(1000, settings.DEMO_ESPACE_MO * 3 // 4) if settings.DEMO else 1000

# Un seul fichier peut contenir toutes les coupes d'un scanner
TAILLE_MAX_MO = TOTAL_MAX_MO
TAILLE_MAX = TAILLE_MAX_MO * 1024 * 1024


def espace_utilise():
    """Place prise par tous les fichiers envoyés, en octets."""
    return sum(
        os.path.getsize(os.path.join(dossier, nom))
        for dossier, _, noms in os.walk(settings.MEDIA_ROOT) for nom in noms
    )


def type_reel_du_fichier(fichier):
    """Lit les premiers octets du fichier pour deviner son vrai type,
    sans se fier au nom ni à l'extension."""
    debut = fichier.read(132)
    fichier.seek(0)  # on remet le fichier au début pour la suite

    if debut.startswith(b'\xff\xd8\xff'):
        return 'jpeg'
    if debut.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if debut[4:8] in (b'ftyp', b'moov', b'mdat', b'free', b'wide', b'skip'):
        return 'mp4_mov'
    if debut.startswith(b'\x1aE\xdf\xa3'):
        return 'webm'
    if debut[0:4] == b'RIFF' and debut[8:12] == b'AVI ':
        return 'avi'
    if debut[128:132] == b'DICM':
        return 'dicom'
    return None


def valider_fichier_medical(fichier):
    # Fichier déjà enregistré auparavant : inutile de le contrôler à nouveau.
    if getattr(fichier, '_committed', False):
        return

    # 1. L'extension doit être dans la liste autorisée
    extension = os.path.splitext(fichier.name)[1].lower()
    if extension not in TYPES_PAR_EXTENSION:
        raise ValidationError(
            "Format non autorisé. Formats acceptés : DICOM (.dcm), JPG, PNG, MP4, MOV, WEBM, AVI."
        )

    # 2. La taille ne doit pas dépasser la limite
    if fichier.size > TAILLE_MAX:
        raise ValidationError(f"Fichier trop volumineux (maximum {TAILLE_MAX_MO} Mo).")

    # 3. Le contenu réel doit correspondre à l'extension
    if type_reel_du_fichier(fichier) != TYPES_PAR_EXTENSION[extension]:
        raise ValidationError(
            "Le contenu du fichier ne correspond pas à son format. Fichier refusé."
        )
