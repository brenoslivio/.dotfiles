/* Album links are created by the administrator, never with the guest's credentials. */
(() => {
    'use strict';
    if (window.albumSharingLoaded) return;
    window.albumSharingLoaded = true;
    const { api, element: el, dialog, every } = window.MediaPicker;
    const endpoint = 'album-shares';
    const expires = seconds => new Date(seconds * 1000).toLocaleString();
    const button = (text, action) => {
        const b = el('button', text);
        b.type = 'button';
        b.onclick = action;
        return b;
    };
    const style = el('style');
    style.textContent = `
      .mr-dialog.album-links {width:min(540px,94vw)}
      .album-links input:not([type=checkbox]),.album-links select {box-sizing:border-box;width:100%;padding:10px 12px;border-radius:7px;color:inherit;background:#242d3a;border:1px solid #586478;font:inherit;margin:6px 0 14px}
      .album-links label {display:block;margin:10px 0}
      .album-links input[type=checkbox] {margin-right:9px;accent-color:#51c7ed}
      .album-links .grant {border-top:1px solid #445063;padding:12px 0;overflow-wrap:anywhere}
      .album-links .grant p {font-size:.9em;margin:4px 0 10px}
      .album-links [role=status] {color:#9adfff}
      .album-share-action {color:inherit;cursor:pointer;display:inline-flex;align-items:center;gap:.4em;white-space:nowrap;border:0;border-radius:20px;background:#ffffff1c;padding:.68em 1em;margin:.4em;font:inherit}
      .album-share-action:hover,.album-share-action:focus-visible {background:#20769a}
    `;
    document.head.append(style);
    let currentDialog;
    function open(item) {
        currentDialog?.finish();
        const view = dialog(item ? 'Share album' : 'Album links', () => { currentDialog = null; });
        currentDialog = view;
        const { panel } = view;
        panel.classList.add('album-links');
        const status = el('p');
        status.setAttribute('role', 'status');
        const list = el('div');
        const result = el('div');
        const showLinks = async () => {
            try {
                const { links } = await api(endpoint);
                list.replaceChildren(el('h3', 'Active album links'));
                if (!links.length) list.append(el('p', 'No active links.'));
                for (const link of links) {
                    const row = el('div', undefined, 'grant');
                    const rights = [link.stream && 'Play', link.download && 'Download', link.locked && 'Password'].filter(Boolean);
                    const revoke = button('Revoke', async () => {
                        revoke.disabled = true;
                        try {
                            await api(endpoint + '/' + link.id + '/revoke', {});
                            if (result.dataset.id === link.id) result.replaceChildren();
                            status.textContent = 'Link revoked.';
                            await showLinks();
                        } catch (err) { status.textContent = err.message; revoke.disabled = false; }
                    });
                    row.append(el('strong', link.name), el('p', rights.join(' · ') + ' · Expires ' + expires(link.expires)), revoke);
                    list.append(row);
                }
            } catch (err) { status.textContent = err.message; }
        };
        if (item) {
            const form = el('form');
            const hours = el('select');
            for (const [n, label] of [[1,'1 hour'],[24,'24 hours'],[72,'3 days'],[168,'7 days']])
                hours.add(new Option(label, n, false, n === 24));
            const duration = el('label', 'Link expires in');
            duration.append(hours);
            const check = text => {
                const box = el('input'), label = el('label', text);
                box.type = 'checkbox'; box.checked = true;
                label.prepend(box); form.append(label);
                return box;
            };
            form.append(el('strong', item.Name), el('p', 'Anyone with the link can access this album until it expires. Share only music you have permission to distribute.'), duration);
            const stream = check('Allow playback'), download = check('Allow track and ZIP downloads');
            const password = el('input'), label = el('label', 'Password (optional)');
            password.type = 'password'; password.minLength = 8; password.maxLength = 128;
            password.autocomplete = 'new-password'; password.placeholder = 'At least 8 characters';
            label.append(password);
            const generate = el('button', 'Generate link');
            generate.type = 'submit';
            form.append(label, generate);
            form.onsubmit = async event => {
                event.preventDefault();
                if (!stream.checked && !download.checked) { status.textContent = 'Choose at least one permission.'; return; }
                generate.disabled = true;
                try {
                    const grant = await api(endpoint, { album: item.Id, hours: Number(hours.value),
                        stream: stream.checked, download: download.checked, password: password.value });
                    password.value = '';
                    form.hidden = true;
                    const field = el('input');
                    field.readOnly = true; field.setAttribute('aria-label','Share link');
                    field.value = new URL(grant.link, location.origin).href;
                    const copy = button('Copy link', async () => {
                        try { await navigator.clipboard.writeText(field.value); status.textContent = 'Link copied.'; }
                        catch { field.select(); status.textContent = 'Copy the selected link.'; }
                    });
                    result.dataset.id = grant.id;
                    result.replaceChildren(el('strong', item.Name), el('p', 'Copy this link before closing. It expires ' + expires(grant.expires) + '.'), field, copy);
                    status.textContent = '';
                    field.select();
                    await showLinks();
                } catch (err) { status.textContent = err.message; generate.disabled = false; }
            };
            panel.append(form);
        }
        panel.append(result, status, list);
        showLinks();
    }

    const manage = button('Album links', () => open());
    manage.className = 'mr-launcher';
    const share = button('Share album', () => open(album));
    share.className = 'album-share-action';
    share.prepend(el('span', 'share', 'material-icons'));
    share.firstChild.setAttribute('aria-hidden','true');
    let account, admin = false, album, route, retry = 0;
    const user = () => window.ApiClient?.getCurrentUserId?.();
    async function refresh() {
        const uid = user();
        if (uid !== account) {
            account = uid; admin = false; album = route = null; retry = 0;
            currentDialog?.finish(); share.remove(); manage.remove();
        }
        if (!uid) return;
        if (!admin && Date.now() >= retry) {
            retry = Date.now() + 30000;
            const me = await ApiClient.getCurrentUser();
            if (uid !== user()) return;
            admin = !!me?.Policy?.IsAdministrator;
        }
        if (!admin) return;
        if (!manage.isConnected) document.getElementById('media-controls-menu')?.append(manage);
        const [page, query] = (location.hash.replace(/^#!?/, '') || location.pathname.replace(/^.*\/web\/?/, '/')).split('?');
        const id = /^\/?details(?:\.html)?\/?$/.test(page) && new URLSearchParams(query || location.search).get('id');
        if (route !== id) {
            route = id; album = null; share.remove();
            if (id) {
                try {
                    const item = await ApiClient.getItem(uid, id);
                    if (uid === user() && route === id && item?.Type === 'MusicAlbum') album = item;
                } catch { if (route === id) route = null; }
            }
        }
        if (!album) return;
        const bar = [...document.querySelectorAll('.mainDetailButtons')].find(n => n.getClientRects().length && !n.closest('.hide,[hidden]'));
        if (bar && share.parentElement !== bar) bar.append(share);
    }
    every(refresh, 1000);
    for (const name of ['viewshow', 'je:user-changed']) document.addEventListener(name, () => refresh().catch(() => {}));
    window.addEventListener('hashchange', () => refresh().catch(() => {}));
    refresh().catch(() => {});
})();
