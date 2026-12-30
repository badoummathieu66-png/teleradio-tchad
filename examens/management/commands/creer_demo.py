"""Remplit la version de démonstration : comptes, patients et examens inventés."""
import io
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from examens import envois
from examens.models import CompteRendu, Examen, FichierRecu, Image, Patient
from examens.roles import GROUPE_RADIOLOGUES, GROUPE_TECHNICIENS

MOTS = ("mangue riviere tambour lune cheval jardin pirogue soleil marche coton baobab "
        "sable miel panier fleuve lampe citron dune guitare nuage oiseau pagne savane "
        "tomate village zebre arachide bateau colline dattier etoile fenetre girafe horizon "
        "igname kora lion mil natte orange palmier quartier rizerie sesame tortue vallee").split()

COMPTES = [
    ('technicien1', GROUPE_TECHNICIENS), ('technicien2', GROUPE_TECHNICIENS),
    ('radiologue1', GROUPE_RADIOLOGUES), ('radiologue2', GROUPE_RADIOLOGUES),
]


def mot_de_passe():
    return '-'.join(secrets.choice(MOTS) for _ in range(4)) + str(secrets.randbelow(90) + 10)


def jpeg(pixels):
    """Enregistre une image de synthèse, avec une mention bien visible."""
    from PIL import Image as ImagePIL, ImageDraw, ImageFilter
    image = ImagePIL.fromarray(pixels.clip(0, 255).astype('uint8')).filter(ImageFilter.GaussianBlur(2))
    ImageDraw.Draw(image).text((14, 14), "IMAGE INVENTEE - DEMONSTRATION", fill=255, font_size=22)
    sortie = io.BytesIO()
    image.save(sortie, 'JPEG', quality=85)
    return sortie.getvalue()


def thorax():
    import numpy as np
    y, x = np.mgrid[-1:1:900j, -1:1:800j]
    poumons = np.exp(-((np.abs(x) - .4) / .26) ** 4 - (y / .62) ** 4)
    cotes = np.sin(y * 26 + np.abs(x) * 5) * (np.abs(x) > .14)
    coeur = np.exp(-((x - .12) / .24) ** 4 - ((y - .22) / .3) ** 4)
    return jpeg(165 - 115 * poumons + 14 * cotes + 60 * coeur)


def echographie():
    import numpy as np
    y, x = np.mgrid[0:1:700j, -.6:.6:800j]
    secteur = (np.abs(np.arctan2(x, y + .12)) < .62) & (np.hypot(x, y + .12) < 1.08)
    grain = np.random.default_rng(3).gamma(2, 32, x.shape)
    masse = np.hypot((x - .05) / .2, (y - .5) / .14) < 1
    return jpeg(np.where(secteur, np.where(masse, grain * .15, grain * (1.15 - y * .5)), 0))


def panoramique():
    import numpy as np
    y, x = np.mgrid[-1:1:480j, -2:2:1000j]
    arc = y - .16 * x ** 2 + .22
    dents = np.exp(-((np.abs(arc) - .2) / .17) ** 4) * (.55 + .45 * (np.abs(np.sin(x * 9)) > .3))
    os_ = np.exp(-((np.abs(arc) - .5) / .3) ** 4)
    return jpeg(35 + 150 * dents * (np.abs(x) < 1.6) + 70 * os_)


def scanner(patient, lesion, coupes=12):
    """Des coupes DICOM de synthèse : un ovale, deux cavités et parfois une tache."""
    import numpy as np
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

    y, x = np.mgrid[-1:1:256j, -1:1:256j]
    serie, etude = generate_uid(), generate_uid()
    for n in range(1, coupes + 1):
        hauteur = (n - coupes / 2) / coupes
        rayon = np.hypot(x / .78, y) / (.93 - .5 * hauteur ** 2)
        valeurs = np.full(x.shape, -1000.0)
        valeurs[rayon < 1] = 1100
        valeurs[rayon < .92] = 34
        cavite = max(.02, .28 - hauteur ** 2)
        valeurs[np.hypot((np.abs(x) - .13) / .08, y / cavite) < 1] = 6
        if lesion:
            valeurs[np.hypot(x - .36, y + .1) < max(0, .2 - abs(hauteur) * .5)] = 68
        valeurs += np.random.default_rng(n).normal(0, 3, x.shape)

        ds = Dataset()
        ds.file_meta = FileMetaDataset()
        ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = CTImageStorage
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
        ds.StudyInstanceUID, ds.SeriesInstanceUID = etude, serie
        ds.SpecificCharacterSet = 'ISO_IR 192'
        ds.PatientID, ds.PatientName = patient.identifiant, patient.nom.replace(' ', '^')
        ds.Modality, ds.SeriesDescription = 'CT', 'IMAGE INVENTEE - DEMONSTRATION'
        ds.SeriesNumber, ds.InstanceNumber = 1, n
        ds.Rows = ds.Columns = 256
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, 'MONOCHROME2'
        ds.BitsAllocated = ds.BitsStored = 16
        ds.HighBit, ds.PixelRepresentation = 15, 1
        ds.RescaleSlope, ds.RescaleIntercept = 1, 0
        ds.WindowCenter, ds.WindowWidth = 40, 80
        ds.PixelData = valeurs.astype('<i2').tobytes()
        sortie = io.BytesIO()
        ds.save_as(sortie, enforce_file_format=True)
        yield f'{n}.dcm', sortie.getvalue()


class Command(BaseCommand):
    help = "Crée les comptes, les patients et les examens inventés de la démonstration."

    def add_arguments(self, parser):
        parser.add_argument('--recommencer', action='store_true',
                            help="Efface tous les patients et examens, puis recrée ceux du début.")
        parser.add_argument('--mot-de-passe', default='',
                            help="Même mot de passe pour tous les comptes. Seulement sur votre ordinateur.")

    def handle(self, *args, recommencer=False, mot_de_passe='', **options):
        if not settings.DEMO:
            raise CommandError("Cette commande marche seulement dans la version de démonstration.")
        if mot_de_passe and not settings.DEBUG:
            raise CommandError("Un mot de passe commun est interdit pour une version en ligne.")
        if Patient.objects.exists():
            if not recommencer:
                self.stdout.write("Les exemples existent déjà.")
                return
            for image in Image.objects.all():
                image.fichier.delete(save=False)
            envois.supprimer(FichierRecu.objects.all())
            Examen.objects.all().delete()
            Patient.objects.all().delete()
        with transaction.atomic():
            nouveaux = self.creer_comptes(mot_de_passe)
            self.creer_examens()
        self.stdout.write("Exemples créés.")
        for nom, code in nouveaux:
            self.stdout.write(f"COMPTE {nom} {code}")

    def creer_comptes(self, commun):
        nouveaux = []
        for nom, groupe in [('admin', None)] + COMPTES:
            if User.objects.filter(username=nom).exists():
                continue
            code = commun or mot_de_passe()
            if groupe:
                # Sur votre ordinateur, l'identité est déjà remplie pour gagner du temps.
                identite = {'first_name': 'Exemple', 'last_name': nom.capitalize()} if commun else {}
                User.objects.create_user(nom, password=code, **identite).groups.add(
                    Group.objects.get_or_create(name=groupe)[0])
            else:
                User.objects.create_superuser(nom, password=code)
            nouveaux.append((nom, code))
        return nouveaux

    def creer_examens(self):
        maintenant = timezone.now()
        technicien = User.objects.get(username='technicien1')

        def patient(identifiant, nom, age, sexe):
            return Patient.objects.create(identifiant=identifiant, nom=nom, age=age, sexe=sexe)

        def examen(p, type_examen, minutes, fichiers, **champs):
            e = Examen.objects.create(
                patient=p, type_examen=type_examen, technicien='Exemple Technicien',
                technicien_compte=technicien, medecin_prescripteur='Dr Exemple', **champs)
            for nom, contenu in fichiers:
                Image.objects.create(examen=e, fichier=ContentFile(contenu, nom))
            Examen.objects.filter(pk=e.pk).update(date_creation=maintenant - timedelta(minutes=minutes))
            return Examen.objects.get(pk=e.pk)

        def interpreter(e, minutes, texte, conclusion):
            cr = CompteRendu.objects.create(
                examen=e, radiologue='Exemple Radiologue', texte=texte, conclusion=conclusion,
                image_cle=e.images.order_by('id')[e.images.count() // 2])
            fin = e.date_creation + timedelta(minutes=minutes)
            CompteRendu.objects.filter(pk=cr.pk).update(date_envoi=fin)
            Examen.objects.filter(pk=e.pk).update(date_interpretation=fin)

        # Du plus ancien au plus récent, pour des numéros dans l'ordre.
        a = patient('DEMO-001', 'Exemple Un', 34, 'F')
        interpreter(
            examen(a, 'panoramique', 2900, [('pano.jpg', panoramique())], motif="Exemple : douleur dentaire."),
            95, "Texte d'exemple, écrit pour la démonstration.", "Exemple : pas d'anomalie visible.")
        b = patient('DEMO-002', 'Exemple Deux', 58, 'M')
        interpreter(
            examen(b, 'scanner', 1500, scanner(b, False), poids='71.5', motif="Exemple : maux de tête."),
            130, "Texte d'exemple, écrit pour la démonstration.", "Exemple : pas d'anomalie visible.")
        examen(patient('DEMO-003', 'Exemple Trois', 27, 'F'), 'echo', 210, [('echo.jpg', echographie())],
               motif="Exemple : douleur au ventre.")
        examen(patient('DEMO-004', 'Exemple Quatre', 45, 'M'), 'radio', 95, [('thorax.jpg', thorax())],
               motif="Exemple : toux depuis trois semaines.")
        examen(b, 'scanner', 25, scanner(b, True), urgent=True, poids='71.5',
               motif="Exemple : faiblesse soudaine d'un côté du corps.")
