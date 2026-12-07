let sort = 'az';
let loading = false;
let page = 1;
let searchScope = 'albums';
let currentLetter = 'null';
let letterOrder = [];
let currentLetterIndex = 0;
let substantialLetters = [];
let hasNext = true;

async function init() {
    const res = await fetch('/api/releases/letters');
    const data = await res.json();
    substantialLetters = data.substantial;

    letterOrder = data.letters;

    const startLetter = substantialLetters[Math.floor(Math.random() * substantialLetters.length)];
    currentLetterIndex = letterOrder.indexOf(startLetter);

    buildLetterNav();
    showLetter(currentLetterIndex);
}

function buildLetterNav() {
    const nav = document.getElementById('letter-nav');
    if (!nav) return;
    nav.innerHTML = '';
    letterOrder.forEach((letter, index) => {
        const tab = document.createElement('button');
        tab.className = 'letter-tab';
        tab.textContent = letter;
        tab.dataset.index = index;
        if (index === currentLetterIndex) tab.classList.add('active');
        tab.addEventListener('click', () => navigateToLetter(index));
        nav.appendChild(tab);
    });
}

async function showLetter(index) {
    currentLetterIndex = index;
    const letter = letterOrder[index];
    const collection = document.getElementById('collection');
    collection.innerHTML = '';
    
    document.getElementById('loading').style.display = 'block';
    
    const res = await fetch(`/api/releases/by-letter?letter=${encodeURIComponent(letter)}&format=${activeFormat}`);
    const data = await res.json();
    
    document.getElementById('loading').style.display = 'none';
    
    data.releases.forEach(release => appendRelease(release));
    
    document.querySelectorAll('.letter-tab').forEach(tab => {
        tab.classList.toggle('active', parseInt(tab.dataset.index) === index);
    });
    centerActiveTab();
    updateEdgeTabs();
}

// On phones the letter row scrolls sideways: keep the current letter in view.
// (Scrolls the row only, never the page.)
function centerActiveTab() {
    const nav = document.getElementById('letter-nav');
    const tab = nav && nav.querySelector('.letter-tab.active');
    if (!tab || nav.scrollWidth <= nav.clientWidth) return;
    nav.scrollTo({
        left: tab.offsetLeft - nav.clientWidth / 2 + tab.offsetWidth / 2,
        behavior: 'smooth'
    });
}

// "← B   C →" under the records, for phones, where the edge tabs don't fit
function updateLetterFooter() {
    const footer = document.getElementById('letter-footer');
    if (!footer) return;
    if (!isLetterNavActive() || isSearching) {
        footer.innerHTML = '';
        return;
    }
    const prev = letterOrder[currentLetterIndex - 1];
    const next = letterOrder[currentLetterIndex + 1];
    footer.innerHTML =
        (prev ? `<button class="letter-step" data-step="-1">← ${prev}</button>` : '<span></span>') +
        (next ? `<button class="letter-step" data-step="1">${next} →</button>` : '<span></span>');
}

document.getElementById('letter-footer').addEventListener('click', function (e) {
    const btn = e.target.closest('.letter-step');
    if (btn) navigateToLetter(currentLetterIndex + parseInt(btn.dataset.step));
});

// Swipe left/right across the records to change letters (phones)
(function () {
    const collection = document.getElementById('collection');
    let startX = null, startY = null;
    collection.addEventListener('touchstart', function (e) {
        startX = e.touches[0].clientX;
        startY = e.touches[0].clientY;
    }, { passive: true });
    collection.addEventListener('touchend', function (e) {
        if (startX === null) return;
        const dx = e.changedTouches[0].clientX - startX;
        const dy = e.changedTouches[0].clientY - startY;
        startX = null;
        // a clear sideways swipe, not a scroll
        if (Math.abs(dx) < 70 || Math.abs(dx) < Math.abs(dy) * 2) return;
        if (!isLetterNavActive() || isSearching) return;
        navigateToLetter(currentLetterIndex + (dx < 0 ? 1 : -1));
    }, { passive: true });
})();

function updateEdgeTabs() {
    const prevTab = document.getElementById('prev-letter-tab');
    const nextTab = document.getElementById('next-letter-tab');
    
    if (!isLetterNavActive()) {
        prevTab.style.display = 'none';
        nextTab.style.display = 'none';
        updateLetterFooter();
        return;
    }
    
    const prevLetter = letterOrder[currentLetterIndex - 1];
    const nextLetter = letterOrder[currentLetterIndex + 1];
    
    prevTab.style.display = prevLetter ? 'flex' : 'none';
    nextTab.style.display = nextLetter ? 'flex' : 'none';
    
    prevTab.textContent = prevLetter || '';
    nextTab.textContent = nextLetter || '';
    updateLetterFooter();
}

function navigateToLetter(index) {
    if (index < 0 || index >= letterOrder.length) return;
    // Changing letters from far down the page: go back to the top of the records.
    // Measured from the grid, since on phones the letter row sticks to the top.
    const nav = document.getElementById('letter-nav');
    const collection = document.getElementById('collection');
    const top = collection.getBoundingClientRect().top + window.scrollY - nav.offsetHeight - 10;
    if (window.scrollY > top + 1) window.scrollTo({ top: top, behavior: 'smooth' });
    showLetter(index);
}

function toggleSort() {
    sort = sort === 'random' ? 'az' : 'random';
    document.getElementById('toggle-sort').textContent =
        sort === 'az' ? 'A-Z View' : 'Random View';
    
    const letterNav = document.getElementById('letter-nav');
    const collection = document.getElementById('collection');
    collection.innerHTML = '';
    
    if (sort === 'random' || !isLetterNavActive()) {
        letterNav.style.display = 'none';
        hasNext = true;
        page = 1;
        loading = false;
        loadReleases();
        updateEdgeTabs();
    } else {
        letterNav.style.display = 'flex';
        showLetter(currentLetterIndex);
        updateEdgeTabs();
    }
}

function isLetterNavActive() {
    return sort === 'az' && (activeFormat === 'all' || activeFormat === 'Vinyl');
}

const toggleBtn = document.getElementById('toggle-sort');

toggleBtn.addEventListener('mouseenter', function() {
    this.textContent = sort === 'az' ? 'Random View' : 'A-Z View';
});

toggleBtn.addEventListener('mouseleave', function() {
    this.textContent = sort === 'az' ? 'A-Z View' : 'Random View';
});

const scopePlaceholders = {
    'albums': 'Search artists and albums...',
    'songs': 'Search song titles...',
    'years': 'Search by year or decade (e.g. 1975, 70s)...'
};

document.querySelectorAll('.scope-pill').forEach(pill => {
    pill.addEventListener('click', function() {
        document.querySelectorAll('.scope-pill').forEach(p => p.classList.remove('active'));
        this.classList.add('active');
        searchScope = this.dataset.scope;
        document.getElementById('search-bar').placeholder = scopePlaceholders[searchScope];

        const query = document.getElementById('search-bar').value.trim();
        if (query) {
            fetch(`/api/search?q=${encodeURIComponent(query)}&scope=${searchScope}`)
                .then(response => response.json())
                .then(data => {
                    document.getElementById('collection').innerHTML = '';
                    data.releases.forEach(release => appendRelease(release));
                });
        }
    });

    pill.addEventListener('mouseenter', function() {
        document.getElementById('search-bar').placeholder = scopePlaceholders[this.dataset.scope];
    });

    pill.addEventListener('mouseleave', function() {
        document.getElementById('search-bar').placeholder = scopePlaceholders[searchScope];
    });
});

function getFormatIcon(format) {
    if (format === 'CD') return '/static/icons/CD.png';
    if(format === 'Cassette') return '/static/icons/cassette.png';
    return '/static/icons/vinyl.png';
}


let searchTimeout = null;
let isSearching = false;

document.getElementById('search-bar').addEventListener('input', function() {
    console.log('input fired:', this.value);
    clearTimeout(searchTimeout);
    const query = this.value.trim();

    if (query === '') {
        isSearching = false;
        document.getElementById('collection').innerHTML = '';
        const letterNav = document.getElementById('letter-nav');
        
        if (isLetterNavActive()) {
            letterNav.style.display = 'flex';
            buildLetterNav();
            showLetter(currentLetterIndex);
        } else {
            letterNav.style.display = 'none';
            hasNext = true;
            loading = false;
            loadReleases();
        }
        return;
    }

    searchTimeout = setTimeout(() => {
        runSearch(query);
    }, 300);
});   

let activeFormat = 'all';

const formatPill = document.getElementById('format-pill');
const formatDropdown = document.getElementById('format-dropdown');

formatPill.addEventListener('click', function(e) {
    e.stopPropagation();
    formatDropdown.classList.toggle('open');
});

document.addEventListener('click', function() {
    formatDropdown.classList.remove('open');
});

document.querySelectorAll('.format-option').forEach(option => {
    option.addEventListener('click', function() {
        document.querySelectorAll('.format-option').forEach(o => o.classList.remove('active'));
        this.classList.add('active');
        activeFormat = this.dataset.format;
        
        // Update pill label
        if (activeFormat === 'all') {
            formatPill.textContent = 'Format ▾';
            formatPill.classList.remove('active-filter');
        } else {
            formatPill.textContent = activeFormat + ' ▾';
            formatPill.classList.add('active-filter');
        }
        
        // Reload with new filter
        const query = document.getElementById('search-bar').value.trim();
        if (query) {
            runSearch(query);
        } else {
            const collection = document.getElementById('collection');
            const letterNav = document.getElementById('letter-nav');
            collection.innerHTML = '';
            
            if (isLetterNavActive()) {
                letterNav.style.display = 'flex';
                fetch(`/api/releases/letters?format=${activeFormat}`)
                    .then(res => res.json())
                    .then(data => {
                        substantialLetters = data.substantial;
                        letterOrder = data.letters;
                        buildLetterNav();
                        showLetter(currentLetterIndex);
                    });
            } else {
                letterNav.style.display = 'none';
                document.getElementById('collection').innerHTML = '';
                page = 1;
                hasNext = true;
                loading = false;
                loadReleases();
                updateEdgeTabs();
            }
        }
    });
});

function creditLinks(release) {
    const parts = release.credit && release.credit.length
        ? release.credit
        : [{ name: release.artist, artist_id: release.artist_id, join: '' }];
    const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    return parts.map(p => (p.artist_id
        ? `<a href="/artist/${p.artist_id}" class="artist-link" onclick="event.stopPropagation()">${esc(p.name)}</a>`
        : esc(p.name)) + esc(p.join)).join('');
}

function appendRelease(release) {
    const collection = document.getElementById('collection');
    const div = document.createElement('div');
    div.className = 'release';
    const displayTitle = release.short_title || release.title;
    const icons = release.formats.map(f => {
        const slug = f === '7"' ? '7inch' : f.toLowerCase();
        return `<a href="/release/${release.id}/${slug}" onclick="event.stopPropagation()"><img src="${getFormatIcon(f)}" class="format-icon" title="${f}"></a>`;
    }).join('');
    div.innerHTML = `
        <div class="cover-wrapper">
            <img src="${release.custom_cover_image_url || release.cover_image_url}" alt="${displayTitle}">
            <div class="format-icons">${icons}</div>
        </div>
        <h2>${displayTitle}</h2>
        <p class="release-artist">${creditLinks(release)}${release.release_year ? ' · <span class="release-year">' + release.release_year + '</span>' : ''}</p>
    `;
    collection.appendChild(div);
    div.addEventListener('click', () => {
        window.location.href = `/release/${release.id}`;
    });
}

function loadReleases() {
    if (loading || !hasNext) return;
    loading = true;
    document.getElementById('loading').style.display = 'block';

    fetch(`/api/releases?page=${page}&sort=${sort}&format=${activeFormat}`)
        .then(response => response.json())
        .then(data => {
            data.releases.forEach(release => appendRelease(release));
            loading = false;
            document.getElementById('loading').style.display = 'none';
            hasNext = data.has_next;
            page++;
        });
}

function insertWrapDivider(){
    const divider = document.createElement('div');
    divider.className = 'section-divider wrap-divider';
    document.getElementById('collection').appendChild(divider);
}

function runSearch(query) {
    isSearching = true;
    updateLetterFooter();
    document.getElementById('letter-nav').style.display = 'none';
    fetch(`/api/search?q=${encodeURIComponent(query)}&scope=${searchScope}&format=${activeFormat}`)
        .then(response => response.json())
        .then(data => {
            document.getElementById('collection').innerHTML = '';
            data.releases.forEach(release => appendRelease(release));
        });
}
function fillViewportIfNeeded() {
    if (document.body.offsetHeight <= window.innerHeight) {
        if (!isLetterNavActive() && !isSearching) {
            loadReleases();
        }
    }
}

window.addEventListener('scroll', () => {
    if (window.innerHeight + window.scrollY >= document.body.offsetHeight - 300) {
        if (!isLetterNavActive() && !isSearching) {
            loadReleases();
            fillViewportIfNeeded();
        }
    }
});

init();