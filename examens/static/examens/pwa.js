// Installation de l'application sur le téléphone ou l'ordinateur.
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(() => {});  // sans lui, le site marche quand même
}

(function () {
  const boutons = document.querySelectorAll('[data-installer]');
  let invitation = null;
  const montrer = oui => boutons.forEach(b => { b.hidden = !oui; });

  // Le navigateur prévient quand l'installation est possible.
  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    invitation = e;
    montrer(true);
  });
  window.addEventListener('appinstalled', () => montrer(false));
  boutons.forEach(b => b.addEventListener('click', function () {
    if (!invitation) return;
    invitation.prompt();
    invitation = null;
    montrer(false);
  }));
})();
