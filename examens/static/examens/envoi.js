// Envoi des fichiers par petits morceaux. Si la connexion se coupe, l'envoi
// continue tout seul là où il s'était arrêté, même pour un scanner de 1 Go.
document.querySelectorAll('form[data-envoi]').forEach(function (formulaire) {
  const MORCEAU = 4 * 1024 * 1024;   // octets par demande
  const FICHIERS_PAR_DEMANDE = 50;
  const EXTENSIONS = /\.(jpe?g|png|mp4|mov|webm|avi|dcm)$/i;

  const champ = formulaire.querySelector('input[type=file]');
  const resume = formulaire.querySelector('[data-resume]');
  const zone = formulaire.querySelector('[data-progression]');
  const barre = zone.querySelector('progress');
  const texte = zone.querySelector('span');
  const bouton = formulaire.querySelector('button[type=submit]');
  const alerte = formulaire.querySelector('[data-alerte]');
  const maxFichiers = Number(champ.dataset.maxFichiers);
  const maxTotal = Number(champ.dataset.maxTotalMo) * 1024 * 1024;
  const mo = octets => (octets / 1024 / 1024).toLocaleString('fr-FR', { maximumFractionDigits: 1 }) + ' Mo';
  let fichiers = [], total = 0, envoi = '', jeton = '';

  class Refus extends Error {}      // le serveur refuse : inutile de réessayer
  class Coupure extends Error {}    // connexion ou serveur en panne : on réessaie
  const pause = ms => new Promise(r => setTimeout(r, ms));

  function nouvelEnvoi() {
    const o = crypto.getRandomValues(new Uint8Array(16));
    o[6] = o[6] & 15 | 64; o[8] = o[8] & 63 | 128;
    envoi = [...o].map(n => n.toString(16).padStart(2, '0')).join('')
      .replace(/^(.{8})(.{4})(.{4})(.{4})/, '$1-$2-$3-$4-');
  }

  function prevenir(message) {
    alerte.textContent = message;
    alerte.hidden = !message;
    if (message) alerte.scrollIntoView({ block: 'center' });
  }

  function controler() {
    if (!fichiers.length) return 'Choisissez au moins un fichier.';
    if (fichiers.length > maxFichiers) return `Choisissez ${maxFichiers} fichiers au maximum par envoi.`;
    if (total > maxTotal) return `La sélection dépasse ${champ.dataset.maxTotalMo} Mo. Envoyez-la en plusieurs fois.`;
    const vide = fichiers.find(f => !f.size);
    return vide ? `${vide.name} est vide. Retirez-le de la sélection.` : '';
  }

  function choisir() {
    // Ordre naturel : IM-2 avant IM-10.
    fichiers = [...champ.files].sort((a, b) => a.name.localeCompare(b.name, 'fr', { numeric: true }));
    total = fichiers.reduce((somme, f) => somme + f.size, 0);
    resume.textContent = fichiers.length
      ? `${fichiers.length} fichier${fichiers.length > 1 ? 's' : ''}, ${mo(total)}` : '';
    nouvelEnvoi();
    prevenir(fichiers.length ? controler() : '');
  }
  champ.addEventListener('change', choisir);
  choisir();

  // Avant un long envoi, vérifie que les fichiers sans extension connue sont des DICOM.
  async function formatsInconnus() {
    const refuses = [];
    for (const f of fichiers) {
      if (EXTENSIONS.test(f.name)) continue;
      const debut = new TextDecoder('latin1').decode(await f.slice(128, 132).arrayBuffer());
      if (debut !== 'DICM') refuses.push(f.name);
    }
    if (!refuses.length) return '';
    return `Format non accepté : ${refuses.slice(0, 5).join(', ')}`
      + (refuses.length > 5 ? ` et ${refuses.length - 5} autres` : '') + '. Retirez ces fichiers de la sélection.';
  }

  function demander(methode, adresse, corps, progres) {
    return new Promise(function (reussi, rate) {
      const x = new XMLHttpRequest();
      x.open(methode, adresse);
      x.timeout = 280000;
      x.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
      if (jeton) x.setRequestHeader('X-CSRFToken', jeton);
      if (progres) x.upload.addEventListener('progress', p => progres(p.loaded / p.total));
      x.onerror = x.ontimeout = () => rate(new Coupure());
      x.onload = function () {
        const json = (x.getResponseHeader('Content-Type') || '').includes('json');
        if (x.status >= 500) return rate(new Coupure());
        if (json && x.status === 200) return reussi({ json: JSON.parse(x.responseText) });
        if (json) return rate(new Refus(JSON.parse(x.responseText).erreur));
        const page = new DOMParser().parseFromString(x.responseText, 'text/html');
        if (x.status === 200 && page.querySelector('form[data-envoi]')) return reussi({ page: page });
        if (x.status === 413) return rate(new Refus("L'hébergeur refuse cet envoi. Prévenez l'administrateur."));
        rate(new Refus("Votre session est terminée. Gardez cette page ouverte, reconnectez-vous dans un autre onglet, "
          + "puis revenez ici et cliquez de nouveau sur le bouton : l'envoi continuera où il s'est arrêté."));
      };
      x.send(corps);
    });
  }

  // Réessaie tant que la connexion est coupée, avec une attente de plus en plus longue.
  async function insister(action) {
    for (let essai = 0; ; essai++) {
      try {
        return await action(essai);
      } catch (erreur) {
        if (!(erreur instanceof Coupure)) throw erreur;
        texte.textContent = `Connexion coupée à ${Math.floor(barre.value)} %. `
          + "Laissez cette page ouverte : l'envoi reprendra tout seul.";
        await pause(Math.min(20000, 2000 * 2 ** essai));
      }
    }
  }

  const adresseEnvoi = () => formulaire.dataset.envoi.replace(/[0-9a-f]{8}-[0-9a-f-]{27}/, envoi);

  async function etatDuServeur() {
    const { json } = await demander('GET', adresseEnvoi());
    jeton = json.jeton;
    return fichiers.map((_, i) => json.recus[i] || 0);
  }

  function formulaireSansFichiers(controle) {
    const donnees = new FormData(formulaire);
    donnees.delete(champ.name);
    donnees.delete('csrfmiddlewaretoken');  // le jeton à jour est dans l'en-tête
    donnees.set('envoi', envoi);
    donnees.set('nombre', fichiers.length);
    donnees.set('octets', total);
    if (controle) donnees.set('controle', '1');
    return donnees;
  }

  function montrerErreurs(page) {
    // Le serveur a refusé un champ : on affiche ses messages sans vider le formulaire.
    formulaire.querySelectorAll('[data-erreurs]').forEach(function (place) {
      const nouvelle = page && page.querySelector(`[data-erreurs="${place.dataset.erreurs}"]`);
      place.replaceChildren(...(nouvelle ? nouvelle.childNodes : []));
    });
  }

  async function envoyerFichiers() {
    let recus = await insister(etatDuServeur);
    const depart = Date.now();
    const deja = recus.reduce((a, b) => a + b, 0);
    let fait = deja;

    function progres(enCours) {
      const octets = Math.min(total, fait + enCours);
      barre.value = octets / total * 100;
      let reste = '';
      const secondes = (Date.now() - depart) / 1000;
      if (secondes > 5 && octets > deja) {
        const minutes = Math.ceil((total - octets) / ((octets - deja) / secondes) / 60);
        reste = minutes > 1 ? `, encore ${minutes} minutes environ` : ', encore 1 minute environ';
      }
      texte.textContent = `Envoi : ${Math.floor(barre.value)} % (${mo(octets)} sur ${mo(total)})${reste}`;
    }
    progres(0);

    while (fait < total) {
      recus = await insister(async function (essai) {
        // Après une coupure, le serveur dit ce qu'il a vraiment reçu.
        if (essai) {
          recus = await etatDuServeur();
          fait = recus.reduce((a, b) => a + b, 0);
        }
        const corps = new FormData();
        let place = MORCEAU, nombre = 0;
        for (let i = 0; i < fichiers.length && place > 0 && nombre < FICHIERS_PAR_DEMANDE; i++) {
          if (recus[i] >= fichiers[i].size) continue;
          // Lu tout de suite : une clé USB retirée est signalée comme telle, et non comme une coupure.
          const bloc = new Blob([await fichiers[i].slice(recus[i], recus[i] + place).arrayBuffer()]);
          corps.append('numero', i);
          corps.append('nom', fichiers[i].name);
          corps.append('taille', fichiers[i].size);
          corps.append('debut', recus[i]);
          corps.append('bloc', bloc, 'bloc');
          place -= bloc.size;
          nombre++;
        }
        if (!nombre) return recus;
        const { json } = await demander('POST', adresseEnvoi(), corps, part => progres(part * (MORCEAU - place)));
        return fichiers.map((_, i) => json.recus[i] || 0);
      });
      fait = recus.reduce((a, b) => a + b, 0);
      progres(0);
    }
  }

  async function toutEnvoyer() {
    const cible = formulaire.action;
    await insister(etatDuServeur);
    // D'abord le formulaire seul : une erreur est signalée avant le long envoi.
    let reponse = await insister(() => demander('POST', cible, formulaireSansFichiers(true)));
    if (!reponse.page && !reponse.json.suite) {
      montrerErreurs(null);
      await envoyerFichiers();
      texte.textContent = 'Enregistrement…';
      reponse = await insister(() => demander('POST', cible, formulaireSansFichiers(false)));
    }
    if (reponse.page) {
      montrerErreurs(reponse.page);
      throw new Refus("L'envoi est refusé. Corrigez les champs signalés en rouge : vos fichiers sont toujours sélectionnés.");
    }
    window.onbeforeunload = null;
    location.assign(reponse.json.suite);
  }

  formulaire.addEventListener('submit', async function (e) {
    e.preventDefault();
    if (bouton.disabled) return;
    bouton.disabled = true;
    let veille = null;
    try {
      const probleme = controler() || await formatsInconnus();
      prevenir(probleme);
      if (probleme) { bouton.disabled = false; return; }
      barre.value = 0;
      texte.textContent = 'Préparation…';
      zone.hidden = false;
      champ.disabled = true;  // la sélection ne doit pas changer pendant l'envoi
      window.onbeforeunload = () => true;
      // Empêche un téléphone de se mettre en veille pendant l'envoi.
      veille = navigator.wakeLock ? await navigator.wakeLock.request('screen').catch(() => null) : null;
      await toutEnvoyer();
    } catch (erreur) {
      window.onbeforeunload = null;
      bouton.disabled = champ.disabled = false;
      zone.hidden = true;
      prevenir(erreur instanceof Refus ? erreur.message
        : "Un fichier ne peut plus être lu. Si les images sont sur une clé USB, vérifiez qu'elle est branchée, puis choisissez-les de nouveau.");
    } finally {
      if (veille) veille.release().catch(() => {});
    }
  });
});
