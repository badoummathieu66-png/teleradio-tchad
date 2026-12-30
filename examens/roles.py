"""Rôles des utilisateurs, d'après leurs groupes."""
from django.contrib.auth import get_user_model

GROUPE_RADIOLOGUES = 'Radiologues'
GROUPE_TECHNICIENS = 'Techniciens'


def radiologues():
    """Les comptes actifs des radiologues, par ordre alphabétique."""
    return get_user_model().objects.filter(
        is_active=True, groups__name=GROUPE_RADIOLOGUES).order_by('last_name', 'first_name', 'username')


def is_radiologue(user):
    return user.groups.filter(name=GROUPE_RADIOLOGUES).exists()


def is_technicien(user):
    return user.groups.filter(name=GROUPE_TECHNICIENS).exists()
