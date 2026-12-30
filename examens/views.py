import logging
import mimetypes
import tempfile
import uuid
import zipfile
from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver
from axes.signals import user_locked_out

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Avg, DurationField, ExpressionWrapper, F
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import envois
from .alertes import prevenir_radiologues, prevenir_remplacement
from .dicom import FENETRES, ImageIllisible, image_png, lire_entete
from .models import Examen, Image
from .forms import (
    CompteRenduForm, ExamenForm, FichiersForm, MonCompteForm, PatientForm, RadiologueForm, TechnicienForm,
)
from .reseau import adresse_ip
from .roles import is_radiologue, is_technicien


# Journal d'accès (écrit dans logs/acces.log, voir settings.py)
journal = logging.getLogger('teleradio.acces')


def sur_une_ligne(texte):
    """Empêche d'ajouter de fausses lignes au journal avec un identifiant piégé."""
    return ''.join(c if c.isprintable() else '?' for c in str(texte))[:150]


@receiver(user_logged_in)
def journal_connexion(sender, request, user, **kwargs):
    journal.info(f"CONNEXION par={user.username} ip={adresse_ip(request)}")


@receiver(user_logged_out)
def journal_deconnexion(sender, request, user, **kwargs):
    if user is not None:
        journal.info(f"DECONNEXION par={user.username}")


@receiver(user_login_failed)
def journal_echec_connexion(sender, credentials, request=None, **kwargs):
    journal.warning(
        f"ECHEC_CONNEXION identifiant={sur_une_ligne(credentials.get('username', '?'))} ip={adresse_ip(request)}"
    )


@receiver(user_locked_out)
def journal_blocage(sender, request=None, username=None, ip_address=None, **kwargs):
    journal.warning(f"COMPTE_BLOQUE identifiant={sur_une_ligne(username)} ip={ip_address}")


def nom_affiche(user):
    return user.get_full_name() or user.username


# --- Décorateurs de rôle ----------------------------------------------------

def role_requis(test_func):
    def decorateur(view_func):
        @wraps(view_func)
        @login_required
        def wrapper(request, *args, **kwargs):
            if not test_func(request.user):
                journal.warning(
                    f"ACCES_REFUSE page={request.path} par={request.user.username}"
                )
                raise PermissionDenied
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorateur


radiologue_requis = role_requis(is_radiologue)
technicien_requis = role_requis(is_technicien)


# --- Vues -------------------------------------------------------------------

def enregistrer_images(examen, fichiers):
    """Enregistre tous les fichiers, ou aucun si l'un d'eux échoue."""
    images = []
    try:
        with transaction.atomic():
            for fichier in fichiers:
                image = Image(examen=examen, fichier=fichier)
                images.append(image)
                image.save()
    except Exception:
        for image in images:
            if image.fichier._committed:
                image.fichier.delete(save=False)
        raise


def enregistrer_envoi(examen, form):
    """Enregistre les fichiers du formulaire. Renvoie leur nombre."""
    recus = form.cleaned_data.get('recus')
    if recus:
        envois.enregistrer(examen, recus)
        return len(recus)
    fichiers = form.cleaned_data['fichiers']
    enregistrer_images(examen, fichiers)
    return len(fichiers)


def envoi_deja_arrive(request):
    """Le navigateur renvoie le formulaire si la première réponse s'est perdue."""
    try:
        envoi = uuid.UUID(request.POST.get('envoi', ''))
    except ValueError:
        return False
    return envois.deja_enregistre(request.user, envoi)


@technicien_requis
def envoi_fichiers(request, envoi):
    """Reçoit les morceaux de fichiers de envoi.js, ou dit ce qui est déjà arrivé."""
    if request.method == 'POST':
        champs = [request.POST.getlist(nom) for nom in ('numero', 'taille', 'debut', 'nom')]
        blocs = request.FILES.getlist('bloc')
        try:
            morceaux = [(int(n), nom, int(t), int(d), bloc)
                        for n, t, d, nom, bloc in zip(*champs, blocs, strict=True)]
        except ValueError:
            return JsonResponse({'erreur': "Envoi incorrect. Actualisez la page."}, status=400)
        try:
            deja = envois.octets_recus(request.user, envoi)
            envois.verifier_place(deja + sum(b.size for b in blocs), deja)
            for morceau in morceaux:
                envois.recevoir(request.user, envoi, *morceau)
        except ValidationError as erreur:
            return JsonResponse({'erreur': erreur.messages[0]}, status=400)
    else:
        envois.nettoyer()
    return JsonResponse({'recus': envois.etat(request.user, envoi), 'jeton': get_token(request)})


def envoi_reussi(request, message):
    messages.success(request, message)
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'suite': reverse('mes_examens')})  # voir envoi.js
    return redirect('mes_examens')


def adresse_vue(image, vue=1, fenetre=''):
    """Adresse d'une image affichable par le navigateur."""
    if not image.est_dicom():
        return reverse('image_securisee', args=[image.id])
    adresse = f"{reverse('apercu_dicom', args=[image.id])}?vue={vue}"
    return f"{adresse}&fenetre={fenetre}" if fenetre else adresse


def nom_destinataire(examen):
    choisi = examen.radiologue_choisi
    return f"Dr {nom_affiche(choisi)}" if choisi else "tous les radiologues"


def prevenir(request, examen):
    prevenir_radiologues(examen, request.build_absolute_uri(
        reverse('detail_examen', args=[examen.id])))


def examens_du_technicien(user):
    return (Examen.objects
            .filter(technicien_compte=user)
            .select_related('patient', 'compte_rendu', 'radiologue_choisi', 'radiologue_compte')
            .order_by('-date_creation'))


@login_required
def accueil(request):
    """Tableau de bord : son contenu dépend du rôle."""
    user = request.user
    radiologue, technicien = is_radiologue(user), is_technicien(user)
    if not radiologue and not technicien and user.is_staff:
        return redirect('admin:index')

    contexte = {}
    if radiologue:
        # Les nombres en attente et urgents viennent du menu (context_processors.py).
        contexte['prochains'] = Examen.objects.file_attente(user).select_related('patient')[:5]
        contexte['nb_en_cours'] = Examen.objects.filter(
            statut='en_cours', radiologue_compte=user).count()
        contexte['delai_moyen'] = (
            Examen.objects
            .filter(date_interpretation__gte=timezone.now() - timedelta(days=30))
            .aggregate(moyenne=Avg(ExpressionWrapper(
                F('date_interpretation') - F('date_creation'), output_field=DurationField())))
        )['moyenne']
    if technicien:
        miens = examens_du_technicien(user)
        contexte['derniers'] = miens[:5]
        contexte['envoyes_attente'] = miens.filter(statut='en_attente').count()
        contexte['envoyes_en_cours'] = miens.filter(statut='en_cours').count()
        contexte['envoyes_interpretes'] = miens.filter(statut='interprete').count()
    return render(request, 'examens/accueil.html', contexte)


@technicien_requis
def ajouter_examen(request):
    if envoi_deja_arrive(request):
        return envoi_reussi(request, "Examen envoyé.")
    donnees, fichiers = (request.POST, request.FILES) if request.method == 'POST' else (None, None)
    nouveau = request.POST.get('mode_patient') == 'nouveau'

    examen_form = ExamenForm(donnees, nouveau_patient=nouveau)
    fichiers_form = FichiersForm(donnees, fichiers, compte=request.user)
    patient_form = PatientForm(donnees if nouveau else None, prefix='nouveau')
    technicien_form = TechnicienForm(donnees, prefix='technicien', initial={
        'prenom': request.user.first_name, 'nom': request.user.last_name, 'email': request.user.email,
    })

    if request.method == 'POST':
        formulaires = [examen_form, fichiers_form, technicien_form] + ([patient_form] if nouveau else [])
        # La liste oblige à contrôler tous les formulaires, pour montrer toutes les erreurs.
        valide = all([f.is_valid() for f in formulaires])
        if valide and fichiers_form.cleaned_data.get('controle'):
            return JsonResponse({'correct': True})  # les fichiers peuvent partir
        if valide:
            with transaction.atomic():
                examen = examen_form.save(commit=False)
                if nouveau:
                    examen.patient = patient_form.save()
                technicien = technicien_form.cleaned_data
                examen.technicien = f"{technicien['prenom']} {technicien['nom']}"
                examen.technicien_email = technicien['email']
                # Même si le nom écrit est différent, on garde le compte utilisé.
                examen.technicien_compte = request.user
                examen.save()

                nombre = enregistrer_envoi(examen, fichiers_form)

                if not request.user.get_full_name():
                    # Premier envoi : on retient l'identité pour la prochaine fois.
                    request.user.first_name = technicien['prenom']
                    request.user.last_name = technicien['nom']
                    request.user.email = request.user.email or technicien['email']
                    request.user.save(update_fields=['first_name', 'last_name', 'email'])

            choisi = examen.radiologue_choisi
            journal.info(
                f"DEPOT examen={examen.id} fichiers={nombre} par={request.user.username}"
                f" pour={choisi.username if choisi else 'tous'}"
            )
            prevenir(request, examen)
            return envoi_reussi(request, f"Examen envoyé à {nom_destinataire(examen)} ({nombre} fichier{'s' if nombre > 1 else ''}).")

    return render(request, 'examens/ajouter_examen.html', {
        'examen_form': examen_form,
        'fichiers_form': fichiers_form,
        'patient_form': patient_form,
        'technicien_form': technicien_form,
        # Garde la liste des patients dans la page même en mode « nouveau ».
        'choix_patient': (ExamenForm() if nouveau else examen_form)['patient'],
        'nouveau': nouveau,
    })


@technicien_requis
def ajouter_images(request, examen_id):
    """Complète un examen déjà envoyé, tant qu'il n'est pas interprété."""
    examen = get_object_or_404(Examen, id=examen_id)
    if examen.technicien_compte_id != request.user.id:
        journal.warning(
            f"ACCES_REFUSE ajout examen={examen.id} par={request.user.username}"
        )
        raise PermissionDenied
    if examen.statut == 'interprete':
        messages.warning(request, "Cet examen est déjà interprété. Créez un nouvel examen.")
        return redirect('mes_examens')

    if envoi_deja_arrive(request):
        return envoi_reussi(request, "Fichiers ajoutés à l'examen.")

    form = FichiersForm(compte=request.user)
    if request.method == 'POST':
        form = FichiersForm(request.POST, request.FILES, compte=request.user)
        if form.is_valid():
            if form.cleaned_data.get('controle'):
                return JsonResponse({'correct': True})
            nombre = enregistrer_envoi(examen, form)
            journal.info(
                f"AJOUT_FICHIERS examen={examen.id} fichiers={nombre} par={request.user.username}"
            )
            return envoi_reussi(request, f"{nombre} fichier(s) ajouté(s) à l'examen.")
    return render(request, 'examens/ajouter_images.html', {'examen': examen, 'fichiers_form': form})


@technicien_requis
def choisir_radiologue(request, examen_id):
    """Change le destinataire, tant qu'aucun radiologue n'a pris l'examen."""
    examen = get_object_or_404(Examen, id=examen_id)
    if examen.technicien_compte_id != request.user.id:
        journal.warning(
            f"ACCES_REFUSE destinataire examen={examen.id} par={request.user.username}"
        )
        raise PermissionDenied
    avant = examen.radiologue_choisi_id
    form = RadiologueForm(request.POST if request.method == 'POST' else None, instance=examen)
    if request.method == 'POST' and not form.is_valid():
        return render(request, 'examens/choisir_radiologue.html', {'examen': examen, 'form': form})
    if request.method == 'POST':
        # Le filtre évite de changer un examen pris par un radiologue au même moment.
        change = Examen.objects.filter(pk=examen.pk, statut='en_attente').update(
            radiologue_choisi=examen.radiologue_choisi)
        if change:
            if examen.radiologue_choisi_id != avant:
                choisi = examen.radiologue_choisi
                journal.info(
                    f"DESTINATAIRE examen={examen.id} pour={choisi.username if choisi else 'tous'}"
                    f" par={request.user.username}"
                )
                prevenir(request, examen)
            messages.success(request, f"Examen n° {examen.id} envoyé à {nom_destinataire(examen)}.")
            return redirect('mes_examens')
    if request.method == 'POST' or examen.statut != 'en_attente':
        messages.warning(request, "Un radiologue a déjà pris cet examen : on ne peut plus changer.")
        return redirect('mes_examens')
    return render(request, 'examens/choisir_radiologue.html', {'examen': examen, 'form': form})


@technicien_requis
def mes_examens(request):
    """Le technicien suit l'état de ses propres examens."""
    return render(request, 'examens/mes_examens.html', {
        'examens': examens_du_technicien(request.user).prefetch_related('images'),
    })


@radiologue_requis
def alertes(request):
    """État de la file d'attente, demandé régulièrement par alertes.js."""
    file = dict(Examen.objects.file_attente(request.user).values_list('id', 'urgent'))
    return JsonResponse({'attente': sorted(file), 'urgents': sorted(i for i in file if file[i])})


@radiologue_requis
def liste_examens(request):
    return render(request, 'examens/liste_examens.html', {
        'examens': Examen.objects.file_attente(request.user).select_related('patient'),
        'pour_un_confrere': (Examen.objects.pour_un_confrere(request.user)
                             .select_related('patient', 'radiologue_choisi')),
        'mes_examens_en_cours': (Examen.objects
                                 .filter(statut='en_cours', radiologue_compte=request.user)
                                 .select_related('patient')
                                 .order_by('-urgent', 'date_creation')),
    })


@radiologue_requis
@require_POST
def prendre_en_charge(request, examen_id):
    examen = get_object_or_404(Examen, id=examen_id)
    if not request.user.get_full_name():
        messages.warning(request, "Écrivez d'abord votre prénom et votre nom : ils signent le compte rendu.")
        return redirect('mon_compte')
    if examen.prendre_en_charge(request.user):
        if examen.remplace:
            absent = examen.radiologue_choisi
            journal.info(f"REMPLACEMENT examen={examen.id} par={request.user.username} absent={absent.username}")
            prevenir_remplacement(examen, nom_affiche(request.user))
            messages.info(request, f"Dr {nom_affiche(absent)} verra que vous avez pris cet examen à sa place.")
        journal.info(f"PRISE_EN_CHARGE examen={examen.id} par={request.user.username}")
        return redirect('detail_examen', examen_id=examen.id)
    messages.warning(request, "Cet examen a déjà été pris en charge.")
    return redirect('liste_examens')


@radiologue_requis
@require_POST
def remplacements_lus(request):
    """Le radiologue a lu les messages affichés : seulement ceux-là disparaissent."""
    numeros = [n for n in request.POST.getlist('examen') if n.isdecimal() and len(n) < 16]
    Examen.objects.pris_par_un_confrere(request.user).filter(pk__in=numeros).update(remplacement_vu=True)
    return redirect('liste_examens')


@radiologue_requis
@require_POST
def remettre_en_attente(request, examen_id):
    examen = get_object_or_404(Examen, id=examen_id)
    if examen.remettre_en_attente(request.user):
        journal.info(f"REMISE_EN_ATTENTE examen={examen.id} par={request.user.username}")
        messages.success(request, f"L'examen est remis en attente pour {nom_destinataire(examen)}.")
    return redirect('liste_examens')


@radiologue_requis
def detail_examen(request, examen_id):
    examen = get_object_or_404(Examen, id=examen_id)
    a_moi = examen.statut == 'en_cours' and examen.radiologue_compte_id == request.user.id
    peut_rediger = a_moi and bool(request.user.get_full_name())
    form = CompteRenduForm(request.POST or None, examen=examen)

    if request.method == 'POST':
        if not peut_rediger:
            messages.warning(request, "Prenez d'abord l'examen en charge pour rédiger le compte rendu.")
            return redirect('liste_examens')

        if form.is_valid():
            compte_rendu = form.save(commit=False)
            compte_rendu.examen = examen
            compte_rendu.radiologue = nom_affiche(request.user)
            compte_rendu.radiologue_email = request.user.email
            compte_rendu.save()
            journal.info(
                f"COMPTE_RENDU examen={examen.id} par={request.user.username}"
            )
            messages.success(request, f"Compte rendu de l'examen n° {examen.id} envoyé au technicien.")
            return redirect('liste_examens')
    else:
        journal.info(
            f"CONSULTATION examen={examen.id} par={request.user.username}"
        )

    images = list(examen.images.order_by('id'))
    dicoms = [i for i in images if i.est_dicom()]
    entete = None
    if dicoms:
        try:
            with dicoms[0].fichier.open('rb') as fichier:
                entete = lire_entete(fichier)
        except OSError:
            pass  # fichier absent du disque
    return render(request, 'examens/detail_examen.html', {
        'examen': examen,
        'videos': [i for i in images if i.est_video()],
        'dicoms': dicoms,
        'nb_sans_image': sum(1 for i in dicoms if not i.nb_vues),
        'nom_dicom': entete['nom'] if entete else '',
        'vues': [
            {'id': i.id, 'vue': vue, 'adresse': adresse_vue(i, vue), 'dicom': i.est_dicom()}
            for i in images if not i.est_video() for vue in range(1, i.nb_vues + 1)
        ],
        'fenetres': [(cle, nom) for cle, (nom, _, _) in FENETRES.items()]
        if dicoms and examen.type_examen == 'scanner' else [],
        # Aide à ne pas confondre plusieurs examens du même type.
        'autres_examens': examen.patient.examens.exclude(pk=examen.pk).order_by('-date_creation'),
        'a_moi': a_moi,
        'peut_rediger': peut_rediger,
        'form': form,
    })


@login_required
def mon_compte(request):
    """Chacun écrit son prénom et son nom, qui signent ses examens et comptes rendus."""
    form = MonCompteForm(request.POST or None, instance=request.user)
    if request.method == 'POST' and form.is_valid():
        form.save()
        journal.info(f"COMPTE_MODIFIE par={request.user.username}")
        messages.success(request, "Votre compte est enregistré.")
        return redirect('accueil')
    return render(request, 'examens/mon_compte.html', {'form': form})


def peut_voir_images(user, examen):
    return is_radiologue(user) or (
        is_technicien(user) and examen.technicien_compte_id == user.id
    )


@login_required
def compte_rendu(request, examen_id):
    """Document à imprimer ou à enregistrer en PDF pour le médecin prescripteur."""
    examen = get_object_or_404(Examen, id=examen_id)
    if not peut_voir_images(request.user, examen):
        journal.warning(
            f"ACCES_REFUSE compte_rendu examen={examen.id} par={request.user.username}"
        )
        raise PermissionDenied
    if not hasattr(examen, 'compte_rendu'):
        raise Http404
    journal.info(
        f"COMPTE_RENDU_OUVERT examen={examen.id} par={request.user.username}"
    )
    rapport = examen.compte_rendu
    return render(request, 'examens/compte_rendu.html', {
        'examen': examen, 'patient': examen.patient, 'rapport': rapport,
        'image': rapport.image_cle and adresse_vue(
            rapport.image_cle, rapport.image_vue, rapport.image_fenetre),
    })


@login_required
def dicom_zip(request, examen_id):
    """Tous les fichiers DICOM d'un examen dans une seule archive."""
    examen = get_object_or_404(Examen, id=examen_id)
    if not peut_voir_images(request.user, examen):
        journal.warning(
            f"ACCES_REFUSE archive examen={examen.id} par={request.user.username}"
        )
        raise PermissionDenied
    dicoms = [i for i in examen.images.order_by('id') if i.est_dicom()]
    if not dicoms:
        raise Http404

    archive = tempfile.TemporaryFile()
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for numero, image in enumerate(dicoms, 1):
            with image.fichier.open('rb') as source, z.open(f'{numero:04d}.dcm', 'w') as cible:
                for bloc in source.chunks():
                    cible.write(bloc)
    archive.seek(0)
    journal.info(
        f"ARCHIVE_DICOM examen={examen.id} fichiers={len(dicoms)} par={request.user.username}"
    )
    return FileResponse(archive, as_attachment=True, filename=f'examen-{examen.id}.zip')


@login_required
def apercu_dicom(request, image_id):
    """Une vue d'un fichier DICOM, convertie en PNG pour le navigateur."""
    image = get_object_or_404(Image, id=image_id)
    if not peut_voir_images(request.user, image.examen):
        journal.warning(
            f"ACCES_REFUSE apercu image={image.id} par={request.user.username}"
        )
        raise PermissionDenied
    vue, fenetre = request.GET.get('vue', '1'), request.GET.get('fenetre', '')
    if (not image.est_dicom() or not vue.isdecimal() or len(vue) > 5
            or not 1 <= int(vue) <= image.nb_vues or (fenetre and fenetre not in FENETRES)):
        raise Http404
    try:
        with image.fichier.open('rb') as fichier:
            contenu = image_png(fichier, int(vue), fenetre)
    except FileNotFoundError:
        raise Http404
    except ImageIllisible as erreur:
        journal.warning(f"DICOM_ILLISIBLE image={image.id} cause={sur_une_ligne(erreur)}")
        return HttpResponse("Image illisible", status=422, content_type='text/plain; charset=utf-8')
    journal.info(
        f"FICHIER_VU image={image.id} vue={vue} examen={image.examen_id} par={request.user.username}"
    )
    return HttpResponse(contenu, content_type='image/png')


@login_required
def image_securisee(request, image_id):
    image = get_object_or_404(Image, id=image_id)
    user = request.user

    if not peut_voir_images(user, image.examen):
        journal.warning(
            f"ACCES_REFUSE fichier={image.id} examen={image.examen_id} par={user.username}"
        )
        raise PermissionDenied("Accès non autorisé à cette image.")

    journal.info(
        f"FICHIER_VU fichier={image.id} examen={image.examen_id} par={user.username}"
    )
    content_type, _ = mimetypes.guess_type(image.fichier.name)
    return FileResponse(
        image.fichier.open('rb'),
        content_type=content_type or 'application/octet-stream',
        as_attachment=image.est_dicom(),  # un navigateur ne sait pas afficher le DICOM
    )


@technicien_requis
def supprimer_fichiers_examen(request, examen_id):
    examen = get_object_or_404(Examen, id=examen_id)

    if examen.technicien_compte_id != request.user.id:
        journal.warning(
            f"ACCES_REFUSE suppression examen={examen.id} par={request.user.username}"
        )
        raise PermissionDenied
    if examen.statut != 'interprete':
        return redirect('mes_examens')

    if request.method == 'POST':
        nombre = 0
        # L'image jointe au compte rendu est gardée : elle fait partie du document.
        for image in examen.images.exclude(pk=examen.compte_rendu.image_cle_id):
            image.fichier.delete(save=False)
            image.delete()
            nombre += 1
        journal.info(
            f"SUPPRESSION_FICHIERS examen={examen.id} nombre={nombre} par={request.user.username}"
        )
        return redirect('mes_examens')

    return render(request, 'examens/confirmer_suppression.html', {'examen': examen})