# Télé-Radio du Tchad

Application web de téléradiologie : un technicien envoie un examen d'imagerie, un radiologue l'interprète à distance et renvoie un compte rendu signé.

**Démonstration en ligne :** https://teleradiotchad.pythonanywhere.com (accès sur demande)

> Projet de démonstration. Tous les patients et toutes les images sont inventés. L'application n'est pas un dispositif médical certifié.

## Le problème

Au Tchad, les radiologues sont peu nombreux. Des patients attendent parfois plus de 24 heures l'interprétation de leur scanner ou de leur radiographie, et des images circulent par messagerie, sans suivi ni confidentialité.

Ce projet est né de ce constat, fait pendant un stage en imagerie médicale à N'Djamena.

## La solution

1. Le technicien exporte les images de l'appareil, puis les envoie avec le bulletin d'examen.
2. Il choisit un radiologue précis, ou tous les radiologues.
3. Le radiologue reçoit une alerte, ouvre les images et rédige son compte rendu.
4. Le technicien imprime le document signé.

![File d'attente du radiologue](captures/file_attente.png)
![Lecture d'un scanner](captures/scanner.png)
![Envoi d'un examen](captures/nouvel_examen.png)

## Fonctions principales

- Scanner, radiographie, échographie, IRM, mammographie et panoramique ; fichiers DICOM, JPG, PNG et vidéos.
- Lecture des coupes DICOM dans le navigateur, avec les fenêtres cerveau, os, poumon et abdomen.
- Envoi par morceaux, jusqu'à 1 Go et 2 000 fichiers : après une coupure d'Internet, l'envoi reprend où il s'était arrêté.
- Examens urgents en premier, avec une alerte.
- Remplacement : si le radiologue choisi est absent, un confrère peut prendre l'examen et le radiologue absent est prévenu.
- Délai moyen entre l'envoi et le compte rendu, calculé sur 30 jours.
- Installation sur téléphone ou ordinateur depuis le navigateur.

## Sécurité

- Deux rôles séparés : un technicien ne voit que ses examens.
- Blocage après 5 mots de passe faux, session fermée après 2 heures sans activité.
- Contrôle du contenu réel de chaque fichier, noms d'origine jamais enregistrés.
- Journal des accès aux examens.
- Aucun secret ni aucune donnée dans ce dépôt.

## Technologies

Python 3.12, Django 6, SQLite, pydicom, NumPy, Pillow, HTML, CSS et JavaScript.

## Installer

```bash
python -m venv venv
venv\Scripts\activate          # sous Linux ou Mac : source venv/bin/activate
pip install -r requirements.txt
```

Copiez `exemple.env.txt` sous le nom `.env` et mettez-y une clé, puis :

```bash
python manage.py migrate
python manage.py creer_demo --mot-de-passe demo
python manage.py runserver
```

Ouvrez http://127.0.0.1:8000 et connectez-vous avec `technicien1` ou `radiologue1`, mot de passe `demo`.

Pour lancer les 45 tests automatiques, écrivez d'abord `DEMO=False` dans `.env`, puis : `python manage.py test`

## Limites et suite

- Pas encore utilisée avec de vrais patients : il faut l'accord de l'hôpital et un hébergement adapté aux données de santé.
- La version en ligne gratuite est limitée à 150 Mo par envoi.
- Prochaine étape : un essai avec des techniciens et des radiologues, pour mesurer le délai gagné.

## Comment ce projet a été réalisé

L'idée, le besoin métier, les choix de fonctionnement, les essais et la mise en ligne sont de Mathieu, étudiant en master d'imagerie médicale, qui avait commencé l'application (premiers modèles et premières pages Django). La plus grande partie du code actuel a été écrite avec l'assistant IA Claude, à partir de ses demandes et de ses retours, et de ceux d'un technicien.
