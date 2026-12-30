// Visionneuse : zoom, déplacement, luminosité, contraste et négatif.
// Les réglages changent seulement l'affichage, jamais le fichier d'origine.
document.querySelectorAll('[data-visionneuse]').forEach(function (boite) {
  const scene = boite.querySelector('.scene');
  const image = scene.querySelector('img');
  const niveau = boite.querySelector('output');
  const luminosite = boite.querySelector('[name=luminosite]');
  const contraste = boite.querySelector('[name=contraste]');
  const negatif = boite.querySelector('[data-action=negatif]');
  const doigts = new Map();
  let zoom = 1, x = 0, y = 0;

  // --- Série d'images ---
  const vues = [...boite.querySelectorAll('data')];
  const erreurImage = boite.querySelector('.erreur-image');
  let fenetre = '';
  const adresse = i => vues[i].value + (fenetre && 'dicom' in vues[i].dataset ? '&fenetre=' + fenetre : '');
  const curseur = boite.querySelector('[name=coupe]');
  const numero = boite.querySelector('[data-numero]');
  const chargees = new Map();  // images déjà reçues, gardées pour cette page seulement
  let coupe = 0;

  function charger(i) {
    const cle = adresse(i);
    if (!chargees.has(cle)) {
      chargees.set(cle, fetch(cle).then(function (r) {
        if (r.status === 422) throw new Error('illisible');
        if (!r.ok || r.redirected) throw new Error('image non reçue');
        return r.blob();
      }).then(b => URL.createObjectURL(b)).catch(function (erreur) {
        chargees.delete(cle);  // permet de réessayer
        throw erreur;
      }));
    }
    return chargees.get(cle);
  }

  function ecrireNumero(suite) {
    if (numero) numero.textContent = `${coupe + 1} sur ${vues.length}${suite}`;
  }

  function montrer(i) {
    coupe = Math.max(0, Math.min(vues.length - 1, i));
    const voulue = adresse(coupe);
    if (curseur) curseur.value = coupe + 1;
    erreurImage.hidden = true;
    // Tant que la nouvelle image n'est pas là, on cache l'ancienne pour éviter toute confusion.
    const attente = setTimeout(function () { image.style.visibility = 'hidden'; }, 80);
    ecrireNumero('');
    charger(coupe).then(function (locale) {
      clearTimeout(attente);
      if (voulue !== adresse(coupe)) return;
      image.src = locale;
      image.style.visibility = '';
      // Prépare les images voisines.
      [coupe + 1, coupe + 2, coupe - 1].forEach(n => vues[n] && charger(n).catch(() => {}));
    }, function (erreur) {
      clearTimeout(attente);
      if (voulue !== adresse(coupe)) return;
      image.style.visibility = 'hidden';
      if (erreur.message === 'illisible') erreurImage.hidden = false;
      else ecrireNumero(' : image non reçue, réessayez');
    });
  }

  boite.querySelectorAll('[data-fenetre]').forEach(function (bouton, _, tous) {
    bouton.addEventListener('click', function () {
      fenetre = bouton.dataset.fenetre;
      tous.forEach(b => b.setAttribute('aria-pressed', b === bouton));
      montrer(coupe);
    });
  });

  // --- Image jointe au compte rendu ---
  const champImage = document.getElementById('id_image_cle');
  const jointe = document.querySelector('[data-image-jointe]');

  function joindre(i) {
    const donnee = vues[i];
    const apercu = jointe.querySelector('img');
    const aucune = !donnee;
    champImage.value = aucune ? '' : donnee.dataset.id;
    document.getElementById('id_image_vue').value = aucune ? 1 : donnee.dataset.vue;
    document.getElementById('id_image_fenetre').value = aucune ? '' : fenetre;
    apercu.hidden = jointe.querySelector('button').hidden = aucune;
    if (aucune) apercu.removeAttribute('src'); else apercu.src = adresse(i);
    jointe.querySelector('span').textContent = aucune ? 'Aucune image jointe.'
      : `Image ${i + 1} jointe au compte rendu.`;
  }
  if (champImage && jointe) {
    jointe.querySelector('button').addEventListener('click', () => joindre(-1));
    // Retrouve le choix si le formulaire revient avec une erreur.
    const vueChoisie = document.getElementById('id_image_vue').value;
    const deja = vues.findIndex(d => d.dataset.id === champImage.value && d.dataset.vue === vueChoisie);
    if (deja >= 0) {
      const choisie = boite.querySelector(`[data-fenetre="${document.getElementById('id_image_fenetre').value}"]`);
      if (choisie) choisie.click();
      joindre(deja);
    }
  }

  function afficher() {
    // L'image ne peut pas sortir complètement de la scène.
    const maxX = scene.clientWidth * (zoom - 1) / 2;
    const maxY = scene.clientHeight * (zoom - 1) / 2;
    x = Math.max(-maxX, Math.min(maxX, x));
    y = Math.max(-maxY, Math.min(maxY, y));
    image.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
    image.style.filter = `brightness(${luminosite.value}%) contrast(${contraste.value}%)`
      + (negatif.getAttribute('aria-pressed') === 'true' ? ' invert(1)' : '');
    niveau.textContent = Math.round(zoom * 100) + ' %';
    scene.classList.toggle('zoome', zoom > 1);
  }

  // Zoome en gardant fixe le point visé (souris ou milieu des doigts).
  function zoomer(facteur, clientX, clientY) {
    const cadre = scene.getBoundingClientRect();
    const px = clientX === undefined ? 0 : clientX - cadre.left - cadre.width / 2;
    const py = clientY === undefined ? 0 : clientY - cadre.top - cadre.height / 2;
    const nouveau = Math.max(1, Math.min(10, zoom * facteur));
    x = px - (px - x) * nouveau / zoom;
    y = py - (py - y) * nouveau / zoom;
    zoom = nouveau;
    afficher();
  }

  function reinitialiser() {
    zoom = 1; x = 0; y = 0;
    luminosite.value = 100; contraste.value = 100;
    negatif.setAttribute('aria-pressed', 'false');
    afficher();
  }

  const actions = {
    joindre: () => joindre(coupe),
    precedente: () => montrer(coupe - 1),
    suivante: () => montrer(coupe + 1),
    plus: () => zoomer(1.4),
    moins: () => zoomer(1 / 1.4),
    reinitialiser: reinitialiser,
    negatif: () => {
      negatif.setAttribute('aria-pressed', negatif.getAttribute('aria-pressed') !== 'true');
      afficher();
    },
    plein_ecran: () => document.fullscreenElement ? document.exitFullscreen() : boite.requestFullscreen(),
  };
  boite.querySelectorAll('[data-action]').forEach(function (bouton) {
    if (bouton.dataset.action === 'plein_ecran' && !boite.requestFullscreen) { bouton.hidden = true; }
    bouton.addEventListener('click', actions[bouton.dataset.action]);
  });
  luminosite.addEventListener('input', afficher);
  contraste.addEventListener('input', afficher);

  scene.addEventListener('wheel', function (e) {
    e.preventDefault();
    if (curseur && !e.ctrlKey) {
      montrer(coupe + (e.deltaY > 0 ? 1 : -1));
      return;
    }
    zoomer(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX, e.clientY);
  }, { passive: false });
  scene.addEventListener('dblclick', e => zoom > 1 ? (zoom = 1, afficher()) : zoomer(2.5, e.clientX, e.clientY));

  const ecart = p => Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y);
  scene.addEventListener('pointerdown', function (e) {
    doigts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    scene.setPointerCapture(e.pointerId);
    if (zoom > 1) scene.classList.add('glisse');
  });
  scene.addEventListener('pointermove', function (e) {
    const avant = doigts.get(e.pointerId);
    if (!avant) return;
    const ancien = [...doigts.values()];
    const ici = { x: e.clientX, y: e.clientY };
    doigts.set(e.pointerId, ici);
    const points = [...doigts.values()];
    if (points.length === 2) {
      zoomer(ecart(points) / Math.max(1, ecart(ancien)), (points[0].x + points[1].x) / 2, (points[0].y + points[1].y) / 2);
    } else if (zoom > 1) {
      x += ici.x - avant.x; y += ici.y - avant.y;
      afficher();
    }
  });
  ['pointerup', 'pointercancel'].forEach(nom => scene.addEventListener(nom, function (e) {
    doigts.delete(e.pointerId);
    scene.classList.remove('glisse');
  }));

  scene.addEventListener('keydown', function (e) {
    const pas = { ArrowLeft: [40, 0], ArrowRight: [-40, 0], ArrowUp: [0, 40], ArrowDown: [0, -40] }[e.key];
    if (e.key === '+') zoomer(1.4);
    else if (e.key === '-') zoomer(1 / 1.4);
    else if (e.key === '0') reinitialiser();
    else if (curseur && e.key === 'PageDown') montrer(coupe + 1);
    else if (curseur && e.key === 'PageUp') montrer(coupe - 1);
    else if (pas && zoom > 1) { x += pas[0]; y += pas[1]; afficher(); }
    else return;
    e.preventDefault();
  });
  window.addEventListener('resize', afficher);
  // Le navigateur peut avoir gardé d'anciens réglages après un rechargement.
  reinitialiser();
  if (curseur) {
    curseur.addEventListener('input', () => montrer(Number(curseur.value) - 1));
  }
  montrer(0);
});
