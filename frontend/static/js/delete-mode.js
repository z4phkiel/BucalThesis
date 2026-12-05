// Delete mode: a trashcan icon shows a checkbox in each row, so several rows go to the Archives (or, in the Archives,
// are restored or deleted for good) in one step. A page opts in with data attributes (delete_mode.html):
//   [data-delete-mode] data-noun                holds the trashcan, the action icons, the batch form and the table(s)
//   [data-delete-toggle]                        the trashcan: on and off (aria-pressed); off clears every tick
//   [data-delete-bar], [data-delete-count]      the action icons, shown while on; a hidden "3 selected" for screen readers
//   [data-delete-action="archive" | "restore"]  sends the batch form of the same name; any other action (the Archives'
//                                               "delete", a popup) only gets data-name and data-ids kept up to date
//   form[data-delete-form="archive" | "restore"]  the form the rows' checkboxes belong to (their form attribute)
//   input.select-all, input.row-select           in a table's first header cell and in each row's first cell; a row's
//                                               data-noun names its kind, so Linkage/Files reads "2 links and 1 file"
// The holder also gets a "deletemodechange" event (detail.on) each time the trashcan is pressed (dashboard.js).
// A form with data-fetch (the Masterlist) is sent without leaving the page. The holder then gets a "rowsarchived"
// event with the ids the server moved, and the page removes those rows itself, keeping its search and page.
document.addEventListener('DOMContentLoaded', function () {
    const NAMES_SHOWN = 5;
    // An action icon's tooltip and screen reader label, with the ticked rows counted (amount) or none ticked
    const LABELS = {
        archive: function (amount) { return amount ? 'Move ' + amount + ' to the Archives' : 'Move to Archives'; },
        restore: function (amount) { return amount ? 'Restore ' + amount : 'Restore'; },
        delete: function (amount) { return amount ? 'Delete ' + amount + ' permanently' : 'Delete permanently'; },
    };

    document.querySelectorAll('[data-delete-mode]').forEach(function (holder) {
        const toggle = holder.querySelector('[data-delete-toggle]');
        const bar = holder.querySelector('[data-delete-bar]');
        const count = holder.querySelector('[data-delete-count]');
        const actions = holder.querySelectorAll('[data-delete-action]');
        let sending = false;        // a Restore on its way: the page is about to change

        function boxes(within) {
            return Array.from((within || holder).querySelectorAll('.row-select'));
        }
        function ticked() {
            return boxes().filter(function (box) { return box.checked; });
        }
        // A select-all box's own table's rows that are shown: rows left out by a search or on another page have no box
        function shown(selectAll) {
            return boxes(selectAll.closest('table')).filter(function (box) { return box.offsetParent !== null; });
        }
        // "3 students", or "2 links and 1 file" for a page with two tables
        function amount(list) {
            const counts = new Map();
            list.forEach(function (box) {
                const noun = box.dataset.noun || holder.dataset.noun;
                counts.set(noun, (counts.get(noun) || 0) + 1);
            });
            return Array.from(counts, function (entry) {
                return entry[1] + ' ' + entry[0] + (entry[1] === 1 ? '' : 's');
            }).join(' and ');
        }
        // Every tick is named or counted, so rows hidden by a search or on another page never go unseen
        function names(list) {
            const named = list.slice(0, NAMES_SHOWN).map(function (box) { return box.dataset.name; }).join(', ');
            return list.length > NAMES_SHOWN ? named + ', and ' + (list.length - NAMES_SHOWN) + ' more' : named;
        }

        function update() {
            const list = ticked();
            const counted = list.length ? amount(list) : '';
            count.textContent = holder.classList.contains('is-deleting') ? list.length + ' selected' : '';
            actions.forEach(function (action) {
                const label = LABELS[action.dataset.deleteAction](counted);
                action.disabled = sending || !list.length;
                action.setAttribute('aria-label', label);
                action.title = label;
                action.querySelector('.delete-badge').textContent = list.length || '';
                action.dataset.ids = list.map(function (box) { return box.value; }).join(',');
                action.dataset.name = list.length === 1 ? list[0].dataset.name : counted + ': ' + names(list);
            });
            // Looked up each time: the Dashboard's table arrives after the page
            holder.querySelectorAll('.select-all').forEach(function (selectAll) {
                const visible = shown(selectAll);
                const on = visible.filter(function (box) { return box.checked; }).length;
                selectAll.checked = visible.length > 0 && on === visible.length;
                selectAll.indeterminate = on > 0 && on < visible.length;
            });
        }

        function setMode(on) {
            holder.classList.toggle('is-deleting', on);
            toggle.setAttribute('aria-pressed', String(on));
            bar.hidden = !on;
            if (!on) {
                boxes().forEach(function (box) { box.checked = false; });
            }
            update();
            holder.dispatchEvent(new CustomEvent('deletemodechange', { detail: { on: on } }));
        }

        function send(form) {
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
                setMode(false);
                holder.dispatchEvent(new CustomEvent('rowsarchived', { detail: { ids: reply.ids } }));
                confirmToast.done(reply.message);
            }).catch(function (error) {
                confirmToast.done('Could not move the ' + holder.dataset.noun + 's to the Archives. Please try again.', 'danger');
                throw error;        // the toast closes and focus goes back to the icon
            });
        }

        toggle.addEventListener('click', function () {
            setMode(!holder.classList.contains('is-deleting'));
        });

        holder.addEventListener('change', function (event) {
            if (event.target.matches('.select-all')) {
                shown(event.target).forEach(function (box) { box.checked = event.target.checked; });
            }
            if (event.target.matches('.row-select, .select-all')) {
                update();
            }
        });

        // A search or another page changes which rows are shown, and so the select-all boxes
        ['input', 'click', 'keyup'].forEach(function (type) {
            document.addEventListener(type, function () {
                if (holder.classList.contains('is-deleting')) {
                    requestAnimationFrame(update);
                }
            });
        });

        actions.forEach(function (action) {
            const form = holder.querySelector('form[data-delete-form="' + action.dataset.deleteAction + '"]');
            if (!form) {
                return;
            }
            action.addEventListener('click', function () {
                if (action.dataset.deleteAction === 'restore') {
                    sending = true;
                    action.disabled = true;
                    action.setAttribute('aria-busy', 'true');
                    form.submit();
                    return;
                }
                const list = ticked();
                confirmToast.ask({
                    title: 'Move ' + amount(list) + ' to the Archives?',
                    note: names(list) + '. ' + (list.length === 1 ? 'It' : 'They') + ' can be restored from the Archives.',
                    opener: action,
                    onYes: function () {
                        if ('fetch' in form.dataset) {
                            return send(form);
                        }
                        form.submit();      // leaves the page; the toast stays busy until the next page arrives
                    },
                });
            });
        });

        // The Back button can bring the page back as it was left, still ticked
        window.addEventListener('pageshow', function (event) {
            if (event.persisted) {
                sending = false;
                actions.forEach(function (action) { action.removeAttribute('aria-busy'); });
                setMode(false);
            }
        });

        update();       // labels and badges start from no ticks
    });
});
