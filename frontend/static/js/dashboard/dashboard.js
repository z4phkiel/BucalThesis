document.addEventListener('DOMContentLoaded', function () {
    const toggleBtn = document.getElementById('toggleMetricBtn');
    const metricsCard = document.getElementById('metricsCard');
    const fab = document.getElementById('metricEditFab');
    const forecastCard = document.getElementById('forecastCard');

    // Pages that extend this template load this script too, but don't have the dashboard
    if (!forecastCard) {
        return;
    }
    // Without view_metrics (Faculty) the page has the forecast and the small cards, but no yearly metrics to show or edit
    const hasMetrics = Boolean(toggleBtn && metricsCard && fab);

    const TYPING_PAUSE_MS = 700;    // how long after the last keystroke the save prompt starts
    const LOADING_BAR_MS = 600;     // matches the metric-loading-fill animation in index.css
    const SAVED_NOTICE_MS = 1800;
    const METRICS_PER_PAGE = 10;    // an even number, so every page starts on the same table stripe
    const PANEL_MS = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 300;   // matches .metrics-panel in index.css

    const fabLabel = document.getElementById('metricEditFabLabel');
    const loadingBar = document.getElementById('metricLoadingBar');
    const saveModal = document.getElementById('metricSaveModal');
    const saveSummary = document.getElementById('metricSaveSummary');
    const saveNote = document.getElementById('metricSaveNote');
    const saveError = document.getElementById('metricSaveError');
    const saveProgress = document.getElementById('metricSaveProgress');
    const discardBtn = document.getElementById('metricDiscardBtn');
    const saveBtn = document.getElementById('metricSaveBtn');
    const savedNotice = document.getElementById('metricSavedNotice');
    const metricsPanel = document.getElementById('metricsPanel');
    const metricsTable = document.getElementById('metricsTable');
    const pager = document.getElementById('metricsPager');
    const pagerSummary = document.getElementById('metricsPagerSummary');
    const pagerList = document.getElementById('metricsPagerList');
    const forecastPlaceholder = forecastCard.innerHTML;
    const tablePlaceholder = hasMetrics ? metricsTable.innerHTML : '';
    // Delete mode (delete-mode.js) and the spreadsheet import (import.js), for roles that may edit the metrics
    const deleteHolder = hasMetrics ? metricsCard.querySelector('[data-delete-mode]') : null;
    const importForm = hasMetrics ? metricsCard.querySelector('form[data-import]') : null;

    // The small cards, filled in from the same response as the forecast
    const smallCards = [
        { id: 'recentStudents', error: 'The recent enrollments could not be loaded.' },
        { id: 'weekEvents', error: 'This week\'s events could not be loaded.' },
    ].map(function (card) {
        card.el = document.getElementById(card.id);
        card.placeholder = card.el.innerHTML;
        return card;
    });

    let editableRows = [];      // filled in once the table has loaded
    let currentPage = 1;
    let tableOpen = false;
    let panelTimer = null;
    let editing = false;
    let typingTimer = null;
    let loadingTimer = null;
    let savedTimer = null;
    let latestForecastRequest = 0;
    let deleting = false;       // delete mode is on: the pencil hides, so ticked rows and typed edits never mix

    // The pencil belongs to the table, so it only shows while the table is open and has something to edit
    function updateFab() {
        fab.hidden = !(tableOpen && editableRows.length) || deleting;
    }

    // The table drops down when opened and folds back up when closed
    function setTableOpen(open) {
        tableOpen = open;
        clearTimeout(panelTimer);
        toggleBtn.textContent = open ? 'Hide Yearly Metric' : 'Show Yearly Metric';
        metricsPanel.classList.remove('is-settled');

        if (open) {
            metricsCard.classList.remove('d-none');
            void metricsPanel.offsetHeight;     // starts the animation from the closed height
            holdTableHeight();
        }
        metricsPanel.classList.toggle('is-open', open);

        panelTimer = setTimeout(function () {
            metricsPanel.classList.toggle('is-settled', open);
            metricsCard.classList.toggle('d-none', !open);
        }, PANEL_MS);
        updateFab();
    }

    function pageCount() {
        return Math.max(1, Math.ceil(editableRows.length / METRICS_PER_PAGE));
    }

    // Measured on a full page, so a shorter last page doesn't move the page controls or the card below
    function holdTableHeight() {
        if (currentPage < pageCount() && metricsTable.offsetHeight) {
            metricsTable.style.minHeight = `${metricsTable.offsetHeight}px`;
        }
    }

    function pageButton(label, page) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'page-link';
        button.textContent = label;
        button.dataset.page = page;

        const item = document.createElement('li');
        item.className = 'page-item';
        item.appendChild(button);
        return item;
    }

    function buildPager() {
        pagerList.replaceChildren(pageButton('Previous', 'previous'));
        for (let page = 1; page <= pageCount(); page++) {
            pagerList.appendChild(pageButton(String(page), page));
        }
        pagerList.appendChild(pageButton('Next', 'next'));
        pager.hidden = pageCount() < 2;
    }

    function updatePager() {
        const first = (currentPage - 1) * METRICS_PER_PAGE + 1;
        const last = Math.min(currentPage * METRICS_PER_PAGE, editableRows.length);
        pagerSummary.textContent = `Showing ${first} to ${last} of ${editableRows.length} school years`;

        pagerList.querySelectorAll('.page-link').forEach(function (button) {
            const target = button.dataset.page;
            const isCurrent = Number(target) === currentPage;
            const isDisabled = (target === 'previous' && currentPage === 1) ||
                (target === 'next' && currentPage === pageCount());

            button.disabled = isDisabled;
            button.parentElement.classList.toggle('active', isCurrent);
            button.parentElement.classList.toggle('disabled', isDisabled);
            if (isCurrent) {
                button.setAttribute('aria-current', 'page');
            } else {
                button.removeAttribute('aria-current');
            }
        });
    }

    // Other pages' rows are only hidden, so their unsaved edits stay in place and still get saved
    function showPage(page) {
        currentPage = Math.min(Math.max(page, 1), pageCount());
        const first = (currentPage - 1) * METRICS_PER_PAGE;
        editableRows.forEach(function (row, i) {
            row.hidden = i < first || i >= first + METRICS_PER_PAGE;
        });
        updatePager();
    }

    function showRowsPage(row) {
        showPage(Math.floor(editableRows.indexOf(row) / METRICS_PER_PAGE) + 1);
    }

    function rowInputs(row) {
        return Array.from(row.querySelectorAll('.metric-input'));
    }

    function setRowMode(row, mode) {
        // mode is either 'edit' or 'display'
        row.querySelectorAll('.metric-edit-group').forEach(function (group) {
            group.classList.toggle('d-none', mode === 'display');
        });
        row.querySelectorAll('.metric-display').forEach(function (display) {
            display.classList.toggle('d-none', mode === 'edit');
            if (mode === 'display') {
                const input = row.querySelector(`.metric-input[data-field="${display.dataset.field}"]`);
                const unit = display.querySelector('.metric-unit');
                display.querySelector('.metric-value').textContent = input.value === '' ? '—' : input.value;
                if (unit) {
                    unit.classList.toggle('is-blank', input.value === '');
                }
            }
        });
    }

    // defaultValue holds the last value the server has, so it is what edits are compared with
    function inputChanged(input) {
        if (input.value === '' || input.defaultValue === '') {
            return input.value !== input.defaultValue;
        }
        return Number(input.value) !== Number(input.defaultValue);
    }

    function changedRows() {
        return editableRows.filter(function (row) {
            return rowInputs(row).some(inputChanged);
        });
    }

    function refreshChanges() {
        editableRows.forEach(function (row) {
            let rowChanged = false;
            rowInputs(row).forEach(function (input) {
                const changed = inputChanged(input);
                input.classList.toggle('is-changed', changed);
                rowChanged = rowChanged || changed;
            });
            row.classList.toggle('is-changed', rowChanged);
            if (!rowChanged) {
                row.classList.remove('has-error');
            }
        });

        const rows = changedRows();
        const years = rows.map(function (row) { return row.dataset.schoolYear; });
        saveSummary.textContent = `${years.length === 1 ? 'School year' : 'School years'} changed: ${years.join(', ')}`;
        saveNote.hidden = !rows.some(function (row) {
            return rowInputs(row).some(function (input) { return input.value === ''; });
        });
        return rows;
    }

    function clearError() {
        saveError.textContent = '';
        saveError.hidden = true;
    }

    function hidePrompt() {
        clearTimeout(typingTimer);
        clearTimeout(loadingTimer);
        typingTimer = null;
        loadingTimer = null;
        loadingBar.hidden = true;
        saveModal.hidden = true;
        clearError();
    }

    function showLoadingThenModal() {
        typingTimer = null;
        savedNotice.hidden = true;
        loadingBar.hidden = false;
        loadingTimer = setTimeout(function () {
            loadingTimer = null;
            loadingBar.hidden = true;
            saveModal.hidden = false;
        }, LOADING_BAR_MS);
    }

    function promptToSave(delay) {
        // Once the bar or the modal is showing, further edits only update the modal's text
        if (!saveModal.hidden || loadingTimer) {
            return;
        }
        clearTimeout(typingTimer);
        typingTimer = setTimeout(showLoadingThenModal, delay);
    }

    function setEditing(on) {
        editing = on;
        metricsCard.classList.toggle('is-editing', on);
        fab.classList.toggle('is-editing', on);
        fab.setAttribute('aria-pressed', String(on));
        fab.setAttribute('aria-label', on ? 'Finish editing yearly metrics' : 'Edit yearly metrics');
        fabLabel.textContent = on ? 'Done editing' : 'Edit metrics';
        editableRows.forEach(function (row) {
            setRowMode(row, on ? 'edit' : 'display');
        });
        // Both reload the table, which would drop edits not saved yet
        if (deleteHolder) {
            deleteHolder.querySelector('[data-delete-toggle]').disabled = on;
        }
        if (importForm) {
            importForm.querySelector('[data-import-button]').disabled = on;
        }
    }

    function setSaving(saving) {
        saveProgress.hidden = !saving;
        saveProgress.firstElementChild.style.width = '0%';
        saveBtn.textContent = saving ? 'Saving...' : 'Save changes';
        [saveBtn, discardBtn, fab].forEach(function (control) {
            control.disabled = saving;
        });
        editableRows.forEach(function (row) {
            rowInputs(row).forEach(function (input) {
                input.readOnly = saving;
            });
        });
    }

    // Resolves to null when the row saved, or to the message explaining why it didn't
    function saveRow(row) {
        const payload = {};
        rowInputs(row).forEach(function (input) {
            // payload[input.dataset.field] = parseFloat(input.value) || 0;    // a blank field counts as 0
            payload[input.dataset.field] = input.value === '' ? null : Number(input.value);
        });

        return fetch(row.dataset.updateUrl, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').content
            },
            body: JSON.stringify(payload)
        })
            .then(function (res) {
                return res.json().then(function (body) {
                    return { status: res.status, body: body };
                });
            })
            .then(function (result) {
                if (result.status === 200 && result.body.success) {
                    rowInputs(row).forEach(function (input) {
                        input.value = payload[input.dataset.field];
                        input.defaultValue = input.value;
                    });
                    return null;
                }
                console.error('Save failed:', result.status, result.body);
                return result.body.error || `Save failed (status ${result.status}).`;
            })
            .catch(function (err) {
                console.error('Network/parse error:', err);
                return 'Could not reach the server. Your changes are still here, so please try again.';
            });
    }

    function showForecastRefreshError() {
        if (forecastCard.querySelector('.forecast-refresh-note')) {
            return;
        }
        const note = document.createElement('p');
        note.className = 'forecast-refresh-note small mt-3 mb-0';
        note.textContent = 'Your changes were saved, but the forecast could not be updated. Reload the page to see the latest forecast.';
        forecastCard.querySelector('.card-body').appendChild(note);
    }

    // Resolves to the table, forecast and small cards from the server
    function requestDashboardData() {
        return fetch(forecastCard.dataset.url, { cache: 'no-store' })
            .then(function (res) {
                if (res.status === 401) {
                    // Logged out in the meantime: reloading goes to the login page, so this never resolves
                    window.location.reload();
                    return new Promise(function () {});
                }
                if (!res.ok) {
                    throw new Error(`status ${res.status}`);
                }
                return res.text();
            })
            .then(function (html) {
                const page = new DOMParser().parseFromString(html, 'text/html');
                const table = page.getElementById('metricsTable');
                const forecast = page.getElementById('forecastCard');
                const cards = smallCards.map(function (card) {
                    return page.getElementById(card.id);
                });
                if ((hasMetrics && !table) || !forecast || cards.includes(null)) {
                    throw new Error('the response has no dashboard data');
                }
                return { table: table, forecast: forecast, cards: cards };
            });
    }

    function showLoadError() {
        forecastCard.innerHTML = `<div class="card-body dashboard-load-error">
            <p class="mb-3">The forecast could not be loaded.</p>
            <button type="button" class="btn btn-primary btn-sm" data-retry-dashboard>Try again</button>
        </div>`;
        if (hasMetrics) {
            metricsTable.innerHTML = '<div class="dashboard-load-error p-4">The yearly metrics could not be loaded.</div>';
        }
        smallCards.forEach(function (card) {
            card.el.innerHTML = '';
            const message = document.createElement('p');
            message.className = 'dashboard-load-error mb-0';
            message.textContent = card.error;
            card.el.appendChild(message);
        });
    }

    function loadDashboard() {
        forecastCard.innerHTML = forecastPlaceholder;
        if (hasMetrics) {
            metricsTable.innerHTML = tablePlaceholder;
            metricsTable.style.minHeight = '';
            pager.hidden = true;
        }
        forecastCard.setAttribute('aria-busy', 'true');
        smallCards.forEach(function (card) {
            card.el.innerHTML = card.placeholder;
            card.el.setAttribute('aria-busy', 'true');
        });

        requestDashboardData()
            .then(function (data) {
                forecastCard.innerHTML = data.forecast.innerHTML;
                smallCards.forEach(function (card, i) {
                    card.el.innerHTML = data.cards[i].innerHTML;
                });
                if (!hasMetrics) {
                    return;
                }
                metricsTable.innerHTML = data.table.innerHTML;
                editableRows = Array.from(metricsTable.querySelectorAll('tr')).filter(function (row) {
                    return row.querySelector('.metric-input');
                });
                buildPager();
                showPage(1);
                holdTableHeight();
                updateFab();
            })
            .catch(function (err) {
                console.error('Dashboard data failed to load:', err);
                showLoadError();
            })
            .finally(function () {
                forecastCard.removeAttribute('aria-busy');
                smallCards.forEach(function (card) {
                    card.el.removeAttribute('aria-busy');
                });
            });
    }

    // If saves overlap, only the newest response is used, so an older forecast can't replace a newer one
    function refreshForecast() {
        const request = ++latestForecastRequest;
        forecastCard.classList.add('is-updating');
        forecastCard.setAttribute('aria-busy', 'true');

        requestDashboardData()
            .then(function (data) {
                if (request === latestForecastRequest) {
                    forecastCard.innerHTML = data.forecast.innerHTML;
                }
            })
            .catch(function (err) {
                console.error('Forecast refresh failed:', err);
                if (request === latestForecastRequest) {
                    showForecastRefreshError();
                }
            })
            .finally(function () {
                if (request === latestForecastRequest) {
                    forecastCard.classList.remove('is-updating');
                    forecastCard.removeAttribute('aria-busy');
                }
            });
    }

    async function saveChanges() {
        const rows = refreshChanges();
        if (!rows.length) {
            hidePrompt();
            return;
        }

        clearError();
        setSaving(true);

        const failures = [];
        let firstFailedRow = null;
        for (let i = 0; i < rows.length; i++) {
            const error = await saveRow(rows[i]);
            rows[i].classList.toggle('has-error', Boolean(error));
            if (error) {
                failures.push(`${rows[i].dataset.schoolYear}: ${error}`);
                firstFailedRow = firstFailedRow || rows[i];
            }
            saveProgress.firstElementChild.style.width = `${((i + 1) / rows.length) * 100}%`;
        }

        setSaving(false);
        refreshChanges();

        // Any year that saved can change the forecast, even if another year in this save was rejected
        if (failures.length < rows.length) {
            refreshForecast();
        }

        if (failures.length) {
            saveError.textContent = failures.join(' ');
            saveError.hidden = false;
            showRowsPage(firstFailedRow);   // the rejected year may be on another page
            return;
        }

        hidePrompt();
        setEditing(false);
        savedNotice.hidden = false;
        clearTimeout(savedTimer);
        savedTimer = setTimeout(function () {
            savedNotice.hidden = true;
        }, SAVED_NOTICE_MS);
    }

    function discardChanges() {
        editableRows.forEach(function (row) {
            rowInputs(row).forEach(function (input) {
                input.value = input.defaultValue;
            });
        });
        refreshChanges();
        hidePrompt();
        setEditing(false);
    }

    function pulseModal() {
        saveModal.classList.remove('is-pulsing');
        void saveModal.offsetWidth;     // restarts the animation if it is already running
        saveModal.classList.add('is-pulsing');
    }

    forecastCard.addEventListener('click', function (event) {
        if (event.target.matches('[data-retry-dashboard]')) {
            loadDashboard();
        }
    });

    // Faculty: nothing to open, edit or page through, so the data is all there is
    if (!hasMetrics) {
        loadDashboard();
        return;
    }

    toggleBtn.addEventListener('click', function () {
        setTableOpen(!tableOpen);
        if (tableOpen || !editing) {
            return;
        }

        // Closing the table ends editing, unless there are edits left to save or discard
        if (changedRows().length) {
            promptToSave(0);
        } else {
            hidePrompt();
            setEditing(false);
        }
    });

    fab.addEventListener('click', function () {
        if (!editing) {
            setEditing(true);
            rowInputs(editableRows[(currentPage - 1) * METRICS_PER_PAGE])[0].focus();
            return;
        }

        // Unsaved edits are never dropped by leaving edit mode: they must be saved or discarded
        if (changedRows().length) {
            promptToSave(0);
            pulseModal();
            return;
        }
        hidePrompt();
        setEditing(false);
    });

    metricsCard.addEventListener('input', function (event) {
        if (!event.target.matches('.metric-input')) {
            return;
        }
        event.target.closest('tr').classList.remove('has-error');
        if (refreshChanges().length) {
            promptToSave(TYPING_PAUSE_MS);
        } else {
            hidePrompt();
        }
    });

    // Leaving a field or pressing Enter means the edit is finished, so there's no need to wait
    metricsCard.addEventListener('change', function (event) {
        if (event.target.matches('.metric-input') && changedRows().length) {
            promptToSave(0);
        }
    });

    metricsCard.addEventListener('keydown', function (event) {
        if (event.key === 'Enter' && event.target.matches('.metric-input') && changedRows().length) {
            event.preventDefault();
            promptToSave(0);
        }
    });

    pagerList.addEventListener('click', function (event) {
        const button = event.target.closest('.page-link');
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

        // Previous or Next can become disabled, which would drop keyboard focus
        if (button.disabled) {
            pagerList.querySelector('[aria-current="page"]').focus();
        }
    });

    saveBtn.addEventListener('click', saveChanges);
    discardBtn.addEventListener('click', discardChanges);

    // Years moved to the Archives or imported change the table and the forecast: both load again, the panel stays open
    if (deleteHolder) {
        deleteHolder.addEventListener('deletemodechange', function (event) {
            deleting = event.detail.on;
            updateFab();
        });
        deleteHolder.addEventListener('rowsarchived', loadDashboard);
    }
    if (importForm) {
        importForm.addEventListener('imported', function (event) {
            loadDashboard();
            confirmToast.done(event.detail.message);
        });
    }

    window.addEventListener('beforeunload', function (event) {
        if (changedRows().length) {
            event.preventDefault();
            event.returnValue = '';
        }
    });

    loadDashboard();
});
