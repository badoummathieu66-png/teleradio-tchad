"""Règle l'adresse Gmail qui envoie les messages, puis fait un essai."""
import os
import smtplib
import tempfile
from email.message import EmailMessage
from getpass import getpass
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email

SERVEUR, PORT = 'smtp.gmail.com', 587


def demander_adresse(question):
    while True:
        adresse = input(question).strip()
        try:
            validate_email(adresse)
            return adresse
        except ValidationError:
            print("Cette adresse n'est pas correcte. Exemple : teleradio.tchad@gmail.com")


def demander_mot_de_passe():
    while True:
        saisie = getpass("Mot de passe d'application (rien ne s'affiche, c'est normal) : ")
        # Google l'affiche en 4 groupes séparés par des espaces.
        code = ''.join(c for c in saisie if c.isascii() and c.isalnum())
        if len(code) == 16:
            return code
        print(f"J'ai reçu {len(code)} caractères au lieu de 16. Copiez le code de Google, "
              "faites un clic droit ici pour le coller, puis Entrée.")


def envoyer_essai(expediteur, code, destinataire):
    message = EmailMessage()
    message['Subject'] = "Essai de Télé-Radio du Tchad"
    message['From'] = expediteur
    message['To'] = destinataire
    message.set_content("Les e-mails de Télé-Radio du Tchad fonctionnent.")
    with smtplib.SMTP(SERVEUR, PORT, timeout=30) as serveur:
        serveur.starttls()
        serveur.login(expediteur, code)
        serveur.send_message(message)


def enregistrer(chemin, valeurs):
    """Remplace ou ajoute les lignes du fichier .env, sans toucher aux autres."""
    lignes = chemin.read_text(encoding='utf-8').splitlines() if chemin.exists() else []
    lignes = [l for l in lignes if l.split('=', 1)[0].strip() not in valeurs]
    lignes += [f'{cle}={valeur}' for cle, valeur in valeurs.items()]
    descripteur, provisoire = tempfile.mkstemp(dir=chemin.parent)
    with os.fdopen(descripteur, 'w', encoding='utf-8') as fichier:
        fichier.write('\n'.join(lignes) + '\n')
    os.replace(provisoire, chemin)


class Command(BaseCommand):
    help = "Règle l'adresse Gmail qui envoie les messages de l'application."

    def handle(self, *args, **options):
        expediteur = demander_adresse("Adresse Gmail de l'application : ")
        code = demander_mot_de_passe()
        destinataire = demander_adresse("Adresse où recevoir le message d'essai : ")

        self.stdout.write("Envoi du message d'essai...")
        try:
            envoyer_essai(expediteur, code, destinataire)
        except smtplib.SMTPAuthenticationError:
            raise CommandError(
                "Google refuse l'adresse ou le code. Vérifiez l'adresse, créez un nouveau "
                "mot de passe d'application, puis recommencez. Rien n'a été enregistré.")
        except smtplib.SMTPRecipientsRefused:
            raise CommandError("L'adresse qui reçoit l'essai est refusée. Rien n'a été enregistré.")
        except (OSError, smtplib.SMTPException) as erreur:
            raise CommandError(
                f"Gmail ne répond pas ({type(erreur).__name__}). Vérifiez Internet, puis "
                "recommencez. Rien n'a été enregistré.")

        enregistrer(Path(settings.BASE_DIR) / 'teleradio_projet' / '.env', {
            'EMAIL_HOST_USER': expediteur, 'EMAIL_HOST_PASSWORD': code})
        self.stdout.write("C'est réglé. Regardez la boîte de réception, et aussi les indésirables (spam).")
        self.stdout.write("Fermez puis relancez l'application avec Lancer_Tele-Radio.")
