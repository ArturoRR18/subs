// Tema Jellyfin: cambia textos de botones que la traduccion de Jellyfin deja confusos.
// Se sube con `py tema_jellyfin.py --js` al plugin JavaScript Injector.
// Jellyfin vuelve a poner el texto original cada vez que dibuja una ficha, asi que se
// reaplica cuando cambia la pagina o el atributo.
(function () {
  'use strict';
  if (window.__tjTextos) return;
  window.__tjTextos = true;

  // selector -> texto del tooltip (title / aria-label)
  var TEXTOS = {
    '.itemDetailPage .btnReplay': 'Volver a empezar'
  };

  function aplicar() {
    Object.keys(TEXTOS).forEach(function (sel) {
      document.querySelectorAll(sel).forEach(function (b) {
        if (b.title !== TEXTOS[sel]) b.title = TEXTOS[sel];
        if (b.getAttribute('aria-label') !== TEXTOS[sel]) b.setAttribute('aria-label', TEXTOS[sel]);
      });
    });
  }

  var pendiente = false;
  new MutationObserver(function () {
    if (pendiente) return;
    pendiente = true;
    requestAnimationFrame(function () { pendiente = false; aplicar(); });
  }).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['title', 'class'] });
  aplicar();
})();
