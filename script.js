const DATA_FILE_PATH = 'data/products.json';
const STORES_PATH = 'data/stores/';

// Country names as Systembolaget spells them. Keep in sync with the EU list in
// ../systembolaget_xpanded. "EU" is a real value (products blended from
// several EU countries); vague ones like "Okänt ursprung" count as non-EU.
const EU_COUNTRIES = new Set([
    'Belgien', 'Bulgarien', 'Cypern', 'Danmark', 'Estland', 'Finland', 'Frankrike',
    'Grekland', 'Irland', 'Italien', 'Kroatien', 'Lettland', 'Litauen', 'Luxemburg',
    'Malta', 'Nederländerna', 'Polen', 'Portugal', 'Rumänien', 'Slovakien', 'Slovenien',
    'Spanien', 'Sverige', 'Tjeckien', 'Tyskland', 'Ungern', 'Österrike', 'EU',
]);
const SEARCH_DELAY_MS = 300;
const ROWS_PER_PAGE = 200; // rendering all ~28k rows takes seconds

// Every filter and the sort live here, and are mirrored in the URL so a
// search can be shared or survive a refresh. Only non-default values are
// written to the URL.
const DEFAULTS = {
    q: '',
    cat: '',
    store: '',
    maxPrice: '',
    maxVol: '',
    minAbv: '',
    hideOrder: false,
    hideUs: false,
    euOnly: false,
    hideOos: true,
    deposit: true,
    dropsOnly: false,
    sort: 'apk',
    dir: 'desc',
};
const URL_KEYS = {
    q: 'q', cat: 'kategori', store: 'butik', maxPrice: 'maxpris', maxVol: 'maxvolym', minAbv: 'minalkohol',
    hideOrder: 'dolj-ordervaror', hideUs: 'dolj-usa', euOnly: 'bara-eu', hideOos: 'dolj-slutsalda', deposit: 'pant', dropsOnly: 'sankta',
    sort: 'sortera', dir: 'ordning',
};
// The direction a column sorts in when you first click it.
const FIRST_DIR = { name: 'asc', category: 'asc', vol: 'desc', abv: 'desc', price: 'asc', apk: 'desc' };

let state = { ...DEFAULTS };
let storeProducts = null; // Set of product numbers in the chosen store
let storeInfo = null;
let storeStock = null; // {full, fetchedAt, stock: {nr: count}} for the chosen store, if fetched
let allProducts = [];
let currentProducts = [];
let shownRows = 0;

const $ = id => document.getElementById(id);
const tableBody = document.querySelector('#products-table tbody');
const collator = new Intl.Collator('sv', { sensitivity: 'base' });
const fmtNumber = (n, decimals = 0) => n.toLocaleString('sv-SE', {
    minimumFractionDigits: decimals, maximumFractionDigits: decimals,
});
// Prices the way Systembolaget writes them: 1 249:00, 25:70.
const fmtPrice = n => {
    const [kr, ore] = n.toFixed(2).split('.');
    return `${Number(kr).toLocaleString('sv-SE')}:${ore}`;
};

// ---- State <-> URL and controls ---------------------------------------------

function readStateFromUrl() {
    const params = new URLSearchParams(location.search);
    const next = { ...DEFAULTS };
    for (const [key, urlKey] of Object.entries(URL_KEYS)) {
        if (!params.has(urlKey)) continue;
        const value = params.get(urlKey);
        next[key] = typeof DEFAULTS[key] === 'boolean' ? value === '1' : value;
    }
    if (!(next.sort in FIRST_DIR)) next.sort = DEFAULTS.sort;
    if (next.dir !== 'asc' && next.dir !== 'desc') next.dir = FIRST_DIR[next.sort];
    return next;
}

function writeStateToUrl() {
    const params = new URLSearchParams();
    for (const [key, urlKey] of Object.entries(URL_KEYS)) {
        if (state[key] === DEFAULTS[key]) continue;
        params.set(urlKey, typeof state[key] === 'boolean' ? (state[key] ? '1' : '0') : state[key]);
    }
    const query = params.toString();
    history.replaceState(null, '', query ? `?${query}` : location.pathname);
}

const CONTROLS = {
    q: 'search', cat: 'category', store: 'store', maxPrice: 'max-price', maxVol: 'max-volume', minAbv: 'min-abv',
    hideOrder: 'hide-order', hideUs: 'hide-us', euOnly: 'eu-only', hideOos: 'hide-out-of-stock', deposit: 'with-deposit',
    dropsOnly: 'drops-only',
};

function stateToControls() {
    for (const [key, id] of Object.entries(CONTROLS)) {
        const el = $(id);
        if (el.type === 'checkbox') el.checked = state[key];
        else el.value = state[key];
    }
}

function controlsToState() {
    for (const [key, id] of Object.entries(CONTROLS)) {
        const el = $(id);
        state[key] = el.type === 'checkbox' ? el.checked : el.value.trim();
    }
}

// ---- Filtering and sorting --------------------------------------------------

const price = p => (state.deposit ? p.priceDeposit : p.price);
const apk = p => (state.deposit ? p.apkDeposit : p.apk);

function parseLimit(value) {
    const n = parseFloat(String(value).replace(',', '.'));
    return Number.isFinite(n) ? n : null;
}

function filteredProducts() {
    const q = state.q.toLowerCase();
    const maxPrice = parseLimit(state.maxPrice);
    const maxVol = parseLimit(state.maxVol);
    const minAbv = parseLimit(state.minAbv);

    return allProducts.filter(p =>
        (!q || p.searchText.includes(q)) &&
        (!state.cat || p.cat1 === state.cat) &&
        (!storeProducts || storeProducts.has(p.nr)) &&
        (maxPrice === null || price(p) <= maxPrice) &&
        (maxVol === null || p.vol <= maxVol) &&
        (minAbv === null || p.abv >= minAbv) &&
        (!state.hideOrder || p.assortment !== 'BS') &&
        (!state.hideUs || p.country !== 'USA') &&
        (!state.euOnly || EU_COUNTRIES.has(p.country)) &&
        (!state.hideOos || !(p.outOfStock || storeStock?.stock[p.nr] === 0)) &&
        (!state.dropsOnly || p.drop)
    );
}

function sortProducts(products) {
    const dir = state.dir === 'asc' ? 1 : -1;
    const keys = {
        vol: p => p.vol,
        abv: p => p.abv,
        price,
        apk,
    };
    let compare;
    if (state.sort === 'name') {
        compare = (a, b) => collator.compare(a.name, b.name);
    } else if (state.sort === 'category') {
        compare = (a, b) => collator.compare(a.category, b.category) || collator.compare(a.name, b.name);
    } else {
        const key = keys[state.sort];
        compare = (a, b) => (key(a) ?? 0) - (key(b) ?? 0);
    }
    return products.sort((a, b) => dir * compare(a, b));
}

function update({ pushUrl = true } = {}) {
    if (pushUrl) writeStateToUrl();
    renderSortIndicators();
    renderTable(sortProducts(filteredProducts()));
}

// ---- Rendering --------------------------------------------------------------

function renderSortIndicators() {
    for (const th of document.querySelectorAll('th[data-sort]')) {
        const active = th.dataset.sort === state.sort;
        th.setAttribute('aria-sort', active ? (state.dir === 'asc' ? 'ascending' : 'descending') : 'none');
    }
    document.querySelector('th[data-sort="price"]').textContent =
        state.deposit ? 'Pris inkl. pant (kr)' : 'Pris (kr)';
}

function renderTable(products) {
    tableBody.innerHTML = '';
    currentProducts = products;
    shownRows = 0;

    if (products.length === 0) {
        tableBody.innerHTML = '<tr><td colspan="7">Inga produkter matchar.</td></tr>';
        updateShowMore();
        return;
    }
    appendRows();
}

function appendRows() {
    const next = currentProducts.slice(shownRows, shownRows + ROWS_PER_PAGE);
    shownRows += next.length;

    for (const p of next) {
        const row = tableBody.insertRow();
        if (p.outOfStock) row.classList.add('out-of-stock');

        const nameCell = row.insertCell();
        nameCell.textContent = p.name;
        if (p.outOfStock) nameCell.append(badge('Slutsåld'));
        if (p.assortment === 'BS') nameCell.append(badge('Ordervara'));
        if (p.drop) nameCell.append(badge('Sänkt pris', 'drop'));
        const stock = storeStock?.stock[p.nr];
        if (stock > 0) nameCell.append(badge(`${fmtNumber(stock)} st`, 'stock'));
        else if (stock === 0 && !p.outOfStock) nameCell.append(badge('Slut i butiken', 'stock none'));

        nameCell.className = 'name';

        const category = row.insertCell();
        category.className = 'category';
        category.textContent = [p.category, p.country].filter(Boolean).join(' · ');

        // data-label is shown as a caption in the phone layout, where the
        // table header is hidden.
        const cells = [
            ['Volym', p.vol != null ? `${fmtNumber(p.vol)} ml` : '-'],
            ['Alkohol', p.abv != null ? `${fmtNumber(p.abv, 1)} %` : '-'],
            ['Pris', price(p) != null ? fmtPrice(price(p)) : '-'],
            ['APK', apk(p) != null ? fmtNumber(apk(p), 2) : '-'],
        ];
        for (const [label, text] of cells) {
            const cell = row.insertCell();
            cell.className = 'num';
            cell.dataset.label = label;
            cell.textContent = text;
        }
        row.cells[row.cells.length - 1].classList.add('apk');
        row.cells[row.cells.length - 2].classList.add('price');
        if (p.drop) {
            const was = document.createElement('s');
            was.className = 'was';
            was.title = `Sänkt ${p.drop.since}`;
            was.textContent = fmtPrice(p.drop.was + (state.deposit ? p.deposit || 0 : 0));
            row.cells[row.cells.length - 2].prepend(was, ' ');
        }

        const link = document.createElement('a');
        link.href = `https://www.systembolaget.se/${p.nr}`;
        link.className = 'visit';
        link.textContent = 'Visa';
        link.target = '_blank';
        link.rel = 'noopener';
        const linkCell = row.insertCell();
        linkCell.className = 'link';
        linkCell.appendChild(link);
    }
    updateShowMore();
}

function badge(text, kind) {
    const el = document.createElement('span');
    el.className = kind ? `badge ${kind}` : 'badge';
    el.textContent = text;
    return el;
}

function updateShowMore() {
    const total = currentProducts.length;
    $('result-count').textContent = `Visar ${fmtNumber(shownRows)} av ${fmtNumber(total)} produkter`;
    $('show-more').hidden = shownRows >= total;
}

function showLastUpdated(generatedAt) {
    const formatted = new Intl.DateTimeFormat('sv-SE', {
        year: 'numeric', month: 'long', day: 'numeric',
        hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Stockholm',
    }).format(new Date(generatedAt));
    $('last-updated-time').textContent = `Senast uppdaterad: ${formatted}`;
}

function fillCategories() {
    const counts = new Map();
    for (const p of allProducts) counts.set(p.cat1, (counts.get(p.cat1) || 0) + 1);
    const select = $('category');
    for (const [cat, n] of [...counts].sort((a, b) => b[1] - a[1])) {
        if (!cat) continue;
        select.add(new Option(`${cat} (${fmtNumber(n)})`, cat));
    }
}

// ---- Loading and events -----------------------------------------------------

let storeIndex = [];

async function loadStoreIndex() {
    try {
        const response = await fetch(`${STORES_PATH}index.json`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        storeIndex = await response.json();
    } catch (error) {
        console.warn('No store lists available:', error);
        $('store-control').hidden = true;
        return;
    }
    const select = $('store');
    const groups = new Map();
    for (const s of storeIndex) {
        const group = s.featured ? 'Uppdateras varje natt' : s.county || 'Övriga';
        if (!groups.has(group)) groups.set(group, []);
        groups.get(group).push(s);
    }
    const names = [...groups.keys()].sort((a, b) =>
        (b === 'Uppdateras varje natt') - (a === 'Uppdateras varje natt') || collator.compare(a, b));
    for (const name of names) {
        const optgroup = document.createElement('optgroup');
        optgroup.label = name;
        for (const s of groups.get(name)) {
            const label = s.name === s.address ? `${s.city}, ${s.name}` : `${s.city}, ${s.name} (${s.address})`;
            const option = new Option(s.count == null ? `${label} – inga data än` : label, s.id);
            option.disabled = s.count == null;
            optgroup.append(option);
        }
        select.append(optgroup);
    }
}

async function loadStore() {
    storeProducts = null;
    storeInfo = null;
    storeStock = null;
    if (state.store) {
        storeInfo = storeIndex.find(s => s.id === state.store) || null;
        const id = encodeURIComponent(state.store);
        try {
            const response = await fetch(`${STORES_PATH}${id}.json`);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            storeProducts = new Set((await response.json()).products);
        } catch (error) {
            console.error('Could not load store:', error);
            state.store = '';
            $('store').value = '';
        }
        // Stock counts are optional: most stores only have them for their
        // best products by APK, and a new store has none yet.
        if (storeProducts) {
            try {
                const response = await fetch(`${STORES_PATH}${id}.stock.json`);
                if (response.ok) storeStock = await response.json();
            } catch (error) {
                console.warn('No stock counts for store:', error);
            }
        }
    }
    renderStoreNote();
}

function fmtDate(iso, withTime = false) {
    return new Intl.DateTimeFormat('sv-SE', {
        day: 'numeric', month: 'short', timeZone: 'Europe/Stockholm',
        ...(withTime && { hour: '2-digit', minute: '2-digit' }),
    }).format(new Date(iso));
}

function renderStoreNote() {
    const note = $('store-note');
    if (!storeProducts || !storeInfo) {
        note.textContent = '';
        return;
    }
    const parts = [`sortiment ${fmtDate(storeInfo.fetchedAt)}`];
    if (storeStock) {
        const scope = storeStock.full ? 'lager' : 'lager för topp 100 APK';
        parts.push(`${scope} ${fmtDate(storeStock.fetchedAt, true)}`);
    }
    note.textContent = `Hämtat: ${parts.join(', ')}`;
}

async function fetchData() {
    try {
        const response = await fetch(DATA_FILE_PATH);
        if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
        const data = await response.json();

        // Work out everything derived once, instead of on every keystroke.
        allProducts = data.products.map(p => {
            const name = `${p.bold} ${p.thin}`.trim();
            return {
                ...p,
                name,
                category: p.cat2 || p.cat1 || '',
                priceDeposit: p.price != null ? p.price + (p.deposit || 0) : null,
                searchText: [name, p.cat1, p.cat2, p.country, ...p.grapes]
                    .filter(Boolean).join(' ').toLowerCase(),
            };
        });

        showLastUpdated(data.generatedAt);
        fillCategories();
        await loadStoreIndex();
        stateToControls(); // again, now that the category and store options exist
        await loadStore();
        update({ pushUrl: false });
    } catch (error) {
        console.error('Could not fetch products:', error);
        tableBody.innerHTML = '<tr><td colspan="7">Kunde inte ladda produkterna.</td></tr>';
    }
}

let searchTimeout = null;
async function onControlChange(event) {
    const storeBefore = state.store;
    controlsToState();
    if (state.store !== storeBefore) await loadStore();
    clearTimeout(searchTimeout);
    // Typing waits until you pause; everything else updates at once.
    if (event.type === 'input' && event.target.type !== 'checkbox') {
        searchTimeout = setTimeout(update, SEARCH_DELAY_MS);
    } else {
        update();
    }
}

for (const id of Object.values(CONTROLS)) {
    const el = $(id);
    el.addEventListener(el.tagName === 'SELECT' || el.type === 'checkbox' ? 'change' : 'input', onControlChange);
}

for (const th of document.querySelectorAll('th[data-sort]')) {
    th.tabIndex = 0;
    const sortBy = () => {
        const key = th.dataset.sort;
        state.dir = state.sort === key ? (state.dir === 'asc' ? 'desc' : 'asc') : FIRST_DIR[key];
        state.sort = key;
        update();
    };
    th.addEventListener('click', sortBy);
    th.addEventListener('keydown', e => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sortBy(); }
    });
}

$('reset').addEventListener('click', async () => {
    state = { ...DEFAULTS };
    stateToControls();
    await loadStore();
    update();
});

$('show-more').addEventListener('click', appendRows);

window.addEventListener('popstate', async () => {
    state = readStateFromUrl();
    stateToControls();
    await loadStore();
    update({ pushUrl: false });
});

state = readStateFromUrl();
stateToControls();
fetchData();
