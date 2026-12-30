"""Envoi des fichiers par petits morceaux, pour les gros scanners et les connexions qui coupent.

Le navigateur (envoi.js) découpe la sélection. Chaque morceau reçu est gardé :
après une coupure, l'envoi continue au lieu de recommencer. Le nom d'origine des
fichiers, qui peut contenir le nom du patient, n'est jamais enregistré.
"""
import os
import shutil
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .dicom import lire_entete
from .models import FichierRecu, Image
from .validators import (
    NOMBRE_MAX, TOTAL_MAX_MO, TYPES_PAR_EXTENSION, espace_utilise, type_reel_du_fichier,
    valider_fichier_medical,
)

MO = 1024 * 1024
MORCEAU_MAX = 8 * MO
RESERVE = 500 * MO  # place toujours laissée libre sur le disque
ABANDON = timedelta(hours=24)
PLUSIEURS_PATIENTS = "Ces fichiers DICOM appartiennent à plusieurs patients. Envoyez un examen par patient."


def verifier_place(octets, deja=0):
    """Refuse un envoi trop gros, ou plus gros que la place qui reste."""
    if octets > TOTAL_MAX_MO * MO:
        raise ValidationError(f"La sélection dépasse {TOTAL_MAX_MO} Mo. Envoyez-la en plusieurs fois.")
    reste = max(0, octets - deja)
    if settings.DEMO and espace_utilise() + reste > settings.DEMO_ESPACE_MO * MO:
        raise ValidationError(
            "La démonstration n'a plus de place. Demandez à l'administrateur de libérer des examens.")
    if shutil.disk_usage(settings.BASE_DIR).free < reste + RESERVE:
        raise ValidationError("Le serveur n'a plus assez de place. Prévenez l'administrateur.")


def de_l_envoi(compte, envoi):
    return FichierRecu.objects.filter(compte=compte, envoi=envoi)


def octets_recus(compte, envoi):
    return de_l_envoi(compte, envoi).aggregate(total=Sum('recu'))['total'] or 0


def etat(compte, envoi):
    """Ce que le serveur a déjà : {numéro du fichier: octets reçus}."""
    return dict(de_l_envoi(compte, envoi).values_list('numero', 'recu'))


def supprimer(recus):
    for recu in recus:
        default_storage.delete(recu.chemin)
        recu.delete()


def nettoyer():
    """Efface les envois commencés puis abandonnés."""
    supprimer(FichierRecu.objects.filter(date__lt=timezone.now() - ABANDON))


def recevoir(compte, envoi, numero, nom, taille, debut, bloc):
    """Ajoute un morceau à son fichier. Contrôle le fichier quand il est complet."""
    if not (0 <= numero < NOMBRE_MAX and 0 < taille <= TOTAL_MAX_MO * MO and bloc.size <= MORCEAU_MAX):
        raise ValidationError("Fichier vide ou trop volumineux.")
    recu, _ = FichierRecu.objects.get_or_create(
        compte=compte, envoi=envoi, numero=numero, defaults={
            'taille': taille,
            'chemin': f"examens/{timezone.localdate():%Y/%m/%d}/{uuid.uuid4().hex}.part",
        })
    if recu.complet or debut != recu.recu or taille != recu.taille:
        return  # morceau déjà reçu : le navigateur demandera où continuer
    if debut + bloc.size > taille:
        raise ValidationError("Fichier modifié pendant l'envoi. Choisissez-le de nouveau.")

    chemin = default_storage.path(recu.chemin)
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, 'r+b' if debut else 'wb') as fichier:
        fichier.seek(debut)
        for partie in bloc.chunks():
            fichier.write(partie)
        fichier.truncate()
    recu.recu = debut + bloc.size
    if recu.recu == taille:
        try:
            terminer(recu, nom)
        except ValidationError as erreur:
            supprimer([recu])
            raise ValidationError(f"{nom} : {erreur.messages[0]}")
    recu.save()


def terminer(recu, nom):
    """Mêmes contrôles que pour un envoi simple, puis lecture de l'en-tête DICOM."""
    chemin = default_storage.path(recu.chemin)
    extension = os.path.splitext(nom)[1].lower()
    with open(chemin, 'rb') as ouvert:
        fichier = File(ouvert, name=nom)
        # Les scanners exportent souvent le DICOM sans extension.
        if extension not in TYPES_PAR_EXTENSION and type_reel_du_fichier(fichier) == 'dicom':
            extension = '.dcm'
            fichier.name += extension
        fichier.size = recu.taille
        valider_fichier_medical(fichier)
        if extension == '.dcm':
            entete = lire_entete(ouvert) or {}
            recu.nb_vues = entete.get('nb_vues', 0)
            recu.patient_dicom = entete.get('patient', '')[:200]
            recu.serie, recu.coupe = entete.get('ordre', (0, 0))
    if recu.patient_dicom and (
            de_l_envoi(recu.compte, recu.envoi)
            .exclude(patient_dicom='').exclude(patient_dicom=recu.patient_dicom).exists()):
        raise ValidationError(PLUSIEURS_PATIENTS)
    nouveau = os.path.splitext(recu.chemin)[0] + extension
    os.replace(chemin, default_storage.path(nouveau))
    recu.chemin, recu.complet = nouveau, True


def fichiers_complets(compte, envoi, nombre):
    """Les fichiers de l'envoi, dans l'ordre des coupes. Refuse s'il en manque."""
    recus = list(de_l_envoi(compte, envoi).order_by('serie', 'coupe', 'numero'))
    if len(recus) != nombre or not all(r.complet for r in recus):
        raise ValidationError("Il manque des fichiers. Cliquez de nouveau sur le bouton d'envoi.")
    return recus


def enregistrer(examen, recus):
    """Transforme les fichiers reçus en images de l'examen, sans les recopier."""
    with transaction.atomic():
        Image.objects.bulk_create([
            Image(examen=examen, fichier=r.chemin, nb_vues=r.nb_vues, envoi=r.envoi) for r in recus])
        FichierRecu.objects.filter(pk__in=[r.pk for r in recus]).delete()


def deja_enregistre(compte, envoi):
    """Vrai si cet envoi est arrivé, mais que la réponse s'est perdue en route."""
    return Image.objects.filter(envoi=envoi, examen__technicien_compte=compte).exists()
