// Masterlist: search, sorting, page controls, and fitting the rows to the screen so the page doesn't need scrolling
document.addEventListener('DOMContentLoaded', function () {
    const MIN_ROWS = 5;
    const GRADE_ORDER = ['Kindergarten', 'Grade 1', 'Grade 2', 'Grade 3', 'Grade 4', 'Grade 5', 'Grade 6'];
    const NEXT_SORT = { none: 'ascending', ascending: 'descending', descending: 'none' };

    const rows = Array.from(document.querySelectorAll('.student-row'));
    if (!rows.length) {
        return;
    }

    const search = document.getElementById('studentSearch');
    const frame = document.getElementById('studentTable');
    const content = document.getElementById('pageContent');
    const noResults = document.getElementById('noSearchResults');
    const pager = document.getElementById('studentPager');
    const pagerList = document.getElementById('studentPagerList');
    const pagerSummary = document.getElementById('studentPagerSummary');
    const rowHeight = rows[0].getBoundingClientRect().height;
    const sortHeads = Array.from(frame.querySelectorAll('th[aria-sort]'));
    const collator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });

    // Each row's sort values, read once. A missing grade or gender is null. position is the server's order, newest enrolled first.
    const sortData = new Map(rows.map(function (row, i) {
        const grade = GRADE_ORDER.indexOf(row.dataset.grade.replace('_', ' '));
        return [row, {
            name: row.querySelector('.student-name').title,     // the full name, without the No signature badge
            grade: grade < 0 ? null : grade,
            sex: row.dataset.sex || null,
            position: i,
        }];
    }));

    let matches = rows;
    let pageSize = MIN_ROWS;
    let currentPage = 1;
    let anchorRow = 0;      // first row of the page the user chose. Resizing keeps this row on screen.

    function pageCount() {
        return Math.max(1, Math.ceil(matches.length / pageSize));
    }

    // Always 7 slots once there are many pages, so the Next button stays put. null is a gap: 1 ... 4 5 6 ... 20
    function pageSlots() {
        const total = pageCount();
        if (total <= 7) {
            return Array.from({ length: total }, function (_, i) { return i + 1; });
        }
        if (currentPage <= 4) {
            return [1, 2, 3, 4, 5, null, total];
        }
        if (currentPage >= total - 3) {
            return [1, null, total - 4, total - 3, total - 2, total - 1, total];
        }
        return [1, null, currentPage - 1, currentPage, currentPage + 1, null, total];
    }

    function pagerItem(label, page, isDisabled) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'page-link';
        button.textContent = label;
        button.dataset.page = page;
        button.disabled = isDisabled;

        const item = document.createElement('li');
        item.className = 'page-item';
        item.classList.toggle('disabled', isDisabled);
        if (page === currentPage) {
            item.classList.add('active');
            button.setAttribute('aria-current', 'page');
        }
        item.appendChild(button);
        return item;
    }

    function drawPager() {
        pagerList.replaceChildren(
            pagerItem('Previous', 'previous', currentPage === 1),
            ...pageSlots().map(function (slot) {
                return slot ? pagerItem(String(slot), slot, false) : pagerItem('...', 'gap', true);
            }),
            pagerItem('Next', 'next', currentPage === pageCount())
        );
        pagerList.hidden = pageCount() < 2;

        if (!matches.length) {
            pagerSummary.textContent = '';
            return;
        }
        const first = (currentPage - 1) * pageSize + 1;
        const last = Math.min(currentPage * pageSize, matches.length);
        const noun = (search.value.trim() ? 'matching ' : '') + (matches.length === 1 ? 'student' : 'students');
        pagerSummary.textContent = `Showing ${first} to ${last} of ${matches.length} ${noun}`;
    }

    function drawPage(page) {
        currentPage = Math.min(Math.max(page, 1), pageCount());
        const first = (currentPage - 1) * pageSize;
        const shown = new Set(matches.slice(first, first + pageSize));
        rows.forEach(function (row) {
            row.hidden = !shown.has(row);
        });
        noResults.hidden = matches.length > 0;
        drawPager();
    }

    function showPage(page) {
        drawPage(page);
        anchorRow = (currentPage - 1) * pageSize;
    }

    // Shows as many rows as fit above the bottom of the screen. The table keeps that height on a shorter
    // page, so the page controls don't move while searching or changing pages.
    function fitToScreen() {
        if (!frame.offsetHeight) {
            return;     // hidden behind the loading placeholder
        }
        const tableChrome = frame.querySelector('thead').getBoundingClientRect().height +
            frame.offsetHeight - frame.clientHeight;
        const above = frame.getBoundingClientRect().top + window.scrollY;
        const below = pager.offsetHeight + parseFloat(getComputedStyle(pager).marginTop) +
            parseFloat(getComputedStyle(content).paddingBottom);
        const size = Math.max(MIN_ROWS, Math.floor((window.innerHeight - above - tableChrome - below) / rowHeight));

        if (size !== pageSize) {
            // An open menu would lose its row if that row moves to another page
            frame.querySelectorAll('.student-actions.show').forEach(function (button) {
                bootstrap.Dropdown.getOrCreateInstance(button).hide();
            });
            pageSize = size;
            drawPage(Math.floor(anchorRow / size) + 1);
        }
        frame.style.minHeight = `${tableChrome + Math.min(rows.length, size) * rowHeight}px`;
    }

    // Keeps the rows' current order, so search results stay sorted
    function filterRows() {
        const term = search.value.trim().toLowerCase();
        matches = rows.filter(function (row) {
            const name = row.querySelector('.student-name').title.toLowerCase();
            const lrn = row.querySelector('.student-lrn').textContent.toLowerCase();
            return name.includes(term) || lrn.includes(term);
        });
    }

    // A missing value goes last in either direction. Ties go by name, then by enrollment order.
    function compareBy(key, sign) {
        return function (rowA, rowB) {
            const a = sortData.get(rowA);
            const b = sortData.get(rowB);
            if (a[key] === null || b[key] === null) {
                if (a[key] !== b[key]) {
                    return a[key] === null ? 1 : -1;
                }
            } else {
                const order = typeof a[key] === 'number' ? a[key] - b[key] : collator.compare(a[key], b[key]);
                if (order) {
                    return sign * order;
                }
            }
            return collator.compare(a.name, b.name) || a.position - b.position;
        };
    }

    search.addEventListener('input', function () {
        filterRows();
        showPage(1);
    });

    // Each click on a header goes A to Z, then Z to A, then back to newest enrolled first
    frame.querySelector('thead').addEventListener('click', function (event) {
        const button = event.target.closest('.sort-btn');
        if (!button) {
            return;
        }
        const head = button.closest('th');
        const next = NEXT_SORT[head.getAttribute('aria-sort')];
        sortHeads.forEach(function (other) {
            other.setAttribute('aria-sort', 'none');
        });
        head.setAttribute('aria-sort', next);

        rows.sort(next === 'none' ? compareBy('position', 1) : compareBy(button.dataset.sort, next === 'ascending' ? 1 : -1));
        noResults.before(...rows);
        filterRows();
        showPage(1);
    });

    pagerList.addEventListener('click', function (event) {
        const button = event.target.closest('button[data-page]');
        if (!button || button.disabled) {
            return;
        }
        const target = button.dataset.page;
        if (target === 'previous') {
            showPage(currentPage - 1);
        } else if (target === 'next') {
            showPage(currentPage + 1);
        } else {
            showPage(Number(target));
        }
        // The buttons were redrawn, so focus goes back to the same one, or the current page if it is now disabled
        const again = pagerList.querySelector(`[data-page="${target}"]:not(:disabled)`);
        (again || pagerList.querySelector('[aria-current]')).focus();
    });

    // ---------- Delete: moves the student to the Archives without reloading, so the search, sorting and page stay ----------
    function removeRow(row) {
        const index = matches.indexOf(row);
        const neighbour = matches[index + 1] || matches[index - 1];
        rows.splice(rows.indexOf(row), 1);
        sortData.delete(row);
        row.remove();

        // The # column counts in enrollment order, as the server numbered it
        rows.slice().sort(compareBy('position', 1)).forEach(function (other, i) {
            other.cells[0].textContent = i + 1;
        });
        if (!rows.length) {
            noResults.cells[0].textContent = 'No enrolled students found.';
        }
        filterRows();
        drawPage(currentPage);
        fitToScreen();

        // The clicked dots are gone: focus the next row's dots, or the first on this page, or the search
        const visible = neighbour && !neighbour.hidden ? neighbour : matches.find(function (other) { return !other.hidden; });
        (visible ? visible.querySelector('.student-actions') : search).focus();
    }

    frame.addEventListener('submit', function (event) {
        const form = event.target.closest('form[data-archive]');
        if (!form) {
            return;
        }
        event.preventDefault();
        const row = form.closest('tr');
        confirmToast.ask({
            title: form.dataset.archive,
            opener: row.querySelector('.student-actions'),
            onYes: function () {
                return fetch(form.action, { method: 'POST', body: new FormData(form) }).then(function (response) {
                    if (response.status === 401) {
                        window.location.reload();       // signed out: the reload goes to sign in
                        return new Promise(function () {});
                    }
                    if (!response.ok) {
                        throw new Error(response.status);
                    }
                    return response.json();
                }).then(function (reply) {
                    removeRow(row);
                    confirmToast.done(reply.message);
                }).catch(function (error) {
                    confirmToast.done('Could not move the student to the Archives. Please try again.', 'danger');
                    throw error;        // the toast closes and focus goes back to the row's dots
                });
            },
        });
    });

    window.addEventListener('resize', fitToScreen);

    pager.hidden = false;
    showPage(1);        // draws the page controls first, because fitToScreen measures them
    fitToScreen();
});
