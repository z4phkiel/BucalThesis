// Masterlist import: sends the chosen .xlsx or .csv file. When some of its students are already on the Masterlist,
// the server saves nothing and lists them; the window asks once, and Overwrite or Skip sends the same file again with
// the answer, so the server keeps nothing in between. Separate from enrolled.js, which stops when the list is empty.
document.addEventListener('DOMContentLoaded', function () {
    const form = document.getElementById('importForm');
    if (!form) {
        return;
    }
    const file = document.getElementById('importFile');
    const button = document.getElementById('importButton');
    const windowElement = document.getElementById('importModal');
    const popup = bootstrap.Modal.getOrCreateInstance(windowElement);
    const title = document.getElementById('importTitle');
    const note = document.getElementById('importNote');
    const list = document.getElementById('importList');
    const close = document.getElementById('importClose');
    const choices = windowElement.querySelectorAll('[data-import-choice]');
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

    function setBusy(busy) {
        button.disabled = busy;
        button.textContent = busy ? 'Importing...' : 'Import';
    }

    function send(choice) {
        const data = new FormData(form);
        if (choice) {
            data.append('on_duplicate', choice);
        }
        setBusy(true);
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
                window.location.reload();       // shows the new rows and the server's "Imported the file" message
                return;
            }
            setBusy(false);
            if (result.status === 413) {
                show('The file is too large', 'Choose a file under 11 MB.', [], false);
            } else if (result.status === 409) {
                const count = reply.duplicates.length;
                show(count + (count === 1 ? ' student is' : ' students are') + ' already on the Masterlist',
                     'Overwrite replaces their enrollment forms with the file (their signatures stay). ' +
                     'Skip leaves them as they are and imports the rest. Cancel imports nothing.',
                     reply.duplicates.map(function (twin) { return 'Row ' + twin.row + ': ' + twin.name; }), true);
            } else {
                show('The file was not imported', 'Nothing was saved. Fix these in the file, then import it again.',
                     reply.errors.concat(reply.more ? ['and ' + reply.more + ' more'] : []), false);
            }
        }).catch(function () {      // offline, signed out, or a page that isn't the import's answer
            setBusy(false);
            show('Could not import the file', 'Nothing was saved. Please try again.', [], false);
        });
    }

    button.addEventListener('click', function () {
        file.click();
    });

    file.addEventListener('change', function () {
        if (file.files.length) {
            send(null);
        }
    });

    choices.forEach(function (choice) {
        choice.addEventListener('click', function () {
            pending = choice.dataset.importChoice;
            popup.hide();
        });
    });

    windowElement.addEventListener('hidden.bs.modal', function () {
        // Sent once the window has closed, so an answer that needs it can open it again (Bootstrap ignores show()
        // while it is still closing). send() reads the file before it is cleared below.
        if (pending) {
            send(pending);
            pending = null;
        }
        file.value = '';    // so choosing the same file again, after fixing it, still sends it
        if (!button.disabled) {
            button.focus();
        }
    });
});
