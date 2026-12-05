// Spreadsheet import (the Masterlist, the Dashboard's Yearly Metrics): sends the chosen .xlsx or .csv file. When some
// of its rows are already there, the server saves nothing and lists them; the window (import_modal.html) asks once, and
// Overwrite or Skip sends the same file again with the answer, so the server keeps nothing in between.
// Each form[data-import] holds its file input and [data-import-button], and says what it imports:
//   data-noun        one row ("student"), data-place where they already are ("on the Masterlist")
//   data-overwrite   what Overwrite does, for the window
//   data-reload      reload the page after an import (the server's message shows on it); without it the form gets an
//                    "imported" event with the server's reply, and the page refreshes itself (dashboard.js)
// Separate from enrolled.js, which stops when the list is empty.
document.addEventListener('DOMContentLoaded', function () {
    const forms = document.querySelectorAll('form[data-import]');
    const windowElement = document.getElementById('importModal');
    if (!forms.length || !windowElement) {
        return;
    }
    const popup = bootstrap.Modal.getOrCreateInstance(windowElement);
    const title = document.getElementById('importTitle');
    const note = document.getElementById('importNote');
    const list = document.getElementById('importList');
    const close = document.getElementById('importClose');
    const choices = windowElement.querySelectorAll('[data-import-choice]');
    let current = null;     // the form whose file the window is about
    let pending = null;     // 'overwrite' or 'skip', chosen in the window

    function show(heading, text, items, asking) {
        title.textContent = heading;
        note.textContent = text;
        list.replaceChildren(...items.map(function (item) {
            const entry = document.createElement('li');
            entry.textContent = item;
            return entry;
        }));
        list.hidden = !items.length;
        choices.forEach(function (choice) { choice.hidden = !asking; });
        close.textContent = asking ? 'Cancel' : 'Close';
        popup.show();
    }

    function parts(form) {
        return { file: form.querySelector('input[type="file"]'), button: form.querySelector('[data-import-button]') };
    }

    function setBusy(form, busy) {
        const button = parts(form).button;
        button.disabled = busy;
        button.textContent = busy ? 'Importing...' : 'Import';
    }

    function send(form, choice) {
        const data = new FormData(form);
        if (choice) {
            data.append('on_duplicate', choice);
        }
        current = form;
        setBusy(form, true);
        fetch(form.action, { method: 'POST', body: data }).then(function (response) {
            if (response.status === 413) {      // refused by Flask's MAX_CONTENT_LENGTH before the route runs
                return { status: 413 };
            }
            return response.json().then(function (reply) {
                return { status: response.status, reply: reply };
            });
        }).then(function (result) {
            const reply = result.reply;
            if (result.status === 200) {
                if ('reload' in form.dataset) {
                    window.location.reload();       // shows the new rows and the server's "Imported the file" message
                    return;
                }
                setBusy(form, false);
                parts(form).file.value = '';
                form.dispatchEvent(new CustomEvent('imported', { detail: reply }));
                return;
            }
            setBusy(form, false);
            if (result.status === 413) {
                show('The file is too large', 'Choose a file under 11 MB.', [], false);
            } else if (result.status === 409) {
                const count = reply.duplicates.length;
                const noun = form.dataset.noun + (count === 1 ? ' is' : 's are');
                show(count + ' ' + noun + ' already ' + form.dataset.place,
                     form.dataset.overwrite + ' Skip leaves them as they are and imports the rest. Cancel imports nothing.',
                     reply.duplicates.map(function (twin) { return 'Row ' + twin.row + ': ' + twin.name; }), true);
            } else {
                show('The file was not imported', 'Nothing was saved. Fix these in the file, then import it again.',
                     reply.errors.concat(reply.more ? ['and ' + reply.more + ' more'] : []), false);
            }
        }).catch(function () {      // offline, signed out, or a page that isn't the import's answer
            setBusy(form, false);
            show('Could not import the file', 'Nothing was saved. Please try again.', [], false);
        });
    }

    forms.forEach(function (form) {
        const file = parts(form).file;
        parts(form).button.addEventListener('click', function () {
            file.click();
        });
        file.addEventListener('change', function () {
            if (file.files.length) {
                send(form, null);
            }
        });
    });

    choices.forEach(function (choice) {
        choice.addEventListener('click', function () {
            pending = choice.dataset.importChoice;
            popup.hide();
        });
    });

    windowElement.addEventListener('hidden.bs.modal', function () {
        if (!current) {
            return;
        }
        const form = current;
        // Sent once the window has closed, so an answer that needs it can open it again (Bootstrap ignores show()
        // while it is still closing). send() reads the file before it is cleared below.
        if (pending) {
            send(form, pending);
            pending = null;
        }
        parts(form).file.value = '';    // so choosing the same file again, after fixing it, still sends it
        if (!parts(form).button.disabled) {
            parts(form).button.focus();
        }
    });
});
