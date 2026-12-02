// Tema Jellyfin: capsula "Inicio | Favoritos" en la barra superior (estilo Abyss).
// Se sube con `py tema_jellyfin.py --js` al plugin JavaScript Injector.
// Jellyfin 12 quito las pestanas Inicio/Favoritos de bajo la barra (la barra vieja
// .headerTabs queda oculta) y paso "Favoritos" a la barra nueva (MUI), que la opcion
// cabecera-minima de Nebula oculta. Este script pone su propia capsula junto al logo,
// con la activa en pildora blanca. Trae sus propios estilos.
(function () {
  'use strict';
  if (window.__tjHeaderTabs) return;
  window.__tjHeaderTabs = true;

  var CSS = [
    '.tjCapsula { display: inline-flex; align-items: center; margin-left: 14px; padding: 5px 2.5px;',
    '  border-radius: 50px; background-color: rgba(42,42,42,.9); border: 1px solid rgba(87,87,87,.18);',
    '  box-shadow: 0 4px 30px rgba(0,0,0,.1); backdrop-filter: blur(15px); -webkit-backdrop-filter: blur(15px); }',
    '.tjCapsula a { display: inline-block !important; cursor: pointer; padding: .45em 1.4em; margin: 0 2.5px; border-radius: 50px; color: rgba(255,255,255,.85);',
    '  text-decoration: none; font-size: .9rem; font-weight: 600; white-space: nowrap;',
    '  transition: background .37s cubic-bezier(.16,1,.3,1), color .37s cubic-bezier(.16,1,.3,1); }',
    '.tjCapsula a:not(.tjActiva):hover { background: rgba(255,255,255,.08) !important; color: #fff !important; }',
    '.tjCapsula a.tjActiva, .tjCapsula a.tjActiva:hover { background: rgb(245,245,247) !important; color: #121212 !important; }'
  ].join('\n');
  var st = document.createElement('style');
  st.id = 'tjHeaderTabsCss';
  st.textContent = CSS;
  document.head.appendChild(st);

  var TABS = [['Inicio', '#/home'], ['Favoritos', '#/home?tab=1']];

  function marcar(cap) {
    var h = location.hash;
    var fav = /^#\/home\?(.*&)?tab=1(&|$)/.test(h);
    var ini = !fav && /^#\/(home)?(\?|$)/.test(h);
    cap.children[0].classList.toggle('tjActiva', ini);
    cap.children[1].classList.toggle('tjActiva', fav);
  }

  function poner() {
    var logo = document.querySelector('header.MuiAppBar-root a[href="#/"]');
    if (!logo) return;
    var cap = document.querySelector('.tjCapsula');
    if (!cap) {
      cap = document.createElement('nav');
      cap.className = 'tjCapsula';
      TABS.forEach(function (t) {
        var a = document.createElement('a');
        a.textContent = t[0];
        // Sin href: cabecera-minima de Nebula oculta todo [href^="#/home?tab=1"] de la barra.
        a.setAttribute('role', 'link');
        a.tabIndex = 0;
        a.addEventListener('click', function () { location.hash = t[1]; });
        a.addEventListener('keydown', function (e) { if (e.key === 'Enter') location.hash = t[1]; });
        cap.appendChild(a);
      });
    }
    if (cap.previousSibling !== logo) logo.after(cap);
    marcar(cap);
  }

  window.addEventListener('hashchange', poner);
  new MutationObserver(function () {
    var cap = document.querySelector('.tjCapsula');
    var logo = document.querySelector('header.MuiAppBar-root a[href="#/"]');
    if (logo && (!cap || cap.previousSibling !== logo)) poner();
  }).observe(document.body, { childList: true, subtree: true });
  poner();
})();
