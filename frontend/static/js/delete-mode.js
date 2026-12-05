// Delete mode: a table's "Delete mode" button shows a checkbox in each row, so several rows go to the Archives
// (or, in the Archives, are restored or deleted for good) in one step. A table opts in with data attributes:
//   [data-delete-mode] data-noun, data-nouns    holds the toggle, the bar, the batch form and the table
//   [data-delete-toggle]                        "Delete mode" / "Done"; Done clears every tick
//   [data-delete-bar] with [data-delete-count]  shown while on, with the action buttons
//   [data-delete-action="archive" | "restore"]  sends the batch form of the same name; any other action (the Archives'
//                                               "delete", a popup) only gets data-name and data-ids kept up to date
//   form[data-delete-form="archive" | "restore"]  the form the rows' checkboxes belong to (their form attribute)
//   input.select-all, input.row-select           in the first header cell and in each row's first cell
// A form with data-fetch (the Masterlist) is sent without leaving the page. The holder then gets a "rowsarchived"
// event with the ids the server moved, and the page removes those rows itself, keeping its search and page.
document.addEventListener('DOMContentLoaded', function () {
    const NAMES_SHOWN = 5;

    document.querySelectorAll('[data-delete-mode]').forEach(function (holder) {
        const toggle = holder.querySelector('[data-delete-toggle]');
        const bar = holder.querySelector('[data-delete-bar]');
        const count = holder.querySelector('[data-delete-count]');
        const actions = holder.querySelectorAll('[data-delete-action]');
        const selectAll = holder.querySelector('.select-all');
        let sending = false;        // a Restore on its way: the page is about to change

        function boxes() {
            return Array.from(holder.querySelectorAll('.row-select'));
        }
        function ticked() {
            return boxes().filter(function (box) { return box.checked; });
        }
        // Rows left out by a search or on another page have no layout box
        function shown() {
            return boxes().filter(function (box) { return box.offsetParent !== null; });
        }
        function amount(n) {
            return n + ' ' + (n === 1 ? holder.dataset.noun : holder.dataset.nouns);
        }
        // Every tick is named or counted, so rows hidden by a search or on another page never go unseen
        function names(list) {
            const named = list.slice(0, NAMES_SHOWN).map(function (box) { return box.dataset.name; }).join(', ');
            return list.length > NAMES_SHOWN ? named + ', and ' + (list.length - NAMES_SHOWN) + ' more' : named;
        }

        function update() {
            const list = ticked();
            count.textContent = list.length + ' selected';
            actions.forEach(function (action) {
                action.disabled = sending || !list.length;
                action.dataset.ids = list.map(function (box) { return box.value; }).join(',');
                action.dataset.name = list.length === 1 ? list[0].dataset.name : amount(list.length) + ': ' + names(list);
            });
            if (selectAll) {
                const visible = shown();
                const on = visible.filter(function (box) { return box.checked; }).length;
                selectAll.checked = visible.length > 0 && on === visible.length;
                selectAll.indeterminate = on > 0 && on < visible.length;
            }
        }

        function setMode(on) {
            holder.classList.toggle('is-deleting', on);
            toggle.setAttribute('aria-pressed', String(on));
            toggle.textContent = on ? 'Done' : 'Delete mode';
            bar.hidden = !on;
            if (!on) {
                boxes().forEach(function (box) { box.checked = false; });
            }
            update();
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
                confirmToast.done('Could not move the ' + holder.dataset.nouns + ' to the Archives. Please try again.', 'danger');
                throw error;        // the toast closes and focus goes back to the button
            });
        }

        toggle.addEventListener('click', function () {
            setMode(!holder.classList.contains('is-deleting'));
        });

        holder.addEventListener('change', function (event) {
            if (event.target === selectAll) {
                shown().forEach(function (box) { box.checked = selectAll.checked; });
            }
            if (event.target.matches('.row-select, .select-all')) {
                update();
            }
        });

        // A search or another page changes which rows are shown, and so the select-all box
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
                    action.textContent = 'Restoring...';
                    form.submit();
                    return;
                }
                const list = ticked();
                confirmToast.ask({
                    title: 'Move ' + amount(list.length) + ' to the Archives?',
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
                setMode(false);
                actions.forEach(function (action) {
                    if (action.dataset.deleteAction === 'restore') action.textContent = 'Restore';
                });
            }
        });
    });
});
