import logging
import os
import uuid

from django.conf import settings
from django.core.mail import send_mail
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from .dicom import lire_entete
from .validators import valider_fichier_medical

logger = logging.getLogger(__name__)


class Patient(models.Model):
    identifiant = models.CharField(max_length=20, unique=True)  # ex: T-0472
    # Visible seulement par les techniciens et les radiologues.
    nom = models.CharField("nom et prénom", max_length=150, blank=True)
    age = models.PositiveIntegerField()
    sexe = models.CharField(max_length=1, choices=[('M', 'Masculin'), ('F', 'Féminin')])

    def __str__(self):
        # Sans le nom : ce texte apparaît dans l'administration et son historique.
        return f"Patient {self.identifiant}"

    @property
    def designation(self):
        """Nom et identifiant, pour les pages des techniciens et des radiologues."""
        return f"{self.nom} ({self.identifiant})" if self.nom else str(self)


class ExamenQuerySet(models.QuerySet):
    def file_attente(self, radiologue=None):
        """Examens que personne n'a pris : urgents d'abord, puis les plus anciens.

        Avec un radiologue : ceux envoyés à tous et ceux envoyés à lui seul.
        """
        file = self.filter(statut='en_attente').order_by('-urgent', 'date_creation')
        if radiologue is not None:
            file = file.filter(Q(radiologue_choisi=None) | Q(radiologue_choisi=radiologue))
        return file

    def pour_un_confrere(self, radiologue):
        """Examens en attente envoyés à un autre radiologue."""
        return self.file_attente().exclude(radiologue_choisi=None).exclude(radiologue_choisi=radiologue)

    def pris_par_un_confrere(self, radiologue):
        """Examens envoyés à ce radiologue mais pris par un autre, et pas encore signalés."""
        return (self.filter(radiologue_choisi=radiologue, remplacement_vu=False)
                .exclude(radiologue_compte=None).exclude(radiologue_compte=radiologue)
                .order_by('date_prise_en_charge'))


class Examen(models.Model):
    TYPE_CHOICES = [
        ('scanner', 'Scanner'),
        ('radio', 'Radiographie'),
        ('echo', 'Échographie'),
        ('irm', 'IRM'),
        ('mammographie', 'Mammographie'),
        ('panoramique', 'Panoramique dentaire'),
        ('autre', 'Autre examen'),
    ]

    STATUT_CHOICES = [
        ('en_attente', "En attente d'interprétation"),
        ('en_cours', "En cours d'interprétation"),
        ('interprete', 'Interprété'),
    ]

    # PROTECT : supprimer un patient ne doit pas effacer ses examens.
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name='examens')
    # Poids le jour de l'examen, car il change avec le temps.
    poids = models.DecimalField("poids (kg)", max_digits=4, decimal_places=1, blank=True, null=True)
    type_examen = models.CharField(max_length=20, choices=TYPE_CHOICES)
    urgent = models.BooleanField(default=False)
    statut = models.CharField(max_length=20, choices=STATUT_CHOICES, default='en_attente')

    technicien = models.CharField(max_length=100)
    technicien_email = models.EmailField(blank=True, null=True)
    technicien_compte = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='examens_envoyes', blank=True, null=True,
    )

    medecin_prescripteur = models.CharField(max_length=100, blank=True)
    motif = models.TextField("motif de l'examen", blank=True)  # écrit sur le bulletin
    medecin_email = models.EmailField(blank=True)

    # Choisi par le technicien. Vide : l'examen est proposé à tous les radiologues.
    radiologue_choisi = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        related_name='examens_recus', blank=True, null=True, verbose_name="envoyé à",
    )
    # Celui qui a vraiment pris l'examen en charge.
    radiologue_compte = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='examens_pris_en_charge', blank=True, null=True,
    )

    # Le radiologue choisi a lu qu'un confrère a pris l'examen à sa place.
    remplacement_vu = models.BooleanField(default=False, editable=False)

    date_creation = models.DateTimeField(auto_now_add=True)
    date_prise_en_charge = models.DateTimeField(blank=True, null=True, editable=False)
    date_interpretation = models.DateTimeField(blank=True, null=True, editable=False)

    # Ancien champ, doublon de statut : gardé pour ne pas casser les vues existantes.
    interprete = models.BooleanField(default=False)

    objects = ExamenQuerySet.as_manager()

    def __str__(self):
        return f"Examen {self.get_type_examen_display()} - {self.patient}"

    def prendre_en_charge(self, radiologue):
        """Réserve l'examen. Renvoie False si un autre radiologue l'a déjà pris."""
        reussi = Examen.objects.filter(pk=self.pk, statut='en_attente').update(
            statut='en_cours',
            radiologue_compte=radiologue,
            date_prise_en_charge=timezone.now(),
            remplacement_vu=False,
        )
        self.refresh_from_db()
        return reussi == 1

    def remettre_en_attente(self, radiologue):
        """Le radiologue rend l'examen pour qu'un autre puisse le prendre."""
        changements = {'statut': 'en_attente', 'radiologue_compte': None, 'date_prise_en_charge': None}
        if self.radiologue_choisi_id == radiologue.pk:
            changements['radiologue_choisi'] = None  # il ne peut pas le faire : proposé à tous
        reussi = Examen.objects.filter(
            pk=self.pk, statut='en_cours', radiologue_compte=radiologue).update(**changements)
        self.refresh_from_db()
        return reussi == 1

    @property
    def remplace(self):
        """Vrai si un autre radiologue que celui choisi a pris l'examen."""
        return bool(self.radiologue_choisi_id and self.radiologue_compte_id
                    and self.radiologue_choisi_id != self.radiologue_compte_id)

    @property
    def delai(self):
        """Temps écoulé entre l'envoi et l'interprétation (ou maintenant)."""
        return (self.date_interpretation or timezone.now()) - self.date_creation


class Image(models.Model):
    examen = models.ForeignKey(Examen, on_delete=models.CASCADE, related_name='images')
    fichier = models.FileField(
        upload_to='examens/%Y/%m/%d/',
        validators=[valider_fichier_medical],
    )
    date_upload = models.DateTimeField(auto_now_add=True)
    # Nombre d'images affichables dans le fichier (un DICOM peut en contenir plusieurs)
    nb_vues = models.PositiveIntegerField(default=1, editable=False)
    # Numéro de l'envoi : évite d'enregistrer deux fois le même si la connexion se coupe
    envoi = models.UUIDField(blank=True, null=True, editable=False, db_index=True)

    def save(self, *args, **kwargs):
        # Le nom d'origine peut contenir le nom du patient : on le remplace
        # par un nom au hasard, impossible à deviner.
        if self.fichier and not self.fichier._committed:
            extension = os.path.splitext(self.fichier.name)[1].lower()
            self.fichier.name = f"{uuid.uuid4().hex}{extension}"
            if self.est_dicom():
                entete = lire_entete(self.fichier)
                self.nb_vues = entete['nb_vues'] if entete else 0
        super().save(*args, **kwargs)

    def est_video(self):
        return self.fichier.name.lower().endswith(('.mp4', '.mov', '.avi', '.webm'))

    def est_photo(self):
        return not self.est_video() and not self.est_dicom()

    def est_dicom(self):
        return self.fichier.name.lower().endswith('.dcm')

    def __str__(self):
        return f"Fichier de {self.examen}"


class FichierRecu(models.Model):
    """Fichier en cours d'envoi, reçu par morceaux (voir envois.py).

    Il devient une Image quand le technicien termine son envoi.
    """
    compte = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    envoi = models.UUIDField()
    numero = models.PositiveIntegerField()  # place dans la sélection du technicien
    chemin = models.CharField(max_length=100)
    taille = models.PositiveBigIntegerField()  # taille attendue, en octets
    recu = models.PositiveBigIntegerField(default=0)
    complet = models.BooleanField(default=False)
    # Lu dans le DICOM, pour mettre les coupes dans l'ordre et contrôler le patient
    serie = models.IntegerField(default=0)
    coupe = models.IntegerField(default=0)
    nb_vues = models.PositiveIntegerField(default=1)
    patient_dicom = models.CharField(max_length=200, blank=True)
    date = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['compte', 'envoi', 'numero'], name='un_seul_fichier_par_numero')]


class CompteRendu(models.Model):
    examen = models.OneToOneField(Examen, on_delete=models.CASCADE, related_name='compte_rendu')
    radiologue = models.CharField(max_length=100)
    radiologue_email = models.EmailField(blank=True)
    texte = models.TextField()
    conclusion = models.TextField(blank=True)
    # Image choisie par le radiologue pour illustrer le document (facultatif)
    image_cle = models.ForeignKey(
        Image, on_delete=models.SET_NULL, related_name='+', blank=True, null=True,
        verbose_name="image jointe",
    )
    image_vue = models.PositiveIntegerField("vue", default=1)
    image_fenetre = models.CharField("fenêtre", max_length=20, blank=True)
    date_envoi = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Compte-rendu de {self.examen}"

    def save(self, *args, **kwargs):
        est_nouveau = self.pk is None
        # Compte rendu et statut sont enregistrés ensemble, ou pas du tout.
        with transaction.atomic():
            super().save(*args, **kwargs)
            self.examen.statut = 'interprete'
            self.examen.interprete = True
            if self.examen.date_interpretation is None:
                self.examen.date_interpretation = self.date_envoi
            self.examen.save(update_fields=['statut', 'interprete', 'date_interpretation'])
            if est_nouveau:
                transaction.on_commit(self.notifier_technicien)

    def notifier_technicien(self):
        """Prévient le technicien, sans mettre de donnée médicale dans l'e-mail."""
        if not self.examen.technicien_email:
            return
        try:
            send_mail(
                'Compte-rendu disponible',
                f"Le compte-rendu de l'examen n° {self.examen.pk} est disponible. "
                "Connectez-vous à l'application pour le consulter.",
                None,  # adresse DEFAULT_FROM_EMAIL de settings.py
                [self.examen.technicien_email],
            )
        except Exception:
            # Le compte rendu est déjà enregistré : une panne d'e-mail ne doit pas bloquer.
            logger.exception("E-mail non envoyé pour l'examen %s", self.examen.pk)
