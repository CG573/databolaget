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
const MAX_STORES = 4; // more columns than this don't fit the table
const ROWS_PER_PAGE = 200; // rendering all ~28k rows takes seconds

// Every filter and the sort live here, and are mirrored in the URL so a
// search can be shared or survive a refresh. Only non-default values are
// written to the URL.
const DEFAULTS = {
    q: '',
    cat: '',
    store: '',
    compare: '', // ids of the stores compared with `store`, comma-separated
    view: '', // when comparing: 'alla', 'skillnad', or the id of the only store to have it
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
    q: 'q', cat: 'kategori', store: 'butik', compare: 'jamfor', view: 'visa', maxPrice: 'maxpris', maxVol: 'maxvolym', minAbv: 'minalkohol',
    hideOrder: 'dolj-ordervaror', hideUs: 'dolj-usa', euOnly: 'bara-eu', hideOos: 'dolj-slutsalda', deposit: 'pant', dropsOnly: 'sankta',
    sort: 'sortera', dir: 'ordning',
};
// The direction a column sorts in when you first click it.
const FIRST_DIR = { name: 'asc', category: 'asc', vol: 'desc', abv: 'desc', price: 'asc', apk: 'desc' };

let state = { ...DEFAULTS };
// The chosen stores, more than one when comparing: {id, info, products, stock}.
// `products` is a Set of product numbers, `stock` is {full, fetchedAt,
// stock: {nr: count}} or null if not fetched.
let stores = [];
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

const comparing = () => stores.length > 1;
const carries = (store, p) => store.products.has(p.nr);
const stockCount = (store, p) => store.stock?.stock[p.nr];
// Carried and not known to be sold out. Most counts aren't fetched, so a
// product without one is taken to be there.
const has = (store, p) => carries(store, p) && stockCount(store, p) !== 0;

function matchesView(p, view) {
    if (!view) return true;
    const holders = stores.filter(s => has(s, p));
    if (view === 'alla') return holders.length === stores.length;
    if (view === 'skillnad') return holders.length > 0 && holders.length < stores.length;
    return holders.length === 1 && holders[0].id === view;
}

function filteredProducts() {
    const q = state.q.toLowerCase();
    const maxPrice = parseLimit(state.maxPrice);
    const maxVol = parseLimit(state.maxVol);
    const minAbv = parseLimit(state.minAbv);

    return allProducts.filter(p =>
        (!q || p.searchText.includes(q)) &&
        (!state.cat || p.cat1 === state.cat) &&
        (!stores.length || stores.some(s => carries(s, p))) &&
        (maxPrice === null || price(p) <= maxPrice) &&
        (maxVol === null || p.vol <= maxVol) &&
        (minAbv === null || p.abv >= minAbv) &&
        (!state.hideOrder || p.assortment !== 'BS') &&
        (!state.hideUs || p.country !== 'USA') &&
        (!state.euOnly || EU_COUNTRIES.has(p.country)) &&
        (!state.hideOos || !(p.outOfStock || (stores.length && !stores.some(s => has(s, p))))) &&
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
    const products = filteredProducts();
    renderComparison(products);
    renderTable(sortProducts(comparing() ? products.filter(p => matchesView(p, state.view)) : products));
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

// The panel above the table: how many of the matching products each store
// has, and buttons to show only the ones they share or differ on.
function renderComparison(products) {
    for (const th of document.querySelectorAll('th.at-store')) th.remove();
    $('compare').hidden = !comparing();
    if (!comparing()) return;

    const linkHeader = document.querySelector('th.link');
    $('compare-stores').replaceChildren(...stores.map(store => {
        const name = shortName(store);
        const th = document.createElement('th');
        th.className = 'num at-store';
        th.textContent = name;
        linkHeader.before(th);

        const item = document.createElement('li');
        const title = document.createElement('strong');
        title.textContent = name;
        const count = document.createElement('span');
        count.textContent = `${fmtNumber(products.filter(p => has(store, p)).length)} produkter`;
        const note = document.createElement('span');
        note.className = 'mono';
        note.textContent = fetchedNote(store);
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.textContent = 'Ta bort';
        remove.setAttribute('aria-label', `Ta bort ${name} från jämförelsen`);
        remove.addEventListener('click', () => changeStores(chosenIds().filter(id => id !== store.id)));
        item.append(title, count, note, remove);
        return item;
    }));

    const views = [
        ['', 'Alla'],
        ['alla', stores.length === 2 ? 'Finns i båda' : 'Finns i alla'],
        ['skillnad', 'Skiljer sig'],
        ...stores.map(s => [s.id, `Bara ${shortName(s)}`]),
    ];
    $('compare-views').replaceChildren(...views.map(([view, label]) => {
        const button = document.createElement('button');
        button.type = 'button';
        const n = products.filter(p => matchesView(p, view)).length;
        button.textContent = `${label} (${fmtNumber(n)})`;
        button.setAttribute('aria-pressed', String(state.view === view));
        button.addEventListener('click', () => {
            const index = views.findIndex(([v]) => v === view);
            state.view = view;
            update();
            $('compare-views').children[index]?.focus(); // the buttons were just replaced
        });
        return button;
    }));

    $('compare-hint').textContent = stores.every(s => s.stock?.full) ? ''
        : '"Finns" betyder att varan ingår i butikens sortiment men att antalet inte är hämtat, så den kan vara slut.';
}

function storeCell(store, p) {
    const cell = document.createElement('td');
    cell.className = 'num at-store';
    cell.dataset.label = shortName(store);
    const count = stockCount(store, p);
    if (!carries(store, p)) {
        cell.textContent = '–';
        cell.title = 'Ingår inte i butikens sortiment';
        cell.classList.add('missing');
    } else if (count === 0) {
        cell.textContent = 'Slut';
        cell.classList.add('none');
    } else {
        cell.textContent = count > 0 ? `${fmtNumber(count)} st` : 'Finns';
    }
    return cell;
}

function renderTable(products) {
    tableBody.innerHTML = '';
    currentProducts = products;
    shownRows = 0;

    if (products.length === 0) {
        const columns = 7 + (comparing() ? stores.length : 0);
        tableBody.innerHTML = `<tr><td colspan="${columns}">Inga produkter matchar.</td></tr>`;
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
        // When comparing, each store has its own column instead.
        const stock = stores.length === 1 ? stockCount(stores[0], p) : undefined;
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

        if (comparing()) row.append(...stores.map(s => storeCell(s, p)));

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
        $('compare-control').hidden = true;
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
            if (option.disabled) option.dataset.empty = '1';
            optgroup.append(option);
        }
        select.append(optgroup);
    }
    $('compare-add').append(new Option('', ''), ...[...select.querySelectorAll('optgroup')].map(g => g.cloneNode(true)));
}

// Every chosen store: the one in the "Butik" picker, then those compared with it.
const compareIds = () => state.compare.split(',').filter(Boolean);
const chosenIds = () => [...new Set([state.store, ...compareIds()].filter(Boolean))].slice(0, MAX_STORES);

function setChosenIds(ids) {
    state.store = ids[0] || '';
    state.compare = ids.slice(1).join(',');
    // "Bara <store>" and the other views only make sense for the stores compared.
    const views = ids.length > 1 ? ['alla', 'skillnad', ...ids] : [];
    if (!views.includes(state.view)) state.view = '';
}

const storeCache = new Map(); // id -> loaded store, so adding one doesn't refetch the rest

async function fetchStore(id) {
    if (storeCache.has(id)) return storeCache.get(id);
    const path = `${STORES_PATH}${encodeURIComponent(id)}`;
    const store = { id, info: storeIndex.find(s => s.id === id) || null, products: null, stock: null };
    try {
        const response = await fetch(`${path}.json`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        store.products = new Set((await response.json()).products);
    } catch (error) {
        console.error('Could not load store:', error);
        return null;
    }
    // Stock counts are optional: most stores only have them for their
    // best products by APK, and a new store has none yet.
    try {
        const response = await fetch(`${path}.stock.json`);
        if (response.ok) store.stock = await response.json();
    } catch (error) {
        console.warn('No stock counts for store:', error);
    }
    storeCache.set(id, store);
    return store;
}

async function loadStores() {
    const ids = chosenIds();
    const loaded = (await Promise.all(ids.map(fetchStore))).filter(Boolean);
    // The choice changed while loading; the newer call takes care of it.
    if (chosenIds().join() !== ids.join()) return;
    stores = loaded;
    setChosenIds(stores.map(s => s.id));
    renderStoreControls();
}

function renderStoreControls() {
    $('store').value = state.store;
    renderStoreNote();

    const ids = chosenIds();
    const add = $('compare-add');
    add.disabled = !ids.length || ids.length >= MAX_STORES;
    add.options[0].textContent = !ids.length ? 'Välj en butik först'
        : ids.length >= MAX_STORES ? `Högst ${MAX_STORES} butiker` : 'Lägg till butik';
    for (const option of add.options) {
        if (option.value) option.disabled = ids.includes(option.value) || !!option.dataset.empty;
    }
    add.value = '';
}

// Most stores are named by their address, where the city says more, unless
// another store in the same city is also being compared.
function shortName({ id, info }) {
    if (!info) return id;
    const sameCity = stores.some(s => s.id !== id && s.info?.city === info.city);
    return info.name === info.address && !sameCity ? info.city : info.name;
}

function fmtDate(iso, withTime = false) {
    return new Intl.DateTimeFormat('sv-SE', {
        day: 'numeric', month: 'short', timeZone: 'Europe/Stockholm',
        ...(withTime && { hour: '2-digit', minute: '2-digit' }),
    }).format(new Date(iso));
}

function fetchedNote({ info, stock }) {
    if (!info) return '';
    const parts = [`sortiment ${fmtDate(info.fetchedAt)}`];
    if (stock) {
        const scope = stock.full ? 'lager' : 'lager för topp 100 APK';
        parts.push(`${scope} ${fmtDate(stock.fetchedAt, true)}`);
    }
    return `Hämtat: ${parts.join(', ')}`;
}

function renderStoreNote() {
    // When comparing, the note is shown per store in the comparison instead.
    $('store-note').textContent = stores.length === 1 ? fetchedNote(stores[0]) : '';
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
        await loadStores();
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
    if (state.store !== storeBefore) {
        // "Alla butiker" ends the comparison too.
        setChosenIds(state.store ? chosenIds() : []);
        await loadStores();
    }
    clearTimeout(searchTimeout);
    // Typing waits until you pause; everything else updates at once.
    if (event.type === 'input' && event.target.type !== 'checkbox') {
        searchTimeout = setTimeout(update, SEARCH_DELAY_MS);
    } else {
        update();
    }
}

async function changeStores(ids) {
    setChosenIds(ids);
    await loadStores();
    update();
}

$('compare-add').addEventListener('change', event => changeStores([...chosenIds(), event.target.value]));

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
    await loadStores();
    update();
});

$('show-more').addEventListener('click', appendRows);

window.addEventListener('popstate', async () => {
    state = readStateFromUrl();
    stateToControls();
    await loadStores();
    update({ pushUrl: false });
});

state = readStateFromUrl();
stateToControls();
fetchData();
