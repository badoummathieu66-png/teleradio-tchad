from django.urls import path
from django.contrib.auth import views as auth_views
from . import pwa, views

urlpatterns = [
    path('manifest.webmanifest', pwa.manifeste, name='manifeste'),
    path('sw.js', pwa.service_worker, name='service_worker'),
    path('hors-ligne/', pwa.hors_ligne, name='hors_ligne'),
    path('login/', auth_views.LoginView.as_view(template_name='examens/login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(next_page='login'), name='logout'),
    path('', views.accueil, name='accueil'),
    path('alertes/', views.alertes, name='alertes'),
    path('mon-compte/', views.mon_compte, name='mon_compte'),
    path('nouvel-examen/', views.ajouter_examen, name='ajouter_examen'),
    path('envoi/<uuid:envoi>/', views.envoi_fichiers, name='envoi_fichiers'),
    path('mes-examens/', views.mes_examens, name='mes_examens'),
    path('examens/', views.liste_examens, name='liste_examens'),
    path('examens/remplacements-lus/', views.remplacements_lus, name='remplacements_lus'),
    path('examens/<int:examen_id>/', views.detail_examen, name='detail_examen'),
    path('examens/<int:examen_id>/prendre-en-charge/', views.prendre_en_charge, name='prendre_en_charge'),
    path('examens/<int:examen_id>/remettre-en-attente/', views.remettre_en_attente, name='remettre_en_attente'),
    path('examens/<int:examen_id>/choisir-radiologue/', views.choisir_radiologue, name='choisir_radiologue'),
    path('examens/<int:examen_id>/ajouter-images/', views.ajouter_images, name='ajouter_images'),
    path('examens/<int:examen_id>/compte-rendu/', views.compte_rendu, name='compte_rendu'),
    path('examens/<int:examen_id>/dicom.zip', views.dicom_zip, name='dicom_zip'),
    path('image/<int:image_id>/apercu/', views.apercu_dicom, name='apercu_dicom'),
    path('image/<int:image_id>/', views.image_securisee, name='image_securisee'),
    path('examens/<int:examen_id>/liberer-espace/', views.supprimer_fichiers_examen, name='supprimer_fichiers_examen'),
]