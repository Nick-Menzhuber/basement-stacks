/* Screensaver controls for any admin page: "On the TV" and "Staff pick".

   Drop a placeholder anywhere, even in HTML rendered later:
       <span class="tvc" data-kind="book" data-id="12"></span>
   Add data-compact for a tight row, data-picks="no" where picks don't apply
   (artists). Changes save straight away, separate from the page's Save button. */
(function () {
    var flags = {}, pickers = [], loaded = false;

    var css = document.createElement('style');
    css.textContent =
        '.tvc { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 0.5rem 0.9rem; font-size: 0.85rem; color: #bbb; }' +
        '.tvc label { display: inline-flex !important; flex-direction: row !important; align-items: center; gap: 0.35rem; cursor: pointer; margin: 0; color: #bbb; font-size: 0.85rem; }' +
        '.tvc input[type=checkbox] { width: 17px; height: 17px; accent-color: #4a7c59; margin: 0; }' +
        '.tvc select { width: auto !important; padding: 0.25rem 0.4rem !important; font-size: 0.85rem !important; background: #222; color: #ddd; border: 1px solid #444; border-radius: 4px; }' +
        '.tvc select.picked { border-color: #b8913a; color: #f0c766; }' +
        '.tvc .tvc-msg { color: #7a9; font-size: 0.78rem; min-width: 3em; }' +
        '.tvc .tvc-msg.err { color: #e08a7a; }' +
        '.tvc a { color: #888; font-size: 0.8rem; }' +
        '.tvc.off .tvc-on span { color: #888; text-decoration: line-through; }' +
        '.tvc[data-compact] { gap: 0.4rem; }';
    document.head.appendChild(css);

    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
        });
    }

    function state(el) {
        return flags[el.dataset.kind + ':' + el.dataset.id] || { on: true, pick: null };
    }

    function fill(el) {
        if (!loaded || !el.dataset.id || el.dataset.filled === el.dataset.id) return;
        el.dataset.filled = el.dataset.id;
        var s = state(el), compact = el.hasAttribute('data-compact');
        var html = '<label class="tvc-on" title="Shows up on the bar TV screensaver"><input type="checkbox"' + (s.on ? ' checked' : '') + '>' +
            '<span>' + (compact ? 'TV' : 'On the TV screensaver') + '</span></label>';
        if (el.dataset.picks !== 'no') {
            if (pickers.length) {
                var names = pickers.slice();
                if (s.pick && names.indexOf(s.pick) === -1) names.push(s.pick);
                html += '<select class="tvc-pick' + (s.pick ? ' picked' : '') + '" aria-label="Staff pick">' +
                    '<option value="">' + (compact ? '☆' : '☆ Not a staff pick') + '</option>' +
                    names.map(function (n) {
                        return '<option value="' + esc(n) + '"' + (n === s.pick ? ' selected' : '') + '>★ ' + esc(n) + (compact ? '' : '’s pick') + '</option>';
                    }).join('') + '</select>';
            } else if (!compact) {
                html += '<a href="/admin/screensaver">Set up staff picks →</a>';
            }
        }
        html += '<span class="tvc-msg" aria-live="polite"></span>';
        el.innerHTML = html;
        el.classList.toggle('off', !s.on);
    }

    function fillAll(root) {
        Array.prototype.forEach.call((root || document).querySelectorAll('.tvc'), fill);
    }

    function save(el, body) {
        var msg = el.querySelector('.tvc-msg');
        msg.className = 'tvc-msg';
        msg.textContent = '…';
        body.kind = el.dataset.kind;
        body.id = +el.dataset.id;
        return fetch('/admin/api/screensaver/item', {
            method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
        }).then(function (r) {
            if (r.redirected) { location.href = '/admin/login?next=' + encodeURIComponent(location.pathname); throw new Error('login'); }
            return r.json().then(function (b) { if (!r.ok) throw new Error(b.error || 'Not saved'); return b; });
        }).then(function (result) {
            flags[el.dataset.kind + ':' + el.dataset.id] = result;
            // Every control for this thing on the page shows the same answer
            Array.prototype.forEach.call(document.querySelectorAll('.tvc[data-kind="' + el.dataset.kind + '"][data-id="' + el.dataset.id + '"]'), function (other) {
                delete other.dataset.filled;
                fill(other);
            });
            var fresh = el.querySelector('.tvc-msg');
            if (fresh) {
                fresh.textContent = 'Saved';
                setTimeout(function () { if (fresh.textContent === 'Saved') fresh.textContent = ''; }, 1500);
            }
        }).catch(function (err) {
            delete el.dataset.filled;
            fill(el);
            var m = el.querySelector('.tvc-msg');
            m.className = 'tvc-msg err';
            m.textContent = err.message === 'login' ? '' : err.message;
        });
    }

    document.addEventListener('change', function (e) {
        var el = e.target.closest('.tvc');
        if (!el) return;
        if (e.target.matches('.tvc-on input')) save(el, { on: e.target.checked });
        else if (e.target.matches('.tvc-pick')) save(el, { pick: e.target.value });
    });
    // Clicks inside shouldn't open or toggle whatever row the control sits in
    document.addEventListener('click', function (e) {
        if (e.target.closest('.tvc') && !e.target.closest('a')) e.stopPropagation();
    }, true);

    new MutationObserver(function (changes) {
        if (!loaded) return;
        changes.forEach(function (c) {
            Array.prototype.forEach.call(c.addedNodes, function (n) {
                if (n.nodeType !== 1) return;
                if (n.classList.contains('tvc')) fill(n);
                else fillAll(n);
            });
            if (c.type === 'attributes' && c.target.classList && c.target.classList.contains('tvc')) fill(c.target);
        });
    }).observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['data-id'] });

    fetch('/admin/api/screensaver/flags').then(function (r) { return r.json(); }).then(function (b) {
        flags = b.flags || {};
        pickers = b.pickers || [];
        loaded = true;
        fillAll();
    }).catch(function () {});
})();
