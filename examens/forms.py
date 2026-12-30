import os
import re

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.validators import MaxValueValidator, MinValueValidator

from .dicom import FENETRES, lire_entete
from .models import CompteRendu, Examen, Patient
from . import envois
from .roles import radiologues
from .validators import (
    NOMBRE_MAX, TOTAL_MAX_MO, TYPES_PAR_EXTENSION, type_reel_du_fichier,
    valider_fichier_medical,
)


class ChoixPatient(forms.ModelChoiceField):
    def label_from_instance(self, patient):
        return f"{patient.designation}, {patient.get_sexe_display().lower()}, {patient.age} an{'s' if patient.age > 1 else ''}"


class PatientForm(forms.ModelForm):
    # Pas d'attribut « required » dans le HTML : ce bloc est parfois masqué.
    use_required_attribute = False
    nom = forms.CharField(
        label="Nom et prénom", max_length=150,
        help_text="Visible seulement par les techniciens et les radiologues. Écrivez « Inconnu » si besoin.",
    )
    age = forms.IntegerField(
        label="Âge (en années)", min_value=0, validators=[MaxValueValidator(130)],
        help_text="0 pour un bébé de moins d'un an.",
    )

    class Meta:
        model = Patient
        fields = ['nom', 'identifiant', 'age', 'sexe']
        help_texts = {
            'identifiant': "Un numéro différent pour chaque patient, par exemple T-0472.",
        }

    def clean_identifiant(self):
        identifiant = self.cleaned_data['identifiant'].strip()
        if Patient.objects.filter(identifiant__iexact=identifiant).exists():
            raise forms.ValidationError(
                "Cet identifiant existe déjà. Choisissez « Patient déjà enregistré »."
            )
        return identifiant


class ChoixRadiologue(forms.ModelChoiceField):
    def __init__(self, **kwargs):
        super().__init__(
            queryset=radiologues(), required=False, label="Envoyer à",
            empty_label="Tous les radiologues (le premier disponible)",
            help_text="Si vous choisissez un nom, l'examen arrive dans sa liste. "
                      "Vous pourrez changer tant que personne ne l'a pris.", **kwargs)

    def label_from_instance(self, compte):
        return f"Dr {compte.get_full_name()}" if compte.get_full_name() else compte.username


class RadiologueForm(forms.ModelForm):
    """Changer le radiologue d'un examen déjà envoyé."""
    radiologue_choisi = ChoixRadiologue()

    class Meta:
        model = Examen
        fields = ['radiologue_choisi']


class ExamenForm(forms.ModelForm):
    use_required_attribute = False
    radiologue_choisi = ChoixRadiologue()
    patient = ChoixPatient(
        queryset=Patient.objects.order_by('nom', 'identifiant'), empty_label="Choisir un patient")
    poids = forms.DecimalField(
        label="Poids en kg (facultatif)", required=False, max_digits=4, decimal_places=1, localize=True,
        validators=[MinValueValidator(0.3), MaxValueValidator(400)],
        help_text="Le jour de l'examen, par exemple 62,5.",
    )

    class Meta:
        model = Examen
        fields = ['patient', 'poids', 'type_examen', 'urgent', 'medecin_prescripteur', 'motif',
                  'radiologue_choisi']
        labels = {
            'type_examen': "Type d'examen",
            'medecin_prescripteur': "Médecin prescripteur",
            'motif': "Motif de l'examen (facultatif)",
        }
        help_texts = {
            'motif': "Ce que le médecin a écrit : symptômes, maladie recherchée. Cela aide le radiologue.",
        }
        widgets = {'motif': forms.Textarea(attrs={'class': 'court', 'rows': 3})}

    def __init__(self, *args, nouveau_patient=False, **kwargs):
        super().__init__(*args, **kwargs)
        if nouveau_patient:
            # Le patient vient alors de PatientForm.
            del self.fields['patient']


class TechnicienForm(forms.Form):
    """La personne qui a réalisé l'examen. Son compte est aussi enregistré par la vue."""
    use_required_attribute = False
    prenom = forms.CharField(label="Prénom", max_length=49)
    nom = forms.CharField(label="Nom", max_length=49)
    email = forms.EmailField(
        label="Adresse e-mail (facultatif)", required=False,
        help_text="Pour être prévenu quand le compte rendu est prêt.",
    )


class CompteRenduForm(forms.ModelForm):
    class Meta:
        model = CompteRendu
        fields = ['texte', 'conclusion', 'image_cle', 'image_vue', 'image_fenetre']
        labels = {'texte': "Résultats", 'conclusion': "Conclusion"}
        help_texts = {
            'texte': "Ce que vous voyez sur les images.",
            'conclusion': "Le diagnostic, en une ou deux phrases. Il sera mis en évidence.",
        }
        widgets = {
            'conclusion': forms.Textarea(attrs={'class': 'court', 'rows': 4}),
            'image_cle': forms.HiddenInput(),
            'image_vue': forms.HiddenInput(),
            'image_fenetre': forms.HiddenInput(),
        }

    def __init__(self, *args, examen, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['conclusion'].required = True
        # Seulement les images de cet examen, jamais celles d'un autre patient.
        self.fields['image_cle'].queryset = examen.images.all()

        self.fields['image_vue'].required = False

    def clean_image_vue(self):
        return self.cleaned_data['image_vue'] or 1

    def clean_image_fenetre(self):
        fenetre = self.cleaned_data['image_fenetre']
        return fenetre if fenetre in FENETRES else ''

    def clean(self):
        donnees = super().clean()
        image = donnees.get('image_cle')
        if image and (image.est_video() or not 1 <= donnees.get('image_vue', 1) <= image.nb_vues):
            self.add_error('image_cle', "Choisissez une image JPG, PNG ou DICOM.")
        return donnees


class MonCompteForm(forms.ModelForm):
    first_name = forms.CharField(label="Prénom", max_length=150)
    last_name = forms.CharField(label="Nom", max_length=150)

    class Meta:
        model = get_user_model()
        fields = ['first_name', 'last_name', 'email']
        labels = {'email': "Adresse e-mail (facultatif)"}
        help_texts = {'email': "Pour recevoir les alertes, sans aucune information sur les patients."}


class ChampFichiers(forms.FileField):
    """Champ qui accepte plusieurs fichiers et les contrôle un par un."""

    def __init__(self, *args, **kwargs):
        kwargs['widget'] = SelecteurFichiers(attrs={
            'data-max-fichiers': NOMBRE_MAX, 'data-max-total-mo': TOTAL_MAX_MO})
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        if not data and not self.required:
            return []  # les fichiers sont arrivés avant, par morceaux
        fichiers = [super(ChampFichiers, self).clean(f, initial) for f in (data or [None])]
        if len(fichiers) > NOMBRE_MAX:
            raise forms.ValidationError(f"Choisissez {NOMBRE_MAX} fichiers au maximum par envoi.")
        envois.verifier_place(sum(f.size for f in fichiers))

        erreurs = []
        for fichier in fichiers:
            # Les scanners exportent souvent le DICOM sans extension : on l'ajoute.
            extension = os.path.splitext(fichier.name)[1].lower()
            if extension not in TYPES_PAR_EXTENSION and type_reel_du_fichier(fichier) == 'dicom':
                fichier.name += '.dcm'
            try:
                valider_fichier_medical(fichier)
            except forms.ValidationError as erreur:
                erreurs.append(f"{fichier.name} : {erreur.messages[0]}")
        if erreurs:
            reste = len(erreurs) - 5
            if reste > 0:
                erreurs = erreurs[:5] + [f"Et {reste} autre(s) fichier(s) refusé(s)."]
            raise forms.ValidationError(erreurs)

        entetes = {id(f): lire_entete(f) or {} for f in fichiers if f.name.lower().endswith('.dcm')}
        if len({e['patient'] for e in entetes.values() if e.get('patient')}) > 1:
            raise forms.ValidationError(
                "Ces fichiers DICOM appartiennent à plusieurs patients. Envoyez un examen par patient.")

        def ordre(fichier):
            # Le numéro de coupe du DICOM d'abord, puis l'ordre naturel : IM-2 avant IM-10.
            return entetes.get(id(fichier), {}).get('ordre', (0, 0)), [
                (0, int(m), '') if m.isdigit() else (1, 0, m.lower())
                for m in re.findall(r'[0-9]+|[^0-9]+', fichier.name)]
        return sorted(fichiers, key=ordre)


class SelecteurFichiers(forms.ClearableFileInput):
    allow_multiple_selected = True
    template_name = 'django/forms/widgets/file.html'


class FichiersForm(forms.Form):
    use_required_attribute = False
    fichiers = ChampFichiers(
        label="Images, vidéos ou fichiers DICOM",
        help_text=(
            "Pour en choisir plusieurs, gardez la touche Ctrl enfoncée, ou faites Ctrl + A. "
            f"DICOM, JPG, PNG, MP4, MOV, WEBM ou AVI. {NOMBRE_MAX} fichiers et {TOTAL_MAX_MO} Mo au maximum."
        ),
    )

    def __init__(self, *args, compte=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.compte = compte
        if self.data.get('envoi'):
            # Envoi par morceaux (envoi.js) : ces champs remplacent le champ « fichiers ».
            self.fields['fichiers'].required = False
            self.fields['envoi'] = forms.UUIDField()
            self.fields['nombre'] = forms.IntegerField(min_value=1, max_value=NOMBRE_MAX)
            self.fields['octets'] = forms.IntegerField(min_value=1)
            self.fields['controle'] = forms.BooleanField(required=False)
        if settings.DEMO:
            self.fields['fictif'] = forms.BooleanField(
                label="Je confirme que ces images ne viennent pas d'un vrai patient",
                error_messages={'required': "Cette version est une démonstration : aucun vrai patient."},
            )

    def clean(self):
        donnees = super().clean()
        if 'envoi' in self.fields:
            if not all(donnees.get(c) for c in ('envoi', 'nombre', 'octets')):
                self.add_error('fichiers', "Choisissez au moins un fichier.")
            else:
                try:
                    if donnees['controle']:
                        # Avant un long envoi : la place est-elle suffisante ?
                        deja = envois.octets_recus(self.compte, donnees['envoi'])
                        envois.verifier_place(donnees['octets'], deja)
                    else:
                        donnees['recus'] = envois.fichiers_complets(
                            self.compte, donnees['envoi'], donnees['nombre'])
                except forms.ValidationError as erreur:
                    self.add_error('fichiers', erreur)
        return donnees
