import io
import shutil
import struct
import smtplib
import tempfile
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.staticfiles import finders
from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.management import CommandError, call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image as ImagePIL
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

from .reseau import adresse_ip
from .models import CompteRendu, Examen, FichierRecu, Image, Patient



def vrai_dicom(numero=1, patient='P1', vues=1, **champs):
    """Fabrique un petit scanner : 4 pixels à -1000, 0, 40 et 1000 unités Hounsfield."""
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.SOPClassUID = ds.file_meta.MediaStorageSOPClassUID = CTImageStorage
    ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
    ds.PatientID, ds.PatientName, ds.Modality = patient, 'Mahamat^Ali', 'CT'
    ds.SeriesNumber, ds.InstanceNumber = 1, numero
    ds.Rows = ds.Columns = 2
    ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, 'MONOCHROME2'
    ds.BitsAllocated = ds.BitsStored = 16
    ds.HighBit, ds.PixelRepresentation = 15, 1
    ds.RescaleSlope, ds.RescaleIntercept = 1, 0
    ds.WindowCenter, ds.WindowWidth = 0, 2000
    if vues > 1:
        ds.NumberOfFrames = vues
    ds.PixelData = struct.pack('<4h', -1000, 0, 40, 1000) * vues
    for nom, valeur in champs.items():
        setattr(ds, nom, valeur)
    sortie = io.BytesIO()
    ds.save_as(sortie, enforce_file_format=True)
    return sortie.getvalue()


JPG = b'\xff\xd8\xff' + b'0' * 200
DICOM = b'\0' * 128 + b'DICM' + b'0' * 50
MEDIA_TEST = tempfile.mkdtemp()


@override_settings(
    MEDIA_ROOT=MEDIA_TEST,
    AXES_ENABLED=False,
    AUTHENTICATION_BACKENDS=['django.contrib.auth.backends.ModelBackend'],
)
class ParcoursTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_TEST, ignore_errors=True)

    def setUp(self):
        radiologues = Group.objects.create(name='Radiologues')
        techniciens = Group.objects.create(name='Techniciens')
        self.tech1, self.tech2, self.radio1, self.radio2 = [
            User.objects.create_user(n) for n in ('tech1', 'tech2', 'radio1', 'radio2')]
        for radiologue, prenom in ((self.radio1, 'Amina'), (self.radio2, 'Brahim')):
            radiologue.first_name, radiologue.last_name = prenom, 'Saleh'
            radiologue.save()
        self.tech1.groups.add(techniciens)
        self.tech2.groups.add(techniciens)
        self.radio1.groups.add(radiologues)
        self.radio2.groups.add(radiologues)
        self.patient = Patient.objects.create(identifiant='T-1', age=40, sexe='M')

    def deposer(self, nom='a.jpg', contenu=JPG, **extra):
        self.client.force_login(self.tech1)
        return self.client.post(reverse('ajouter_examen'), {
            'patient': self.patient.id, 'type_examen': 'scanner',
            'medecin_prescripteur': 'Dr Test', 'technicien-prenom': 'Moussa', 'technicien-nom': 'Idriss',
            'fichiers': [SimpleUploadedFile(nom, contenu)], **extra})

    def test_parcours_complet(self):
        self.assertRedirects(self.deposer(), reverse('mes_examens'))
        examen = Examen.objects.get()
        self.assertEqual(examen.technicien_compte, self.tech1)
        detail = reverse('detail_examen', args=[examen.id])
        prendre = reverse('prendre_en_charge', args=[examen.id])

        self.client.force_login(self.radio1)
        self.assertContains(self.client.get(reverse('liste_examens')), 'Patient T-1')
        self.assertContains(self.client.get(detail), 'Prendre en charge')
        self.client.post(detail, {'texte': 'trop tôt', 'conclusion': 'c'})
        self.assertEqual(CompteRendu.objects.count(), 0)
        self.assertEqual(self.client.get(prendre).status_code, 405)
        self.assertRedirects(self.client.post(prendre), detail)

        self.client.force_login(self.radio2)
        self.assertContains(self.client.post(prendre, follow=True), 'déjà été pris')
        self.assertContains(self.client.get(detail), 'pris en charge par Amina Saleh')
        self.client.post(detail, {'texte': 'pas à moi', 'conclusion': 'c'})
        self.assertEqual(CompteRendu.objects.count(), 0)

        self.client.force_login(self.radio1)
        self.assertContains(self.client.post(detail, {'texte': 'Texte à garder', 'conclusion': ' '}), 'errorlist')
        self.assertContains(self.client.post(detail, {'texte': 'Texte à garder'}), 'Texte à garder')
        self.assertEqual(CompteRendu.objects.count(), 0)
        self.client.post(detail, {'texte': 'Poumons normaux', 'conclusion': 'Rien à signaler'})
        examen.refresh_from_db()
        self.assertEqual(examen.statut, 'interprete')
        self.assertIsNotNone(examen.date_interpretation)
        self.assertContains(self.client.get(detail), 'Poumons normaux')

        self.client.force_login(self.tech1)
        self.assertContains(self.client.get(reverse('mes_examens')), 'Poumons normaux')

    def test_remettre_en_attente(self):
        self.deposer()
        examen = Examen.objects.get()
        examen.prendre_en_charge(self.radio1)
        url = reverse('remettre_en_attente', args=[examen.id])
        self.client.force_login(self.radio2)
        self.client.post(url)
        examen.refresh_from_db()
        self.assertEqual(examen.statut, 'en_cours')
        self.client.force_login(self.radio1)
        self.client.post(url)
        examen.refresh_from_db()
        self.assertEqual(examen.statut, 'en_attente')

    def test_un_technicien_ne_voit_pas_les_examens_des_autres(self):
        self.deposer()
        image = Image.objects.get()
        url = reverse('image_securisee', args=[image.id])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.tech2)
        self.assertNotContains(self.client.get(reverse('mes_examens')), 'Patient T-1')
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(
            reverse('supprimer_fichiers_examen', args=[image.examen_id])).status_code, 403)
        self.client.logout()
        self.assertIn('/login/', self.client.get(url).url)
        self.assertEqual(self.client.get('/media/' + image.fichier.name).status_code, 404)

    def test_fichiers(self):
        for nom, contenu in (('virus.jpg', b'MZ' + b'0' * 200), ('a.exe', JPG), ('a.dcm', JPG)):
            self.assertEqual(self.deposer(nom, contenu).status_code, 200)
        self.assertEqual(Examen.objects.count(), 0)
        self.deposer('scan.dcm', DICOM)
        self.assertIn('attachment', self.client.get(
            reverse('image_securisee', args=[Image.objects.get().id]))['Content-Disposition'])
        self.client.force_login(self.radio1)
        self.assertContains(self.client.get(
            reverse('detail_examen', args=[Examen.objects.get().id])), 'Télécharger le fichier DICOM')

    def test_urgents_en_premier(self):
        self.deposer()
        self.deposer(urgent='on')
        self.assertTrue(Examen.objects.file_attente().first().urgent)

    def test_email(self):
        examen = Examen.objects.create(
            patient=self.patient, type_examen='radio', technicien='t', technicien_email='t@example.com')
        with self.captureOnCommitCallbacks(execute=True):
            CompteRendu.objects.create(examen=examen, radiologue='r', texte='CONFIDENTIEL')
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn('CONFIDENTIEL', mail.outbox[0].body)

    def test_panne_email_ne_bloque_pas(self):
        examen = Examen.objects.create(
            patient=self.patient, type_examen='radio', technicien='t', technicien_email='t@example.com')
        with patch('examens.models.send_mail', side_effect=OSError), \
                self.assertLogs('examens.models', 'ERROR'), \
                self.captureOnCommitCallbacks(execute=True):
            CompteRendu.objects.create(examen=examen, radiologue='r', texte='t')
        self.assertEqual(CompteRendu.objects.count(), 1)

    def test_admin(self):
        self.deposer()
        admin = User.objects.create_superuser('chef', password='x')
        self.client.force_login(admin)
        examen = Examen.objects.get()
        Image.objects.get().fichier.delete(save=False)  # fichier absent du disque
        self.assertEqual(self.client.get(
            reverse('admin:examens_examen_change', args=[examen.id])).status_code, 200)
        donnees = {
            'patient': self.patient.id, 'type_examen': 'radio', 'statut': 'en_attente', 'technicien': 'tech1',
            'images-TOTAL_FORMS': 0, 'images-INITIAL_FORMS': 0,
        }
        self.assertEqual(self.client.post(
            reverse('admin:examens_examen_change', args=[examen.id]), donnees).status_code, 302)
        examen.refresh_from_db()
        self.assertEqual((examen.type_examen, examen.images.count()), ('radio', 1))

    def test_nouveau_patient(self):
        def envoyer(**extra):
            return self.deposer(patient='', mode_patient='nouveau', **{
                'nouveau-nom': 'Ali Mahamat', 'nouveau-identifiant': 'T-0472', 'nouveau-age': '0', 'nouveau-sexe': 'F', **extra})
        # Un fichier refusé ne doit pas laisser un patient orphelin.
        self.assertContains(envoyer(fichiers=[SimpleUploadedFile('a.jpg', b'MZ')]), 'Fichier refusé')
        self.assertFalse(Patient.objects.filter(identifiant='T-0472').exists())
        self.assertRedirects(envoyer(), reverse('mes_examens'))
        self.assertEqual(Examen.objects.get().patient.identifiant, 'T-0472')
        self.assertContains(envoyer(**{'nouveau-identifiant': 't-0472'}), 'existe déjà')
        self.assertContains(envoyer(**{'nouveau-identifiant': 'T-9', 'nouveau-age': '400'}), 'errorlist')
        self.assertEqual(Examen.objects.count(), 1)

    def test_patient_obligatoire(self):
        self.assertContains(self.deposer(patient=''), 'errorlist')
        self.assertEqual(Examen.objects.count(), 0)

    def test_tableau_de_bord(self):
        self.deposer(urgent='on')
        reponse = self.client.get(reverse('accueil'))
        self.assertContains(reponse, 'Derniers envois')
        self.assertNotContains(reponse, 'Examens à interpréter')
        self.client.force_login(self.radio1)
        reponse = self.client.get(reverse('accueil'))
        self.assertEqual(reponse.context['nb_urgents'], 1)
        self.assertNotContains(reponse, 'Nouvel examen')
        self.client.force_login(User.objects.create_user('sans_role'))
        self.assertContains(self.client.get(reverse('accueil')), 'pas encore de rôle')

    def test_plusieurs_fichiers(self):
        lot = [SimpleUploadedFile(f'DUPONT-{n}.jpg', JPG + bytes([n])) for n in (10, 2, 1)]
        self.assertRedirects(self.deposer(fichiers=lot), reverse('mes_examens'))
        images = list(Image.objects.order_by('id'))
        # Ordre naturel des coupes, et nom du patient absent du disque.
        self.assertEqual([i.fichier.read()[-1] for i in images], [1, 2, 10])
        self.assertFalse(any('DUPONT' in i.fichier.name for i in images))
        self.client.force_login(self.radio1)
        self.assertContains(self.client.get(
            reverse('detail_examen', args=[images[0].examen_id])), '1 sur 3')

    def test_un_mauvais_fichier_refuse_tout_l_envoi(self):
        lot = [SimpleUploadedFile('a.jpg', JPG), SimpleUploadedFile('b.jpg', b'MZ' * 90)]
        self.assertContains(self.deposer(fichiers=lot), 'b.jpg')
        self.assertEqual((Examen.objects.count(), Image.objects.count()), (0, 0))
        self.assertContains(self.deposer(fichiers=[]), 'errorlist')

    def test_dicom_sans_extension_et_archive(self):
        self.deposer(fichiers=[SimpleUploadedFile('IM0001', DICOM), SimpleUploadedFile('1.2.840.7', DICOM)])
        examen = Examen.objects.get()
        url = reverse('dicom_zip', args=[examen.id])
        self.client.force_login(self.radio1)
        contenu = b''.join(self.client.get(url).streaming_content)
        archive = zipfile.ZipFile(io.BytesIO(contenu))
        self.assertEqual(archive.namelist(), ['0001.dcm', '0002.dcm'])
        self.assertEqual(archive.read('0001.dcm'), DICOM)
        self.client.force_login(self.tech2)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_ajouter_images(self):
        self.deposer()
        examen = Examen.objects.get()
        url = reverse('ajouter_images', args=[examen.id])
        def lot():
            return {'fichiers': [SimpleUploadedFile('b.jpg', JPG)]}
        reponse = self.client.post(url, lot(), headers={'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual(reponse.json(), {'suite': reverse('mes_examens')})
        self.assertEqual(examen.images.count(), 2)
        self.client.force_login(self.tech2)
        self.assertEqual(self.client.post(url, lot()).status_code, 403)
        examen.prendre_en_charge(self.radio1)
        CompteRendu.objects.create(examen=examen, radiologue='r', texte='t')
        self.client.force_login(self.tech1)
        self.client.post(url, lot())
        self.assertEqual(examen.images.count(), 2)

    def test_securite_acces_selon_le_role(self):
        self.deposer()
        examen, image = Examen.objects.get(), Image.objects.get()
        sans_role = User.objects.create_user('sans_role')
        e, i = [examen.id], [image.id]
        radiologue = [('alertes', []), ('liste_examens', []), ('detail_examen', e), ('prendre_en_charge', e), ('remettre_en_attente', e), ('remplacements_lus', [])]
        technicien = [('ajouter_examen', []), ('mes_examens', []), ('envoi_fichiers', [uuid.uuid4()]),
                      ('ajouter_images', e), ('choisir_radiologue', e), ('supprimer_fichiers_examen', e)]
        partage = [('image_securisee', i), ('dicom_zip', e), ('compte_rendu', e), ('apercu_dicom', i)]
        interdits = [
            (sans_role, radiologue + technicien + partage),
            (self.tech1, radiologue), (self.radio1, technicien),
            (self.tech2, radiologue + technicien[3:] + partage),
        ]
        for user, pages in interdits:
            self.client.force_login(user)
            for nom, args in pages:
                for methode in (self.client.get, self.client.post):
                    with self.subTest(user=user.username, page=nom):
                        self.assertEqual(methode(reverse(nom, args=args)).status_code, 403)
        self.client.logout()
        for nom, args in radiologue + technicien + partage + [('accueil', [])]:
            with self.subTest(page=nom):
                self.assertIn('/login/', self.client.get(reverse(nom, args=args)).url)

    def test_securite_formulaires_et_en_tetes(self):
        self.deposer()
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.radio1)
        url = reverse('prendre_en_charge', args=[Examen.objects.get().id])
        self.assertEqual(strict.post(url).status_code, 403)
        reponse = strict.get(reverse('accueil'))
        self.assertIn('no-store', reponse['Cache-Control'])
        self.assertIn("default-src 'self'", reponse['Content-Security-Policy'])
        self.assertEqual(reponse['X-Content-Type-Options'], 'nosniff')

    def test_securite_texte_piege(self):
        """Du code écrit dans un compte rendu s'affiche comme du texte."""
        self.deposer()
        examen = Examen.objects.get()
        examen.prendre_en_charge(self.radio1)
        CompteRendu.objects.create(examen=examen, radiologue='r', texte='<script>alert(1)</script>')
        self.assertNotContains(self.client.get(reverse('mes_examens')), '<script>alert')

    def test_securite_journal(self):
        with self.assertLogs('teleradio.acces', 'WARNING') as journal:
            self.client.post(reverse('login'), {'username': 'x\nCONNEXION par=chef', 'password': 'y'})
        self.assertNotIn('\n', journal.records[0].getMessage())

    def test_identite_du_patient(self):
        Patient.objects.update(nom='Ali Mahamat')
        self.deposer(poids='62,5', urgent='on')
        self.deposer()
        premier, second = Examen.objects.order_by('id')
        self.assertEqual(str(premier.poids), '62.5')
        self.assertContains(self.client.get(reverse('mes_examens')), 'Ali Mahamat (T-1)')
        self.assertContains(self.client.get(reverse('ajouter_examen')), 'Ali Mahamat (T-1), masculin, 40 ans')
        self.client.force_login(self.radio1)
        page = self.client.get(reverse('detail_examen', args=[premier.id]))
        self.assertContains(page, 'Ali Mahamat')
        self.assertContains(page, '62,5 kg')
        self.assertContains(page, reverse('detail_examen', args=[second.id]))
        self.assertContains(self.deposer(poids='5000'), 'errorlist')

    def test_securite_nom_cache_a_l_administrateur(self):
        Patient.objects.update(nom='Ali Mahamat')
        self.deposer()
        examen = Examen.objects.get()
        chef = User.objects.create_superuser('chef', password='x')
        pages = [
            reverse('admin:examens_patient_changelist'),
            reverse('admin:examens_patient_change', args=[self.patient.id]),
            reverse('admin:examens_patient_delete', args=[self.patient.id]),
            reverse('admin:examens_examen_changelist'),
            reverse('admin:examens_examen_change', args=[examen.id]),
        ]
        self.client.force_login(chef)
        for page in pages:
            with self.subTest(page=page):
                self.assertNotContains(self.client.get(page), 'Mahamat')
        # La recherche ne doit pas non plus permettre de deviner le nom.
        self.assertNotContains(self.client.get(pages[0], {'q': 'Mahamat'}), 'T-1')
        self.client.post(pages[1], {'identifiant': 'T-1', 'age': 41, 'sexe': 'M', 'nom': 'x'})
        self.patient.refresh_from_db()
        self.assertEqual((self.patient.nom, self.patient.age), ('Ali Mahamat', 41))
        chef.groups.add(Group.objects.get(name='Radiologues'))
        self.assertContains(self.client.get(pages[0]), 'Mahamat')

    def test_document_du_compte_rendu(self):
        Patient.objects.update(nom='Ali Mahamat')
        self.deposer(fichiers=[SimpleUploadedFile(f'{n}.jpg', JPG) for n in (1, 2, 3)])
        self.deposer()
        examen, autre = Examen.objects.order_by('id')
        examen.prendre_en_charge(self.radio1)
        document = reverse('compte_rendu', args=[examen.id])
        self.assertEqual(self.client.get(document).status_code, 404)

        self.client.force_login(self.radio1)
        detail = reverse('detail_examen', args=[examen.id])
        donnees = {'texte': 'Lésion visible', 'conclusion': 'AVC ischémique'}
        # L'image d'un autre examen est refusée.
        self.client.post(detail, {**donnees, 'image_cle': autre.images.get().id})
        self.assertFalse(CompteRendu.objects.exists())
        cle = examen.images.order_by('id')[1]
        self.client.post(detail, {**donnees, 'image_cle': cle.id})
        self.assertEqual(CompteRendu.objects.get().image_cle, cle)

        self.client.force_login(self.tech1)
        page = self.client.get(document)
        for texte in ('Ali Mahamat', 'T-1', 'Dr Test', 'AVC ischémique', 'Dr Amina Saleh',
                      reverse('image_securisee', args=[cle.id])):
            self.assertContains(page, texte)
        # Libérer l'espace garde l'image du document.
        self.client.post(reverse('supprimer_fichiers_examen', args=[examen.id]))
        self.assertEqual(list(examen.images.all()), [cle])
        self.assertEqual(self.client.get(reverse('image_securisee', args=[cle.id])).status_code, 200)

    def pixels(self, image, **parametres):
        reponse = self.client.get(reverse('apercu_dicom', args=[image.id]), parametres)
        self.assertEqual((reponse.status_code, reponse['Content-Type']), (200, 'image/png'))
        return list(ImagePIL.open(io.BytesIO(reponse.content)).tobytes())

    def test_dicom_affiche_et_joint(self):
        self.deposer(fichiers=[
            SimpleUploadedFile('a', vrai_dicom(numero=2, vues=3)), SimpleUploadedFile('b', vrai_dicom(numero=1))])
        examen = Examen.objects.get()
        premiere, seconde = examen.images.order_by('id')
        self.assertEqual((premiere.nb_vues, seconde.nb_vues), (1, 3))  # ordre des coupes
        examen.prendre_en_charge(self.radio1)
        self.client.force_login(self.radio1)
        detail = reverse('detail_examen', args=[examen.id])
        page = self.client.get(detail)
        self.assertContains(page, '1 sur 4')
        self.assertContains(page, 'Mahamat Ali')
        # Fenêtre d'origine (0, 2000), puis cerveau (40, 80).
        self.assertEqual(self.pixels(premiere), [0, 127, 132, 255])
        self.assertEqual(self.pixels(premiere, fenetre='cerveau'), [0, 0, 127, 255])
        apercu = reverse('apercu_dicom', args=[seconde.id])
        for faux in ({'vue': 4}, {'vue': 0}, {'vue': 'x'}, {'fenetre': 'x'}):
            self.assertEqual(self.client.get(apercu, faux).status_code, 404)

        donnees = {'texte': 't', 'conclusion': 'c', 'image_cle': seconde.id, 'image_fenetre': 'cerveau'}
        self.client.post(detail, {**donnees, 'image_vue': 9})
        self.assertFalse(CompteRendu.objects.exists())
        self.client.post(detail, {**donnees, 'image_vue': 2})
        self.assertContains(self.client.get(reverse('compte_rendu', args=[examen.id])),
                            f'{apercu}?vue=2&amp;fenetre=cerveau')

    def test_dicom_de_deux_patients_refuse(self):
        lot = [SimpleUploadedFile(p, vrai_dicom(patient=p)) for p in ('P1', 'P2')]
        self.assertContains(self.deposer(fichiers=lot), 'plusieurs patients')
        self.assertEqual(Examen.objects.count(), 0)

    def test_dicom_illisible(self):
        self.deposer(fichiers=[
            SimpleUploadedFile('vide.dcm', DICOM), SimpleUploadedFile('coupe.dcm', vrai_dicom(PixelData=b'\0\0'))])
        vide, coupe = Image.objects.order_by('nb_vues')
        self.client.force_login(self.radio1)
        self.assertContains(
            self.client.get(reverse('detail_examen', args=[vide.examen_id])), '1 fichier sans image')
        self.assertEqual(self.client.get(reverse('apercu_dicom', args=[vide.id])).status_code, 404)
        self.assertEqual(self.client.get(reverse('apercu_dicom', args=[coupe.id])).status_code, 422)

    def test_nom_du_radiologue_obligatoire(self):
        self.deposer()
        examen = Examen.objects.get()
        User.objects.filter(pk=self.radio1.pk).update(first_name='', last_name='')
        self.client.force_login(self.radio1)
        prendre = reverse('prendre_en_charge', args=[examen.id])
        self.assertRedirects(self.client.post(prendre), reverse('mon_compte'))
        examen.prendre_en_charge(self.radio1)
        detail = reverse('detail_examen', args=[examen.id])
        self.client.post(detail, {'texte': 't', 'conclusion': 'c'})
        self.assertFalse(CompteRendu.objects.exists())
        self.assertContains(self.client.get(detail), 'Compléter mon compte')
        # On ne peut changer que son propre nom, pas ses droits.
        self.client.post(reverse('mon_compte'), {
            'first_name': 'Amina', 'last_name': 'Saleh', 'is_superuser': 'on', 'username': 'chef'})
        self.radio1.refresh_from_db()
        self.assertEqual((self.radio1.get_full_name(), self.radio1.username, self.radio1.is_superuser),
                         ('Amina Saleh', 'radio1', False))
        self.client.post(detail, {'texte': 't', 'conclusion': 'c'})
        self.assertEqual(CompteRendu.objects.get().radiologue, 'Amina Saleh')

    def test_bulletin_technicien_et_signature(self):
        self.client.force_login(self.tech1)
        self.assertContains(self.deposer(**{'technicien-nom': ''}), 'errorlist')
        self.assertEqual(Examen.objects.count(), 0)
        self.deposer(type_examen='irm', motif='Douleur au genou', **{'technicien-email': 'moussa@example.com'})
        examen = Examen.objects.get()
        self.assertEqual(
            (examen.technicien, examen.technicien_email, examen.technicien_compte),
            ('Moussa Idriss', 'moussa@example.com', self.tech1))
        # L'identité est retenue pour l'envoi suivant.
        self.assertContains(self.client.get(reverse('ajouter_examen')), 'value="Idriss"')
        # Un autre nom ne modifie pas le compte, et le compte reste enregistré.
        self.deposer(**{'technicien-prenom': 'Zara'})
        self.tech1.refresh_from_db()
        self.assertEqual(self.tech1.first_name, 'Moussa')

        User.objects.filter(pk=self.radio1.pk).update(email='amina@example.com')
        examen.prendre_en_charge(self.radio1)
        self.client.force_login(self.radio1)
        detail = reverse('detail_examen', args=[examen.id])
        self.assertContains(self.client.get(detail), 'Douleur au genou')
        # Le radiologue ne peut pas signer avec le nom d'un autre.
        self.client.post(detail, {'texte': 't', 'conclusion': 'c', 'radiologue': 'Un Autre'})
        page = self.client.get(reverse('compte_rendu', args=[examen.id]))
        for texte in ('Compte rendu : IRM', 'Douleur au genou', 'Moussa Idriss', 'Dr Amina Saleh', 'amina@example.com'):
            self.assertContains(page, texte)
        self.assertNotContains(page, 'Un Autre')

    def test_application_installable(self):
        manifeste = self.client.get(reverse('manifeste'))
        self.assertEqual(manifeste['Content-Type'], 'application/manifest+json')
        for icone in manifeste.json()['icons']:
            self.assertIsNotNone(finders.find(icone['src'].removeprefix('/static/')))
        sw = self.client.get(reverse('service_worker'))
        self.assertIn('text/javascript', sw['Content-Type'])
        self.assertContains(sw, reverse('hors_ligne'))
        # La page gardée sur l'appareil ne contient rien de personnel.
        page = self.client.get(reverse('hors_ligne'))
        self.assertContains(page, 'Pas de connexion')
        self.assertNotContains(page, 'data-utilisateur')

    def test_alertes(self):
        self.deposer()
        self.deposer(urgent='on')
        normal, urgent = Examen.objects.order_by('id')
        self.assertEqual(self.client.get(reverse('alertes')).status_code, 403)
        self.client.force_login(self.radio1)
        self.assertEqual(self.client.get(reverse('alertes')).json(), {
            'attente': [normal.id, urgent.id], 'urgents': [urgent.id]})
        urgent.prendre_en_charge(self.radio1)
        self.assertEqual(self.client.get(reverse('alertes')).json(), {'attente': [normal.id], 'urgents': []})

    # --- Choix du radiologue ---

    def nombres(self, radiologue):
        self.client.force_login(radiologue)
        page = self.client.get(reverse('liste_examens'))
        return (page.context['nb_attente'], len(page.context['examens']), len(page.context['pour_un_confrere']))

    def test_envoyer_a_un_radiologue_precis(self):
        User.objects.filter(pk=self.radio1.pk).update(email='r1@example.com')
        User.objects.filter(pk=self.radio2.pk).update(email='r2@example.com')
        self.assertContains(self.deposer(patient=''), 'Dr Amina Saleh')
        self.deposer(radiologue_choisi=self.radio1.id)
        examen = Examen.objects.get()
        self.assertEqual([m.bcc for m in mail.outbox], [['r1@example.com']])
        self.assertContains(self.client.get(reverse('mes_examens')), 'Envoyé à Dr Amina Saleh')
        self.assertEqual(self.nombres(self.radio2), (0, 0, 1))
        self.assertEqual(self.client.get(reverse('alertes')).json(), {'attente': [], 'urgents': []})
        self.assertContains(self.client.get(reverse('detail_examen', args=[examen.id])), 'votre confrère')
        self.assertEqual(self.nombres(self.radio1), (1, 1, 0))
        self.assertContains(self.client.get(reverse('accueil')), 'Envoyé à vous')

        # Le technicien change d'avis.
        url = reverse('choisir_radiologue', args=[examen.id])
        self.client.force_login(self.tech2)
        self.assertEqual(self.client.post(url, {'radiologue_choisi': self.radio2.id}).status_code, 403)
        self.client.force_login(self.tech1)
        self.assertContains(self.client.get(url), 'Dr Brahim Saleh')
        self.assertContains(self.client.post(url, {'radiologue_choisi': self.tech2.id}), 'errorlist')
        self.assertRedirects(self.client.post(url, {'radiologue_choisi': self.radio2.id}), reverse('mes_examens'))
        self.assertEqual(mail.outbox[-1].bcc, ['r2@example.com'])
        self.assertEqual((self.nombres(self.radio1), self.nombres(self.radio2)), ((0, 0, 1), (1, 1, 0)))

        # Un confrère dépanne puis le rend : il revient au radiologue choisi.
        examen.refresh_from_db()
        self.assertTrue(examen.prendre_en_charge(self.radio1))
        self.client.force_login(self.tech1)
        self.client.post(url, {'radiologue_choisi': ''})
        examen.refresh_from_db()
        self.assertEqual(examen.radiologue_choisi, self.radio2)  # déjà pris : plus de changement
        examen.remettre_en_attente(self.radio1)
        self.assertEqual(examen.radiologue_choisi, self.radio2)
        # Le radiologue choisi le rend : il est proposé à tous.
        examen.prendre_en_charge(self.radio2)
        examen.remettre_en_attente(self.radio2)
        self.assertEqual((self.nombres(self.radio1), self.nombres(self.radio2)), ((1, 1, 0), (1, 1, 0)))

    def test_confrere_absent_prevenu(self):
        User.objects.filter(pk=self.radio1.pk).update(email='r1@example.com')
        self.deposer(radiologue_choisi=self.radio1.id)
        examen = Examen.objects.get()
        prendre = reverse('prendre_en_charge', args=[examen.id])
        self.client.force_login(self.radio2)
        mail.outbox.clear()
        self.assertContains(self.client.post(prendre, follow=True), 'Dr Amina Saleh verra')
        self.assertEqual(mail.outbox[0].to, ['r1@example.com'])
        self.assertNotIn('T-1', mail.outbox[0].subject + mail.outbox[0].body)
        self.assertNotContains(self.client.get(reverse('liste_examens')), 'En votre absence')
        self.client.post(reverse('remplacements_lus'), {'examen': examen.id})  # pas pour lui : sans effet
        self.client.force_login(self.tech1)
        self.assertContains(self.client.get(reverse('mes_examens')), 'Dr Brahim Saleh, en l')

        self.client.force_login(self.radio1)
        for page in ('accueil', 'liste_examens'):
            self.assertContains(self.client.get(reverse(page)), 'pris par Dr Brahim Saleh')
        self.client.post(reverse('remplacements_lus'), {'examen': ['x', examen.id]})
        self.assertNotContains(self.client.get(reverse('liste_examens')), 'En votre absence')

        # Rendu puis repris : un nouveau message. Pris par le radiologue choisi : aucun message.
        examen.refresh_from_db()
        examen.remettre_en_attente(self.radio2)
        examen.prendre_en_charge(self.radio2)
        self.assertContains(self.client.get(reverse('accueil')), 'En votre absence')
        examen.remettre_en_attente(self.radio2)
        mail.outbox.clear()
        self.client.post(prendre)
        self.assertNotContains(self.client.get(reverse('accueil')), 'En votre absence')
        self.assertEqual(mail.outbox, [])

    def test_radiologue_desactive(self):
        self.deposer(radiologue_choisi=self.radio1.id)
        User.objects.filter(pk=self.radio1.pk).update(is_active=False)
        self.assertEqual(self.nombres(self.radio2), (0, 0, 1))  # l'examen reste visible
        self.assertNotContains(self.deposer(patient=''), 'Amina')

    # --- Envoi par morceaux ---

    def morceaux(self, envoi, *liste):
        """liste : (numéro, nom, contenu complet, début, fin)"""
        return self.client.post(reverse('envoi_fichiers', args=[envoi]), {
            'numero': [m[0] for m in liste], 'nom': [m[1] for m in liste],
            'taille': [len(m[2]) for m in liste], 'debut': [m[3] for m in liste],
            'bloc': [SimpleUploadedFile('bloc', m[2][m[3]:m[4]]) for m in liste]})

    def finir(self, envoi, nombre, **extra):
        return self.deposer(fichiers=[], envoi=envoi, nombre=nombre, octets=1000, **extra)

    def test_envoi_par_morceaux(self):
        envoi = str(uuid.uuid4())
        self.client.force_login(self.tech1)
        c1, c2, c3 = [vrai_dicom(n) for n in (1, 2, 3)]
        self.assertEqual(self.finir(envoi, 3, controle='1').json(), {'correct': True})
        self.assertContains(self.finir(envoi, 3, controle='1', patient=''), 'errorlist')
        # Un gros fichier en deux morceaux, et les coupes dans le désordre.
        r = self.morceaux(envoi, (0, 'DUPONT.dcm', c3, 0, 100), (1, 'x', c1, 0, None)).json()
        self.assertEqual(r['recus'], {'0': 100, '1': len(c1)})
        self.assertContains(self.finir(envoi, 3), 'Il manque des fichiers')
        # Connexion coupée : le même morceau arrive deux fois, puis la suite.
        self.morceaux(envoi, (0, 'DUPONT.dcm', c3, 0, 100))
        self.morceaux(envoi, (0, 'DUPONT.dcm', c3, 100, None), (2, 'y.dcm', c2, 0, None))
        self.assertRedirects(self.finir(envoi, 3), reverse('mes_examens'))
        self.assertEqual([i.fichier.read() for i in Image.objects.order_by('id')], [c1, c2, c3])
        self.assertFalse(any('DUPONT' in i.fichier.name for i in Image.objects.all()))
        self.assertEqual(FichierRecu.objects.count(), 0)
        # La réponse s'était perdue : le même formulaire ne crée pas un deuxième examen.
        self.assertRedirects(self.finir(envoi, 3), reverse('mes_examens'))
        self.assertEqual((Examen.objects.count(), Image.objects.count()), (1, 3))

        autre, examen = str(uuid.uuid4()), Examen.objects.get()
        self.morceaux(autre, (0, 'z.jpg', JPG, 0, None))
        self.client.post(reverse('ajouter_images', args=[examen.id]), {'envoi': autre, 'nombre': 1, 'octets': 9})
        self.assertEqual(examen.images.count(), 4)

    def test_envoi_par_morceaux_refuses(self):
        envoi = str(uuid.uuid4())
        self.client.force_login(self.tech1)
        for nom, contenu, erreur in (('a.jpg', b'MZ' * 99, 'ne correspond pas'), ('a.exe', JPG, 'non autorisé')):
            r = self.morceaux(envoi, (0, nom, contenu, 0, None))
            self.assertEqual(r.status_code, 400)
            self.assertIn(erreur, r.json()['erreur'])
        self.assertEqual(FichierRecu.objects.count(), 0)
        self.morceaux(envoi, (0, 'a', vrai_dicom(patient='A'), 0, None))
        r = self.morceaux(envoi, (1, 'b', vrai_dicom(patient='B'), 0, None))
        self.assertIn('plusieurs patients', r.json()['erreur'])
        self.assertEqual(self.morceaux(envoi, (5000, 'a.jpg', JPG, 0, None)).status_code, 400)
        self.assertEqual(self.client.post(reverse('envoi_fichiers', args=[envoi]), {'numero': 'x'}).status_code, 400)
        # Un autre technicien ne voit pas et n'utilise pas cet envoi.
        self.client.force_login(self.tech2)
        self.assertEqual(self.client.get(reverse('envoi_fichiers', args=[envoi])).json()['recus'], {})
        # Un envoi abandonné est effacé du disque après une journée.
        chemin = Path(MEDIA_TEST) / FichierRecu.objects.get().chemin
        self.assertTrue(chemin.exists())
        FichierRecu.objects.update(date=timezone.now() - timedelta(hours=25))
        self.client.get(reverse('envoi_fichiers', args=[envoi]))
        self.assertFalse(chemin.exists() or FichierRecu.objects.exists())

    def test_trop_gros_ou_disque_plein(self):
        envoi = str(uuid.uuid4())
        page = self.deposer(fichiers=[], envoi=envoi, nombre=1, octets=1001 * 1024 ** 2, controle='1')
        self.assertContains(page, 'dépasse 1000 Mo')
        with patch('examens.envois.shutil.disk_usage', return_value=MagicMock(free=10)):
            self.assertContains(self.finir(envoi, 1, controle='1'), 'plus assez de place')

    def test_alerte_email_urgent_seulement(self):
        User.objects.filter(pk=self.radio1.pk).update(email='r1@example.com')
        User.objects.filter(pk=self.radio2.pk).update(email='r2@example.com', is_active=False)
        self.deposer()
        self.assertEqual(len(mail.outbox), 0)
        self.deposer(urgent='on')
        message = mail.outbox[0]
        self.assertEqual((message.bcc, message.to), (['r1@example.com'], []))
        self.assertNotIn('T-1', message.subject + message.body)
        with patch('examens.alertes.EmailMessage.send', side_effect=OSError), \
                self.assertLogs('examens.alertes', 'ERROR'):
            self.assertRedirects(self.deposer(urgent='on'), reverse('mes_examens'))

    def test_les_alertes_ne_prolongent_pas_la_session(self):
        self.client.force_login(self.radio1)
        url = reverse('alertes')
        self.assertNotIn('sessionid', self.client.get(url, headers={'X-Arriere-Plan': '1'}).cookies)
        self.assertIn('sessionid', self.client.get(url).cookies)

    def test_securite_compte_rendu_non_modifiable(self):
        examen = Examen.objects.create(patient=self.patient, type_examen='radio', technicien='t')
        cr = CompteRendu.objects.create(examen=examen, radiologue='r', texte='original')
        self.client.force_login(User.objects.create_superuser('chef', password='x'))
        self.client.post(reverse('admin:examens_compterendu_change', args=[cr.id]), {'texte': 'faux'})
        cr.refresh_from_db()
        self.assertEqual(cr.texte, 'original')


@override_settings(AXES_ENABLED=True)
class BlocageTests(TestCase):
    def test_blocage_par_personne(self):
        for nom in ('ami', 'cible'):
            User.objects.create_user(nom, password='bon-mot-de-passe')
        url = reverse('login')
        for _ in range(5):
            reponse = self.client.post(url, {'username': 'cible', 'password': 'faux'})
        self.assertContains(reponse, 'Connexion bloquée', status_code=429)
        self.assertEqual(self.client.post(
            url, {'username': 'cible', 'password': 'bon-mot-de-passe'}).status_code, 429)
        # Un collègue sur la même connexion Internet n'est pas bloqué.
        self.assertEqual(self.client.post(
            url, {'username': 'ami', 'password': 'bon-mot-de-passe'}).status_code, 302)


class ReglageEmailTests(SimpleTestCase):
    module = 'examens.management.commands.regler_email'

    def lancer(self, dossier, smtp):
        with patch(f'{self.module}.settings.BASE_DIR', dossier), \
                patch(f'{self.module}.smtplib.SMTP', smtp), \
                patch('builtins.print'), \
                patch('builtins.input', side_effect=['pas-une-adresse', 'appli@gmail.com', 'moi@example.com']), \
                patch(f'{self.module}.getpass', side_effect=['court', 'abcd efgh ijkl mnop']):
            sortie = io.StringIO()
            call_command('regler_email', stdout=sortie)
            return sortie.getvalue()

    def test_reglage(self):
        with tempfile.TemporaryDirectory() as dossier:
            env = Path(dossier) / 'teleradio_projet' / '.env'
            env.parent.mkdir()
            avant = 'SECRET_KEY=a=b#c\nEMAIL_HOST_USER=ancien@gmail.com\nDEBUG=True'  # sans retour à la ligne final
            env.write_text(avant)

            refus = MagicMock()
            refus.return_value.__enter__.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, b'non')
            with self.assertRaisesMessage(CommandError, 'Google refuse'):
                self.lancer(dossier, refus)
            self.assertEqual(env.read_text(), avant)

            smtp = MagicMock()
            sortie = self.lancer(dossier, smtp)
            serveur = smtp.return_value.__enter__.return_value
            serveur.login.assert_called_once_with('appli@gmail.com', 'abcdefghijklmnop')
            serveur.send_message.assert_called_once()
            self.assertNotIn('abcdefghijklmnop', sortie)
            self.assertEqual(env.read_text().splitlines(), [
                'SECRET_KEY=a=b#c', 'DEBUG=True',
                'EMAIL_HOST_USER=appli@gmail.com', 'EMAIL_HOST_PASSWORD=abcdefghijklmnop'])


@override_settings(DEMO=True, MEDIA_ROOT=MEDIA_TEST, AXES_ENABLED=False,
                   AUTHENTICATION_BACKENDS=['django.contrib.auth.backends.ModelBackend'])
class DemonstrationTests(TestCase):
    def creer(self, **options):
        sortie = io.StringIO()
        call_command('creer_demo', stdout=sortie, **options)
        return dict(ligne.split()[1:] for ligne in sortie.getvalue().splitlines() if ligne.startswith('COMPTE'))

    def test_demonstration(self):
        comptes = self.creer()
        self.assertEqual(set(comptes), {'admin', 'technicien1', 'technicien2', 'radiologue1', 'radiologue2'})
        self.assertEqual((Patient.objects.count(), Examen.objects.count()), (4, 5))
        self.assertEqual(Examen.objects.file_attente().first().type_examen, 'scanner')
        self.assertEqual(self.creer(), {})  # une deuxième fois ne change rien
        self.creer(recommencer=True)
        self.assertEqual(Examen.objects.count(), 5)

        self.assertContains(self.client.get(reverse('login')), 'bandeau-demo')
        self.assertTrue(self.client.login(username='radiologue1', password=comptes['radiologue1']))
        for examen in Examen.objects.all():
            self.assertContains(self.client.get(reverse('detail_examen', args=[examen.id])), 'bandeau-demo')
        for image in Image.objects.all():
            nom = 'apercu_dicom' if image.est_dicom() else 'image_securisee'
            self.assertEqual(self.client.get(reverse(nom, args=[image.id])).status_code, 200)
        fini = Examen.objects.filter(statut='interprete').first()
        self.assertContains(self.client.get(reverse('compte_rendu', args=[fini.id])), 'sans valeur médicale')

    def envoyer(self, **extra):
        return self.client.post(reverse('ajouter_examen'), {
            'patient': Patient.objects.first().id, 'type_examen': 'radio', 'technicien-prenom': 'A',
            'technicien-nom': 'B', 'fichiers': [SimpleUploadedFile('a.jpg', JPG)], **extra})

    def test_mot_de_passe_commun(self):
        with self.assertRaises(CommandError):  # interdit en ligne (DEBUG=False)
            self.creer(mot_de_passe='demo')
        with override_settings(DEBUG=True):
            self.assertEqual(set(self.creer(mot_de_passe='demo').values()), {'demo'})
        self.assertTrue(self.client.login(username='radiologue1', password='demo'))
        urgent = Examen.objects.file_attente().first()
        self.assertRedirects(self.client.post(reverse('prendre_en_charge', args=[urgent.id])),
                             reverse('detail_examen', args=[urgent.id]))

    def test_envoi_limite(self):
        comptes = self.creer()
        self.client.login(username='technicien2', password=comptes['technicien2'])
        self.assertContains(self.envoyer(), 'aucun vrai patient')
        with override_settings(DEMO_ESPACE_MO=0):
            self.assertContains(self.envoyer(fictif='on'), 'plus de place')
        self.assertRedirects(self.envoyer(fictif='on'), reverse('mes_examens'))

    @override_settings(DEMO=False)
    def test_refus_hors_demonstration(self):
        with self.assertRaises(CommandError):
            self.creer()
        self.assertNotContains(self.client.get(reverse('login')), 'Démonstration')

    def test_adresse_ip(self):
        requete = RequestFactory().get('/', REMOTE_ADDR='10.0.0.1', HTTP_X_REAL_IP='1.2.3.4')
        self.assertEqual(adresse_ip(requete), '10.0.0.1')  # l'en-tête est ignoré sans proxy
        with override_settings(DERRIERE_PROXY=True):
            self.assertEqual(adresse_ip(requete), '1.2.3.4')
