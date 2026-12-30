"""Lecture des fichiers DICOM avec pydicom : en-tête et image affichable."""
import io

# Fenêtres habituelles du scanner : (centre, largeur) en unités Hounsfield
FENETRES = {
    'cerveau': ("Cerveau", 40, 80),
    'os': ("Os", 500, 2000),
    'poumon': ("Poumon", -600, 1500),
    'abdomen': ("Abdomen", 40, 400),
}
PIXELS_MAX = 60_000_000
VUES_MAX = 2000


class ImageIllisible(Exception):
    pass


def lire_entete(fichier):
    """Renvoie les informations utiles, ou None si l'en-tête est illisible."""
    from pydicom import dcmread

    try:
        fichier.seek(0)
        ds = dcmread(fichier, stop_before_pixels=True)
        nom = str(ds.get('PatientName', '') or '').replace('^', ' ').strip()
        return {
            'nom': nom,
            'patient': str(ds.get('PatientID', '') or '').strip() or nom,
            'ordre': (int(ds.get('SeriesNumber') or 0), int(ds.get('InstanceNumber') or 0)),
            # 0 : ce fichier ne contient pas d'image (un rapport, par exemple)
            'nb_vues': min(int(ds.get('NumberOfFrames') or 1), VUES_MAX)
            if ds.get('Rows') and ds.get('Columns') else 0,
        }
    except Exception:  # un fichier abîmé peut provoquer n'importe quelle erreur
        return None
    finally:
        fichier.seek(0)


def image_png(fichier, vue=1, fenetre=''):
    """Convertit une vue en PNG 8 bits, sans modifier le fichier d'origine."""
    try:
        return _convertir(fichier, vue, fenetre)
    except Exception as erreur:
        raise ImageIllisible(str(erreur)) from erreur


def _convertir(fichier, vue, fenetre):
    import numpy as np
    from PIL import Image
    from pydicom import dcmread
    from pydicom.pixels import apply_color_lut, apply_modality_lut, apply_voi_lut, pixel_array

    # Sans les pixels : un fichier peut contenir des centaines de coupes.
    ds = dcmread(fichier, stop_before_pixels=True)
    if ds.Rows * ds.Columns > PIXELS_MAX:
        raise ValueError("image trop grande")
    fichier.seek(0)
    pixels = pixel_array(fichier, index=vue - 1)  # cette vue seulement, couleurs converties en RVB

    if ds.PhotometricInterpretation == 'PALETTE COLOR':
        pixels = apply_color_lut(pixels, ds)
    if pixels.ndim == 3:
        if pixels.dtype != np.uint8:
            pixels = pixels / max(1, np.iinfo(pixels.dtype).max) * 255
        gris = pixels
    else:
        pixels = apply_modality_lut(pixels, ds).astype('float64')
        scanner = ds.get('Modality') == 'CT' and 'RescaleSlope' in ds
        if fenetre and scanner:
            _, centre, largeur = FENETRES[fenetre]
            bas, haut = centre - largeur / 2, centre + largeur / 2
        elif ds.get('VOILUTSequence'):
            pixels = apply_voi_lut(pixels.astype('int64'), ds).astype('float64')
            bas, haut = 0, 2 ** int(ds.VOILUTSequence[0].LUTDescriptor[2]) - 1
        elif ds.get('WindowCenter') is not None and ds.get('WindowWidth') is not None:
            premier = lambda v: float(v if isinstance(v, (int, float, str)) else v[0])
            centre, largeur = premier(ds.WindowCenter), max(1.0, premier(ds.WindowWidth))
            bas, haut = centre - largeur / 2, centre + largeur / 2
        else:
            bas, haut = pixels.min(), pixels.max()
        gris = (pixels - bas) / max(haut - bas, 1e-6) * 255
        if ds.PhotometricInterpretation == 'MONOCHROME1':
            gris = 255 - gris  # dans ce format, le blanc est noté 0

    sortie = io.BytesIO()
    Image.fromarray(np.clip(gris, 0, 255).astype('uint8')).save(sortie, 'PNG', compress_level=4)
    return sortie.getvalue()
