// Alertes du radiologue : toutes les 20 secondes, demande au serveur s'il y a
// du nouveau, met la liste à jour et joue un son pour un examen urgent.
(function () {
  const INTERVALLE = 20000;
  const corps = document.body;
  const bandeau = document.querySelector('[data-alerte-examen]');
  const texte = bandeau.querySelector('span');
  const boutonSon = document.querySelector('[data-son]');
  const compteur = document.querySelector('[data-compteur]');
  const titre = document.title;
  const cle = 'alertes.' + corps.dataset.utilisateur;
  let echecs = 0, actif = false, audio = null, finie = false;

  function lire(nom) { try { return localStorage.getItem(cle + nom); } catch (e) { return null; } }
  function ecrire(nom, valeur) { try { localStorage.setItem(cle + nom, valeur); } catch (e) { /* sans mémoire */ } }

  // --- Son ---
  function afficherSon() {
    const oui = lire('.son') !== 'non';
    boutonSon.setAttribute('aria-pressed', oui);
    boutonSon.textContent = oui ? 'Son activé' : 'Son coupé';
  }
  function preparerSon() {
    // Le navigateur n'autorise le son qu'après un premier clic dans la page.
    try {
      audio = audio || new AudioContext();
      if (audio.state === 'suspended') audio.resume();
    } catch (e) { audio = null; }
  }
  function sonner() {
    if (lire('.son') === 'non' || !audio) return;
    [0, 0.35, 0.7].forEach(function (retard) {
      const note = audio.createOscillator(), volume = audio.createGain();
      const debut = audio.currentTime + retard;
      note.frequency.value = 880;
      volume.gain.setValueAtTime(0.0001, debut);
      volume.gain.exponentialRampToValueAtTime(0.3, debut + 0.02);
      volume.gain.exponentialRampToValueAtTime(0.0001, debut + 0.25);
      note.connect(volume).connect(audio.destination);
      note.start(debut); note.stop(debut + 0.26);
    });
  }
  boutonSon.addEventListener('click', function () {
    ecrire('.son', lire('.son') === 'non' ? 'oui' : 'non');
    afficherSon();
    preparerSon();
    sonner();  // fait entendre le son quand on l'active
  });
  ['pointerdown', 'keydown'].forEach(nom => document.addEventListener(nom, function () {
    actif = true;
    preparerSon();
  }));

  // --- Bandeau ---
  function annoncer(message, urgent) {
    texte.textContent = message;
    bandeau.classList.toggle('urgent', urgent);
    bandeau.hidden = false;
    document.title = (urgent ? 'URGENT : ' : 'Nouveau : ') + titre;
  }
  bandeau.querySelector('button').addEventListener('click', function () {
    bandeau.hidden = true;
    document.title = titre;
  });

  // --- Mise à jour ---
  function demander(adresse) {
    // « Arrière-plan » : cette demande automatique ne prolonge pas la session.
    const entetes = actif ? {} : { 'X-Arriere-Plan': '1' };
    return fetch(adresse, { headers: entetes, cache: 'no-store' }).then(function (r) {
      if (r.redirected || r.status === 403) { finie = true; throw new Error('session terminée'); }
      if (!r.ok) throw new Error('réponse ' + r.status);
      return r;
    });
  }

  function actualiserListes() {
    const zones = document.querySelectorAll('[data-actualiser]');
    if (!zones.length) return Promise.resolve();
    return demander(location.href).then(r => r.text()).then(function (html) {
      const page = new DOMParser().parseFromString(html, 'text/html');
      zones.forEach(function (zone) {
        const neuve = page.querySelector(`[data-actualiser="${zone.dataset.actualiser}"]`);
        if (!neuve || neuve.innerHTML === zone.innerHTML) return;
        const lien = zone.contains(document.activeElement) && document.activeElement.getAttribute('href');
        zone.replaceChildren(...neuve.childNodes);
        const meme = lien && zone.querySelector(`a[href="${lien}"]`);
        if (meme) meme.focus();
      });
    });
  }

  function verifier() {
    demander(corps.dataset.alertes).then(r => r.json()).then(function (etat) {
      if (echecs >= 2) { bandeau.hidden = true; document.title = titre; }
      echecs = 0;
      actif = false;
      compteur.textContent = etat.attente.length;
      compteur.hidden = !etat.attente.length;
      compteur.classList.toggle('urgent', etat.urgents.length > 0);

      // Compare avec la liste de la dernière fois : un ancien examen peut aussi
      // arriver chez ce radiologue si le technicien change le destinataire.
      const memoire = lire('.vus');
      const vus = new Set((memoire || '').split(',').map(Number));
      const nouveau = i => memoire !== null && !vus.has(i);
      ecrire('.vus', etat.attente.join(','));
      if (etat.urgents.some(nouveau)) {
        annoncer('Un nouvel examen urgent attend une interprétation.', true);
        sonner();
      } else if (etat.attente.some(nouveau)) {
        annoncer('Un nouvel examen attend une interprétation.', false);
      }
      return actualiserListes();
    }).catch(function () {
      echecs += 1;
      if (finie) {
        annoncer("Votre session est terminée : vous ne recevez plus d'alertes. Copiez votre texte si vous étiez en train d'écrire, puis actualisez la page.", true);
      } else if (echecs >= 2) {
        annoncer("Connexion perdue : la liste n'est plus à jour et les alertes sont arrêtées. Nouvel essai automatique.", true);
      }
    }).finally(function () {
      if (!finie) setTimeout(verifier, INTERVALLE);
    });
  }

  afficherSon();
  verifier();
})();
