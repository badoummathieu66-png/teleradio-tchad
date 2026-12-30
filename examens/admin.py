from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from .models import Patient, Examen, Image, CompteRendu
from .roles import is_radiologue, is_technicien

# Nom de l'espace d'administration : modifiez ces trois textes comme vous voulez.
admin.site.site_header = "Télé-Radio du Tchad"      # en haut de chaque page
admin.site.site_title = "Télé-Radio du Tchad"       # onglet du navigateur
admin.site.index_title = "Administration"             # titre de la page d'accueil


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    """Le nom du patient est caché à un administrateur qui n'est ni technicien ni radiologue."""

    def peut_voir_nom(self, request):
        return is_radiologue(request.user) or is_technicien(request.user)

    def get_fields(self, request, obj=None):
        nom = ['nom'] if self.peut_voir_nom(request) else []
        return nom + ['identifiant', 'age', 'sexe']

    def get_list_display(self, request):
        nom = ['nom'] if self.peut_voir_nom(request) else []
        return ['identifiant'] + nom + ['age', 'sexe']

    def get_search_fields(self, request):
        nom = ['nom'] if self.peut_voir_nom(request) else []
        return ['identifiant'] + nom


class ImageInline(admin.TabularInline):
    """Liste des fichiers d'un examen. Le technicien les envoie depuis le site."""
    model = Image
    extra = 0
    can_delete = False
    fields = ['ouvrir', 'date_upload']
    readonly_fields = fields

    @admin.display(description="Fichier")
    def ouvrir(self, obj):
        return format_html('<a href="{}">Ouvrir</a>', reverse('image_securisee', args=[obj.pk]))

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Examen)
class ExamenAdmin(admin.ModelAdmin):
    inlines = [ImageInline]
    list_display = ('patient', 'type_examen', 'urgent', 'statut', 'technicien', 'radiologue_compte')
    list_filter = ('statut', 'urgent', 'type_examen')
    search_fields = ('patient__identifiant', 'technicien')


@admin.register(Image)
class ImageAdmin(admin.ModelAdmin):
    list_display = ('examen', 'date_upload')


@admin.register(CompteRendu)
class CompteRenduAdmin(admin.ModelAdmin):
    """Lecture seule : seul le radiologue écrit un compte rendu, depuis le site."""
    list_display = ('examen', 'radiologue', 'date_envoi')
    search_fields = ('radiologue',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
