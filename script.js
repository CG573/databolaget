const DATA_FILE_PATH = 'data/products.json';
const SEARCH_DELAY_MS = 300;

let allProducts = [];
const tableBody = document.querySelector('#products-table tbody');

const productName = p => `${p.bold} ${p.thin}`.trim();
const productUrl = p => `https://www.systembolaget.se/${p.nr}`;
const nameCollator = new Intl.Collator('sv', { sensitivity: 'base' });

function applyFiltersAndSort() {
    let products = allProducts;

    const searchTerm = document.getElementById('search').value.trim().toLowerCase();
    if (searchTerm) {
        products = products.filter(p => p.searchText.includes(searchTerm));
    }

    const assortment = document.getElementById('filter-assortment').value;
    if (assortment) {
        products = products.filter(p => p.assortment === assortment);
    }

    const sortBy = document.getElementById('sort-by').value;
    const byNumber = (key, dir) => (a, b) => dir * ((a[key] ?? 0) - (b[key] ?? 0));
    const sorters = {
        'apk-desc': byNumber('apk', -1),
        'apk-asc': byNumber('apk', 1),
        'price-asc': byNumber('price', 1),
        'price-desc': byNumber('price', -1),
        'volume-desc': byNumber('vol', -1),
        'name-asc': (a, b) => nameCollator.compare(a.name, b.name),
    };
    products = [...products].sort(sorters[sortBy]);

    renderTable(products);
}

function showLastUpdated(generatedAt) {
    const formatted = new Intl.DateTimeFormat('sv-SE', {
        year: 'numeric',
        month: 'long',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        timeZone: 'Europe/Stockholm',
    }).format(new Date(generatedAt));
    document.getElementById('last-updated-time').textContent = `Senast uppdaterad: ${formatted}`;
}

async function fetchData() {
    try {
        const response = await fetch(DATA_FILE_PATH);
        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
        }
        const data = await response.json();

        // Build each product's search text once, instead of on every keystroke.
        allProducts = data.products.map(p => ({
            ...p,
            name: productName(p),
            searchText: [productName(p), p.cat1, p.cat2, p.country, ...p.grapes]
                .filter(Boolean).join(' ').toLowerCase(),
        }));

        showLastUpdated(data.generatedAt);
        applyFiltersAndSort();
    } catch (error) {
        console.error('Could not fetch products:', error);
        tableBody.innerHTML = '<tr><td colspan="7">Kunde inte ladda produkterna.</td></tr>';
    }
}

// Rendering all ~28k rows takes seconds, so show a page at a time.
const ROWS_PER_PAGE = 200;
let currentProducts = [];
let shownRows = 0;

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
        row.insertCell().textContent = p.name;
        row.insertCell().textContent = p.cat2 || p.cat1 || '-';
        row.insertCell().textContent = p.vol ?? '-';
        row.insertCell().textContent = p.abv != null ? `${p.abv}%` : '-';
        row.insertCell().textContent = p.price != null ? `${p.price.toFixed(2)} kr` : '-';
        row.insertCell().textContent = p.apk != null ? p.apk.toFixed(2) : '-';

        const link = document.createElement('a');
        link.href = productUrl(p);
        link.textContent = 'Visa';
        link.target = '_blank';
        link.rel = 'noopener';
        row.insertCell().appendChild(link);
    }
    updateShowMore();
}

function updateShowMore() {
    const total = currentProducts.length;
    const fmt = n => n.toLocaleString('sv-SE');
    document.getElementById('result-count').textContent =
        `Visar ${fmt(shownRows)} av ${fmt(total)} produkter`;
    document.getElementById('show-more').hidden = shownRows >= total;
}

document.getElementById('show-more').addEventListener('click', appendRows);

let searchTimeout = null;
function debouncedApplyFiltersAndSort() {
    clearTimeout(searchTimeout);
    searchTimeout = setTimeout(applyFiltersAndSort, SEARCH_DELAY_MS);
}

document.getElementById('search').addEventListener('input', debouncedApplyFiltersAndSort);
document.getElementById('filter-assortment').addEventListener('change', applyFiltersAndSort);
document.getElementById('sort-by').addEventListener('change', applyFiltersAndSort);

fetchData();
